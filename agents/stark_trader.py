import json
import math
import os
import re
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
    "leverage": 5,
    "max_open_positions": 4,
}

state = {
    "running": False,
    "entries_paused": False,
    "symbol": "BTCUSDT",
    "balance": INITIAL_BALANCE,
    "position": None,
    "positions": {},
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
    "last_symbol_check_ts": {},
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
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL UNIQUE,
                position TEXT,
                entry_price REAL,
                peak_pnl_pct REAL,
                entry_reason TEXT,
                opened_at TEXT,
                strategy TEXT,
                leverage INTEGER NOT NULL DEFAULT 5,
                margin REAL NOT NULL DEFAULT 0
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
        trade_columns = {row[1] for row in c.execute("PRAGMA table_info(trades)")}
        if "leverage" not in trade_columns:
            c.execute("ALTER TABLE trades ADD COLUMN leverage INTEGER")
        if "margin" not in trade_columns:
            c.execute("ALTER TABLE trades ADD COLUMN margin REAL")
        if "pnl_usd" not in trade_columns:
            c.execute("ALTER TABLE trades ADD COLUMN pnl_usd REAL")

        position_columns = {row[1] for row in c.execute("PRAGMA table_info(open_position)")}
        if "leverage" not in position_columns:
            c.execute("ALTER TABLE open_position ADD COLUMN leverage INTEGER NOT NULL DEFAULT 5")
        if "margin" not in position_columns:
            c.execute("ALTER TABLE open_position ADD COLUMN margin REAL NOT NULL DEFAULT 0")
        table_sql = c.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'open_position'"
        ).fetchone()[0]
        if "check(id=1)" in "".join(table_sql.lower().split()):
            c.execute('''
                CREATE TABLE open_position_multi (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL UNIQUE,
                    position TEXT,
                    entry_price REAL,
                    peak_pnl_pct REAL,
                    entry_reason TEXT,
                    opened_at TEXT,
                    strategy TEXT,
                    leverage INTEGER NOT NULL DEFAULT 5,
                    margin REAL NOT NULL DEFAULT 0
                )
            ''')
            c.execute(
                "INSERT INTO open_position_multi "
                "(id, symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, "
                "strategy, leverage, margin) "
                "SELECT id, symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, "
                "strategy, 1, COALESCE((SELECT value FROM account WHERE key = 'balance'), ?) "
                "FROM open_position",
                (INITIAL_BALANCE,),
            )
            c.execute("DROP TABLE open_position")
            c.execute("ALTER TABLE open_position_multi RENAME TO open_position")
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
    for key in ("tp_pct", "sl_pct", "trail_pct", "max_daily_loss_pct", "check_interval_sec",
                "leverage", "max_open_positions"):
        if key in rows:
            settings[key] = int(rows[key]) if key in ("leverage", "max_open_positions") else float(rows[key])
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


def load_open_positions():
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        rows = conn.execute(
            'SELECT symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy, '
            'leverage, margin FROM open_position ORDER BY id'
        )
        return {
            row[0]: {
                "symbol": row[0],
                "position": row[1],
                "entry_price": float(row[2]),
                "peak_pnl_pct": float(row[3] or 0.0),
                "entry_reason": row[4] or "",
                "opened_at": row[5] or "",
                "strategy": row[6] or "AI",
                "leverage": int(row[7] or 5),
                "margin": float(row[8] or 0.0),
            }
            for row in rows
        }
    finally:
        conn.close()


def load_open_position():
    """Compatibility accessor returning the first active position, if any."""
    positions = load_open_positions()
    return next(iter(positions.values()), None)


def _save_open_position(
    symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy,
    leverage=None, margin=None,
):
    init_db()
    settings = get_settings()
    leverage = int(leverage if leverage is not None else settings["leverage"])
    if margin is None:
        margin = load_balance() / settings["max_open_positions"]
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            '''
            INSERT INTO open_position
                (symbol, position, entry_price, peak_pnl_pct, entry_reason, opened_at, strategy,
                 leverage, margin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                position = excluded.position, entry_price = excluded.entry_price,
                peak_pnl_pct = excluded.peak_pnl_pct, entry_reason = excluded.entry_reason,
                opened_at = excluded.opened_at, strategy = excluded.strategy,
                leverage = excluded.leverage, margin = excluded.margin
            ''',
            (symbol, position, float(entry_price), float(peak_pnl_pct), entry_reason, opened_at,
             strategy, leverage, float(margin)),
        )
        conn.commit()
    finally:
        conn.close()


def _update_open_position_peak(symbol, peak_pnl_pct):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'UPDATE open_position SET peak_pnl_pct = ? WHERE symbol = ?',
            (float(peak_pnl_pct), symbol),
        )
        conn.commit()
    finally:
        conn.close()


def _record_closed_trade(
    symbol, position, price, result, pnl, pnl_usd, margin, leverage, entry_reason, new_balance,
    entry_price, entry_timestamp,
):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'INSERT INTO trades '
            '(timestamp, symbol, action, price, result, profit, reason, entry_price, entry_timestamp, '
            'leverage, margin, pnl_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (
                str(datetime.now()), symbol, f"CLOSE_{position}", float(price), result,
                float(pnl), entry_reason, float(entry_price), entry_timestamp, int(leverage),
                float(margin), float(pnl_usd),
            ),
        )
        c.execute(
            'INSERT OR REPLACE INTO account (key, value) VALUES (?, ?)',
            ('balance', float(new_balance)),
        )
        c.execute('DELETE FROM open_position WHERE symbol = ?', (symbol,))
        conn.commit()
    finally:
        conn.close()


def _sync_legacy_position_state_locked():
    """Keep the former single-position state fields as a view of the first active trade."""
    active = next(iter(state["positions"].values()), None)
    if active is None:
        state.update({
            "position": None, "entry_price": 0.0, "peak_pnl_pct": 0.0,
            "entry_reason": "", "entry_strategy": "", "opened_at": "",
            "leverage": 0, "margin": 0.0,
        })
        return
    state["symbol"] = active["symbol"]
    state["position"] = active["position"]
    state["entry_price"] = active["entry_price"]
    state["peak_pnl_pct"] = active["peak_pnl_pct"]
    state["entry_reason"] = active["entry_reason"]
    state["entry_strategy"] = active["strategy"]
    state["opened_at"] = active["opened_at"]
    state["leverage"] = active["leverage"]
    state["margin"] = active["margin"]


def _ensure_state_loaded():
    """Hydrate persisted balance and all open positions once per DB path."""
    global _loaded_db_path
    with _lock:
        if _loaded_db_path == DB_NAME:
            return
    bal = load_balance()
    pos_data = load_open_positions()
    with _lock:
        if _loaded_db_path == DB_NAME:
            return
        state["balance"] = bal
        settings = get_settings()
        for active in pos_data.values():
            if active["margin"] <= 0:
                active["margin"] = bal / settings["max_open_positions"]
                _save_open_position(
                    active["symbol"], active["position"], active["entry_price"],
                    active["peak_pnl_pct"], active["entry_reason"], active["opened_at"],
                    active["strategy"], active["leverage"], active["margin"],
                )
        state["positions"] = pos_data
        _sync_legacy_position_state_locked()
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


def _normalize_symbol(symbol, append_quote=False):
    if not isinstance(symbol, str):
        return ""
    normalized = symbol.strip().upper()
    if append_quote and normalized and not normalized.endswith("USDT"):
        normalized += "USDT"
    return normalized if re.fullmatch(r"[A-Z0-9]{2,15}USDT", normalized) else ""


def get_crypto_price(symbol):
    normalized = _normalize_symbol(symbol)
    if not normalized:
        return None
    url = f"https://api.binance.com/api/v3/ticker/price?symbol={normalized}"
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "StarkIndustry/1.2"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                payload = json.loads(resp.read().decode())
            price = float(payload["price"])
            return price if math.isfinite(price) and price > 0 else None
        except Exception:
            time.sleep(1)
    return None


def get_klines(symbol, interval="1m", limit=30):
    normalized = _normalize_symbol(symbol)
    allowed_intervals = {
        "1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h",
        "8h", "12h", "1d", "3d", "1w", "1M",
    }
    if not normalized:
        raise ValueError("symbol must be a valid Binance USDT pair")
    if interval not in allowed_intervals:
        raise ValueError("unsupported Binance kline interval")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("kline limit must be an integer between 1 and 1000")

    url = (
        "https://api.binance.com/api/v3/klines"
        f"?symbol={normalized}&interval={interval}&limit={limit}"
    )
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "StarkIndustry/1.2"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                payload = json.loads(resp.read().decode())
            if isinstance(payload, list):
                return payload
            return []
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
        return 50.0 if gains == 0 else 100.0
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


def _closed_klines(rows, now_ms=None):
    """Exclude Binance candles that have not closed yet; keep legacy rows without close_time."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    closed = []
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        if len(row) > 6 and row[6] not in (None, ""):
            try:
                close_time = int(row[6])
            except (TypeError, ValueError, OverflowError):
                continue
            if close_time >= now_ms:
                continue
        closed.append(row)
    return closed


def _valid_ohlcv_rows(rows):
    """Check OHLCV shape, finiteness, positive prices, and candle consistency."""
    if not isinstance(rows, (list, tuple)) or not rows:
        return False
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            return False
        try:
            opened, high, low, close, volume = (
                float(row[1]), float(row[2]), float(row[3]),
                float(row[4]), float(row[5]),
            )
        except (TypeError, ValueError, OverflowError):
            return False
        if not all(math.isfinite(value) for value in (opened, high, low, close, volume)):
            return False
        if min(opened, high, low, close) <= 0 or volume < 0:
            return False
        if high < max(opened, close, low) or low > min(opened, close, high):
            return False
    return True


def _timeframe_trend(rows, period=20):
    """Return a conservative EMA trend label, or UNKNOWN when history is insufficient."""
    if not rows or len(rows) < period or not _valid_ohlcv_rows(rows):
        return "UNKNOWN"
    try:
        closes = [float(row[4]) for row in rows]
    except (IndexError, TypeError, ValueError, OverflowError):
        return "UNKNOWN"
    if not all(math.isfinite(value) and value > 0 for value in closes):
        return "UNKNOWN"
    ema = calculate_ema(closes, period)
    spread = (closes[-1] - ema) / ema if ema > 0 else 0.0
    if abs(spread) < 0.0005:
        return "NEUTRAL"
    return "BULLISH" if spread > 0 else "BEARISH"


def _calculate_adx_atr(rows, period=14):
    """Calculate Wilder ADX and ATR% from OHLC candles; return (None, None) if short."""
    if not rows or len(rows) < (period * 2 + 1):
        return None, None
    try:
        opens = [float(row[1]) for row in rows]
        highs = [float(row[2]) for row in rows]
        lows = [float(row[3]) for row in rows]
        closes = [float(row[4]) for row in rows]
    except (IndexError, TypeError, ValueError, OverflowError):
        return None, None
    if not all(
        math.isfinite(value) and value > 0
        for value in opens + highs + lows + closes
    ):
        return None, None
    if any(
        high < max(opened, close, low) or low > min(opened, close, high)
        for opened, high, low, close in zip(opens, highs, lows, closes)
    ):
        return None, None

    true_ranges, plus_dm, minus_dm = [], [], []
    for index in range(1, len(rows)):
        up_move = highs[index] - highs[index - 1]
        down_move = lows[index - 1] - lows[index]
        true_ranges.append(max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        ))
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)

    smooth_tr = sum(true_ranges[:period])
    smooth_plus = sum(plus_dm[:period])
    smooth_minus = sum(minus_dm[:period])
    dx_values = []
    for index in range(period - 1, len(true_ranges)):
        if index >= period:
            smooth_tr += true_ranges[index] - smooth_tr / period
            smooth_plus += plus_dm[index] - smooth_plus / period
            smooth_minus += minus_dm[index] - smooth_minus / period
        if smooth_tr <= 0:
            dx_values.append(0.0)
            continue
        plus_di = 100.0 * smooth_plus / smooth_tr
        minus_di = 100.0 * smooth_minus / smooth_tr
        denominator = plus_di + minus_di
        dx_values.append(
            100.0 * abs(plus_di - minus_di) / denominator if denominator else 0.0
        )

    if len(dx_values) < period:
        return None, None
    adx = sum(dx_values[:period]) / period
    for dx in dx_values[period:]:
        adx = ((adx * (period - 1)) + dx) / period
    atr_pct = (smooth_tr / period) / closes[-1] * 100.0
    return adx, atr_pct


def _mtf_alignment(trend_5m, trend_15m, trend_1h):
    """Summarize directional agreement without treating neutral/unknown as confirmation."""
    trends = (trend_5m, trend_15m, trend_1h)
    if all(value == "BULLISH" for value in trends):
        return "BULLISH"
    if all(value == "BEARISH" for value in trends):
        return "BEARISH"
    if "UNKNOWN" in trends:
        return "INCOMPLETE"
    return "MIXED"


def _market_regime(adx, trend_15m, trend_1h):
    """Classify broad conditions; this is context, not a standalone trade signal."""
    if adx is None or not math.isfinite(adx):
        return "UNKNOWN"
    if adx < 20:
        return "RANGING"
    if adx >= 25 and trend_15m == "BULLISH" and trend_1h == "BULLISH":
        return "TRENDING_UP"
    if adx >= 25 and trend_15m == "BEARISH" and trend_1h == "BEARISH":
        return "TRENDING_DOWN"
    return "TRANSITIONAL"


def compute_indicators(k1m, k15m, k5m=None, k1h=None):
    """Compute validated indicators plus optional 5m/1h context and 15m regime data."""
    if not isinstance(k1m, (list, tuple)) or not isinstance(k15m, (list, tuple)):
        raise ValueError("Kline data must be a sequence of candles")
    if len(k1m) < 21 or len(k15m) < 20:
        raise ValueError("At least 21 one-minute and 20 fifteen-minute candles are required")
    if not _valid_ohlcv_rows(k1m) or not _valid_ohlcv_rows(k15m):
        raise ValueError("Kline OHLCV data must be finite, positive, and internally consistent")

    try:
        c1m = [float(k[4]) for k in k1m]
        v1m = [float(k[5]) for k in k1m]
        c15m = [float(k[4]) for k in k15m]
    except (IndexError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Kline data contains invalid OHLCV values") from exc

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
    adx_15m, atr_pct_15m = _calculate_adx_atr(k15m)
    trend_5m = _timeframe_trend(k5m)
    trend_1h = _timeframe_trend(k1h)

    return {
        "price": price,
        "rsi": rsi,
        "ema10": ema10,
        "ema20": ema20,
        "prev_ema10": prev_ema10,
        "prev_ema20": prev_ema20,
        "ema20_15m": ema20_15m,
        "trend": trend,
        "trend_5m": trend_5m,
        "trend_15m": trend,
        "trend_1h": trend_1h,
        "mtf_alignment": _mtf_alignment(trend_5m, trend, trend_1h),
        "adx_15m": adx_15m,
        "atr_pct_15m": atr_pct_15m,
        "market_regime": _market_regime(adx_15m, trend, trend_1h),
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
- Multi-timeframe trend: 5m={ind.get('trend_5m', 'UNKNOWN')}, 15m={ind['trend']}, 1h={ind.get('trend_1h', 'UNKNOWN')}
- MTF alignment: {ind.get('mtf_alignment', 'INCOMPLETE')}
- Market regime: {ind.get('market_regime', 'UNKNOWN')} | 15m ADX: {ind.get('adx_15m') if ind.get('adx_15m') is not None else 'unavailable'} | 15m ATR: {ind.get('atr_pct_15m') if ind.get('atr_pct_15m') is not None else 'unavailable'}%
- Recent Trades: {hist_str}

Treat indicators as evidence, not certainty. If timeframe alignment is MIXED/INCOMPLETE or regime is UNKNOWN/TRANSITIONAL, be conservative and prefer HOLD unless the setup is independently strong. Do not invent missing timeframe values. Confidence is a bounded decision score, not a calibrated probability.
Respond ONLY in valid JSON:
{{"signal": "BUY" | "SELL" | "HOLD", "confidence": 0 to 100, "reason": "short reason"}}
Only BUY or SELL if confidence >= {AI_CONFIDENCE_THRESHOLD}. Otherwise HOLD."""

    raw = ai_brain.ask(prompt, temperature=0.2, json_mode=True)
    decision = ai_brain.parse_json(raw)
    if isinstance(decision, dict):
        sig = str(decision.get("signal", "")).upper().strip()
        try:
            conf = float(decision.get("confidence", 0))
        except (TypeError, ValueError, OverflowError):
            conf = float("nan")
        if sig in ("BUY", "SELL", "HOLD") and math.isfinite(conf) and 0.0 <= conf <= 100.0:
            reason = str(decision.get("reason", "")).strip() or "AI signal"
            return {
                "signal": sig,
                "confidence": conf,
                "reason": reason[:240],
                "source": "AI",
            }

    # Invalid model output must never be treated as a valid high-confidence signal.
    return evaluate_technical_signal(ind)


def _manage_open_position(symbol, price):
    with _lock:
        active = state["positions"].get(symbol)
        if active is None and state["position"] and state["symbol"] == symbol:
            active = {
                "symbol": symbol,
                "position": state["position"],
                "entry_price": state["entry_price"],
                "peak_pnl_pct": state["peak_pnl_pct"],
                "entry_reason": state["entry_reason"],
                "opened_at": state["opened_at"],
                "strategy": state["entry_strategy"],
                "leverage": int(state.get("leverage", 5) or 5),
                "margin": float(state.get("margin", 0.0) or 0.0),
            }
            state["positions"][symbol] = active
        if active is None:
            return
        active = dict(active)
    position = active["position"]
    entry_price = active["entry_price"]
    peak_pnl_pct = active["peak_pnl_pct"]
    entry_timestamp = active["opened_at"]
    if position is None:
        return

    pnl = calc_unrealized_pnl(position, entry_price, price)
    if pnl > peak_pnl_pct:
        with _lock:
            current = state["positions"].get(symbol)
            if current is None or current["opened_at"] != entry_timestamp:
                return
            current["peak_pnl_pct"] = pnl
            _sync_legacy_position_state_locked()
            # Persist peak updates when meaningfully higher so trailing stop survives restarts
            should_persist_peak = (pnl - peak_pnl_pct) >= 0.05 or peak_pnl_pct == 0.0
            if should_persist_peak:
                _update_open_position_peak(symbol, pnl)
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
    """Persist and close one symbol's position once, optionally matching its snapshot."""
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price) or price <= 0:
        return None

    with _lock:
        active = state["positions"].get(symbol)
        if active is None and state["position"] and state["symbol"] == symbol:
            active = {
                "symbol": symbol,
                "position": state["position"],
                "entry_price": state["entry_price"],
                "peak_pnl_pct": state["peak_pnl_pct"],
                "entry_reason": state["entry_reason"],
                "opened_at": state["opened_at"],
                "strategy": state["entry_strategy"],
                "leverage": int(state.get("leverage", 5) or 5),
                "margin": float(state.get("margin", 0.0) or 0.0),
            }
            state["positions"][symbol] = active
        position = active["position"] if active else None
        if (
            position is None
            or (expected_position is not None and position != expected_position)
            or (
                expected_entry_timestamp is not None
                and active["opened_at"] != expected_entry_timestamp
            )
        ):
            return None

        entry_price = active["entry_price"]
        entry_timestamp = active["opened_at"]
        entry_reason = active["entry_reason"]
        margin = float(active["margin"])
        leverage = int(active["leverage"])
        pnl = calc_unrealized_pnl(position, entry_price, price)
        pnl_usd = margin * (pnl / 100.0) * leverage
        result = "PROFIT" if pnl_usd > 0 else "LOSS"
        new_balance = state["balance"] + pnl_usd
        _record_closed_trade(
            symbol,
            position,
            price,
            result,
            pnl * leverage,
            pnl_usd,
            margin,
            leverage,
            f"{entry_reason} [{exit_tag}]",
            new_balance,
            entry_price,
            entry_timestamp,
        )
        state["balance"] = new_balance
        del state["positions"][symbol]
        _sync_legacy_position_state_locked()
        state["last_decision"] = f"CLOSE_{position} {symbol} ({exit_tag}, {pnl * leverage:+.2f}%)"
        state["last_check_time"] = _now_str()

    emoji = "✅" if pnl > 0 else "❌"
    _log_event(
        f"{emoji} CLOSED {position} {symbol} @ ${price:.2f} ({exit_tag}) | "
        f"{result}: {pnl * leverage:+.2f}% on margin ${margin:.2f} @ {leverage}x "
        f"(${pnl_usd:+.2f}) | Balance: ${new_balance:.2f}",
        alert=True,
    )
    return {
        "symbol": symbol,
        "position": position,
        "price": price,
        "pnl_pct": pnl,
        "pnl_usd": pnl_usd,
        "margin": margin,
        "leverage": leverage,
        "balance": new_balance,
    }


def force_close_position(symbol=None):
    """Close one open paper position at a fresh market price."""
    _ensure_state_loaded()
    with _lock:
        active_positions = state["positions"]
        if symbol:
            active = active_positions.get(symbol.upper())
        else:
            active = next(iter(active_positions.values()), None)
        if active:
            symbol = active["symbol"]
            position = active["position"]
            opened_at = active["opened_at"]
        else:
            position = None
            opened_at = ""
    if active is None:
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
    with _lock:
        if state.get("entries_paused", False):
            return
        if symbol in state["positions"] or len(state["positions"]) >= settings["max_open_positions"]:
            return
        last_check = state["last_symbol_check_ts"].get(symbol, 0.0)
        if now_ts - last_check < settings["check_interval_sec"]:
            return
        state["last_symbol_check_ts"][symbol] = now_ts
    conn = sqlite3.connect(DB_NAME)
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN pnl_usd IS NOT NULL THEN pnl_usd "
            "ELSE profit * ? / 100.0 END), 0) FROM trades "
            "WHERE date(timestamp) = date('now', 'localtime')",
            (INITIAL_BALANCE,),
        ).fetchone()
        daily_pnl_pct = (float(row[0] or 0.0) / INITIAL_BALANCE) * 100.0
    finally:
        conn.close()
    if daily_pnl_pct <= -settings["max_daily_loss_pct"]:
        message = (
            f"Daily loss limit reached ({daily_pnl_pct:.2f}% / "
            f"-{settings['max_daily_loss_pct']:.2f}%); new entries blocked."
        )
        with _lock:
            # Keep the management loop alive so existing paper positions still
            # receive TP/SL/trailing-stop checks; only block additional entries.
            state["entries_paused"] = True
            state["last_decision"] = "NEW ENTRIES PAUSED (daily loss limit)"
            state["last_check_time"] = _now_str()
        _log_event(message + " Existing positions remain under management.", alert=True)
        return

    with _lock:
        state["last_ai_check_ts"] = now_ts

    now_ms = int(time.time() * 1000)
    k1m = _closed_klines(get_klines(symbol, "1m", 30), now_ms=now_ms)
    k5m = _closed_klines(get_klines(symbol, "5m", 30), now_ms=now_ms)
    k15m = _closed_klines(get_klines(symbol, "15m", 30), now_ms=now_ms)
    k1h = _closed_klines(get_klines(symbol, "1h", 30), now_ms=now_ms)
    if len(k1m) < 21 or len(k15m) < 20:
        _log_event(
            f"Skipped analysis for {symbol}: insufficient completed candle history "
            f"(1m={len(k1m)}, 15m={len(k15m)})."
        )
        return

    try:
        ind = compute_indicators(k1m, k15m, k5m=k5m, k1h=k1h)
    except ValueError as exc:
        _log_event(f"Skipped analysis for {symbol}: invalid market data ({exc}).")
        return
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
            if symbol in state["positions"] or len(state["positions"]) >= settings["max_open_positions"]:
                return
            reserved_margin = sum(float(active["margin"]) for active in state["positions"].values())
            slots_left = settings["max_open_positions"] - len(state["positions"])
            margin = max(0.0, (state["balance"] - reserved_margin) / slots_left)
            if margin <= 0:
                _log_event(f"Skipped {symbol}: no unallocated paper-trading margin remains.")
                return
            leverage = int(settings["leverage"])
            active = {
                "symbol": symbol, "position": pos, "entry_price": float(price),
                "peak_pnl_pct": 0.0, "entry_reason": reason, "opened_at": opened_at,
                "strategy": source, "leverage": leverage, "margin": margin,
            }
            _save_open_position(
                symbol, pos, price, 0.0, reason, opened_at, source, leverage, margin,
            )
            state["positions"][symbol] = active
            _sync_legacy_position_state_locked()
            notional = margin * leverage
        _log_event(
            f"{emoji} {sig} ({pos}) {symbol} @ ${price:.2f} | Margin: ${margin:.2f} "
            f"| Leverage: {leverage}x | Notional: ${notional:.2f} | "
            f"{source} Conf: {conf:.0f}% | {reason}",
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
        primary_symbol = state["symbol"]
        active_symbols = list(state["positions"])

    if not running:
        return False

    settings = get_settings()
    scanner_symbols = [
        item.strip().upper() for item in settings["scanner_symbols"].split(",") if item.strip()
    ]
    symbols = list(dict.fromkeys([primary_symbol, *scanner_symbols, *active_symbols]))
    for symbol in symbols:
        with _lock:
            if not state["running"]:
                break
            if symbol not in state["positions"] and len(state["positions"]) >= settings["max_open_positions"]:
                continue
        price = get_crypto_price(symbol)
        if not price:
            _log_event(f"Price fetch failed for {symbol}; will retry.")
            continue
        with _lock:
            if symbol == state["symbol"]:
                state["last_price"] = price
        with _lock:
            has_position = symbol in state["positions"]
        if has_position:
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
    sym = _normalize_symbol(symbol, append_quote=True)
    if not sym:
        return "Invalid symbol. Use a Binance USDT pair such as BTCUSDT."
    price = get_crypto_price(sym)
    if not price:
        return f"Invalid symbol or network error for '{sym}'."
    with _lock:
        state["symbol"] = sym
        state["running"] = True
        state["entries_paused"] = False
        state["last_price"] = price
        state["last_ai_check_ts"] = 0.0
        state["last_symbol_check_ts"].clear()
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
        f"Stark Trader started scanning from {sym} (Current Price: ${price:.2f}) 🚀\n"
        f"Strategy: AI + Technical Indicator Fallback | "
        f"TP: +{settings['tp_pct']:.2f}% / SL: -{settings['sl_pct']:.2f}% | "
        f"Up to {settings['max_open_positions']} positions at {settings['leverage']}x"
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
        entries_paused = bool(state.get("entries_paused", False))
        bal = state["balance"]
        lp = state["last_price"]
        active_positions = [dict(position) for position in state["positions"].values()]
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
    if entries_paused:
        strat_line += " | New entries paused (daily loss limit)"
    if last_chk:
        strat_line += f" (last check {last_chk}: {last_dec})"
    else:
        strat_line += f" ({last_dec})"

    lines = [header, strat_line]
    if not active_positions:
        lines.append("Open positions: None")
    else:
        lines.append(
            f"Open positions: {len(active_positions)}/{settings['max_open_positions']} "
            f"| Default leverage: {settings['leverage']}x"
        )
        for active in active_positions:
            price = lp if active["symbol"] == sym else active["entry_price"]
            if fetch_live and active["symbol"] != sym:
                price = get_cached_crypto_price(active["symbol"]) or active["entry_price"]
            upnl_pct = calc_unrealized_pnl(
                active["position"], active["entry_price"], price
            )
            upnl_usd = active["margin"] * (upnl_pct / 100.0) * active["leverage"]
            lines.append(
                f"{active['symbol']} {active['position']} @ ${active['entry_price']:.2f} | "
                f"Margin: ${active['margin']:.2f} | Leverage: {active['leverage']}x | "
                f"Unrealized P&L: {upnl_pct:+.2f}% (${upnl_usd:+.2f})"
            )
            if active["entry_reason"]:
                lines.append(
                    f"Entry Reason [{active['strategy']}]: {active['entry_reason']}"
                )
    return "\n".join(lines)


def history(limit=5):
    rows = get_recent_trades(limit)
    if not rows:
        return "No closed trades yet."
    return "\n".join(
        [f"  {r[0][:19]} | {r[1]} | {r[2]} | {r[3]} ({r[4]:+.2f}%) | {r[5]}" for r in rows]
    )
