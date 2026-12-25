import json
import math
import os
import sqlite3
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime
from core import ai_brain

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_NAME = os.path.join(REPO_ROOT, "stark_memory.db")
INITIAL_BALANCE = 1000.0

# Strategy & risk parameters
TAKE_PROFIT_PCT = 0.6
STOP_LOSS_PCT = -0.3
TRAILING_ACTIVATE_PCT = 0.4
TRAILING_DROP_RATIO = 0.5
ANALYSIS_INTERVAL_SEC = 60
POLL_INTERVAL_SEC = 15
AI_CONFIDENCE_THRESHOLD = 75
TECH_CONFIDENCE_THRESHOLD = 75
DEFAULT_SETTINGS = {
    "tp_pct": 0.6,
    "sl_pct": 0.3,
    "trail_pct": 0.4,
    "max_daily_loss_pct": 3.0,
    "check_interval_sec": 60,
    "scanner_symbols": "BTCUSDT,ETHUSDT,SOLUSDT",
}

state = {
    "running": False,
    "symbol": "BTCUSDT",
    "balance": INITIAL_BALANCE,
    "position": None,
    "entry_price": 0.0,
    "peak_pnl_pct": 0.0,
    "entry_reason": "",
    "entry_strategy": "",
    "opened_at": "",
    "last_price": 0.0,
    "strategy_mode": "IDLE",      # IDLE | AI | TECH_FALLBACK
    "last_decision": "None yet",
    "last_check_time": "",
    "last_ai_check_ts": 0.0,
}

_lock = threading.Lock()
_stop_event = threading.Event()
_thread = None
_loaded_db_path = None
_events = deque(maxlen=50)
_pending_alerts = deque(maxlen=50)
_price_cache = {}
_price_cache_lock = threading.Lock()


def _now_str():
    return datetime.now().strftime("%H:%M:%S")


def _log_event(message, alert=False):
    entry = f"[{_now_str()}] {message}"
    with _lock:
        _events.append(entry)
        if alert:
            _pending_alerts.append(entry)


def pop_alerts():
    """Return and clear queued background trade alerts (safe for CLI prompt rendering)."""
    with _lock:
        alerts = list(_pending_alerts)
        _pending_alerts.clear()
    return alerts


def events(limit=10):
    """Return recent background trader events without touching stdout."""
    with _lock:
        recent = list(_events)[-limit:]
    if not recent:
        return "No trader events yet."
    return "\n".join(f"  {line}" for line in recent)


def init_db():
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute('''
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                symbol TEXT,
                action TEXT,
                price REAL,
                result TEXT,
                profit REAL,
                reason TEXT,
                entry_price REAL,
                entry_timestamp TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS account (
                key TEXT PRIMARY KEY,
                value REAL
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS open_position (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                symbol TEXT,
                position TEXT,
                entry_price REAL,
                peak_pnl_pct REAL,
                entry_reason TEXT,
                opened_at TEXT,
                strategy TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        ''')
        columns = {row[1] for row in c.execute("PRAGMA table_info(trades)")}
        if "entry_price" not in columns:
            c.execute("ALTER TABLE trades ADD COLUMN entry_price REAL")
        if "entry_timestamp" not in columns:
            c.execute("ALTER TABLE trades ADD COLUMN entry_timestamp TEXT")
        c.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            [(key, str(value)) for key, value in DEFAULT_SETTINGS.items()],
        )
        c.execute(
            'INSERT OR IGNORE INTO account (key, value) VALUES (?, ?)',
            ('balance', INITIAL_BALANCE),
        )
        conn.commit()
    finally:
        conn.close()


def get_settings():
    """Return persisted trader settings, falling back safely for old databases."""
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        rows = dict(conn.execute("SELECT key, value FROM settings"))
    finally:
        conn.close()
    settings = dict(DEFAULT_SETTINGS)
    for key in ("tp_pct", "sl_pct", "trail_pct", "max_daily_loss_pct", "check_interval_sec"):
        if key in rows:
            settings[key] = float(rows[key])
    if rows.get("scanner_symbols"):
        settings["scanner_symbols"] = rows["scanner_symbols"]
    return settings


def save_settings(settings):
    """Persist the complete, already validated settings mapping."""
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            [(key, str(value)) for key, value in settings.items()],
        )
        conn.commit()
    finally:
        conn.close()


def get_cached_crypto_price(symbol, cache_seconds=7):
    """Return a recently cached Binance price, serializing concurrent refreshes."""
    sym = symbol.upper()
    now = time.monotonic()
    with _price_cache_lock:
        cached = _price_cache.get(sym)
        if cached and now - cached[0] < cache_seconds:
            return cached[1]
        price = get_crypto_price(sym)
        if price:
            _price_cache[sym] = (time.monotonic(), price)
        return price


def load_balance():
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute('SELECT value FROM account WHERE key = ?', ('balance',))
        row = c.fetchone()
        return float(row[0]) if row else INITIAL_BALANCE
    finally:
        conn.close()


def save_balance(balance):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'INSERT OR REPLACE INTO account (key, value) VALUES (?, ?)',
            ('balance', float(balance)),
        )
        conn.commit()
    finally:
        conn.close()


def load_open_position():
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'SELECT symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy '
            'FROM open_position WHERE id = 1'
        )
        row = c.fetchone()
        if not row:
            return None
        return {
            "symbol": row[0],
            "position": row[1],
            "entry_price": float(row[2]),
            "peak_pnl_pct": float(row[3] or 0.0),
            "entry_reason": row[4] or "",
            "opened_at": row[5] or "",
            "strategy": row[6] or "AI",
        }
    finally:
        conn.close()


def _save_open_position(symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            '''
            INSERT OR REPLACE INTO open_position
                (id, symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (symbol, position, float(entry_price), float(peak_pnl_pct), entry_reason, opened_at, strategy),
        )
        conn.commit()
    finally:
        conn.close()


def _update_open_position_peak(peak_pnl_pct):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'UPDATE open_position SET peak_pnl_pct = ? WHERE id = 1',
            (float(peak_pnl_pct),),
        )
        conn.commit()
    finally:
        conn.close()


def _record_closed_trade(
    symbol, position, price, result, pnl, entry_reason, new_balance, entry_price, entry_timestamp
):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'INSERT INTO trades '
            '(timestamp, symbol, action, price, result, profit, reason, entry_price, entry_timestamp) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                str(datetime.now()), symbol, f"CLOSE_{position}", float(price), result,
                float(pnl), entry_reason, float(entry_price), entry_timestamp,
            ),
        )
        c.execute(
            'INSERT OR REPLACE INTO account (key, value) VALUES (?, ?)',
            ('balance', float(new_balance)),
        )
        c.execute('DELETE FROM open_position WHERE id = 1')
        conn.commit()
    finally:
        conn.close()


def _ensure_state_loaded():
    """Hydrate persisted balance and any open position once per DB path."""
    global _loaded_db_path
    with _lock:
        if _loaded_db_path == DB_NAME:
            return
    bal = load_balance()
    pos_data = load_open_position()
    with _lock:
        if _loaded_db_path == DB_NAME:
            return
        state["balance"] = bal
        if pos_data:
            state["symbol"] = pos_data["symbol"]
            state["position"] = pos_data["position"]
            state["entry_price"] = pos_data["entry_price"]
            state["peak_pnl_pct"] = pos_data["peak_pnl_pct"]
            state["entry_reason"] = pos_data["entry_reason"]
            state["opened_at"] = pos_data["opened_at"]
            state["entry_strategy"] = pos_data["strategy"]
        else:
            state["position"] = None
            state["entry_price"] = 0.0
            state["peak_pnl_pct"] = 0.0
            state["entry_reason"] = ""
            state["opened_at"] = ""
            state["entry_strategy"] = ""
        _loaded_db_path = DB_NAME


def get_recent_trades(limit=5):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'SELECT timestamp, symbol, action, result, profit, reason '
            'FROM trades ORDER BY id DESC LIMIT ?',
            (limit,),
        )
        return c.fetchall()
    finally:
        conn.close()


def get_crypto_price(symbol):
    url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol.upper()}"
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=5) as resp:
                return float(json.loads(resp.read().decode())['price'])
        except Exception:
            time.sleep(1)
    return None


def get_klines(symbol, interval="1m", limit=30):
    url = (
        f"https://api.binance.com/api/v3/klines"
        f"?symbol={symbol.upper()}&interval={interval}&limit={limit}"
    )
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode())
        except Exception:
            time.sleep(1)
    return []


def calculate_rsi(prices, period=14):
    if len(prices) < period + 1:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(-period, 0):
        diff = prices[i] - prices[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100.0 - (100.0 / (1.0 + rs))


def calculate_ema(prices, period=10):
    if not prices:
        return 0.0
    if len(prices) < period:
        return float(prices[-1])
    m = 2.0 / (period + 1.0)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = (p - ema) * m + ema
    return float(ema)


def calc_unrealized_pnl(position, entry_price, current_price):
    if not position or entry_price <= 0 or current_price <= 0:
        return 0.0
    if position == "LONG":
        return ((current_price - entry_price) / entry_price) * 100.0
    return ((entry_price - current_price) / entry_price) * 100.0


def compute_indicators(k1m, k15m):
    """Compute technical indicators from 1m and 15m Binance klines."""
    c1m = [float(k[4]) for k in k1m]
    v1m = [float(k[5]) for k in k1m]
    c15m = [float(k[4]) for k in k15m]

    price = c1m[-1]
    rsi = calculate_rsi(c1m)
    ema10 = calculate_ema(c1m, 10)
    ema20 = calculate_ema(c1m, 20)
    prev_ema10 = calculate_ema(c1m[:-1], 10) if len(c1m) > 1 else ema10
    prev_ema20 = calculate_ema(c1m[:-1], 20) if len(c1m) > 1 else ema20
    ema20_15m = calculate_ema(c15m, 20)
    if ema20_15m > 0 and abs(c15m[-1] - ema20_15m) / ema20_15m < 0.0001:
        trend = "NEUTRAL"
    else:
        trend = "BULLISH" if c15m[-1] > ema20_15m else "BEARISH"
    avg_vol = sum(v1m[:-1]) / max(1, len(v1m) - 1)
    vol_ratio = (v1m[-1] / avg_vol) if avg_vol > 0 else 1.0
    lookback = min(5, len(c1m))
    base = c1m[-lookback]
    momentum_pct = ((c1m[-1] - base) / base) * 100.0 if base > 0 else 0.0

    return {
        "price": price,
        "rsi": rsi,
        "ema10": ema10,
        "ema20": ema20,
        "prev_ema10": prev_ema10,
        "prev_ema20": prev_ema20,
        "ema20_15m": ema20_15m,
        "trend": trend,
        "vol_ratio": vol_ratio,
        "momentum_pct": momentum_pct,
        "last_5_closes": [round(x, 2) for x in c1m[-5:]],
    }


def evaluate_technical_signal(ind):
    """Rule-based EMA/RSI/momentum fallback so trading continues when AI is unavailable."""
    rsi = ind["rsi"]
    ema10, ema20 = ind["ema10"], ind["ema20"]
    prev_ema10, prev_ema20 = ind["prev_ema10"], ind["prev_ema20"]
    trend = ind["trend"]
    vol_ratio = ind["vol_ratio"]
    mom = ind["momentum_pct"]
    closes = ind["last_5_closes"]

    ema_spread = abs(ema10 - ema20) / ema20 if ema20 > 0 else 0.0
    golden_cross = prev_ema10 <= prev_ema20 and ema10 > ema20 and ema_spread >= 0.0002
    death_cross = prev_ema10 >= prev_ema20 and ema10 < ema20 and ema_spread >= 0.0002
    tick_up = len(closes) >= 2 and closes[-1] > closes[-2]
    tick_down = len(closes) >= 2 and closes[-1] < closes[-2]

    if golden_cross and trend == "BULLISH" and rsi < 68 and vol_ratio >= 0.8:
        return {
            "signal": "BUY",
            "confidence": 82,
            "reason": f"Tech: EMA10/20 golden cross, 15m BULLISH, RSI {rsi:.1f}, vol {vol_ratio:.2f}x",
            "source": "TECH_FALLBACK",
        }
    if trend == "BULLISH" and ema10 > ema20 and 30 <= rsi <= 60 and mom >= 0.08 and vol_ratio >= 1.1:
        return {
            "signal": "BUY",
            "confidence": 78,
            "reason": f"Tech: bullish momentum +{mom:.2f}%, EMA10>EMA20, RSI {rsi:.1f}, vol {vol_ratio:.2f}x",
            "source": "TECH_FALLBACK",
        }
    if rsi <= 30 and tick_up:
        return {
            "signal": "BUY",
            "confidence": 76,
            "reason": f"Tech: oversold RSI {rsi:.1f} bounce",
            "source": "TECH_FALLBACK",
        }

    if death_cross and trend == "BEARISH" and rsi > 32 and vol_ratio >= 0.8:
        return {
            "signal": "SELL",
            "confidence": 82,
            "reason": f"Tech: EMA10/20 death cross, 15m BEARISH, RSI {rsi:.1f}, vol {vol_ratio:.2f}x",
            "source": "TECH_FALLBACK",
        }
    if trend == "BEARISH" and ema10 < ema20 and 40 <= rsi <= 70 and mom <= -0.08 and vol_ratio >= 1.1:
        return {
            "signal": "SELL",
            "confidence": 78,
            "reason": f"Tech: bearish momentum {mom:.2f}%, EMA10<EMA20, RSI {rsi:.1f}, vol {vol_ratio:.2f}x",
            "source": "TECH_FALLBACK",
        }
    if rsi >= 70 and tick_down:
        return {
            "signal": "SELL",
            "confidence": 76,
            "reason": f"Tech: overbought RSI {rsi:.1f} pullback",
            "source": "TECH_FALLBACK",
        }

    return {
        "signal": "HOLD",
        "confidence": 50,
        "reason": f"Tech: no setup (trend {trend}, RSI {rsi:.1f}, mom {mom:+.2f}%)",
        "source": "TECH_FALLBACK",
    }


def evaluate_signal(symbol, ind, recent_trades):
    """Query AI for a trade decision; fall back cleanly to rule-based indicators on failure."""
    hist_str = (
        ", ".join([f"{r[1]} {r[2]}:{r[3]}({r[4]:+.2f}%)" for r in recent_trades])
        if recent_trades
        else "None"
    )
    prompt = f"""You are a disciplined pro crypto scalping AI for {symbol}.
Data:
- Price: {ind['price']} | 15m Trend: {ind['trend']} (EMA20: {ind['ema20_15m']:.2f})
- 1m RSI: {ind['rsi']:.2f} | EMA10: {ind['ema10']:.2f} | EMA20: {ind['ema20']:.2f}
- Vol Ratio: {ind['vol_ratio']:.2f}x | 5-bar Momentum: {ind['momentum_pct']:+.2f}% | Last 5 closes: {ind['last_5_closes']}
- Recent Trades: {hist_str}

Respond ONLY in valid JSON:
{{"signal": "BUY" | "SELL" | "HOLD", "confidence": 0 to 100, "reason": "short reason"}}
Only BUY or SELL if confidence >= {AI_CONFIDENCE_THRESHOLD}. Otherwise HOLD."""

    raw = ai_brain.ask(prompt, temperature=0.2, json_mode=True)
    decision = ai_brain.parse_json(raw)
    if isinstance(decision, dict):
        sig = str(decision.get("signal", "")).upper().strip()
        if sig in ("BUY", "SELL", "HOLD"):
            try:
                conf = float(decision.get("confidence", 0))
            except Exception:
                conf = 0.0
            reason = str(decision.get("reason", "")).strip() or "AI signal"
            return {
                "signal": sig,
                "confidence": conf,
                "reason": reason,
                "source": "AI",
            }

    return evaluate_technical_signal(ind)


def _manage_open_position(symbol, price):
    with _lock:
        position = state["position"]
        entry_price = state["entry_price"]
        peak_pnl_pct = state["peak_pnl_pct"]
        entry_reason = state["entry_reason"]
        entry_timestamp = state["opened_at"]

    if position is None:
        return

    pnl = calc_unrealized_pnl(position, entry_price, price)
    if pnl > peak_pnl_pct:
        with _lock:
            if (
                state["position"] != position
                or state["symbol"] != symbol
                or state["opened_at"] != entry_timestamp
            ):
                return
            state["peak_pnl_pct"] = pnl
            # Persist peak updates when meaningfully higher so trailing stop survives restarts
            should_persist_peak = (pnl - peak_pnl_pct) >= 0.05 or peak_pnl_pct == 0.0
            if should_persist_peak:
                _update_open_position_peak(pnl)
        peak_pnl_pct = pnl

    settings = get_settings()
    tp_pct = settings["tp_pct"]
    sl_pct = -settings["sl_pct"]
    trail_pct = settings["trail_pct"]
    hit_tp = pnl >= tp_pct
    hit_sl = pnl <= sl_pct
    hit_trail = peak_pnl_pct >= trail_pct and pnl <= (peak_pnl_pct * TRAILING_DROP_RATIO)

    if hit_tp or hit_sl or hit_trail:
        exit_tag = "TP" if hit_tp else ("SL" if hit_sl else "TRAIL")
        _close_open_position(
            symbol,
            price,
            exit_tag,
            expected_position=position,
            expected_entry_timestamp=entry_timestamp,
        )


def _close_open_position(
    symbol, price, exit_tag, expected_position=None, expected_entry_timestamp=None
):
    """Persist and close the current position once, optionally matching its snapshot."""
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price) or price <= 0:
        return None

    with _lock:
        position = state["position"]
        if (
            position is None
            or state["symbol"] != symbol
            or (expected_position is not None and position != expected_position)
            or (
                expected_entry_timestamp is not None
                and state["opened_at"] != expected_entry_timestamp
            )
        ):
            return None

        entry_price = state["entry_price"]
        entry_timestamp = state["opened_at"]
        entry_reason = state["entry_reason"]
        pnl = calc_unrealized_pnl(position, entry_price, price)
        result = "PROFIT" if pnl > 0 else "LOSS"
        new_balance = state["balance"] * (1.0 + pnl / 100.0)
        _record_closed_trade(
            symbol,
            position,
            price,
            result,
            pnl,
            f"{entry_reason} [{exit_tag}]",
            new_balance,
            entry_price,
            entry_timestamp,
        )
        state["balance"] = new_balance
        state["position"] = None
        state["entry_price"] = 0.0
        state["peak_pnl_pct"] = 0.0
        state["entry_reason"] = ""
        state["entry_strategy"] = ""
        state["opened_at"] = ""
        state["last_decision"] = f"CLOSE_{position} ({exit_tag}, {pnl:+.2f}%)"
        state["last_check_time"] = _now_str()

    emoji = "✅" if pnl > 0 else "❌"
    _log_event(
        f"{emoji} CLOSED {position} {symbol} @ ${price:.2f} ({exit_tag}) | "
        f"{result}: {pnl:+.2f}% | Balance: ${new_balance:.2f}",
        alert=True,
    )
    return {
        "symbol": symbol,
        "position": position,
        "price": price,
        "pnl_pct": pnl,
        "balance": new_balance,
    }


def force_close_position():
    """Close the open paper position at a fresh market price."""
    _ensure_state_loaded()
    with _lock:
        symbol = state["symbol"]
        position = state["position"]
        opened_at = state["opened_at"]
    if position is None:
        return {"ok": False, "message": "No open position to close."}, 409

    price = get_cached_crypto_price(symbol)
    try:
        price = float(price)
    except (TypeError, ValueError):
        price = 0.0
    if not math.isfinite(price) or price <= 0:
        return {
            "ok": False,
            "message": f"Unable to fetch a current price for {symbol}; position remains open.",
        }, 503

    closed = _close_open_position(
        symbol,
        price,
        "MANUAL",
        expected_position=position,
        expected_entry_timestamp=opened_at,
    )
    if closed is None:
        return {"ok": False, "message": "The open position changed before it could be closed."}, 409
    return {
        "ok": True,
        "message": (
            f"Force-closed {closed['position']} {closed['symbol']} at "
            f"${closed['price']:.2f} ({closed['pnl_pct']:+.2f}%)."
        ),
        **closed,
    }, 200


def _check_entry_signal(symbol, price, now_ts):
    settings = get_settings()
    conn = sqlite3.connect(DB_NAME)
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(profit), 0) FROM trades "
            "WHERE date(timestamp) = date('now', 'localtime')"
        ).fetchone()
        daily_pnl_pct = float(row[0] or 0.0)
    finally:
        conn.close()
    if daily_pnl_pct <= -settings["max_daily_loss_pct"]:
        message = (
            f"Daily loss limit reached ({daily_pnl_pct:.2f}% / "
            f"-{settings['max_daily_loss_pct']:.2f}%); new entries blocked."
        )
        with _lock:
            state["running"] = False
            state["last_decision"] = "PAUSED (daily loss limit)"
            state["last_check_time"] = _now_str()
        _log_event(message, alert=True)
        return

    with _lock:
        if now_ts - state["last_ai_check_ts"] < settings["check_interval_sec"]:
            return
        state["last_ai_check_ts"] = now_ts

    k1m = get_klines(symbol, "1m", 30)
    k15m = get_klines(symbol, "15m", 30)
    if not k1m or not k15m:
        _log_event(f"Skipped analysis for {symbol}: unable to fetch Binance klines.")
        return

    ind = compute_indicators(k1m, k15m)
    ind["price"] = price
    hist = get_recent_trades(5)
    decision = evaluate_signal(symbol, ind, hist)

    sig = decision["signal"]
    conf = float(decision["confidence"])
    reason = decision["reason"]
    source = decision["source"]
    threshold = AI_CONFIDENCE_THRESHOLD if source == "AI" else TECH_CONFIDENCE_THRESHOLD

    with _lock:
        state["strategy_mode"] = source
        state["last_decision"] = f"{sig} (conf {conf:.0f}%)"
        state["last_check_time"] = _now_str()

    if sig in ("BUY", "SELL") and conf >= threshold:
        pos = "LONG" if sig == "BUY" else "SHORT"
        emoji = "🟢" if sig == "BUY" else "🟣"
        opened_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _lock:
            state["position"] = pos
            state["entry_price"] = price
            state["peak_pnl_pct"] = 0.0
            state["entry_reason"] = reason
            state["entry_strategy"] = source
            state["opened_at"] = opened_at
            _save_open_position(symbol, pos, price, 0.0, reason, opened_at, source)
        _log_event(
            f"{emoji} {sig} ({pos}) {symbol} @ ${price:.2f} | {source} Conf: {conf:.0f}% | {reason}",
            alert=True,
        )
    else:
        _log_event(f"{symbol} [{source}] -> {sig} (conf {conf:.0f}%) | {reason}", alert=False)


def _run_tick(now_ts=None):
    if now_ts is None:
        now_ts = time.time()
    _ensure_state_loaded()
    with _lock:
        running = state["running"]
        symbol = state["symbol"]
        position = state["position"]

    if not running:
        return False

    price = get_crypto_price(symbol)
    if not price:
        _log_event(f"Price fetch failed for {symbol}; will retry.")
        return False

    with _lock:
        state["last_price"] = price

    if position is not None:
        _manage_open_position(symbol, price)
    else:
        _check_entry_signal(symbol, price, now_ts)
    return True


def _trading_loop():
    while not _stop_event.is_set():
        with _lock:
            running = state["running"]
        if not running:
            _stop_event.wait(1.0)
            continue
        try:
            _run_tick()
        except Exception as exc:
            _log_event(f"Trader loop error: {exc}")
        interval = min(POLL_INTERVAL_SEC, get_settings()["check_interval_sec"])
        _stop_event.wait(max(1.0, interval))


def start(symbol="BTCUSDT"):
    global _thread
    _ensure_state_loaded()
    sym = symbol.upper()
    if not sym.endswith("USDT"):
        sym += "USDT"
    with _lock:
        if state["position"] is not None and state["symbol"] != sym:
            return (
                f"Cannot switch from {state['symbol']} to {sym} while a "
                f"{state['position']} position is open @ ${state['entry_price']:.2f}. "
                "Wait for it to close before switching coins."
            )
    price = get_crypto_price(sym)
    if not price:
        return f"Invalid symbol or network error for '{sym}'."
    with _lock:
        if state["position"] is not None and state["symbol"] != sym:
            return (
                f"Cannot switch from {state['symbol']} to {sym} while a "
                f"{state['position']} position is open @ ${state['entry_price']:.2f}. "
                "Wait for it to close before switching coins."
            )
        state["symbol"] = sym
        state["running"] = True
        state["last_price"] = price
        state["last_ai_check_ts"] = 0.0
    _stop_event.clear()
    settings = get_settings()
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_trading_loop, daemon=True)
        _thread.start()
    _log_event(
        f"Started on {sym} @ ${price:.2f} "
        f"(TP +{settings['tp_pct']:.2f}% / SL -{settings['sl_pct']:.2f}%)",
        alert=False,
    )
    return (
        f"Stark Trader started on {sym} (Current Price: ${price:.2f}) 🚀\n"
        f"Strategy: AI + Technical Indicator Fallback | "
        f"TP: +{settings['tp_pct']:.2f}% / SL: -{settings['sl_pct']:.2f}%"
    )


def stop():
    with _lock:
        state["running"] = False
    _log_event("Stark Trader paused.", alert=False)
    return "Stark Trader paused."


def status(fetch_live=True):
    _ensure_state_loaded()
    with _lock:
        sym = state["symbol"]
        run = state["running"]
        bal = state["balance"]
        pos = state["position"]
        ep = state["entry_price"]
        lp = state["last_price"]
        peak = state["peak_pnl_pct"]
        reason = state["entry_reason"]
        entry_strat = state["entry_strategy"]
        strat_mode = state["strategy_mode"]
        last_dec = state["last_decision"]
        last_chk = state["last_check_time"]

    if fetch_live:
        fetched = get_cached_crypto_price(sym)
        if fetched:
            lp = fetched
            with _lock:
                state["last_price"] = fetched

    settings = get_settings()
    header = f"Mode: {'RUNNING' if run else 'STOPPED'} | Coin: {sym} | Price: ${lp:.2f} | Balance: ${bal:.2f}"
    strat_line = f"Strategy: {strat_mode}"
    if last_chk:
        strat_line += f" (last check {last_chk}: {last_dec})"
    else:
        strat_line += f" ({last_dec})"

    if pos is not None:
        upnl_pct = calc_unrealized_pnl(pos, ep, lp) if lp > 0 else 0.0
        upnl_usd = bal * (upnl_pct / 100.0)
        pos_line = (
            f"Position: {pos} @ ${ep:.2f} | Unrealized P&L: {upnl_pct:+.2f}% (${upnl_usd:+.2f}) | "
            f"Peak: {peak:+.2f}% | TP: +{settings['tp_pct']:.2f}% / "
            f"SL: -{settings['sl_pct']:.2f}%"
        )
        lines = [header, strat_line, pos_line]
        if reason:
            tag = f" [{entry_strat}]" if entry_strat else ""
            lines.append(f"Entry Reason{tag}: {reason}")
        return "\n".join(lines)

    return f"{header}\n{strat_line}\nPosition: None"


def history(limit=5):
    rows = get_recent_trades(limit)
    if not rows:
        return "No closed trades yet."
    return "\n".join(
        [f"  {r[0][:19]} | {r[1]} | {r[2]} | {r[3]} ({r[4]:+.2f}%) | {r[5]}" for r in rows]
    )
