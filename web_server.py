"""Stark Industry v1.2 — Futuristic Web Dashboard Server.

Lightweight, Termux-friendly Flask server providing real-time monitoring,
trading controls, AI chat with Auto-Router, and masked API key diagnostics.
Run with:
    python3 web_server.py
"""

from collections import deque
from datetime import datetime
import hmac
import ipaddress
import json
import math
import os
import platform
import re
import sqlite3
import threading
import time

from flask import Flask, Response, jsonify, render_template, request
from urllib.parse import urlsplit

from agents import stark_coder, stark_publisher, stark_trader
from core import ai_brain
import stark_agent

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(REPO_ROOT, "dashboard", "templates")
STATIC_DIR = os.path.join(REPO_ROOT, "dashboard", "static")
APP_VERSION = "1.2"

app = Flask(
    __name__,
    template_folder=TEMPLATE_DIR,
    static_folder=STATIC_DIR,
    static_url_path="/static",
)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024

_chat_lock = threading.Lock()
_key_test_lock = threading.Lock()
_chat_log = deque(maxlen=60)
_last_key_test = {"tested_at": None, "results": []}
_market_cache = {}
_market_cache_lock = threading.Lock()
_DEFAULT_SCANNER_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
_SETTING_BOUNDS = {
    "tp_pct": (0.05, 20.0),
    "sl_pct": (0.05, 20.0),
    "trail_pct": (0.05, 20.0),
    "max_daily_loss_pct": (0.1, 100.0),
    "check_interval_sec": (5, 3600),
    "max_open_positions": (3, 4),
}

ROUTE_LABELS = {
    "coder": "Stark Coder",
    "publisher": "Stark Publisher",
    "trader_start": "Stark Trader",
    "trader_stop": "Stark Trader",
    "trader_status": "Stark Trader",
    "trader_history": "Stark Trader",
    "trader_log": "Stark Trader",
    "keys": "Keys Status",
    "keys_test": "Keys Health",
    "chat": "Stark Agent AI",
    "explicit": "Explicit Command",
    "help": "Stark Help",
}


def _safe_float(val, default=0.0):
    try:
        number = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _parse_event_line(raw_line):
    match = re.match(r"^\[(\d{2}:\d{2}:\d{2})\]\s*(.*)$", raw_line)
    if match:
        ts, text = match.group(1), match.group(2)
    else:
        ts, text = "", raw_line

    low = text.lower()
    if "daily loss limit" in low:
        tag = "RISK"
    elif "tech_fallback" in low or "tech:" in low:
        tag = "TECH_FALLBACK"
    elif "[tp]" in low or "(tp)" in low:
        tag = "TP"
    elif "[sl]" in low or "(sl)" in low:
        tag = "SL"
    elif "[trail]" in low or "(trail)" in low:
        tag = "TRAIL"
    elif " [ai]" in low or "| ai " in low or "ai conf:" in low:
        tag = "AI"
    else:
        tag = "INFO"

    if "daily loss limit" in low:
        level = "warn"
    elif "closed" in low and "profit" in low:
        level = "profit"
    elif "closed" in low and "loss" in low:
        level = "loss"
    elif "buy (" in low or "sell (" in low:
        level = "signal"
    elif "error" in low or "failed" in low or "unable" in low:
        level = "warn"
    else:
        level = "info"

    return {"time": ts, "text": text, "tag": tag, "level": level}


def _load_all_trades_chronological():
    """Read all closed trades oldest->newest and reconstruct per-trade $ P&L & equity."""
    stark_trader.init_db()
    rows = []
    conn = sqlite3.connect(stark_trader.DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            "SELECT id, timestamp, symbol, action, price, result, profit, reason, "
            "leverage, margin, pnl_usd, entry_price "
            "FROM trades ORDER BY id ASC"
        )
        rows = c.fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()

    running_bal = float(stark_trader.INITIAL_BALANCE)
    curve = [
        {
            "trade_num": 0,
            "timestamp": "Start",
            "symbol": "-",
            "action": "INIT",
            "pnl_pct": 0.0,
            "pnl_usd": 0.0,
            "balance": round(running_bal, 2),
            "result": "START",
        }
    ]
    enriched = []
    for idx, row in enumerate(rows, start=1):
        (trade_id, ts, symbol, action, exit_price, result, pnl_pct, reason,
         leverage, margin, pnl_usd, recorded_entry_price) = row
        exit_price = _safe_float(exit_price)
        pnl_pct = _safe_float(pnl_pct)
        leverage = int(leverage or 1)
        margin = _safe_float(margin)
        action_str = str(action or "")
        side = "SHORT" if "SHORT" in action_str.upper() else "LONG"

        # Approximate entry price from recorded exit price and return %
        if _safe_float(recorded_entry_price) > 0:
            entry_price = _safe_float(recorded_entry_price)
        elif exit_price > 0 and abs(pnl_pct / leverage) < 99.0:
            if side == "LONG":
                entry_price = exit_price / (1.0 + (pnl_pct / leverage / 100.0))
            else:
                entry_price = exit_price / (1.0 - (pnl_pct / leverage / 100.0))
        else:
            entry_price = exit_price

        pnl_usd = _safe_float(pnl_usd, None)
        if pnl_usd is None:
            pnl_usd = running_bal * (pnl_pct / 100.0)
        running_bal += pnl_usd

        enriched.append(
            {
                "id": trade_id,
                "trade_num": idx,
                "timestamp": str(ts or "")[:19],
                "symbol": str(symbol or ""),
                "action": action_str,
                "side": side,
                "entry_price": round(entry_price, 6),
                "exit_price": round(exit_price, 6),
                "pnl_pct": round(pnl_pct, 4),
                "pnl_usd": round(pnl_usd, 2),
                "leverage": leverage,
                "margin": round(margin, 2),
                "balance_after": round(running_bal, 2),
                "result": str(result or ""),
                "reason": str(reason or ""),
            }
        )
        curve.append(
            {
                "trade_num": idx,
                "timestamp": str(ts or "")[:19],
                "symbol": str(symbol or ""),
                "action": action_str,
                "pnl_pct": round(pnl_pct, 2),
                "pnl_usd": round(pnl_usd, 2),
                "balance": round(running_bal, 2),
                "result": str(result or ""),
            }
        )

    return enriched, curve


def _compute_stats(enriched_trades):
    total = len(enriched_trades)
    if total == 0:
        return {
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "best_trade_pct": 0.0,
            "worst_trade_pct": 0.0,
            "avg_trade_pct": 0.0,
        }
    wins = sum(1 for t in enriched_trades if t["pnl_pct"] > 0)
    losses = total - wins
    pnls = [t["pnl_pct"] for t in enriched_trades]
    return {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate": round((wins / total) * 100.0, 1),
        "best_trade_pct": round(max(pnls), 2),
        "worst_trade_pct": round(min(pnls), 2),
        "avg_trade_pct": round(sum(pnls) / total, 2),
    }


def _build_open_position_payload(snap, current_price=None):
    pos = snap["position"]
    ep = snap["entry_price"]
    lp = current_price if current_price and current_price > 0 else ep
    peak = snap["peak_pnl_pct"]
    upnl_pct = stark_trader.calc_unrealized_pnl(pos, ep, lp) if lp > 0 else 0.0
    margin = float(snap["margin"])
    leverage = int(snap["leverage"])
    upnl_usd = margin * (upnl_pct / 100.0) * leverage

    settings = stark_trader.get_settings()
    tp_pct = float(settings["tp_pct"])
    sl_pct = -float(settings["sl_pct"])
    if pos == "LONG":
        tp_price = ep * (1.0 + tp_pct / 100.0)
        sl_price = ep * (1.0 + sl_pct / 100.0)
    else:
        tp_price = ep * (1.0 - tp_pct / 100.0)
        sl_price = ep * (1.0 - sl_pct / 100.0)

    span = tp_pct - sl_pct
    raw_progress = ((upnl_pct - sl_pct) / span) * 100.0 if span > 0 else 50.0
    progress_pct = round(max(0.0, min(100.0, raw_progress)), 1)
    entry_marker_pct = round(((0.0 - sl_pct) / span) * 100.0, 1) if span > 0 else 33.3
    trail_marker_pct = (
        round(((float(settings["trail_pct"]) - sl_pct) / span) * 100.0, 1)
        if span > 0
        else 75.0
    )

    return {
        "symbol": snap["symbol"],
        "side": pos,
        "entry_price": round(ep, 6),
        "current_price": round(lp, 6),
        "unrealized_pnl_pct": round(upnl_pct, 2),
        "unrealized_pnl_usd": round(upnl_usd, 2),
        "return_on_margin_pct": round(upnl_pct * leverage, 2),
        "margin": round(margin, 2),
        "leverage": leverage,
        "notional": round(margin * leverage, 2),
        "peak_pnl_pct": round(peak, 2),
        "tp_pct": tp_pct,
        "sl_pct": sl_pct,
        "tp_price": round(tp_price, 6),
        "sl_price": round(sl_price, 6),
        "progress_pct": progress_pct,
        "entry_marker_pct": entry_marker_pct,
        "trail_marker_pct": trail_marker_pct,
        "trailing_activate_pct": float(settings["trail_pct"]),
        "entry_reason": snap["entry_reason"],
        "strategy": snap["entry_strategy"] or "AI",
        "opened_at": snap["opened_at"],
    }


def _get_trader_snapshot():
    stark_trader._ensure_state_loaded()
    with stark_trader._lock:
        positions = [
            {
                "symbol": position["symbol"],
                "position": position["position"],
                "entry_price": float(position["entry_price"]),
                "peak_pnl_pct": float(position["peak_pnl_pct"]),
                "entry_reason": position["entry_reason"],
                "entry_strategy": position["strategy"],
                "opened_at": position["opened_at"],
                "leverage": int(position["leverage"]),
                "margin": float(position["margin"]),
                "last_price": (
                    float(stark_trader.state["last_price"])
                    if position["symbol"] == stark_trader.state["symbol"]
                    else float(position["entry_price"])
                ),
            }
            for position in stark_trader.state["positions"].values()
        ]
        snap = {
            "running": bool(stark_trader.state["running"]),
            "entries_paused": bool(stark_trader.state.get("entries_paused", False)),
            "symbol": stark_trader.state["symbol"],
            "balance": float(stark_trader.state["balance"]),
            "position": stark_trader.state["position"],
            "entry_price": float(stark_trader.state["entry_price"]),
            "peak_pnl_pct": float(stark_trader.state["peak_pnl_pct"]),
            "entry_reason": stark_trader.state["entry_reason"],
            "entry_strategy": stark_trader.state["entry_strategy"],
            "opened_at": stark_trader.state["opened_at"],
            "last_price": float(stark_trader.state["last_price"]),
            "strategy_mode": stark_trader.state["strategy_mode"],
            "last_decision": stark_trader.state["last_decision"],
            "last_check_time": stark_trader.state["last_check_time"],
            "positions": positions,
        }
        raw_events = list(stark_trader._events)[-30:]
    return snap, raw_events


def _build_status_payload():
    ai_status = ai_brain.status()
    snap, raw_events = _get_trader_snapshot()
    settings = stark_trader.get_settings()
    active_positions = []
    for position in snap["positions"]:
        live_price = stark_trader.get_cached_crypto_price(position["symbol"])
        if live_price:
            position["last_price"] = float(live_price)
        active_positions.append(
            _build_open_position_payload(position, position["last_price"])
        )
    live_price = stark_trader.get_cached_crypto_price(snap["symbol"])
    if live_price:
        snap["last_price"] = float(live_price)
        with stark_trader._lock:
            stark_trader.state["last_price"] = float(live_price)
    enriched_trades, curve = _load_all_trades_chronological()
    stats = _compute_stats(enriched_trades)

    init_bal = float(stark_trader.INITIAL_BALANCE)
    balance = snap["balance"]
    total_pnl_usd = balance - init_bal
    total_pnl_pct = (total_pnl_usd / init_bal) * 100.0 if init_bal > 0 else 0.0

    with _chat_lock:
        chat_len = len(_chat_log)

    return {
        "version": APP_VERSION,
        "server_time": datetime.now().strftime("%H:%M:%S"),
        "ai": {
            **ai_status,
            "env_exists": os.path.exists(ai_brain.DEFAULT_ENV_PATH),
        },
        "trader": {
            "running": snap["running"],
            "entries_paused": snap["entries_paused"],
            "mode": "RUNNING" if snap["running"] else "PAUSED",
            "symbol": snap["symbol"],
            "last_price": round(snap["last_price"], 6),
            "balance": round(balance, 2),
            "initial_balance": round(init_bal, 2),
            "total_pnl_usd": round(total_pnl_usd, 2),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "strategy_mode": snap["strategy_mode"],
            "last_decision": snap["last_decision"],
            "last_check_time": snap["last_check_time"],
            "take_profit_pct": float(settings["tp_pct"]),
            "stop_loss_pct": -float(settings["sl_pct"]),
            "trailing_activate_pct": float(settings["trail_pct"]),
            "trailing_drop_ratio": float(stark_trader.TRAILING_DROP_RATIO),
            "open_position": active_positions[0] if active_positions else None,
            "active_positions": active_positions,
            "max_open_positions": int(settings["max_open_positions"]),
            "leverage": int(settings["leverage"]),
        },
        "stats": stats,
        "equity_curve": curve,
        "events": [_parse_event_line(line) for line in reversed(raw_events)],
        "chat_count": chat_len,
        "system": {
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.release()}",
            "db_exists": os.path.exists(stark_trader.DB_NAME),
            "db_name": os.path.basename(stark_trader.DB_NAME),
            "port": int(os.environ.get("PORT", "5000")),
        },
    }


def _build_keys_status_payload():
    """Return strictly masked key metadata — NEVER raw secret keys."""
    now = time.time()
    ai_status = ai_brain.status()
    entries = []

    with ai_brain._lock:
        for provider, key_entries, models in (
            ("gemini", ai_brain.GEMINI_KEY_ENTRIES, ai_brain.GEMINI_MODELS),
            ("openrouter", ai_brain.OPENROUTER_KEY_ENTRIES, ai_brain.OPENROUTER_MODELS),
        ):
            for label, raw_key in key_entries:
                key_cd_until = ai_brain._key_cooldowns.get((provider, raw_key), 0)
                cooling_models = [
                    m
                    for m in models
                    if ai_brain._model_cooldowns.get((provider, raw_key, m), 0) > now
                ]
                in_cooldown = key_cd_until > now
                cooldown_secs = int(max(0, key_cd_until - now)) if in_cooldown else 0
                entries.append(
                    {
                        "provider": provider,
                        "label": label,
                        "masked_key": ai_brain._mask_key(raw_key),
                        "in_cooldown": in_cooldown,
                        "cooldown_secs": cooldown_secs,
                        "cooling_models": cooling_models,
                    }
                )

    with _key_test_lock:
        last_test = {
            "tested_at": _last_key_test["tested_at"],
            "results": list(_last_key_test["results"]),
        }

    return {
        "env_exists": os.path.exists(ai_brain.DEFAULT_ENV_PATH),
        "gemini_keys": ai_status["gemini_keys"],
        "openrouter_keys": ai_status["openrouter_keys"],
        "gemini_ready": ai_status["gemini_ready"],
        "openrouter_ready": ai_status["openrouter_ready"],
        "gemini_models": ai_status["gemini_models"],
        "openrouter_models": ai_status["openrouter_models"],
        "last_provider": ai_status["last_provider"],
        "last_model": ai_status["last_model"],
        "last_error": ai_status["last_error"],
        "keys": entries,
        "last_test": last_test,
    }


def _dispatch_chat(text):
    """Reuse stark_agent routing & specialist modules while returning structured metadata."""
    low = text.lower().strip()

    # 1. Explicit commands (matching stark_agent.py CLI behavior)
    if low == "help":
        return "help", "Stark Help", "explicit", stark_agent.HELP_TEXT.strip()
    if low in ("clear", "reset"):
        stark_agent.clear_chat_history()
        return "chat", "Stark Agent AI", "explicit", "Chat conversation memory cleared."
    if low == "keys":
        return "keys", "Keys Status", "explicit", stark_agent._format_keys()
    if low in ("keys test", "keys check", "test keys", "check keys"):
        return "keys_test", "Keys Health", "explicit", ai_brain.format_key_test_report()
    if low.startswith("code "):
        return "coder", "Stark Coder", "explicit", stark_coder.run(text[5:].strip())
    if low.startswith("publish "):
        return "publisher", "Stark Publisher", "explicit", stark_publisher.run(text[8:].strip())
    if low == "trade start" or low.startswith("trade start "):
        parts = text.split()
        coin = parts[2] if len(parts) > 2 else "BTCUSDT"
        return "trader_start", "Stark Trader", "explicit", stark_trader.start(coin)
    if low == "trade stop":
        return "trader_stop", "Stark Trader", "explicit", stark_trader.stop()
    if low == "trade status":
        return "trader_status", "Stark Trader", "explicit", stark_trader.status()
    if low == "trade history":
        return "trader_history", "Stark Trader", "explicit", stark_trader.history(10)
    if low in ("trade log", "trade events"):
        return "trader_log", "Stark Trader", "explicit", stark_trader.events(15)

    # 2. Natural-language Auto-Router
    intent = stark_agent.route_intent(text)
    route = intent["route"]
    source = intent["source"]
    agent_name = ROUTE_LABELS.get(route, "Stark Agent AI")

    if route == "coder":
        reply = stark_coder.run(text)
    elif route == "publisher":
        reply = stark_publisher.run(text)
    elif route == "trader_start":
        coin = intent["symbol"] or "BTCUSDT"
        reply = stark_trader.start(coin)
        agent_name = f"Stark Trader ({coin})"
    elif route == "trader_stop":
        reply = stark_trader.stop()
    elif route == "trader_status":
        reply = stark_trader.status()
    elif route == "trader_history":
        reply = stark_trader.history(10)
    elif route == "trader_log":
        reply = stark_trader.events(15)
    elif route == "keys_test":
        reply = ai_brain.format_key_test_report()
    elif route == "keys":
        reply = stark_agent._format_keys()
    else:
        reply = stark_agent._run_chat(text)

    return route, agent_name, source, reply


@app.after_request
def _add_security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
    return resp


@app.before_request
def _protect_dashboard():
    """Require Basic auth when configured and reject cross-origin state changes."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("Origin")
        if origin:
            try:
                origin_host = urlsplit(origin).netloc.lower()
            except ValueError:
                origin_host = ""
            if not origin_host or origin_host != request.host.lower():
                return jsonify({"ok": False, "error": "Cross-origin request rejected."}), 403

    username = os.environ.get("DASHBOARD_USERNAME", "")
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    if bool(username) != bool(password):
        return jsonify({
            "ok": False,
            "error": "Dashboard authentication is misconfigured; set both DASHBOARD_USERNAME and DASHBOARD_PASSWORD.",
        }), 503
    if not username:
        return None

    auth = request.authorization
    supplied_user = auth.username if auth and auth.type.lower() == "basic" else ""
    supplied_password = auth.password if auth and auth.type.lower() == "basic" else ""
    if not (
        hmac.compare_digest(supplied_user or "", username)
        and hmac.compare_digest(supplied_password or "", password)
    ):
        response = jsonify({"ok": False, "error": "Authentication required."})
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Basic realm="Stark Industry Dashboard"'
        return response
    return None


@app.after_request
def _add_security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
    return resp


def _validate_dashboard_host(host):
    """Remote binding is disabled unless HTTP Basic credentials are configured."""
    username = os.environ.get("DASHBOARD_USERNAME", "")
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    if bool(username) != bool(password):
        raise RuntimeError(
            "Set both DASHBOARD_USERNAME and DASHBOARD_PASSWORD, or unset both."
        )
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host.lower() == "localhost"
    if not is_loopback and not (username and password):
        raise RuntimeError(
            "Refusing remote dashboard binding without authentication. "
            "Set DASHBOARD_USERNAME and DASHBOARD_PASSWORD first."
        )


@app.route("/")
def index():
    return render_template("index.html", version=APP_VERSION)


@app.route("/api/status")
def api_status():
    return jsonify(_build_status_payload())


@app.route("/api/stream")
def api_stream():
    """Lightweight SSE stream (use ?once=1 for single snapshot/testing)."""
    once = request.args.get("once") == "1"

    def _generate():
        while True:
            payload = _build_status_payload()
            yield f"data: {json.dumps(payload)}\n\n"
            if once:
                break
            time.sleep(3)

    return Response(
        _generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/trades")
def api_trades():
    limit = max(1, min(500, int(_safe_float(request.args.get("limit"), 100))))
    symbol_f = request.args.get("symbol", "").strip().upper()
    side_f = request.args.get("side", "").strip().upper()
    result_f = request.args.get("result", "").strip().upper()

    enriched, _ = _load_all_trades_chronological()
    filtered = list(reversed(enriched))  # newest first for table
    if symbol_f:
        filtered = [t for t in filtered if symbol_f in t["symbol"].upper()]
    if side_f in ("LONG", "SHORT"):
        filtered = [t for t in filtered if t["side"] == side_f]
    if result_f in ("PROFIT", "LOSS"):
        filtered = [t for t in filtered if t["result"].upper() == result_f]

    return jsonify(
        {
            "total": len(filtered),
            "trades": filtered[:limit],
            "stats": _compute_stats(enriched),
        }
    )


@app.route("/api/events")
def api_events():
    limit = max(1, min(100, int(_safe_float(request.args.get("limit"), 30))))
    _, raw_events = _get_trader_snapshot()
    parsed = [_parse_event_line(line) for line in reversed(raw_events[-limit:])]
    return jsonify({"events": parsed})


@app.route("/api/trader/indicators")
def api_trader_indicators():
    snap, _ = _get_trader_snapshot()
    symbol = request.args.get("symbol", snap["symbol"]).strip().upper()
    if not symbol:
        symbol = snap["symbol"]
    symbol = _normalize_market_symbol(symbol)
    if not re.fullmatch(r"[A-Z0-9]{2,15}USDT", symbol):
        return jsonify({"ok": False, "error": "A valid USDT trading pair is required."}), 400

    now_ms = int(time.time() * 1000)
    k1m = stark_trader._closed_klines(
        stark_trader.get_klines(symbol, "1m", 30), now_ms=now_ms
    )
    k5m = stark_trader._closed_klines(
        stark_trader.get_klines(symbol, "5m", 30), now_ms=now_ms
    )
    k15m = stark_trader._closed_klines(
        stark_trader.get_klines(symbol, "15m", 30), now_ms=now_ms
    )
    k1h = stark_trader._closed_klines(
        stark_trader.get_klines(symbol, "1h", 30), now_ms=now_ms
    )
    if not k1m or not k15m:
        return jsonify(
            {
                "ok": False,
                "symbol": symbol,
                "error": "Unable to reach Binance market data API right now.",
            }
        )

    try:
        ind = stark_trader.compute_indicators(k1m, k15m, k5m=k5m, k1h=k1h)
    except ValueError as exc:
        return jsonify({"ok": False, "symbol": symbol, "error": str(exc)}), 422
    tech_sig = stark_trader.evaluate_technical_signal(ind)
    return jsonify(
        {
            "ok": True,
            "symbol": symbol,
            "updated_at": datetime.now().strftime("%H:%M:%S"),
            "indicators": {
                "price": round(ind["price"], 6),
                "rsi": round(ind["rsi"], 2),
                "ema10": round(ind["ema10"], 6),
                "ema20": round(ind["ema20"], 6),
                "ema20_15m": round(ind["ema20_15m"], 6),
                "trend": ind["trend"],
                "trend_5m": ind["trend_5m"],
                "trend_1h": ind["trend_1h"],
                "mtf_alignment": ind["mtf_alignment"],
                "market_regime": ind["market_regime"],
                "adx_15m": ind["adx_15m"],
                "atr_pct_15m": ind["atr_pct_15m"],
                "vol_ratio": round(ind["vol_ratio"], 2),
                "momentum_pct": round(ind["momentum_pct"], 3),
                "last_5_closes": ind["last_5_closes"],
            },
            "technical_signal": tech_sig,
        }
    )


def _normalize_market_symbol(raw_symbol):
    # Reject punctuation instead of silently stripping it into a different symbol.
    symbol = str(raw_symbol or "").strip().upper()
    if not symbol or not re.fullmatch(r"[A-Z0-9]{2,15}(?:USDT)?", symbol):
        return ""
    if not symbol.endswith("USDT"):
        symbol += "USDT"
    return symbol


def _cached_market_data(key, ttl, loader):
    now = time.monotonic()
    with _market_cache_lock:
        cached = _market_cache.get(key)
        if cached and now - cached[0] < ttl:
            return cached[1]
        result = loader()
        if result is not None:
            _market_cache[key] = (time.monotonic(), result)
        return result


@app.route("/api/scanner")
def api_scanner():
    def _scan():
        settings = stark_trader.get_settings()
        symbols = list(_DEFAULT_SCANNER_SYMBOLS)
        for symbol in settings["scanner_symbols"].split(","):
            normalized = _normalize_market_symbol(symbol)
            if normalized and normalized not in symbols:
                symbols.append(normalized)
        results = []
        now_ms = int(time.time() * 1000)
        for symbol in symbols:
            k1m = stark_trader._closed_klines(
                stark_trader.get_klines(symbol, "1m", 30), now_ms=now_ms
            )
            k15m = stark_trader._closed_klines(
                stark_trader.get_klines(symbol, "15m", 30), now_ms=now_ms
            )
            if len(k1m) < 21 or len(k15m) < 20:
                results.append({
                    "symbol": symbol, "ok": False,
                    "error": "Insufficient completed market data.",
                })
                continue
            try:
                indicators = stark_trader.compute_indicators(k1m, k15m)
            except ValueError:
                results.append({
                    "symbol": symbol, "ok": False,
                    "error": "Market data failed validation.",
                })
                continue
            signal = stark_trader.evaluate_technical_signal(indicators)
            live_price = stark_trader.get_cached_crypto_price(symbol) or indicators["price"]
            results.append({
                "symbol": symbol,
                "ok": True,
                "price": round(float(live_price), 8),
                "trend": indicators["trend"],
                "rsi": round(indicators["rsi"], 2),
                "momentum_pct": round(indicators["momentum_pct"], 4),
                "volume_ratio": round(indicators["vol_ratio"], 3),
                "signal": signal["signal"],
                "confidence": round(float(signal["confidence"]), 1),
                "reason": signal["reason"],
            })
        valid = [item for item in results if item["ok"]]
        if valid:
            actionable = [item for item in valid if item["signal"] in ("BUY", "SELL")]
            best = max(actionable or valid, key=lambda item: item["confidence"])
            best["best_setup"] = True
        return {"ok": bool(valid), "updated_at": datetime.now().strftime("%H:%M:%S"), "coins": results}

    payload = _cached_market_data("scanner", 8, _scan)
    return jsonify(payload or {"ok": False, "error": "Scanner data unavailable.", "coins": []})


def _ema_series(values, period):
    if not values:
        return []
    multiplier = 2.0 / (period + 1.0)
    output = [None] * len(values)
    if len(values) < period:
        return output
    ema = sum(values[:period]) / period
    output[period - 1] = ema
    for index in range(period, len(values)):
        ema = (values[index] - ema) * multiplier + ema
        output[index] = ema
    return [round(value, 8) if value is not None else None for value in output]


@app.route("/api/trader/candles")
def api_trader_candles():
    snap, _ = _get_trader_snapshot()
    symbol = _normalize_market_symbol(request.args.get("symbol", snap["symbol"]))
    interval = request.args.get("interval", "1m")
    try:
        limit = int(request.args.get("limit", "60"))
    except ValueError:
        return jsonify({"ok": False, "error": "limit must be an integer from 1 to 60."}), 400
    if not re.fullmatch(r"[A-Z0-9]{2,15}USDT", symbol):
        return jsonify({"ok": False, "error": "A valid USDT trading pair is required."}), 400
    if interval not in ("1m", "15m"):
        return jsonify({"ok": False, "error": "interval must be 1m or 15m."}), 400
    if not 1 <= limit <= 60:
        return jsonify({"ok": False, "error": "limit must be between 1 and 60."}), 400

    key = ("candles", symbol, interval, limit)

    def _load():
        raw = stark_trader.get_klines(symbol, interval, limit)
        if not raw:
            return None
        closes = [float(row[4]) for row in raw]
        candles = [{
            "time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": closes[index],
            "volume": float(row[5]),
        } for index, row in enumerate(raw)]
        interval_ms = 60_000 if interval == "1m" else 900_000
        start = candles[0]["time"]
        end = candles[-1]["time"] + interval_ms
        markers = []
        stark_trader.init_db()
        conn = sqlite3.connect(stark_trader.DB_NAME)
        try:
            rows = conn.execute(
                "SELECT timestamp, action, price, entry_price, entry_timestamp "
                "FROM trades WHERE symbol = ? ORDER BY id DESC LIMIT 100",
                (symbol,),
            ).fetchall()
            open_rows = conn.execute(
                "SELECT position, entry_price, opened_at FROM open_position WHERE symbol = ?",
                (symbol,),
            ).fetchall()
        finally:
            conn.close()
        for closed_at, action, price, entry_price, entry_at in rows:
            for timestamp, marker_type, marker_price in (
                (entry_at, "entry", entry_price),
                (closed_at, "exit", price),
            ):
                if not timestamp or marker_price is None:
                    continue
                try:
                    marker_ms = int(datetime.fromisoformat(timestamp).timestamp() * 1000)
                except ValueError:
                    continue
                if start <= marker_ms < end:
                    index = min(len(candles) - 1, max(0, int((marker_ms - start) / interval_ms)))
                    markers.append({
                        "index": index,
                        "type": marker_type,
                        "side": "LONG" if "LONG" in action else "SHORT",
                        "price": float(marker_price),
                    })
        for side, entry_price, entry_at in open_rows:
            try:
                marker_ms = int(datetime.fromisoformat(entry_at).timestamp() * 1000)
                if start <= marker_ms < end:
                    markers.append({
                        "index": min(len(candles) - 1, max(0, int((marker_ms - start) / interval_ms))),
                        "type": "entry",
                        "side": side,
                        "price": float(entry_price),
                    })
            except (ValueError, TypeError):
                pass
        return {
            "ok": True,
            "symbol": symbol,
            "interval": interval,
            "updated_at": datetime.now().strftime("%H:%M:%S"),
            "candles": candles,
            "ema10": _ema_series(closes, 10),
            "ema20": _ema_series(closes, 20),
            "markers": markers,
        }

    payload = _cached_market_data(key, 5, _load)
    if payload is None:
        return jsonify({"ok": False, "error": "Unable to fetch Binance candles right now."}), 502
    return jsonify(payload)


@app.route("/api/settings", methods=["GET"])
def api_settings_get():
    return jsonify({"ok": True, "settings": stark_trader.get_settings()})


@app.route("/api/settings", methods=["POST"])
def api_settings_post():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not body:
        return jsonify({"ok": False, "error": "A non-empty JSON settings object is required."}), 400
    allowed = set(_SETTING_BOUNDS) | {"scanner_symbols", "leverage"}
    unknown = set(body) - allowed
    if unknown:
        return jsonify({"ok": False, "error": f"Unknown setting(s): {', '.join(sorted(unknown))}"}), 400
    settings = stark_trader.get_settings()
    for key, value in body.items():
        if key == "scanner_symbols":
            if not isinstance(value, str):
                return jsonify({"ok": False, "error": "scanner_symbols must be a comma-separated string."}), 400
            symbols = [_normalize_market_symbol(s.strip()) for s in value.split(",") if s.strip()]
            if not symbols or len(symbols) > 10 or any(
                not re.fullmatch(r"[A-Z0-9]{2,15}USDT", symbol) for symbol in symbols
            ):
                return jsonify({"ok": False, "error": "Provide 1–10 valid USDT pairs in scanner_symbols."}), 400
            if len(set(symbols)) != len(symbols):
                return jsonify({"ok": False, "error": "scanner_symbols cannot contain duplicates."}), 400
            settings[key] = ",".join(symbols)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return jsonify({"ok": False, "error": f"{key} must be numeric."}), 400
        numeric = float(value)
        if key == "leverage":
            if not numeric.is_integer() or int(numeric) not in (5, 10, 20):
                return jsonify({"ok": False, "error": "leverage must be 5, 10, or 20."}), 400
            settings[key] = int(numeric)
            continue
        low, high = _SETTING_BOUNDS[key]
        if not math.isfinite(numeric) or not low <= numeric <= high:
            return jsonify({"ok": False, "error": f"{key} must be between {low} and {high}."}), 400
        if key in ("check_interval_sec", "max_open_positions") and not numeric.is_integer():
            return jsonify({"ok": False, "error": f"{key} must be a whole number."}), 400
        settings[key] = (
            int(numeric) if key in ("check_interval_sec", "max_open_positions") else numeric
        )
    stark_trader.save_settings(settings)
    with _market_cache_lock:
        _market_cache.pop("scanner", None)
    return jsonify({"ok": True, "settings": settings, "message": "Settings saved."})


@app.route("/api/trader/start", methods=["POST"])
def api_trader_start():
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "A JSON object is required."}), 400
    raw_symbol = body.get("symbol", "BTCUSDT")
    cleaned = _normalize_market_symbol(raw_symbol)
    if not re.fullmatch(r"[A-Z0-9]{2,15}USDT", cleaned):
        return jsonify({
            "ok": False,
            "error": "A valid Binance USDT pair is required.",
        }), 400

    msg = stark_trader.start(cleaned)
    blocked = msg.startswith("Cannot switch")
    failed = msg.startswith("Invalid symbol")
    snap, _ = _get_trader_snapshot()
    status_code = 409 if blocked else (400 if failed else 200)
    return (
        jsonify(
            {
                "ok": not (blocked or failed),
                "message": msg,
                "symbol": snap["symbol"],
                "running": snap["running"],
            }
        ),
        status_code,
    )


@app.route("/api/trader/stop", methods=["POST"])
def api_trader_stop():
    msg = stark_trader.stop()
    return jsonify({"ok": True, "message": msg, "running": False})


@app.route("/api/trader/force-close", methods=["POST"])
def api_trader_force_close():
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "A JSON object is required."}), 400
    raw_symbol = body.get("symbol", "")
    if raw_symbol and not isinstance(raw_symbol, str):
        return jsonify({"ok": False, "error": "symbol must be a string."}), 400
    symbol = raw_symbol.strip().upper() or None
    result, status_code = stark_trader.force_close_position(symbol)
    return jsonify(result), status_code


@app.route("/api/trader/reset", methods=["POST"])
def api_trader_reset():
    """Reset paper trading database (trades, open position, balance) and event feed."""
    stark_trader.init_db()
    with stark_trader._lock:
        stark_trader.state["running"] = False
        stark_trader.state["entries_paused"] = False
        stark_trader.state["balance"] = float(stark_trader.INITIAL_BALANCE)
        stark_trader.state["positions"] = {}
        stark_trader._sync_legacy_position_state_locked()
        stark_trader.state["strategy_mode"] = "IDLE"
        stark_trader.state["last_decision"] = "None yet"
        stark_trader.state["last_check_time"] = ""
        stark_trader.state["last_ai_check_ts"] = 0.0
        stark_trader.state["last_symbol_check_ts"] = {}
        stark_trader._events.clear()
        stark_trader._pending_alerts.clear()

        conn = sqlite3.connect(stark_trader.DB_NAME)
        try:
            c = conn.cursor()
            c.execute("DELETE FROM trades")
            c.execute("DELETE FROM open_position")
            c.execute(
                "INSERT OR REPLACE INTO account (key, value) VALUES (?, ?)",
                ("balance", float(stark_trader.INITIAL_BALANCE)),
            )
            conn.commit()
        finally:
            conn.close()
        stark_trader._loaded_db_path = stark_trader.DB_NAME

    stark_trader._log_event(
        f"Trader memory reset. Balance restored to ${stark_trader.INITIAL_BALANCE:.2f}."
    )
    return jsonify(
        {
            "ok": True,
            "message": f"Trader memory reset. Paper balance restored to ${stark_trader.INITIAL_BALANCE:.2f}.",
        }
    )


@app.route("/api/chat/history")
def api_chat_history():
    with _chat_lock:
        messages = list(_chat_log)
    return jsonify({"messages": messages})


@app.route("/api/chat", methods=["POST"])
def api_chat():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "A JSON object is required."}), 400
    raw_message = body.get("message", "")
    if not isinstance(raw_message, str):
        return jsonify({"ok": False, "error": "message must be a string."}), 400
    text = raw_message.strip()
    if not text:
        return jsonify({"ok": False, "error": "Message cannot be empty."}), 400
    if len(text) > 8000:
        return jsonify({"ok": False, "error": "Message is too long (max 8000 chars)."}), 400

    ts = datetime.now().strftime("%H:%M:%S")
    route, agent_name, source, reply = _dispatch_chat(text)

    user_entry = {"role": "user", "content": text, "time": ts}
    bot_entry = {
        "role": "assistant",
        "content": reply,
        "time": datetime.now().strftime("%H:%M:%S"),
        "route": route,
        "agent": agent_name,
        "source": source,
    }
    with _chat_lock:
        if text.lower() in ("clear", "reset"):
            _chat_log.clear()
        else:
            _chat_log.append(user_entry)
            _chat_log.append(bot_entry)
        history_len = len(_chat_log)

    return jsonify(
        {
            "ok": True,
            "route": route,
            "agent": agent_name,
            "source": source,
            "reply": reply,
            "time": bot_entry["time"],
            "history_len": history_len,
        }
    )


@app.route("/api/chat/clear", methods=["POST"])
def api_chat_clear():
    stark_agent.clear_chat_history()
    with _chat_lock:
        _chat_log.clear()
    return jsonify({"ok": True, "message": "Conversation memory cleared."})


@app.route("/api/keys/status")
def api_keys_status():
    return jsonify(_build_keys_status_payload())


@app.route("/api/keys/test", methods=["POST"])
def api_keys_test():
    with _key_test_lock:
        results = ai_brain.test_keys()
        tested_at = datetime.now().strftime("%H:%M:%S")
        _last_key_test["tested_at"] = tested_at
        _last_key_test["results"] = results

    ok_count = sum(1 for r in results if r.get("ok"))
    return jsonify(
        {
            "ok": True,
            "tested_at": tested_at,
            "results": results,
            "summary": {
                "working": ok_count,
                "total": len(results),
            },
        }
    )


def main():
    stark_trader.init_db()
    stark_trader._ensure_state_loaded()
    host = os.environ.get("HOST", "127.0.0.1")
    _validate_dashboard_host(host)
    port = int(os.environ.get("PORT", "5000"))
    print("==========================================")
    print(f"  ⚡ STARK INDUSTRY v{APP_VERSION} WEB DASHBOARD")
    print("==========================================")
    print(f"  Local URL   : http://localhost:{port}")
    print(f"  Network URL : http://{host}:{port}")
    print("  Press Ctrl+C to stop.")
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
