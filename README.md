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
├── web_server.py           # Lightweight Flask dashboard server (localhost by default; authenticated remote access)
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
- **Python 3.9+** (`stark_agent.py` CLI uses only the Python standard library; `web_server.py` dashboard uses `flask>=3.0.0`)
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

Open **`http://localhost:5000`** in your browser. The dashboard binds to `127.0.0.1` by default and is intentionally local-only.

To expose it on your local network, configure authentication before starting it:

```bash
export DASHBOARD_USERNAME="your-username"
export DASHBOARD_PASSWORD="use-a-long-unique-password"
HOST=0.0.0.0 python3 web_server.py
```

Remote binding without both credentials is refused. Keep the dashboard on trusted networks only. Override the port via the `PORT` environment variable (e.g., `PORT=8080 python3 web_server.py`).

Dashboard views:
- **Command Center** — Live KPI banner (including a fresh cached price while paused), HiDPI equity curve, multi-position monitor with per-trade margin/leverage and individual force-close controls, quick controls, and a multi-coin opportunity radar.
- **Live Terminal** — Binance indicators, a pure-canvas 1m/15m candlestick chart with EMA10/EMA20 overlays and available trade markers, sortable SQLite history, and color-coded `AI` / `TECH_FALLBACK` events.
- **Settings** — SQLite-persisted take-profit, stop-loss, trailing activation, daily loss cap, analysis interval, scanner pairs, 5x/10x/20x leverage, and a 3- or 4-position limit.
- **AI Console** — Interactive chat wired to `core/ai_brain.py` and the Auto-Router with route badges, quick prompt chips, Markdown + copyable code blocks, and Clear Memory.
- **Keys Health** — One-click `ai_brain.test_keys()` probe showing masked keys, active model, latency (`ms`), error category, and fallback chains (raw API keys are **never** exposed to the browser).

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

The runner prints a summary and optionally writes the complete trade list/equity curve to the JSON output. Defaults use a virtual starting balance of $1,000, 5x leverage, four allocation slots, 0.6% take-profit, 0.3% stop-loss, 0.4% trailing activation, and configurable fees/slippage. A single-symbol CSV represents one symbol from the scanner, so allocation slots determine the share of virtual capital assigned to this symbol; the CLI does not simulate the other symbols. Fees default to 0.04% per side and slippage to 2 basis points per side; change these to match the assumptions you want to test.

The engine requires consecutive closed 1-minute candles, uses a signal from a completed candle and enters at the **next candle open**. When price gaps beyond a stop or trailing trigger, it models the fill at the worse candle open. If intrabar ordering is ambiguous, it assumes stop-loss first. Maximum drawdown includes estimated intrabar adverse mark-to-market equity and estimated exit costs. At least 300 one-minute candles are used as warm-up for the 15-minute trend context.

Backtest results are historical simulations, not predictions or guarantees. They can be distorted by data quality, missing candles, liquidity, spread, and execution assumptions. Review out-of-sample periods and keep all testing virtual; this feature is not connected to real-money trading.

---

## About Stark Trader

> **Disclaimer:** Stark Trader is a **paper-trading simulator** only. It starts with a virtual balance of `$1,000.00`, fetches public Binance market data (no exchange API keys needed), and does **not** execute real orders.

- **Signals (AI + Technical Fallback):** Evaluates 1m RSI(14), 1m EMA(10/20), 15m EMA(20) trend, 5-bar momentum, and volume ratio every 60 seconds using the AI brain. If AI keys are unavailable, rate-limited, or return invalid JSON, it seamlessly falls back to a rule-based EMA crossover / momentum / RSI strategy (`TECH_FALLBACK`) so autonomous trading never stalls.
- **Exit rules:** Persisted settings control take-profit, stop-loss, and trailing activation (defaults: `+0.6%`, `-0.3%`, and `+0.4%`; trailing closes after a 50% retrace). The daily realized-loss cap blocks new entries and pauses the trader with an event-feed warning.
- **Multi-position paper trading:** Scans configured symbols independently and can hold up to four distinct-symbol positions concurrently (configurable to three or four). Each entry reserves an explicit share of available paper capital; notional exposure is margin multiplied by the selected 5x, 10x, or 20x leverage. Realized and unrealized P&L are calculated against each trade's margin and leverage.
- **Persistence:** Closed trades, paper balance, and all **open positions** (including per-trade margin, leverage, entry price, strategy, reason, and peak P&L) are persisted in `stark_memory.db` (ignored by `.gitignore`) and survive restarts. Existing single-position databases are migrated automatically.
- **Settings & scanner:** Validated risk settings, leverage, position limit, and scanner symbol preferences are persisted in SQLite; changes are applied by the running trader without restarting it.
- **Clean terminal output:** Background alerts are queued and displayed cleanly before the next prompt (and viewable via `trade log`) so active typing is never interrupted.


## Experimental Omega Helper

`stark_omega_engine.py` is an independent reflection/regime utility. It is not connected to the Stark Trader decision loop and does not change the trading strategy automatically. Its stored scores are reflections, not measured predictive accuracy.
