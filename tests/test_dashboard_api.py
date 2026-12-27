import base64
import json
import sqlite3
from datetime import datetime

import pytest

from agents import stark_trader
import web_server


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_USERNAME", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setattr(stark_trader, "DB_NAME", str(tmp_path / "test.db"))
    monkeypatch.setattr(stark_trader, "_loaded_db_path", None)
    monkeypatch.setattr(web_server, "_market_cache", {})
    for key, value in {
        "running": False,
        "symbol": "BTCUSDT",
        "balance": stark_trader.INITIAL_BALANCE,
        "position": None,
        "positions": {},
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
        "last_symbol_check_ts": {},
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
        "leverage": 10,
        "max_open_positions": 3,
    }

    saved = client.post("/api/settings", json=values)
    assert saved.status_code == 200
    assert client.get("/api/settings").get_json()["settings"] == values

    assert client.post("/api/settings", json={"tp_pct": 0}).status_code == 400
    assert client.post("/api/settings", json={"tp_pct": True}).status_code == 400
    assert client.post("/api/settings", json={"check_interval_sec": 5.5}).status_code == 400
    assert client.post("/api/settings", json={"unexpected": 1}).status_code == 400
    assert client.post("/api/settings", json={"scanner_symbols": "BTCUSDT,BTCUSDT"}).status_code == 400
    assert client.post("/api/settings", json={"leverage": 8}).status_code == 400
    assert client.post("/api/settings", json={"max_open_positions": 2}).status_code == 400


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
    assert payload["pnl_usd"] == 25.0
    assert stark_trader.state["position"] is None
    assert stark_trader.state["balance"] == 1025.0

    conn = sqlite3.connect(stark_trader.DB_NAME)
    try:
        trade = conn.execute(
            "SELECT action, price, reason FROM trades ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert trade == ("CLOSE_LONG", 102.0, "test signal [MANUAL]")
        allocation = conn.execute(
            "SELECT leverage, margin, pnl_usd FROM trades ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert allocation == (5, 250.0, pytest.approx(25.0))
        assert conn.execute("SELECT COUNT(*) FROM open_position").fetchone()[0] == 0
    finally:
        conn.close()
    trade_api = web_server.app.test_client().get("/api/trades").get_json()["trades"][0]
    assert trade_api["leverage"] == 5
    assert trade_api["margin"] == 250
    assert trade_api["pnl_usd"] == pytest.approx(25)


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
        assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 8
    finally:
        conn.close()


def test_legacy_single_position_table_migrates_to_multi_position_schema(tmp_path, monkeypatch):
    old_db = tmp_path / "legacy-position.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(
        "CREATE TABLE open_position (id INTEGER PRIMARY KEY CHECK (id = 1), "
        "symbol TEXT, position TEXT, entry_price REAL, peak_pnl_pct REAL, "
        "entry_reason TEXT, opened_at TEXT, strategy TEXT);"
        "INSERT INTO open_position VALUES "
        "(1, 'BTCUSDT', 'LONG', 100, 0, 'legacy', '2026-01-01 12:00:00', 'AI');"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(stark_trader, "DB_NAME", str(old_db))

    stark_trader.init_db()
    stark_trader._save_open_position(
        "ETHUSDT", "SHORT", 200, 0, "new", "2026-01-01 12:01:00", "AI", 10, 250
    )

    conn = sqlite3.connect(old_db)
    try:
        rows = conn.execute(
            "SELECT symbol, leverage, margin FROM open_position ORDER BY symbol"
        ).fetchall()
        assert rows == [("BTCUSDT", 1, 1000.0), ("ETHUSDT", 10, 250.0)]
    finally:
        conn.close()


def test_status_exposes_live_margin_and_leverage_for_each_position(monkeypatch):
    stark_trader._save_open_position(
        "BTCUSDT", "LONG", 100, 0, "btc", "2026-01-01 12:00:00", "AI", 10, 250
    )
    stark_trader._save_open_position(
        "ETHUSDT", "SHORT", 200, 0, "eth", "2026-01-01 12:01:00", "AI", 20, 125
    )
    prices = {"BTCUSDT": 102, "ETHUSDT": 198}
    monkeypatch.setattr(
        stark_trader, "get_cached_crypto_price", lambda symbol: prices.get(symbol)
    )

    payload = web_server.app.test_client().get("/api/status").get_json()["trader"]
    assert len(payload["active_positions"]) == 2
    btc, eth = payload["active_positions"]
    assert (btc["symbol"], btc["margin"], btc["leverage"], btc["notional"]) == (
        "BTCUSDT", 250, 10, 2500
    )
    assert btc["unrealized_pnl_usd"] == 50
    assert (eth["symbol"], eth["margin"], eth["leverage"], eth["notional"]) == (
        "ETHUSDT", 125, 20, 2500
    )
    assert eth["unrealized_pnl_usd"] == pytest.approx(25)


def test_force_close_targets_only_requested_symbol(monkeypatch):
    stark_trader._save_open_position(
        "BTCUSDT", "LONG", 100, 0, "btc", "2026-01-01 12:00:00", "AI", 10, 250
    )
    stark_trader._save_open_position(
        "ETHUSDT", "SHORT", 200, 0, "eth", "2026-01-01 12:01:00", "AI", 10, 250
    )
    monkeypatch.setattr(stark_trader, "get_cached_crypto_price", lambda symbol: 102)

    result, status_code = stark_trader.force_close_position("BTCUSDT")

    assert status_code == 200
    assert result["symbol"] == "BTCUSDT"
    assert set(stark_trader.load_open_positions()) == {"ETHUSDT"}
    assert stark_trader.load_balance() == pytest.approx(1050)


def test_trading_tick_opens_multiple_distinct_symbol_positions(monkeypatch):
    stark_trader.save_settings({
        **stark_trader.get_settings(),
        "scanner_symbols": "BTCUSDT,ETHUSDT,SOLUSDT,DOGEUSDT",
        "leverage": 10,
        "max_open_positions": 4,
    })
    stark_trader.state["running"] = True
    stark_trader.state["symbol"] = "BTCUSDT"
    monkeypatch.setattr(stark_trader, "get_crypto_price", lambda symbol: 100.0)
    monkeypatch.setattr(stark_trader, "get_klines", lambda *args: _klines())
    monkeypatch.setattr(stark_trader, "get_recent_trades", lambda limit: [])
    monkeypatch.setattr(
        stark_trader,
        "evaluate_signal",
        lambda *args: {"signal": "BUY", "confidence": 90, "reason": "test", "source": "AI"},
    )

    assert stark_trader._run_tick(now_ts=10_000)
    positions = stark_trader.load_open_positions()
    assert set(positions) == {"BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"}
    assert {item["leverage"] for item in positions.values()} == {10}
    assert sum(item["margin"] for item in positions.values()) == pytest.approx(1000)



def test_dashboard_requires_basic_auth_when_credentials_are_configured(monkeypatch):
    monkeypatch.setenv("DASHBOARD_USERNAME", "stark-test")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-secret")
    client = web_server.app.test_client()

    denied = client.get("/api/status")
    assert denied.status_code == 401
    assert denied.headers["WWW-Authenticate"].startswith("Basic")

    token = base64.b64encode(b"stark-test:test-secret").decode("ascii")
    allowed = client.get("/api/status", headers={"Authorization": f"Basic {token}"})
    assert allowed.status_code == 200


def test_dashboard_rejects_cross_origin_state_changes(monkeypatch):
    monkeypatch.setenv("DASHBOARD_USERNAME", "stark-test")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-secret")
    token = base64.b64encode(b"stark-test:test-secret").decode("ascii")
    response = web_server.app.test_client().post(
        "/api/trader/stop",
        headers={
            "Authorization": f"Basic {token}",
            "Origin": "https://attacker.example",
        },
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "Cross-origin request rejected."


def test_remote_dashboard_binding_requires_authentication(monkeypatch):
    monkeypatch.delenv("DASHBOARD_USERNAME", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="without authentication"):
        web_server._validate_dashboard_host("0.0.0.0")

    monkeypatch.setenv("DASHBOARD_USERNAME", "stark-test")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-secret")
    web_server._validate_dashboard_host("0.0.0.0")


def test_dashboard_rejects_oversized_request_bodies():
    response = web_server.app.test_client().post(
        "/api/chat",
        data="x" * (1024 * 1024 + 1),
        content_type="application/json",
    )
    assert response.status_code == 413


def test_ai_signal_rejects_out_of_range_confidence(monkeypatch):
    monkeypatch.setattr(
        stark_trader.ai_brain,
        "ask",
        lambda *args, **kwargs: '{"signal":"BUY","confidence":9999,"reason":"bad"}',
    )
    fallback = {
        "signal": "HOLD",
        "confidence": 50,
        "reason": "safe fallback",
        "source": "TECH_FALLBACK",
    }
    monkeypatch.setattr(stark_trader, "evaluate_technical_signal", lambda indicators: fallback)

    indicators = {
        "price": 1, "trend": "NEUTRAL", "ema20_15m": 1,
        "rsi": 50, "ema10": 1, "ema20": 1, "vol_ratio": 1,
        "momentum_pct": 0, "last_5_closes": [1, 1, 1, 1, 1],
    }
    result = stark_trader.evaluate_signal("BTCUSDT", indicators, [])
    assert result == fallback


def test_ai_signal_rejects_non_finite_confidence(monkeypatch):
    monkeypatch.setattr(
        stark_trader.ai_brain,
        "ask",
        lambda *args, **kwargs: '{"signal":"BUY","confidence":NaN,"reason":"bad"}',
    )
    fallback = {"signal": "HOLD", "confidence": 50, "reason": "fallback", "source": "TECH_FALLBACK"}
    monkeypatch.setattr(stark_trader, "evaluate_technical_signal", lambda indicators: fallback)

    indicators = {
        "price": 1, "trend": "NEUTRAL", "ema20_15m": 1,
        "rsi": 50, "ema10": 1, "ema20": 1, "vol_ratio": 1,
        "momentum_pct": 0, "last_5_closes": [1, 1, 1, 1, 1],
    }
    assert stark_trader.evaluate_signal("BTCUSDT", indicators, []) == fallback


def test_trader_rejects_invalid_market_symbols_without_network(monkeypatch):
    monkeypatch.setattr(
        stark_trader,
        "get_crypto_price",
        lambda symbol: pytest.fail("network must not be called for invalid symbols"),
    )
    assert "Invalid symbol" in stark_trader.start("BTC/USDT?bad")
    assert stark_trader.get_klines("BTC/USDT?bad", "1m", 30) == []
    assert stark_trader.get_klines("BTCUSDT", "1h", 30) == []


def test_event_logging_is_safe_inside_state_lock():
    with stark_trader._lock:
        stark_trader._log_event("nested lock regression")
    assert "nested lock regression" in stark_trader.events(1)


def test_settings_reject_non_finite_numbers():
    client = web_server.app.test_client()
    response = client.post(
        "/api/settings",
        data='{"tp_pct": Infinity}',
        content_type="application/json",
    )
    assert response.status_code == 400


def test_indicator_endpoint_rejects_invalid_symbol_without_network(monkeypatch):
    monkeypatch.setattr(
        stark_trader,
        "get_klines",
        lambda *args: pytest.fail("network must not be called for invalid symbols"),
    )
    response = web_server.app.test_client().get("/api/trader/indicators?symbol=BTC/USDT")
    assert response.status_code == 400



def test_snapshot_preserves_primary_last_price_and_per_position_fallback():
    stark_trader.state["last_price"] = 123.45
    stark_trader._save_open_position(
        "ETHUSDT", "LONG", 2500.0, 0.0, "test", "2026-12-27 10:00:00", "AI", 5, 200
    )
    stark_trader._loaded_db_path = None
    snap, _ = web_server._get_trader_snapshot()
    assert snap["last_price"] == pytest.approx(123.45)
    assert snap["positions"][0]["last_price"] == pytest.approx(2500.0)


def test_bad_query_limits_return_client_errors():
    client = web_server.app.test_client()
    assert client.get("/api/trades?limit=nan").status_code == 400
    assert client.get("/api/trades?limit=1e999").status_code == 400
    assert client.get("/api/events?limit=Infinity").status_code == 400


def test_trader_start_rejects_malformed_json_and_symbols(monkeypatch):
    monkeypatch.setattr(
        stark_trader, "get_crypto_price",
        lambda symbol: pytest.fail("market request must not run for invalid symbol"),
    )
    client = web_server.app.test_client()
    assert client.post("/api/trader/start", json=[]).status_code == 400
    invalid = client.post("/api/trader/start", json={"symbol": "BTC/USDT?bad"})
    assert invalid.status_code == 400


def test_chat_rejects_non_object_json():
    response = web_server.app.test_client().post("/api/chat", json=["not", "an", "object"])
    assert response.status_code == 400


def test_rsi_flat_market_is_neutral_and_low_price_closes_keep_precision():
    assert stark_trader.calculate_rsi([100.0] * 15) == pytest.approx(50.0)
    one_minute, fifteen_minute = [], []
    for index in range(30):
        price = 0.000100 + index * 0.000001
        one_minute.append([
            index * 60_000, str(price), str(price), str(price), str(price),
            "10", index * 60_000 + 59_999,
        ])
        fifteen_minute.append([
            index * 900_000, str(price), str(price), str(price), str(price),
            "10", index * 900_000 + 899_999,
        ])
    indicators = stark_trader.compute_indicators(one_minute, fifteen_minute)
    assert indicators["last_5_closes"][-1] == pytest.approx(0.000129)
    assert len(set(indicators["last_5_closes"])) == 5


def test_compute_indicators_rejects_insufficient_and_non_finite_candles():
    with pytest.raises(ValueError, match="21 closed"):
        stark_trader.compute_indicators([], [])
    one_minute = [
        [i * 60_000, "1", "1", "1", "1", "1", i * 60_000 + 59_999]
        for i in range(21)
    ]
    one_minute[-1][4] = "NaN"
    fifteen_minute = [
        [i * 900_000, "1", "1", "1", "1", "1", i * 900_000 + 899_999]
        for i in range(20)
    ]
    with pytest.raises(ValueError, match="non-finite"):
        stark_trader.compute_indicators(one_minute, fifteen_minute)


def test_only_closed_binance_klines_are_returned():
    def row(close_time):
        return [0, "1", "1", "1", "1", "1", close_time]
    rows = [row(998), row(999), row(1000), row(1200)]
    assert stark_trader._filter_closed_klines(rows, now_ms=1000) == rows[:2]
