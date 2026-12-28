"""Regression tests for stop-loss, risk and state bugs."""
import sqlite3

import pytest

from agents import stark_trader
import web_server
from tests.test_dashboard_api import isolated_database  # noqa: F401  (autouse fixture)


def _open(symbol="ETHUSDT", side="LONG", entry=100.0, leverage=5, margin=250.0):
    stark_trader._save_open_position(
        symbol, side, entry, 0.0, "test", "2026-01-01 12:00:00", "AI", leverage, margin
    )
    stark_trader._loaded_db_path = None
    stark_trader._ensure_state_loaded()


def test_stop_loss_still_fires_while_trader_is_paused(monkeypatch):
    _open()
    stark_trader.state["running"] = False
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: 90.0)

    assert stark_trader._run_tick(now_ts=1) is False
    assert "ETHUSDT" not in stark_trader.load_open_positions()
    trade = stark_trader.get_recent_trades(1)[0]
    assert trade[5].endswith("[LIQ]") or trade[5].endswith("[SL]")


def test_position_monitor_closes_stop_loss_without_running_trader(monkeypatch):
    _open(leverage=5)
    stark_trader.state["running"] = False
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: 99.6)  # -0.4% < -0.3% SL

    assert stark_trader._protect_open_positions() == 1
    assert stark_trader.load_open_positions() == {}
    assert stark_trader.get_recent_trades(1)[0][5].endswith("[SL]")


def test_scan_error_on_one_coin_does_not_skip_stop_loss_on_another(monkeypatch):
    _open("SOLUSDT")
    stark_trader.state["running"] = True
    stark_trader.state["symbol"] = "BTCUSDT"
    prices = {"BTCUSDT": 50_000.0, "ETHUSDT": 3_000.0, "SOLUSDT": 99.0}
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: prices[s])

    def boom(*args, **kwargs):
        raise RuntimeError("klines down")

    monkeypatch.setattr(stark_trader, "get_klines", boom)
    assert stark_trader._run_tick(now_ts=10_000) is True
    assert "SOLUSDT" not in stark_trader.load_open_positions()


def test_open_positions_are_checked_before_entry_scanning(monkeypatch):
    _open("SOLUSDT")
    stark_trader.state["running"] = True
    stark_trader.state["symbol"] = "BTCUSDT"
    calls = []
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: calls.append(s) or 100.0)
    monkeypatch.setattr(stark_trader, "get_klines", lambda *a, **k: [])
    stark_trader._run_tick(now_ts=10_000)
    assert calls[0] == "SOLUSDT"


def test_close_reports_price_move_and_margin_roi_separately(monkeypatch):
    _open(leverage=5, margin=250.0)
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: 99.6)  # -0.4%
    stark_trader._protect_open_positions()
    closed = [e for e in stark_trader._events if "CLOSED" in e][-1]
    assert "price move -0.40%" in closed
    assert "-2.00% on margin" in closed


def test_loss_is_capped_at_margin_and_balance_never_negative(monkeypatch):
    stark_trader.save_balance(100.0)
    stark_trader.state["balance"] = 100.0
    _open(leverage=20, margin=100.0)
    stark_trader.state["balance"] = 100.0
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda s, **k: 80.0)  # -20% at 20x

    stark_trader._protect_open_positions()
    conn = sqlite3.connect(stark_trader.DB_NAME)
    try:
        pnl_usd, reason = conn.execute(
            "SELECT pnl_usd, reason FROM trades ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert pnl_usd == pytest.approx(-100.0)
    assert reason.endswith("[LIQ]")
    assert stark_trader.state["balance"] >= 0.0


def test_settings_reject_stop_loss_that_liquidates_first():
    client = web_server.app.test_client()
    bad = client.post("/api/settings", json={"sl_pct": 6, "leverage": 20})
    assert bad.status_code == 400
    assert "liquidate" in bad.get_json()["error"]
    assert client.post("/api/settings", json={"sl_pct": 4, "leverage": 20}).status_code == 200


def test_daily_loss_limit_counts_open_trade_losses(monkeypatch):
    stark_trader.save_settings({**stark_trader.get_settings(), "max_daily_loss_pct": 3.0})
    _open("SOLUSDT")
    stark_trader.state["positions"]["SOLUSDT"]["unrealized_usd"] = -40.0  # -4% of 1000
    stark_trader.state["running"] = True
    monkeypatch.setattr(stark_trader, "get_klines", lambda *a, **k: pytest.fail("should block"))
    stark_trader._check_entry_signal("BTCUSDT", 100.0, now_ts=10_000)
    assert stark_trader.state["running"] is False
    assert "including open trades" in stark_trader._events[-1]


def test_chosen_coin_is_not_replaced_by_open_trade():
    stark_trader.state["symbol"] = "BTCUSDT"
    _open("SOLUSDT")
    assert stark_trader.state["symbol"] == "BTCUSDT"
    assert stark_trader.state["position"] == "LONG"


def test_snapshot_uses_last_known_price_not_zero():
    stark_trader.state["last_price"] = 123.0
    snap, _ = web_server._get_trader_snapshot()
    assert snap["last_price"] == 123.0


def test_stop_keeps_protecting_open_trades(monkeypatch):
    _open()
    started = []
    monkeypatch.setattr(stark_trader, "ensure_position_monitor", lambda: started.append(True))
    message = stark_trader.stop()
    assert started and "still protected" in message
