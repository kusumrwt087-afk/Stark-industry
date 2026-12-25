import json
import sqlite3
from datetime import datetime

import pytest

from agents import stark_trader
import web_server


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(stark_trader, "DB_NAME", str(tmp_path / "test.db"))
    monkeypatch.setattr(stark_trader, "_loaded_db_path", None)
    monkeypatch.setattr(web_server, "_market_cache", {})
    for key, value in {
        "running": False,
        "symbol": "BTCUSDT",
        "balance": stark_trader.INITIAL_BALANCE,
        "position": None,
        "entry_price": 0.0,
        "peak_pnl_pct": 0.0,
        "entry_reason": "",
        "entry_strategy": "",
        "opened_at": "",
        "last_price": 0.0,
        "strategy_mode": "IDLE",
        "last_decision": "None yet",
        "last_check_time": "",
        "last_ai_check_ts": 0.0,
    }.items():
        monkeypatch.setitem(stark_trader.state, key, value)


def _klines(count=60):
    rows = []
    for index in range(count):
        close = 100.0 + index * 0.1
        rows.append([
            1_700_000_000_000 + index * 60_000,
            str(close - 0.05),
            str(close + 0.2),
            str(close - 0.2),
            str(close),
            "120",
        ])
    return rows


def test_status_and_sse_include_cached_price_while_paused(monkeypatch):
    monkeypatch.setattr(stark_trader, "get_cached_crypto_price", lambda symbol: 67_890.12)
    client = web_server.app.test_client()

    status = client.get("/api/status").get_json()
    assert status["trader"]["mode"] == "PAUSED"
    assert status["trader"]["last_price"] == 67_890.12

    frame = client.get("/api/stream?once=1").get_data(as_text=True)
    event = json.loads(frame.removeprefix("data: ").strip())
    assert event["trader"]["last_price"] == 67_890.12


def test_scanner_returns_indicator_signals_and_best_setup(monkeypatch):
    monkeypatch.setattr(stark_trader, "get_klines", lambda symbol, interval, limit: _klines(30))
    monkeypatch.setattr(stark_trader, "get_cached_crypto_price", lambda symbol: 123.45)
    monkeypatch.setattr(
        stark_trader,
        "evaluate_technical_signal",
        lambda indicators: {"signal": "BUY", "confidence": 80, "reason": "test"},
    )

    response = web_server.app.test_client().get("/api/scanner")
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["ok"]
    assert {coin["symbol"] for coin in payload["coins"]} == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
    assert sum(1 for coin in payload["coins"] if coin.get("best_setup")) == 1
    assert payload["coins"][0]["price"] == 123.45
    assert payload["coins"][0]["signal"] == "BUY"
    assert "rsi" in payload["coins"][0]


def test_candles_include_ohlcv_ema_series_and_trade_markers(monkeypatch):
    rows = _klines()
    monkeypatch.setattr(stark_trader, "get_klines", lambda symbol, interval, limit: rows[-limit:])
    stark_trader.init_db()
    conn = sqlite3.connect(stark_trader.DB_NAME)
    try:
        entry_time = datetime.fromtimestamp(rows[0][0] / 1000).strftime("%Y-%m-%d %H:%M:%S")
        close_time = datetime.fromtimestamp(rows[1][0] / 1000).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO trades "
            "(timestamp, symbol, action, price, result, profit, reason, entry_price, entry_timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (close_time, "BTCUSDT", "CLOSE_LONG", 105.0, "PROFIT", 1.0,
             "test", 104.0, entry_time),
        )
        conn.commit()
    finally:
        conn.close()

    response = web_server.app.test_client().get("/api/trader/candles?symbol=BTCUSDT&interval=1m&limit=60")
    payload = response.get_json()
    assert response.status_code == 200
    assert len(payload["candles"]) == 60
    assert set(payload["candles"][0]) == {"time", "open", "high", "low", "close", "volume"}
    assert len(payload["ema10"]) == len(payload["ema20"]) == 60
    assert {marker["type"] for marker in payload["markers"]} == {"entry", "exit"}


def test_settings_persist_and_reject_invalid_values():
    client = web_server.app.test_client()
    values = {
        "tp_pct": 1.25,
        "sl_pct": 0.75,
        "trail_pct": 0.5,
        "max_daily_loss_pct": 4.0,
        "check_interval_sec": 30,
        "scanner_symbols": "BTCUSDT,ETHUSDT,DOGEUSDT",
    }

    saved = client.post("/api/settings", json=values)
    assert saved.status_code == 200
    assert client.get("/api/settings").get_json()["settings"] == values

    assert client.post("/api/settings", json={"tp_pct": 0}).status_code == 400
    assert client.post("/api/settings", json={"tp_pct": True}).status_code == 400
    assert client.post("/api/settings", json={"check_interval_sec": 5.5}).status_code == 400
    assert client.post("/api/settings", json={"unexpected": 1}).status_code == 400
    assert client.post("/api/settings", json={"scanner_symbols": "BTCUSDT,BTCUSDT"}).status_code == 400


def test_force_close_records_trade_at_fresh_price(monkeypatch):
    stark_trader._save_open_position(
        "BTCUSDT", "LONG", 100.0, 0.0, "test signal", "2026-01-01 12:00:00", "AI"
    )
    monkeypatch.setattr(stark_trader, "get_cached_crypto_price", lambda symbol: 102.0)

    response = web_server.app.test_client().post("/api/trader/force-close")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["ok"]
    assert payload["price"] == 102.0
    assert payload["pnl_pct"] == 2.0
    assert stark_trader.state["position"] is None
    assert stark_trader.state["balance"] == 1020.0

    conn = sqlite3.connect(stark_trader.DB_NAME)
    try:
        trade = conn.execute(
            "SELECT action, price, reason FROM trades ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert trade == ("CLOSE_LONG", 102.0, "test signal [MANUAL]")
        assert conn.execute("SELECT COUNT(*) FROM open_position").fetchone()[0] == 0
    finally:
        conn.close()


def test_force_close_rejects_missing_position_and_unavailable_price(monkeypatch):
    client = web_server.app.test_client()
    missing = client.post("/api/trader/force-close")
    assert missing.status_code == 409
    assert not missing.get_json()["ok"]

    stark_trader._save_open_position(
        "BTCUSDT", "SHORT", 100.0, 0.0, "test signal", "2026-01-01 12:00:00", "AI"
    )
    monkeypatch.setattr(stark_trader, "_loaded_db_path", None)
    monkeypatch.setattr(stark_trader, "get_cached_crypto_price", lambda symbol: None)
    unavailable = client.post("/api/trader/force-close")

    assert unavailable.status_code == 503
    assert stark_trader.state["position"] == "SHORT"
    assert stark_trader.load_open_position()["position"] == "SHORT"


def test_existing_database_trades_table_is_migrated(tmp_path, monkeypatch):
    old_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(old_db)
    conn.execute(
        "CREATE TABLE trades (id INTEGER PRIMARY KEY, timestamp TEXT, symbol TEXT, "
        "action TEXT, price REAL, result TEXT, profit REAL, reason TEXT)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(stark_trader, "DB_NAME", str(old_db))

    stark_trader.init_db()
    conn = sqlite3.connect(old_db)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(trades)")}
        assert {"entry_price", "entry_timestamp"} <= columns
        assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 6
    finally:
        conn.close()
