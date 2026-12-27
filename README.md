# Stark Industry 🤖

Multi-agent AI CLI assistant powered by **Gemini** and **OpenRouter** with automatic multi-key/model fallback, smart error cooldown rotation, a natural-language **Auto-Router**, and an autonomous paper-trading crypto agent.

---

## Agents

| Agent | Module | Role |
|---|---|---|
| **Stark Agent** | `stark_agent.py` | Central CLI orchestrator, Auto-Router & short chat memory |
| **Stark Coder** | `agents/stark_coder.py` | Writing, debugging, refactoring, and explaining code |
| **Stark Publisher** | `agents/stark_publisher.py` | READMEs, docs, release notes, commit messages, and posts |
| **Stark Trader** | `agents/stark_trader.py` | Autonomous paper-trading crypto scalping bot (AI + technical indicator fallback + SQLite) |

---

## Project Structure

```text
Stark-industry/
├── stark_agent.py          # Interactive CLI entry point + Auto-Router
├── web_server.py           # Lightweight Flask web dashboard server (127.0.0.1:5000 by default)
├── dashboard/
│   ├── templates/
│   │   └── index.html      # Single-page Command Center UI (desktop & mobile/Termux)
│   └── static/
│       ├── styles.css      # Obsidian glassmorphism theme & responsive layouts
│       └── app.js          # SSE/polling client, canvas charts, scanner & controls
├── core/
│   ├── __init__.py
│   └── ai_brain.py         # Repo-root .env loader, active models, cooldown rotation & key diagnostics
├── agents/
│   ├── __init__.py
│   ├── stark_coder.py      # Software engineering specialist
│   ├── stark_publisher.py  # Documentation & publishing specialist
│   └── stark_trader.py     # Paper crypto trader (AI + EMA/RSI fallback, full SQLite persistence)
├── requirements.txt        # Flask >= 3.0.0 (CLI remains pure stdlib)
├── .gitignore              # Ignores .env, *.db, __pycache__/, *.pyc
└── README.md
```

---

## Setup

### Prerequisites
- **Python 3.8+** (`stark_agent.py` CLI uses only the Python standard library; `web_server.py` dashboard uses `flask>=3.0.0`)
- At least one **Gemini** or **OpenRouter** API key

### 1. Clone the repository
```bash
git clone https://github.com/kusumrwt087-afk/Stark-industry.git
cd Stark-industry
```

### 2. Optional virtual environment & requirements check
```bash
python3 -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure API keys in `.env`
Create a `.env` file in the repository root (resolved automatically regardless of current working directory; already ignored by `.gitignore`):

```env
# Add one or more Gemini keys (any variable starting with GEMINI_API_KEY or GEMINI_KEY)
GEMINI_API_KEY=your_gemini_key_1
GEMINI_API_KEY_2=your_gemini_key_2

# Optional OpenRouter fallback keys (OPENROUTER_API_KEY* or OPENROUTER_KEY*)
OPENROUTER_API_KEY=your_openrouter_key_1

# Optional: override default model lists (comma-separated)
# GEMINI_MODELS=gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.8-flash,gemini-3.1-flash-lite
# OPENROUTER_MODELS=openrouter/free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free
```

- Values containing `YOUR_` are automatically skipped.
- **Fallback order:**
  1. **Gemini** (`gemini-3.6-flash` → `gemini-3.5-flash-lite` → `gemini-3.8-flash` → `gemini-3.1-flash-lite`) using round-robin key rotation (keys sent via `x-goog-api-key` header).
  2. **OpenRouter** free models (`openrouter/free` → `google/gemma-4-31b-it:free` → `google/gemma-4-26b-a4b-it:free` → `nvidia/nemotron-3-ultra-550b-a55b:free` → `nvidia/nemotron-3.5-lightning:free`).
- **Smart cooldowns:** On `404` (deprecated/unavailable model), `429` (rate limit, respects `Retry-After`), `401`/`403`/`API_KEY_INVALID` (bad key), or `5xx`/network errors, the failing key or model is placed on temporary cooldown so requests stay fast and quiet.
- Run `keys test` inside the CLI to probe every key live and see exact HTTP status codes and error categories.

> **Security:** Never commit `.env` or `*.db` files. Both are ignored by `.gitignore`.

---

## Usage

Start the interactive CLI:

```bash
python3 stark_agent.py
```

### Natural Language (Auto-Router — no prefix required)
Just type naturally and Stark Agent automatically routes your message to the right specialist:

| You type | Routed to |
|---|---|
| `Write a Python function to reverse a linked list` | Stark Coder |
| `Why am I getting KeyError in this dict loop?` | Stark Coder |
| `Draft a release note for v1.2` | Stark Publisher |
| `Start trading ETH` | Stark Trader (`start ETHUSDT`) |
| `Pause the trading bot` | Stark Trader (`stop`) |
| `What's my current trading balance?` | Stark Trader (`status`) |
| `Show my recent closed trades` | Stark Trader (`history`) |
| `Show trader events` | Stark Trader (`log`) |
| `Check which API keys are working` | Key Health Test |
| `How many API keys are loaded?` | Key Status |
| `What can Stark Industry do?` | Stark Agent AI chat (with short memory) |

If all AI keys are temporarily rate-limited or offline, a conservative local fallback still handles clear read-only/safety commands (pausing trading, checking status/balance, viewing history/logs, checking/testing keys).

### Explicit Commands (Classic Prefixes)
All explicit commands **bypass the Auto-Router** for instant dispatch and fewer API calls:

| Command | Description |
|---|---|
| `code <task>` | Send `<task>` directly to Stark Coder |
| `publish <task>` | Send `<task>` directly to Stark Publisher |
| `trade start [COIN]` | Start Stark Trader on `[COIN]` (auto-appends `USDT`, default: `BTCUSDT`) |
| `trade stop` | Pause Stark Trader |
| `trade status` | Show live mode, coin, price, balance, **unrealized P&L**, open position, TP/SL & strategy state |
| `trade history` | Show the last 5 closed trades from `stark_memory.db` |
| `trade log` | Show recent background trader events (`trade events` alias also supported) |
| `keys` | Show counts of loaded and currently ready (non-cooldown) Gemini and OpenRouter keys |
| `keys test` | Probe all loaded keys live and report exact HTTP/error diagnostics (`keys check` alias) |
| `clear` | Clear short conversation memory (`reset` alias) |
| `help` | Show available commands and examples |
| `exit` / `quit` | Exit Stark Agent |

---

## Web Dashboard (Desktop & Mobile / Termux)

Stark Industry v1.2 includes a sleek, real-time Flask command center with **no Node/npm build step**:

```bash
pip install -r requirements.txt
python3 web_server.py
```

Install test dependencies with `pip install -r requirements-dev.txt`, then run the API tests with `python -m pytest`.

Open **`http://localhost:5000`** in your browser. The server binds to `127.0.0.1` by default, so it is not exposed to your local network. Override the port via `PORT` (e.g. `PORT=8080 python3 web_server.py`).

For a trusted local network only, remote binding requires both `DASHBOARD_USERNAME` and `DASHBOARD_PASSWORD` to be set, plus `HOST=0.0.0.0`. Without both credentials the server refuses to start on a non-loopback address. The dashboard also requires authentication when credentials are configured, rejects cross-origin state-changing requests, and limits request bodies to 1 MiB. Basic authentication over this built-in HTTP server is **not encrypted**: do not expose it to the public internet or use it on an untrusted network.

Dashboard views:
- **Command Center** — Live KPI banner (including a fresh cached price while paused), HiDPI equity curve, multi-position monitor with per-trade margin/leverage and individual force-close controls, quick controls, and a multi-coin opportunity radar.
- **Live Terminal** — Binance indicators, a pure-canvas 1m/15m candlestick chart with EMA10/EMA20 overlays and available trade markers, sortable SQLite history, and color-coded `AI` / `TECH_FALLBACK` events.
- **Settings** — SQLite-persisted take-profit, stop-loss, trailing activation, daily loss cap, analysis interval, scanner pairs, 5x/10x/20x leverage, and a 3- or 4-position limit.
- **AI Console** — Interactive chat wired to `core/ai_brain.py` and the Auto-Router with route badges, quick prompt chips, Markdown + copyable code blocks, and Clear Memory.
- **Keys Health** — One-click `ai_brain.test_keys()` probe showing fully masked keys, active model, latency (`ms`), error category, and fallback chains (raw API keys are **never** exposed to the browser).
- **System Pulse** — Live strategy decision, AI key readiness, strategy mode, and last analysis time.
- **Trade CSV Export** — Downloads the currently filtered trade-history rows with timestamps, prices, P&L, virtual margin, leverage, result, and exit reason.

The dashboard and trader run directly on Python/Flask with no Node/npm build step and no JavaScript CDN dependencies. Public Binance market data is briefly cached to limit requests. The running trader scans the configured pairs while managing every open position independently. `.env` and SQLite database files remain ignored by Git.

The open-position monitor includes a confirmed **Force Close** control for each position. It closes only that paper position using a fresh server-fetched Binance price, records realized P&L, margin, and leverage in trade history, and remains available while the trader is paused. It does not execute real exchange orders.

---

## Historical Backtesting (Research Only)

Stark Trader includes a deterministic historical backtester for its **technical fallback** strategy. It does not call the AI provider, require API keys, connect to a trading account, or place orders.

Prepare a CSV containing **closed 1-minute candles** with these column names:

```csv
open_time,open,high,low,close,volume,close_time
1700000000000,....,....,....,....,....,1700000059999
```

Timestamps must be Unix milliseconds in UTC. `close_time` is optional, but recommended so an explicit `--as-of-ms` cutoff can exclude candles that were not yet closed.

Run:

```bash
python3 scripts/backtest.py candles.csv --symbol BTCUSDT --output backtest-result.json
```

The runner prints a summary and optionally writes the complete trade list/equity curve to the JSON output. Defaults mirror the trader's current paper settings where applicable: virtual starting balance $1,000, 5x leverage, four allocation slots, 0.6% take-profit, 0.3% stop-loss, 0.4% trailing activation, plus configurable fees and adverse slippage. Fees default to 0.04% per side and slippage to 2 basis points per side; change these to match the assumptions you want to test.

The engine uses a signal from a completed candle and enters at the **next candle open**. If a candle could have crossed both stop-loss and take-profit, it assumes the stop-loss happened first. If price gaps through a stop or target, the fill uses the candle open rather than the more favorable trigger price. The equity curve marks an open position to market at each candle close so maximum drawdown includes unrealized close-to-close losses. It reports win rate, net P&L after estimated costs, profit factor, maximum drawdown, and fees. At least 300 one-minute candles are used as warm-up for the 15-minute trend context.

Backtest results are historical simulations, not predictions or guarantees. They can be distorted by data quality, missing candles, liquidity, spread, and execution assumptions. Review out-of-sample periods and keep all testing virtual; this feature is not connected to real-money trading.

---

## Stark Omega Engine (Experimental / Separate)

`stark_omega_engine.py` is an isolated reflection-memory and virtual-risk research helper. It is not currently wired into Stark Trader's live signal or position-management path. Its reflection success rate describes stored reflection scores only; it is **not** a historical trading win rate and must not be interpreted as evidence of strategy profitability. Its position-sizing helper returns a capped virtual risk budget, not an exchange order quantity.

---

## About Stark Trader

> **Disclaimer:** Stark Trader is a **paper-trading simulator** only. It starts with a virtual balance of `$1,000.00`, fetches public Binance market data (no exchange API keys needed), and does **not** execute real orders.

- **Signals (AI + Technical Fallback):** Evaluates completed 1m candles with RSI(14), EMA(10/20), 5-bar momentum, and volume ratio. The AI also receives 5m/15m/1h EMA trend context plus 15m Wilder ADX and ATR% regime context; incomplete or conflicting timeframes are explicitly marked and the prompt instructs the model to treat confidence as a bounded score, not a probability. The live signal path excludes Binance candles whose close time has not passed. If AI keys are unavailable, rate-limited, or return invalid JSON/confidence, it falls back to the existing rule-based EMA crossover / momentum / RSI strategy (`TECH_FALLBACK`). The deterministic historical backtester continues to evaluate the technical fallback only; it does not claim to reproduce live AI decisions.
- **Exit rules:** Persisted settings control take-profit, stop-loss, and trailing activation (defaults: `+0.6%`, `-0.3%`, and `+0.4%`; trailing closes after a 50% retrace). The daily realized-loss cap blocks **new entries** while the loop continues managing existing open paper positions; the dashboard shows the entry-pause state and the event feed records the warning.
- **Multi-position paper trading:** Scans configured symbols independently and can hold up to four distinct-symbol positions concurrently (configurable to three or four). Each entry reserves an explicit share of available paper capital; notional exposure is margin multiplied by the selected 5x, 10x, or 20x leverage. Realized and unrealized P&L are calculated against each trade's margin and leverage.
- **Persistence:** Closed trades, paper balance, and all **open positions** (including per-trade margin, leverage, entry price, strategy, reason, and peak P&L) are persisted in `stark_memory.db` (ignored by `.gitignore`) and survive restarts. Existing single-position databases are migrated automatically.
- **Settings & scanner:** Validated risk settings, leverage, position limit, and scanner symbol preferences are persisted in SQLite; changes are applied by the running trader without restarting it.
- **Clean terminal output:** Background alerts are queued and displayed cleanly before the next prompt (and viewable via `trade log`) so active typing is never interrupted.


### Out-of-sample walk-forward evaluation (Research Only)

For a more realistic consistency check, use the walk-forward runner to replay non-overlapping test windows. Earlier candles are indicator warm-up only; signals begin inside each test window, entries use the next candle open, and each fold starts with independent virtual capital.

```bash
python3 scripts/walk_forward.py candles.csv --warmup-bars 300 --test-bars 1440 --output walk-forward.json
```

The report includes per-fold results plus aggregate trade statistics, worst/best fold return, maximum fold drawdown, and fees. Fold returns are independent simulations, not a compounded portfolio curve. This evaluator does not optimize parameters, call AI providers, connect accounts, or place orders. It is a research diagnostic—not a profitability guarantee.
