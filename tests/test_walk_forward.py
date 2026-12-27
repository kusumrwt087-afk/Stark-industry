import pytest

from agents.walk_forward import run_walk_forward


def candles(count):
    rows = []
    base = 1_700_000_000_000
    for index in range(count):
        price = 100 + index * 0.01
        open_time = base + index * 60_000
        rows.append({
            "open_time": open_time,
            "close_time": open_time + 59_999,
            "open": price,
            "high": price + 0.1,
            "low": price - 0.1,
            "close": price,
            "volume": 10,
        })
    return rows


def test_walk_forward_starts_signals_after_warmup_and_splits_windows():
    seen_lengths = []

    def hold_provider(one_minute, fifteen_minute):
        seen_lengths.append(len(one_minute))
        return {"signal": "HOLD"}

    result = run_walk_forward(
        candles(12),
        warmup_bars=5,
        test_bars=3,
        signal_provider=hold_provider,
        min_history=1,
        initial_balance=1000,
        leverage=1,
        max_open_positions=1,
        fee_rate=0,
        slippage_bps=0,
    )

    assert len(result["folds"]) == 2
    assert [fold["test_candles"] for fold in result["folds"]] == [3, 3]
    assert result["aggregate_metrics"]["total_trades"] == 0
    assert result["assumptions"]["warmup_data_is_not_traded"] is True
    # Each fold begins signal evaluation on its first test candle.
    assert seen_lengths[0] == 6


def test_walk_forward_derives_end_time_when_csv_omits_close_time():
    rows = candles(8)
    for row in rows:
        row.pop("close_time")

    result = run_walk_forward(
        rows,
        warmup_bars=3,
        test_bars=3,
        signal_provider=lambda *_: {"signal": "HOLD"},
        leverage=1,
        max_open_positions=1,
        fee_rate=0,
        slippage_bps=0,
    )

    assert result["folds"][0]["test_end_time"] == rows[5]["open_time"] + 59_999


@pytest.mark.parametrize(
    "kwargs",
    [
        {"warmup_bars": 0, "test_bars": 2},
        {"warmup_bars": 2, "test_bars": 0},
        {"warmup_bars": 2, "test_bars": 3, "step_bars": 2},
    ],
)
def test_walk_forward_rejects_invalid_window_configuration(kwargs):
    with pytest.raises(ValueError):
        run_walk_forward(candles(12), **kwargs)


def test_walk_forward_rejects_insufficient_history():
    with pytest.raises(ValueError, match="not enough"):
        run_walk_forward(candles(5), warmup_bars=4, test_bars=2)


def test_walk_forward_keeps_each_fold_independent():
    result = run_walk_forward(
        candles(15),
        warmup_bars=5,
        test_bars=4,
        initial_balance=2500,
        signal_provider=lambda *_: {"signal": "HOLD"},
        min_history=1,
        leverage=1,
        max_open_positions=1,
        fee_rate=0,
        slippage_bps=0,
    )
    assert all(fold["metrics"]["net_profit_usd"] == 0 for fold in result["folds"])
    assert result["aggregate_metrics"]["independent_fold_starting_capital_usd"] == 2500
    assert "not a compounded" in result["aggregate_metrics"]["note"]
