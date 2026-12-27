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
    assert trade["exit_time"] == rows[1]["close_time"]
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



def test_gap_through_stop_uses_realistic_candle_open_fill():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100, 100, 100),
        candle(2, 98, 99, 97, 98),
        candle(3, 98, 98, 98, 98),
    ]
    result = run_backtest(
        rows, initial_balance=1000, leverage=1, max_open_positions=1,
        take_profit_pct=10, stop_loss_pct=0.5, trailing_activation_pct=10,
        fee_rate=0, slippage_bps=0, min_history=1, signal_provider=buy_on_first_bar,
    )
    assert result["trades"][0]["exit_tag"] == "SL"
    assert result["trades"][0]["exit_price"] == pytest.approx(98)


def test_gap_through_take_profit_uses_better_open_fill():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100, 100, 100),
        candle(2, 102, 103, 101.5, 102),
        candle(3, 102, 102, 102, 102),
    ]
    result = run_backtest(
        rows, initial_balance=1000, leverage=1, max_open_positions=1,
        take_profit_pct=0.5, stop_loss_pct=10, trailing_activation_pct=10,
        fee_rate=0, slippage_bps=0, min_history=1, signal_provider=buy_on_first_bar,
    )
    assert result["trades"][0]["exit_tag"] == "TP"
    assert result["trades"][0]["exit_price"] == pytest.approx(102)


def test_max_drawdown_includes_unrealized_intratrade_equity():
    rows = [
        candle(0, 100, 100, 100, 100),
        candle(1, 100, 100, 100, 100),
        candle(2, 100, 101, 89, 90),
        candle(3, 90, 100, 90, 100),
    ]
    result = run_backtest(
        rows, initial_balance=1000, leverage=1, max_open_positions=1,
        take_profit_pct=20, stop_loss_pct=20, trailing_activation_pct=50,
        fee_rate=0, slippage_bps=0, min_history=1, signal_provider=buy_on_first_bar,
    )
    assert result["final_balance"] == pytest.approx(1000)
    assert result["metrics"]["max_drawdown_pct"] == pytest.approx(10)
