import json

import pytest

from agents import stark_trader


def _rows(count, close_time=True):
    rows = []
    base = 1_700_000_000_000
    for i in range(count):
        price = 100.0 + i * 0.1
        row = [
            base + i * 60_000, str(price), str(price + 0.2),
            str(price - 0.2), str(price), "10",
        ]
        if close_time:
            row.append(base + i * 60_000 + 59_999)
        rows.append(row)
    return rows


def _indicators():
    return {
        "price": 100, "trend": "NEUTRAL", "ema20_15m": 100,
        "rsi": 50, "ema10": 100, "ema20": 100, "vol_ratio": 1,
        "momentum_pct": 0, "last_5_closes": [100, 100, 100, 100, 100],
    }


def test_closed_klines_excludes_current_candle():
    rows = _rows(3)
    now_ms = rows[2][6]
    assert len(stark_trader._closed_klines(rows, now_ms=now_ms)) == 2


def test_closed_klines_keeps_legacy_rows_without_close_time():
    rows = _rows(3, close_time=False)
    assert stark_trader._closed_klines(rows, now_ms=10) == rows


def test_compute_indicators_requires_sufficient_history():
    with pytest.raises(ValueError, match="At least 21"):
        stark_trader.compute_indicators(_rows(20), _rows(20))


def test_compute_indicators_rejects_non_finite_market_values():
    one_minute = _rows(21)
    one_minute[-1][4] = "nan"
    with pytest.raises(ValueError, match="finite"):
        stark_trader.compute_indicators(one_minute, _rows(20))


@pytest.mark.parametrize("confidence", ["NaN", "Infinity", "-Infinity", "-1", "101"])
def test_invalid_ai_confidence_falls_back_to_technical_signal(monkeypatch, confidence):
    monkeypatch.setattr(
        stark_trader.ai_brain,
        "ask",
        lambda *args, **kwargs: json.dumps({
            "signal": "BUY", "confidence": confidence, "reason": "bad",
        }),
    )
    monkeypatch.setattr(stark_trader, "evaluate_technical_signal", lambda ind: {
        "signal": "HOLD", "confidence": 50, "reason": "safe fallback",
        "source": "TECH_FALLBACK",
    })
    result = stark_trader.evaluate_signal("BTCUSDT", _indicators(), [])
    assert result["signal"] == "HOLD"
    assert result["source"] == "TECH_FALLBACK"


def test_valid_ai_confidence_is_preserved_and_context_is_sent(monkeypatch):
    captured = {}
    def fake_ask(prompt, **kwargs):
        captured["prompt"] = prompt
        return json.dumps({"signal": "BUY", "confidence": 82, "reason": "valid"})

    monkeypatch.setattr(stark_trader.ai_brain, "ask", fake_ask)
    indicators = {
        **_indicators(),
        "trend_5m": "BULLISH",
        "trend_1h": "BEARISH",
        "mtf_alignment": "MIXED",
        "market_regime": "TRANSITIONAL",
        "adx_15m": 27.5,
        "atr_pct_15m": 0.8,
    }
    result = stark_trader.evaluate_signal("BTCUSDT", indicators, [])
    assert result["signal"] == "BUY"
    assert result["confidence"] == 82
    assert result["source"] == "AI"
    assert "MTF alignment: MIXED" in captured["prompt"]
    assert "Market regime: TRANSITIONAL" in captured["prompt"]
    assert "Confidence is a bounded decision score" in captured["prompt"]



def test_adx_and_atr_are_computed_from_valid_trending_ohlc():
    adx, atr_pct = stark_trader._calculate_adx_atr(_rows(30))
    assert adx is not None and adx > 25
    assert atr_pct is not None and atr_pct > 0


def test_regime_and_mtf_context_are_exposed_to_signal_engine():
    result = stark_trader.compute_indicators(
        _rows(30), _rows(30), k5m=_rows(30), k1h=_rows(30)
    )
    assert result["trend_5m"] == "BULLISH"
    assert result["trend_15m"] == "BULLISH"
    assert result["trend_1h"] == "BULLISH"
    assert result["mtf_alignment"] == "BULLISH"
    assert result["market_regime"] == "TRENDING_UP"


def test_missing_higher_timeframe_data_is_marked_incomplete():
    result = stark_trader.compute_indicators(_rows(30), _rows(30))
    assert result["trend_5m"] == "UNKNOWN"
    assert result["trend_1h"] == "UNKNOWN"
    assert result["mtf_alignment"] == "INCOMPLETE"



def test_market_price_rejects_malformed_symbol_without_network(monkeypatch):
    monkeypatch.setattr(
        stark_trader.urllib.request, "urlopen",
        lambda *args, **kwargs: pytest.fail("network must not be called"),
    )
    assert stark_trader.get_crypto_price("BTC/USDT") is None
    assert stark_trader.get_crypto_price("BTCUSDT?") is None


@pytest.mark.parametrize(
    "symbol,interval,limit",
    [
        ("BTC/USDT", "1m", 30),
        ("BTCUSDT", "10m", 30),
        ("BTCUSDT", "1m", 0),
        ("BTCUSDT", "1m", True),
        ("BTCUSDT", "1m", 1001),
    ],
)
def test_kline_request_validates_symbol_interval_and_limit(symbol, interval, limit):
    with pytest.raises(ValueError):
        stark_trader.get_klines(symbol, interval, limit)


def test_start_rejects_malformed_symbol_without_network(monkeypatch):
    monkeypatch.setattr(
        stark_trader, "get_crypto_price",
        lambda symbol: pytest.fail("network must not be called"),
    )
    assert "Invalid symbol" in stark_trader.start("BTC/USDT")



def test_rsi_returns_neutral_for_flat_price_series():
    assert stark_trader.calculate_rsi([100.0] * 20, period=14) == 50.0


def test_rsi_keeps_extreme_values_for_strictly_directional_series():
    assert stark_trader.calculate_rsi(list(range(1, 21)), period=14) == 100.0
    assert stark_trader.calculate_rsi(list(range(20, 0, -1)), period=14) == 0.0



def test_compute_indicators_rejects_inconsistent_ohlc_ranges():
    one_minute = _rows(21)
    one_minute[-1][2] = "1"
    with pytest.raises(ValueError, match="internally consistent"):
        stark_trader.compute_indicators(one_minute, _rows(20))


def test_optional_timeframe_with_invalid_ohlcv_is_marked_unknown():
    invalid_5m = _rows(30)
    invalid_5m[-1][3] = "nan"
    result = stark_trader.compute_indicators(
        _rows(30), _rows(30), k5m=invalid_5m, k1h=_rows(30)
    )
    assert result["trend_5m"] == "UNKNOWN"
    assert result["mtf_alignment"] == "INCOMPLETE"
