import pytest

from agents.backtester import run_backtest


def candle(minute, opened, high, low, close, volume=10):
    open_time = 1_700_000_000_000 + minute * 60_000
    return {
        "open_time": open_time,
        "close_time": open_time + 59_999,
        "open": opened,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


def buy_on_first_bar(one_minute_rows, fifteen_minute_rows):
    return {"signal": "BUY" if len(one_minute_rows) == 1 else "HOLD"}


def test_backtest_enters_next_open_and_uses_stop_first_on_ambiguous_bar():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 101, 99, 100),
        candle(2, 100, 100, 100, 100),
    ]

    result = run_backtest(
        rows,
        initial_balance=1000,
        leverage=1,
        max_open_positions=1,
        take_profit_pct=0.5,
        stop_loss_pct=0.5,
        fee_rate=0,
        slippage_bps=0,
        min_history=1,
        signal_provider=buy_on_first_bar,
    )

    assert result["metrics"]["total_trades"] == 1
    trade = result["trades"][0]
    assert trade["entry_price"] == 100
    assert trade["exit_tag"] == "SL"
    assert trade["exit_price"] == pytest.approx(99.5)
    assert trade["net_pnl_usd"] == pytest.approx(-5)
    assert result["final_balance"] == pytest.approx(995)


def test_backtest_accounts_for_entry_and_exit_fees():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 101, 100, 100.8),
        candle(2, 100.8, 100.8, 100.8, 100.8),
    ]

    result = run_backtest(
        rows,
        initial_balance=1000,
        leverage=2,
        max_open_positions=1,
        take_profit_pct=0.5,
        stop_loss_pct=1,
        fee_rate=0.001,
        slippage_bps=0,
        min_history=1,
        signal_provider=buy_on_first_bar,
    )

    trade = result["trades"][0]
    assert trade["exit_tag"] == "TP"
    assert trade["gross_pnl_usd"] == pytest.approx(10)
    assert trade["fees_usd"] == pytest.approx(4)
    assert trade["net_pnl_usd"] == pytest.approx(6)
    assert result["final_balance"] == pytest.approx(1006)
    assert result["metrics"]["fees_paid_usd"] == pytest.approx(4)


def test_as_of_cutoff_excludes_unclosed_candles():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100, 100, 100),
        candle(2, 100, 100, 100, 100),
    ]
    cutoff = rows[2]["close_time"]

    result = run_backtest(
        rows,
        as_of_ms=cutoff,
        min_history=1,
        signal_provider=lambda *_: {"signal": "HOLD"},
    )
    assert result["candles_used"] == 2


def test_backtest_rejects_bad_or_out_of_order_candles():
    rows = [candle(1, 100, 100, 100, 100), candle(0, 100, 100, 100, 100)]
    with pytest.raises(ValueError, match="chronological"):
        run_backtest(rows, min_history=1, signal_provider=lambda *_: {"signal": "HOLD"})

    invalid = [candle(0, 100, 99, 101, 100)]
    with pytest.raises(ValueError, match="inconsistent"):
        run_backtest(invalid, min_history=1, signal_provider=lambda *_: {"signal": "HOLD"})


def test_backtest_rejects_non_finite_cost_parameters():
    with pytest.raises(ValueError, match="finite"):
        run_backtest(
            [candle(0, 100, 100, 100, 100), candle(1, 100, 100, 100, 100)],
            fee_rate=float("nan"),
            min_history=1,
            signal_provider=lambda *_: {"signal": "HOLD"},
        )


def test_csv_reader_loads_timestamp_strings(tmp_path):
    from scripts.backtest import read_candles

    path = tmp_path / "candles.csv"
    path.write_text(
        "open_time,open,high,low,close,volume,close_time\n"
        "1700000000000,100,101,99,100,10,1700000059999\n"
        "1700000060000,100,101,99,100,10,1700000119999\n",
        encoding="utf-8",
    )
    result = run_backtest(
        read_candles(path),
        min_history=1,
        signal_provider=lambda *_: {"signal": "HOLD"},
    )
    assert result["candles_used"] == 2



def test_as_of_cutoff_infers_close_time_when_csv_omits_it():
    start = 1_700_000_000_000
    rows = [
        {"open_time": start + index * 60_000, "open": 100, "high": 100, "low": 100, "close": 100, "volume": 1}
        for index in range(4)
    ]
    result = run_backtest(
        rows,
        as_of_ms=start + 120_000,
        min_history=1,
        signal_provider=lambda *_: {"signal": "HOLD"},
    )
    assert result["candles_used"] == 2


def test_backtester_rejects_missing_minute_data():
    rows = [candle(0, 100, 100, 100, 100), candle(2, 100, 100, 100, 100)]
    with pytest.raises(ValueError, match="consecutive 1-minute"):
        run_backtest(rows, min_history=1, signal_provider=lambda *_: {"signal": "HOLD"})


def test_stop_gap_fills_at_the_worse_candle_open():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100.1, 100, 100),
        candle(2, 95, 96, 94, 95),
        candle(3, 95, 95, 95, 95),
    ]
    result = run_backtest(
        rows,
        initial_balance=1000,
        leverage=1,
        max_open_positions=1,
        take_profit_pct=0.5,
        stop_loss_pct=0.5,
        fee_rate=0,
        slippage_bps=0,
        min_history=1,
        signal_provider=buy_on_first_bar,
    )
    trade = result["trades"][0]
    assert trade["exit_tag"] == "SL"
    assert trade["exit_price"] == pytest.approx(95.0)
    assert trade["net_pnl_usd"] == pytest.approx(-50.0)


def test_max_drawdown_includes_open_position_adverse_excursion():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 101, 95, 100),
        candle(2, 100, 100, 100, 100),
    ]
    result = run_backtest(
        rows,
        initial_balance=1000,
        leverage=1,
        max_open_positions=1,
        take_profit_pct=20,
        stop_loss_pct=10,
        trailing_activation_pct=50,
        fee_rate=0,
        slippage_bps=0,
        min_history=1,
        signal_provider=buy_on_first_bar,
    )
    assert result["metrics"]["max_drawdown_pct"] >= 4.9


def test_backtester_canonicalizes_symbol_and_rejects_punctuation():
    rows = [candle(0, 100, 100, 100, 100), candle(1, 100, 100, 100, 100)]
    result = run_backtest(rows, symbol="btc", min_history=1, signal_provider=lambda *_: {"signal": "HOLD"})
    assert result["symbol"] == "BTCUSDT"
    with pytest.raises(ValueError, match="valid base asset"):
        run_backtest(rows, symbol="BTC/USDT", min_history=1, signal_provider=lambda *_: {"signal": "HOLD"})



def test_new_trailing_peak_only_activates_on_the_following_candle():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100.6, 100.2, 100.5),
        candle(2, 100.5, 100.5, 100.2, 100.3),
        candle(3, 100.3, 100.3, 100.3, 100.3),
    ]
    result = run_backtest(
        rows,
        initial_balance=1000,
        leverage=1,
        max_open_positions=1,
        take_profit_pct=5,
        stop_loss_pct=5,
        trailing_activation_pct=0.4,
        trailing_drop_ratio=0.5,
        fee_rate=0,
        slippage_bps=0,
        min_history=1,
        signal_provider=buy_on_first_bar,
    )
    trade = result["trades"][0]
    assert trade["exit_tag"] == "TRAIL"
    assert trade["exit_price"] == pytest.approx(100.3)
