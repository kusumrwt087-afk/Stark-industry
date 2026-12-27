"""Deterministic, fee-aware historical backtesting for Stark Trader.

This module is research-only. It never places exchange orders or uses API keys.
The default signal source is the local technical fallback; AI decisions are not
replayed because historical AI outputs are not reproducible.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Callable, Iterable, Optional


MINUTE_MS = 60_000
FIFTEEN_MINUTES_MS = 15 * MINUTE_MS


def _finite_number(value, field):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be numeric")
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def _normalize_candle(row):
    """Accept a Binance kline array or a mapping with OHLCV fields."""
    if isinstance(row, dict):
        open_time = row.get("open_time", row.get("timestamp"))
        close_time = row.get("close_time")
        values = [row.get(k) for k in ("open", "high", "low", "close", "volume")]
    elif isinstance(row, (list, tuple)) and len(row) >= 6:
        open_time = row[0]
        values = list(row[1:6])
        close_time = row[6] if len(row) > 6 else None
    else:
        raise ValueError("Each candle must be a Binance kline array or OHLCV mapping")

    if isinstance(open_time, bool):
        raise ValueError("candle open_time must be a millisecond timestamp")
    try:
        open_number = float(open_time)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("candle open_time must be a millisecond timestamp")
    if not math.isfinite(open_number) or int(open_number) != open_number:
        raise ValueError("candle open_time must be a finite integer timestamp")
    open_time = int(open_number)
    if close_time is not None:
        if isinstance(close_time, bool):
            raise ValueError("candle close_time must be a millisecond timestamp")
        try:
            close_number = float(close_time)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("candle close_time must be a millisecond timestamp")
        if not math.isfinite(close_number) or int(close_number) != close_number:
            raise ValueError("candle close_time must be a finite integer timestamp")
        close_time = int(close_number)

    opened, high, low, close, volume = [
        _finite_number(value, name)
        for value, name in zip(values, ("open", "high", "low", "close", "volume"))
    ]
    if min(opened, high, low, close) <= 0 or volume < 0:
        raise ValueError("OHLC prices must be positive and volume cannot be negative")
    if high < max(opened, close, low) or low > min(opened, close, high):
        raise ValueError("candle OHLC values are inconsistent")
    if close_time is not None and close_time < open_time:
        raise ValueError("candle close_time cannot precede open_time")

    return {
        "open_time": open_time,
        "open": opened,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "close_time": close_time,
    }


def _prepare_candles(candles: Iterable, as_of_ms=None):
    if as_of_ms is not None:
        if isinstance(as_of_ms, bool) or not isinstance(as_of_ms, (int, float)):
            raise ValueError("as_of_ms must be a millisecond timestamp")
        if not math.isfinite(float(as_of_ms)):
            raise ValueError("as_of_ms must be finite")
        as_of_ms = int(as_of_ms)

    prepared = []
    previous_time = None
    for raw in candles:
        candle = _normalize_candle(raw)
        if previous_time is not None:
            if candle["open_time"] <= previous_time:
                raise ValueError("candles must be strictly chronological with no duplicates")
            if candle["open_time"] - previous_time != MINUTE_MS:
                raise ValueError("expected consecutive 1-minute candles; gaps or another timeframe are not supported")
        previous_time = candle["open_time"]
        # Binance close_time is inclusive. Infer the standard 1m close if omitted.
        effective_close_time = (
            candle["close_time"]
            if candle["close_time"] is not None
            else candle["open_time"] + MINUTE_MS - 1
        )
        candle["close_time"] = effective_close_time
        if as_of_ms is not None and effective_close_time >= as_of_ms:
            continue
        prepared.append(candle)
    return prepared


def _binance_row(candle):
    return [
        candle["open_time"],
        str(candle["open"]),
        str(candle["high"]),
        str(candle["low"]),
        str(candle["close"]),
        str(candle["volume"]),
        candle["close_time"] if candle["close_time"] is not None else candle["open_time"] + MINUTE_MS - 1,
    ]


def _completed_15m_candles(candles):
    groups = defaultdict(list)
    for candle in candles:
        bucket = (candle["open_time"] // FIFTEEN_MINUTES_MS) * FIFTEEN_MINUTES_MS
        groups[bucket].append(candle)

    result = []
    for bucket in sorted(groups):
        rows = groups[bucket]
        # Require all 15 one-minute bars; partial buckets are never used.
        expected = [bucket + offset * MINUTE_MS for offset in range(15)]
        if [row["open_time"] for row in rows] != expected:
            continue
        result.append([
            bucket,
            str(rows[0]["open"]),
            str(max(row["high"] for row in rows)),
            str(min(row["low"] for row in rows)),
            str(rows[-1]["close"]),
            str(sum(row["volume"] for row in rows)),
            bucket + FIFTEEN_MINUTES_MS - 1,
        ])
    return result


def _execution_price(reference_price, side, is_entry, slippage_bps):
    fraction = slippage_bps / 10_000.0
    # LONG entry and SHORT exit are buys; SHORT entry and LONG exit are sells.
    is_buy = (side == "LONG" and is_entry) or (side == "SHORT" and not is_entry)
    return reference_price * (1.0 + fraction if is_buy else 1.0 - fraction)


def _pnl_pct(side, entry_price, exit_price):
    if side == "LONG":
        return (exit_price - entry_price) / entry_price * 100.0
    return (entry_price - exit_price) / entry_price * 100.0


def _close_trade(position, reference_exit, exit_tag, balance, fee_rate, slippage_bps):
    side = position["side"]
    exit_price = _execution_price(reference_exit, side, False, slippage_bps)
    gross_pct = _pnl_pct(side, position["entry_price"], exit_price)
    gross_usd = position["margin"] * (gross_pct / 100.0) * position["leverage"]
    exit_fee = position["margin"] * position["leverage"] * fee_rate
    net_usd = gross_usd - position["entry_fee"] - exit_fee
    new_balance = balance + gross_usd - exit_fee
    trade = {
        "side": side,
        "entry_time": position["entry_time"],
        "exit_time": position["last_time"],
        "entry_price": position["entry_price"],
        "exit_price": exit_price,
        "exit_tag": exit_tag,
        "gross_pnl_usd": gross_usd,
        "fees_usd": position["entry_fee"] + exit_fee,
        "net_pnl_usd": net_usd,
        "net_return_pct": (net_usd / position["margin"]) * 100.0 if position["margin"] else 0.0,
    }
    return trade, new_balance


def _metrics(trades, initial_balance, final_balance, equity_curve):
    wins = [trade["net_pnl_usd"] for trade in trades if trade["net_pnl_usd"] > 0]
    losses = [trade["net_pnl_usd"] for trade in trades if trade["net_pnl_usd"] < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    peak = initial_balance
    max_drawdown = 0.0
    for value in equity_curve:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak * 100.0)
    return {
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (len(wins) / len(trades) * 100.0) if trades else 0.0,
        "net_profit_usd": final_balance - initial_balance,
        "return_pct": ((final_balance / initial_balance) - 1.0) * 100.0,
        # None means there were no losing trades; JSON output remains finite/portable.
        "profit_factor": (gross_profit / gross_loss) if gross_loss else None,
        "max_drawdown_pct": max_drawdown,
        "average_win_usd": (gross_profit / len(wins)) if wins else 0.0,
        "average_loss_usd": (sum(losses) / len(losses)) if losses else 0.0,
        "fees_paid_usd": sum(trade["fees_usd"] for trade in trades),
    }


def run_backtest(
    candles: Iterable,
    *,
    symbol="BTCUSDT",
    initial_balance=1000.0,
    leverage=5,
    max_open_positions=4,
    take_profit_pct=0.6,
    stop_loss_pct=0.3,
    trailing_activation_pct=0.4,
    trailing_drop_ratio=0.5,
    fee_rate=0.0004,
    slippage_bps=2.0,
    min_history=300,
    as_of_ms=None,
    signal_provider: Optional[Callable] = None,
):
    """Backtest closed one-minute candles with next-open entries and conservative exits.

    signal_provider receives (recent_1m_binance_rows, completed_15m_binance_rows)
    and returns a mapping with signal BUY/SELL/HOLD. By default the existing
    technical fallback is used; the AI brain is deliberately not called.
    """
    symbol_raw = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{2,15}(?:USDT)?", symbol_raw):
        raise ValueError("symbol must be a valid base asset or USDT pair, e.g. BTCUSDT")
    base_symbol = symbol_raw[:-4] if symbol_raw.endswith("USDT") else symbol_raw
    if not base_symbol or base_symbol == "USDT":
        raise ValueError("symbol must include a base asset before USDT")
    symbol = base_symbol + "USDT"

    initial_balance = _finite_number(initial_balance, "initial_balance")
    take_profit_pct = _finite_number(take_profit_pct, "take_profit_pct")
    stop_loss_pct = _finite_number(stop_loss_pct, "stop_loss_pct")
    trailing_activation_pct = _finite_number(trailing_activation_pct, "trailing_activation_pct")
    trailing_drop_ratio = _finite_number(trailing_drop_ratio, "trailing_drop_ratio")
    fee_rate = _finite_number(fee_rate, "fee_rate")
    slippage_bps = _finite_number(slippage_bps, "slippage_bps")
    if initial_balance <= 0 or isinstance(min_history, bool) or not isinstance(min_history, int) or min_history < 1:
        raise ValueError("initial_balance must be positive and min_history must be a positive integer")
    if isinstance(leverage, bool) or not isinstance(leverage, int) or not 1 <= leverage <= 100:
        raise ValueError("leverage must be an integer from 1 to 100")
    if isinstance(max_open_positions, bool) or not isinstance(max_open_positions, int) or max_open_positions < 1:
        raise ValueError("max_open_positions must be a positive integer")
    if not 0 < take_profit_pct <= 100 or not 0 < stop_loss_pct <= 100:
        raise ValueError("take-profit and stop-loss percentages must be between 0 and 100")
    if not 0 < trailing_drop_ratio <= 1:
        raise ValueError("trailing_drop_ratio must be in (0, 1]")
    if fee_rate < 0 or slippage_bps < 0 or slippage_bps >= 10_000:
        raise ValueError("fee_rate and slippage_bps must be non-negative; slippage must be below 10000 bps")

    bars = _prepare_candles(candles, as_of_ms=as_of_ms)
    if len(bars) < 2:
        raise ValueError("at least two closed candles are required")

    if signal_provider is None:
        from agents import stark_trader

        def signal_provider(one_minute_rows, fifteen_minute_rows):
            if len(fifteen_minute_rows) < 20 or len(one_minute_rows) < 21:
                return {"signal": "HOLD", "reason": "Insufficient indicator history"}
            indicators = stark_trader.compute_indicators(one_minute_rows, fifteen_minute_rows)
            return stark_trader.evaluate_technical_signal(indicators)

    balance = initial_balance
    trades = []
    equity_curve = [initial_balance]
    drawdown_curve = [initial_balance]
    position = None
    warmup = max(1, int(min_history))

    completed_15m = _completed_15m_candles(bars)
    next_15m_index = 0
    available_15m = []

    for index in range(warmup - 1, len(bars)):
        bar = bars[index]
        current_close_time = bar["close_time"]
        if current_close_time is None:
            current_close_time = bar["open_time"] + MINUTE_MS - 1
        while (
            next_15m_index < len(completed_15m)
            and completed_15m[next_15m_index][6] <= current_close_time
        ):
            available_15m.append(completed_15m[next_15m_index])
            next_15m_index += 1

        if position is not None:
            position["last_time"] = bar["close_time"]
            side = position["side"]
            if side == "LONG":
                favorable = _pnl_pct(side, position["entry_price"], bar["high"])
                adverse = _pnl_pct(side, position["entry_price"], bar["low"])
                adverse_price = bar["low"]
            else:
                favorable = _pnl_pct(side, position["entry_price"], bar["low"])
                adverse = _pnl_pct(side, position["entry_price"], bar["high"])
                adverse_price = bar["high"]
            # Use the peak known before this candle for trailing decisions. OHLC data
            # cannot establish whether the high or low came first inside this bar.
            prior_peak_pnl_pct = position["peak_pnl_pct"]

            # Include open-position adverse mark-to-market in maximum drawdown.
            adverse_fill = _execution_price(adverse_price, side, False, slippage_bps)
            adverse_pnl = _pnl_pct(side, position["entry_price"], adverse_fill)
            estimated_exit_fee = position["margin"] * position["leverage"] * fee_rate
            adverse_equity = (
                balance
                + position["margin"] * position["leverage"] * (adverse_pnl / 100.0)
                - estimated_exit_fee
            )
            drawdown_curve.append(adverse_equity)

            stop_hit = adverse <= -stop_loss_pct
            target_hit = favorable >= take_profit_pct
            trail_level = prior_peak_pnl_pct * trailing_drop_ratio
            trail_hit = (
                prior_peak_pnl_pct >= trailing_activation_pct
                and adverse <= trail_level
            )

            if stop_hit or target_hit or trail_hit:
                if stop_hit:
                    tag = "SL"
                    stop_trigger = position["entry_price"] * (
                        1.0 - stop_loss_pct / 100.0 if side == "LONG"
                        else 1.0 + stop_loss_pct / 100.0
                    )
                    gapped_through_stop = (
                        bar["open"] < stop_trigger if side == "LONG"
                        else bar["open"] > stop_trigger
                    )
                    trigger = bar["open"] if gapped_through_stop else stop_trigger
                elif target_hit:
                    tag = "TP"
                    trigger = position["entry_price"] * (
                        1.0 + take_profit_pct / 100.0 if side == "LONG"
                        else 1.0 - take_profit_pct / 100.0
                    )
                else:
                    tag = "TRAIL"
                    trail_trigger = position["entry_price"] * (
                        1.0 + trail_level / 100.0 if side == "LONG"
                        else 1.0 - trail_level / 100.0
                    )
                    gapped_through_trail = (
                        bar["open"] < trail_trigger if side == "LONG"
                        else bar["open"] > trail_trigger
                    )
                    trigger = bar["open"] if gapped_through_trail else trail_trigger
                trade, balance = _close_trade(
                    position, trigger, tag, balance, fee_rate, slippage_bps
                )
                trades.append(trade)
                equity_curve.append(balance)
                drawdown_curve.append(balance)
                position = None
                continue

            position["peak_pnl_pct"] = max(prior_peak_pnl_pct, favorable)
            mark_fill = _execution_price(bar["close"], side, False, slippage_bps)
            mark_pnl = _pnl_pct(side, position["entry_price"], mark_fill)
            drawdown_curve.append(
                balance
                + position["margin"] * position["leverage"] * (mark_pnl / 100.0)
                - estimated_exit_fee
            )
        else:
            drawdown_curve.append(balance)

        if index == len(bars) - 1 or position is not None:
            continue

        one_minute_rows = [_binance_row(item) for item in bars[max(0, index - 29):index + 1]]
        decision = signal_provider(one_minute_rows, available_15m[-30:])
        signal = str((decision or {}).get("signal", "HOLD")).upper()
        if signal not in ("BUY", "SELL", "HOLD"):
            raise ValueError("signal_provider must return BUY, SELL, or HOLD")

        if signal in ("BUY", "SELL"):
            side = "LONG" if signal == "BUY" else "SHORT"
            entry_reference = bars[index + 1]["open"]
            entry_price = _execution_price(entry_reference, side, True, slippage_bps)
            margin = balance / max_open_positions
            entry_fee = margin * leverage * fee_rate
            balance -= entry_fee
            drawdown_curve.append(balance)
            position = {
                "side": side,
                "entry_time": bars[index + 1]["open_time"],
                "last_time": bars[index + 1]["open_time"],
                "entry_price": entry_price,
                "margin": margin,
                "leverage": leverage,
                "entry_fee": entry_fee,
                "peak_pnl_pct": 0.0,
            }

    if position is not None:
        last_bar = bars[-1]
        position["last_time"] = last_bar["close_time"]
        trade, balance = _close_trade(
            position, last_bar["close"], "END_OF_DATA", balance, fee_rate, slippage_bps
        )
        trades.append(trade)
        equity_curve.append(balance)
        drawdown_curve.append(balance)

    summary = _metrics(trades, initial_balance, balance, drawdown_curve)
    return {
        "symbol": symbol,
        "timeframe": "1m",
        "strategy": "technical_fallback",
        "assumptions": {
            "entry": "next candle open after a closed-candle signal",
            "same_candle_conflict": "stop-loss is evaluated before take-profit and trailing stop",
            "fees": "charged on leveraged notional at entry and exit",
            "slippage_bps_per_side": slippage_bps,
            "incomplete_candles": "close_time is inferred when omitted; with as_of_ms, bars closing at/after the cutoff are excluded",
            "data_continuity": "requires consecutive 1-minute candle open times",
            "drawdown": "includes estimated intrabar adverse mark-to-market equity and exit costs",
            "gap_execution": "stop and trailing stops fill at the candle open when price gaps through the trigger",
            "trailing_activation": "uses the peak known before each candle to avoid assuming intrabar high-before-low ordering",
            "ai_signals": "not used; default backtest is deterministic technical fallback only",
        },
        "initial_balance": initial_balance,
        "final_balance": balance,
        "equity_curve": equity_curve,
        "trades": trades,
        "metrics": summary,
        "candles_used": len(bars),
    }
