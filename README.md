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
├── core/
│   ├── __init__.py
│   └── ai_brain.py         # Repo-root .env loader, active models, cooldown rotation & key diagnostics
├── agents/
│   ├── __init__.py
│   ├── stark_coder.py      # Software engineering specialist
│   ├── stark_publisher.py  # Documentation & publishing specialist
│   └── stark_trader.py     # Paper crypto trader (AI + EMA/RSI fallback, full SQLite persistence)
├── requirements.txt        # Stdlib-only note (no external packages required)
├── .gitignore              # Ignores .env, *.db, __pycache__/, *.pyc
└── README.md
```

---

## Setup

### Prerequisites
- **Python 3.8+** (no third-party packages required — built purely on the Python standard library)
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

## About Stark Trader

> **Disclaimer:** Stark Trader is a **paper-trading simulator** only. It starts with a virtual balance of `$1,000.00`, fetches public Binance market data (no exchange API keys needed), and does **not** execute real orders.

- **Signals (AI + Technical Fallback):** Evaluates 1m RSI(14), 1m EMA(10/20), 15m EMA(20) trend, 5-bar momentum, and volume ratio every 60 seconds using the AI brain. If AI keys are unavailable, rate-limited, or return invalid JSON, it seamlessly falls back to a rule-based EMA crossover / momentum / RSI strategy (`TECH_FALLBACK`) so autonomous trading never stalls.
- **Exit rules:** Closes at `+0.6%` take-profit (`TP`), `-0.3%` stop-loss (`SL`), or trailing stop (`TRAIL`: when peak P&L ≥ `0.4%` and drops to ≤ 50% of peak).
- **Persistence:** Closed trades, paper balance, and **open positions** (including entry price, strategy, reason, and peak P&L) are persisted atomically in `stark_memory.db` (ignored by `.gitignore`) so everything survives restarts.
- **Clean terminal output:** Background alerts are queued and displayed cleanly before the next prompt (and viewable via `trade log`) so active typing is never interrupted.
- **Safety Guard:** Switching to a different coin while a position is open is blocked until the current position closes.
