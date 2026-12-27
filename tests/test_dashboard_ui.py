from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_intelligence_panels_are_wired_to_real_data():
    html = (ROOT / "dashboard" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "dashboard" / "static" / "app.js").read_text(encoding="utf-8")
    required_ids = (
        "riskGateChip", "riskGateText", "riskPositionCount", "riskPositionFill",
        "riskUnrealizedPnl", "perfProfitFactor", "perfExpectancy", "perfAvgWin",
        "perfAvgLoss", "perfStreak", "btnRefreshPerformance", "marketRegime",
        "mtf5m", "mtf15m", "mtf1h", "mtfAlignment", "marketAdx", "marketAtr",
        "signalConfidenceValue", "signalConfidenceBar",
        "pulseDecision", "pulseDecisionDetail", "pulseAiState", "pulseStrategy",
        "pulseLastCheck", "btnExportTrades",
    )
    for element_id in required_ids:
        assert f'id="{element_id}"' in html
    assert "function renderRiskMonitor" in js
    assert "async function loadPerformanceAnalytics" in js
    assert 'apiJson("/api/trades?limit=200")' in js
    assert "ind.trend_5m" in js and "ind.trend_1h" in js
    assert "ind.market_regime" in js and "ind.mtf_alignment" in js
    assert "function renderSystemPulse" in js
    assert "function exportTradesCsv" in js
    assert 'link.download = `stark-paper-trades-' in js
