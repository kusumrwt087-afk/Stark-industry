import math

from web_server import _safe_float
from agents import stark_trader


def test_safe_float_rejects_non_finite_values():
    assert _safe_float("nan", 7.0) == 7.0
    assert _safe_float("inf", 7.0) == 7.0
    assert _safe_float("-inf", 7.0) == 7.0
    assert _safe_float("12.5", 7.0) == 12.5


def test_ai_confidence_out_of_range_falls_back(monkeypatch):
    monkeypatch.setattr(stark_trader.ai_brain, "ask", lambda *a, **k: "invalid")
    monkeypatch.setattr(
        stark_trader.ai_brain,
        "parse_json",
        lambda raw: {"signal": "BUY", "confidence": 101, "reason": "bad confidence"},
    )
    expected = {"signal": "HOLD", "confidence": 50, "reason": "safe fallback", "source": "TECH_FALLBACK"}
    monkeypatch.setattr(stark_trader, "evaluate_technical_signal", lambda ind: expected)
    result = stark_trader.evaluate_signal("BTCUSDT", {}, [])
    assert result == expected


def test_ai_confidence_nan_falls_back(monkeypatch):
    monkeypatch.setattr(stark_trader.ai_brain, "ask", lambda *a, **k: "invalid")
    monkeypatch.setattr(
        stark_trader.ai_brain,
        "parse_json",
        lambda raw: {"signal": "SELL", "confidence": math.nan, "reason": "bad confidence"},
    )
    expected = {"signal": "HOLD", "confidence": 50, "reason": "safe fallback", "source": "TECH_FALLBACK"}
    monkeypatch.setattr(stark_trader, "evaluate_technical_signal", lambda ind: expected)
    result = stark_trader.evaluate_signal("BTCUSDT", {}, [])
    assert result == expected
