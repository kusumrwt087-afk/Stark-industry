import json
import os
import sqlite3
import time
import threading
import urllib.request
from datetime import datetime
from core import ai_brain

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_NAME = os.path.join(REPO_ROOT, "stark_memory.db")
INITIAL_BALANCE = 1000.0

state = {
    "running": False,
    "symbol": "BTCUSDT",
    "balance": INITIAL_BALANCE,
    "position": None,
    "entry_price": 0.0,
    "peak_pnl_pct": 0.0,
    "entry_reason": "",
    "last_price": 0.0,
}
_lock = threading.Lock()
_thread = None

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
                reason TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS account (
                key TEXT PRIMARY KEY,
                value REAL
            )
        ''')
        c.execute(
            'INSERT OR IGNORE INTO account (key, value) VALUES (?, ?)',
            ('balance', INITIAL_BALANCE),
        )
        conn.commit()
    finally:
        conn.close()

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

def _record_closed_trade(symbol, position, price, result, pnl, entry_reason, new_balance):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    try:
        c = conn.cursor()
        c.execute(
            'INSERT INTO trades (timestamp, symbol, action, price, result, profit, reason) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (str(datetime.now()), symbol, f"CLOSE_{position}", price, result, pnl, entry_reason),
        )
        c.execute(
            'INSERT OR REPLACE INTO account (key, value) VALUES (?, ?)',
            ('balance', float(new_balance)),
        )
        conn.commit()
    finally:
        conn.close()

def get_recent_trades(limit=5):
    init_db()
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute('SELECT timestamp, symbol, action, result, profit, reason FROM trades ORDER BY id DESC LIMIT ?', (limit,))
    rows = c.fetchall()
    conn.close()
    return rows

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
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol.upper()}&interval={interval}&limit={limit}"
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
    gains, losses = 0, 0
    for i in range(-period, 0):
        diff = prices[i] - prices[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return 100 - (100 / (1 + rs))

def calculate_ema(prices, period=10):
    if len(prices) < period:
        return prices[-1] if prices else 0
    m = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = (p - ema) * m + ema
    return ema

def _trading_loop():
    last_ai_check = 0
    while True:
        with _lock:
            running = state["running"]
            symbol = state["symbol"]
            position = state["position"]
            entry_price = state["entry_price"]
            peak_pnl_pct = state["peak_pnl_pct"]
            entry_reason = state["entry_reason"]

        if not running:
            time.sleep(2)
            continue

        price = get_crypto_price(symbol)
        if not price:
            time.sleep(5)
            continue

        with _lock:
            state["last_price"] = price

        now = datetime.now().strftime('%H:%M:%S')

        if position is not None:
            pnl = ((price - entry_price) / entry_price) * 100 if position == "LONG" else ((entry_price - price) / entry_price) * 100
            if pnl > peak_pnl_pct:
                with _lock:
                    state["peak_pnl_pct"] = pnl
                peak_pnl_pct = pnl

            if pnl >= 0.6 or pnl <= -0.3 or (peak_pnl_pct >= 0.4 and pnl <= peak_pnl_pct * 0.5):
                result = "PROFIT" if pnl > 0 else "LOSS"
                emoji = "✅" if pnl > 0 else "❌"
                with _lock:
                    state["balance"] += state["balance"] * (pnl / 100)
                    new_bal = state["balance"]
                    state["position"] = None
                    state["peak_pnl_pct"] = 0.0
                    state["entry_reason"] = ""
                    _record_closed_trade(symbol, position, price, result, pnl, entry_reason, new_bal)
                print(f"\n[{now}] {emoji} CLOSED {position} {symbol} @ ${price:.2f} | {result}: {pnl:+.2f}% | Balance: ${new_bal:.2f}\nStark > ", end="", flush=True)

            time.sleep(15)
            continue

        if time.time() - last_ai_check >= 60:
            last_ai_check = time.time()
            k1m = get_klines(symbol, "1m", 30)
            k15m = get_klines(symbol, "15m", 30)
            if not k1m or not k15m:
                time.sleep(10)
                continue

            c1m = [float(k[4]) for k in k1m]
            v1m = [float(k[5]) for k in k1m]
            c15m = [float(k[4]) for k in k15m]
            rsi = calculate_rsi(c1m)
            ema10, ema20 = calculate_ema(c1m, 10), calculate_ema(c1m, 20)
            ema20_15m = calculate_ema(c15m, 20)
            trend = "BULLISH" if c15m[-1] > ema20_15m else "BEARISH"
            avg_vol = sum(v1m[:-1]) / max(1, len(v1m) - 1)
            vol_ratio = v1m[-1] / avg_vol if avg_vol > 0 else 1.0
            hist = get_recent_trades(5)
            hist_str = ", ".join([f"{r[1]} {r[2]}:{r[3]}({r[4]:+.2f}%)" for r in hist]) if hist else "None"

            prompt = f"""You are a disciplined pro crypto scalping AI for {symbol}.
Data:
- Price: {price} | 15m Trend: {trend} (EMA20: {ema20_15m:.2f})
- 1m RSI: {rsi:.2f} | EMA10: {ema10:.2f} | EMA20: {ema20:.2f}
- Vol Ratio: {vol_ratio:.2f}x | Last 5 closes: {[round(x, 2) for x in c1m[-5:]]}
- Recent Trades: {hist_str}

Respond ONLY in valid JSON:
{{"signal": "BUY" | "SELL" | "HOLD", "confidence": 0 to 100, "reason": "short reason"}}
Only BUY or SELL if confidence >= 75. Otherwise HOLD."""

            decision = ai_brain.parse_json(ai_brain.ask(prompt, temperature=0.2, json_mode=True))
            if decision:
                sig = str(decision.get("signal", "HOLD")).upper()
                conf = float(decision.get("confidence", 0))
                reason = str(decision.get("reason", ""))
                if sig in ("BUY", "SELL") and conf >= 75:
                    pos = "LONG" if sig == "BUY" else "SHORT"
                    emoji = "🟢" if sig == "BUY" else "🟣"
                    with _lock:
                        state["position"] = pos
                        state["entry_price"] = price
                        state["peak_pnl_pct"] = 0.0
                        state["entry_reason"] = reason
                    print(f"\n[{now}] {emoji} {sig} ({pos}) {symbol} @ ${price:.2f} | Conf: {conf:.0f}% | {reason}\nStark > ", end="", flush=True)

        time.sleep(15)

def start(symbol="BTCUSDT"):
    global _thread
    init_db()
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
        if not state["running"] and state["position"] is None:
            state["balance"] = load_balance()
        state["symbol"] = sym
        state["running"] = True
        state["last_price"] = price
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_trading_loop, daemon=True)
        _thread.start()
    return f"Stark Trader started on {sym} (Current Price: ${price:.2f}) 🚀"

def stop():
    with _lock:
        state["running"] = False
    return "Stark Trader paused."

def status():
    with _lock:
        if not state["running"] and state["position"] is None:
            state["balance"] = load_balance()
        sym, run, bal, pos, ep, lp = (
            state["symbol"], state["running"], state["balance"],
            state["position"], state["entry_price"], state["last_price"]
        )
    return f"Mode: {'RUNNING' if run else 'STOPPED'} | Coin: {sym} | Price: ${lp:.2f} | Balance: ${bal:.2f} | Position: {pos or 'None'}{' @ $' + f'{ep:.2f}' if pos else ''}"

def history(limit=5):
    rows = get_recent_trades(limit)
    if not rows:
        return "No closed trades yet."
    return "\n".join([f"  {r[0][:19]} | {r[1]} | {r[2]} | {r[3]} ({r[4]:+.2f}%) | {r[5]}" for r in rows])
