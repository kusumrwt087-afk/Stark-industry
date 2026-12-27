"""Out-of-sample walk-forward evaluation for Stark Trader research.

Each fold uses earlier candles only as indicator warm-up and records trades
only inside the following, non-overlapping test window. This module never
places orders and delegates simulation to the deterministic backtester.
"""
from __future__ import annotations

import math
from typing import Callable, Iterable, Optional

from agents.backtester import _prepare_candles, _binance_row, run_backtest


def _positive_int(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _aggregate_metrics(folds, initial_balance):
    trades = [trade for fold in folds for trade in fold["trades"]]
    wins = [t["net_pnl_usd"] for t in trades if t["net_pnl_usd"] > 0]
    losses = [t["net_pnl_usd"] for t in trades if t["net_pnl_usd"] < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    total_pnl = sum(t["net_pnl_usd"] for t in trades)
    fold_count = len(folds)
    return {
        "folds": fold_count,
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": len(wins) / len(trades) * 100.0 if trades else 0.0,
        "net_pnl_usd": total_pnl,
        "average_fold_return_pct": (
            sum(f["metrics"]["return_pct"] for f in folds) / fold_count
            if fold_count else 0.0
        ),
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "worst_fold_return_pct": min(
            (f["metrics"]["return_pct"] for f in folds), default=0.0
        ),
        "best_fold_return_pct": max(
            (f["metrics"]["return_pct"] for f in folds), default=0.0
        ),
        "max_fold_drawdown_pct": max(
            (f["metrics"]["max_drawdown_pct"] for f in folds), default=0.0
        ),
        "fees_paid_usd": sum(t["fees_usd"] for t in trades),
        "independent_fold_starting_capital_usd": initial_balance,
        "note": "Fold returns are independent simulations; they are not a compounded portfolio curve.",
    }


def run_walk_forward(
    candles: Iterable,
    *,
    warmup_bars: int = 300,
    test_bars: int = 1440,
    step_bars: Optional[int] = None,
    initial_balance: float = 1000.0,
    signal_provider: Optional[Callable] = None,
    as_of_ms=None,
    **backtest_options,
):
    """Evaluate non-overlapping test windows after historical warm-up.

    The first signal in each fold is evaluated on the first test candle;
    any resulting entry occurs at the following candle open.
    Each fold starts with independent virtual capital. No parameter fitting or
    strategy optimization is performed by this evaluator.
    """
    warmup_bars = _positive_int(warmup_bars, "warmup_bars")
    test_bars = _positive_int(test_bars, "test_bars")
    step_bars = test_bars if step_bars is None else _positive_int(step_bars, "step_bars")
    if step_bars < test_bars:
        raise ValueError("step_bars must be at least test_bars to prevent overlapping test windows")
    try:
        initial_balance = float(initial_balance)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("initial_balance must be finite and positive") from exc
    if not math.isfinite(initial_balance) or initial_balance <= 0:
        raise ValueError("initial_balance must be finite and positive")

    bars = _prepare_candles(candles, as_of_ms=as_of_ms)
    if len(bars) < warmup_bars + 2:
        raise ValueError("not enough closed candles for warm-up and at least one test entry")

    options = dict(backtest_options)
    options.pop("min_history", None)  # warmup_bars owns the fold boundary

    folds = []
    fold_number = 1
    test_start = warmup_bars
    while test_start < len(bars) - 1:
        test_end = min(test_start + test_bars, len(bars))
        if test_end - test_start < 2:
            break

        # Prefix includes only data available by this fold's test end.
        # min_history delays all signals until the first test candle.
        prefix = [_binance_row(row) for row in bars[:test_end]]
        result = run_backtest(
            prefix,
            initial_balance=initial_balance,
            min_history=test_start + 1,
            signal_provider=signal_provider,
            **options,
        )
        last_test_candle = bars[test_end - 1]
        test_end_time = last_test_candle["close_time"]
        if test_end_time is None:
            # CSV inputs may omit close_time; the CLI and backtester treat
            # these as one-minute candles and use the minute's final millisecond.
            test_end_time = last_test_candle["open_time"] + 60_000 - 1

        folds.append({
            "fold": fold_number,
            "warmup_start_time": bars[0]["open_time"],
            "test_start_time": bars[test_start]["open_time"],
            "test_end_time": test_end_time,
            "warmup_candles": test_start,
            "test_candles": test_end - test_start,
            "metrics": result["metrics"],
            "trades": result["trades"],
            "candles_used": result["candles_used"],
        })
        fold_number += 1
        test_start += step_bars

    if not folds:
        raise ValueError("no complete walk-forward test window could be formed")

    return {
        "mode": "out_of_sample_walk_forward",
        "strategy": "technical_fallback" if signal_provider is None else "custom_signal_provider",
        "assumptions": {
            "folds_are_independent": True,
            "test_windows_overlap": False,
            "warmup_data_is_not_traded": True,
            "entries_use_next_candle_open": True,
            "ai_signals": "not used by the default deterministic strategy",
        },
        "warmup_bars": warmup_bars,
        "test_bars": test_bars,
        "step_bars": step_bars,
        "initial_balance_per_fold": initial_balance,
        "folds": folds,
        "aggregate_metrics": _aggregate_metrics(folds, initial_balance),
    }
