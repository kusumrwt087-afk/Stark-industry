# Stark Industry 🤖

Multi-agent AI CLI assistant powered by **Gemini** and **OpenRouter** with automatic multi-key/model fallback and a natural-language **Auto-Router**.

---

## Agents

| Agent | Module | Role |
|---|---|---|
| **Stark Agent** | `stark_agent.py` | Central CLI orchestrator & natural-language Auto-Router |
| **Stark Coder** | `agents/stark_coder.py` | Writing, debugging, refactoring, and explaining code |
| **Stark Publisher** | `agents/stark_publisher.py` | READMEs, docs, release notes, commit messages, and posts |
| **Stark Trader** | `agents/stark_trader.py` | Paper-trading crypto scalping bot using Binance public data + SQLite |

---

## Project Structure

```text
Stark-industry/
├── stark_agent.py          # Interactive CLI entry point + Auto-Router
├── core/
│   ├── __init__.py
│   └── ai_brain.py         # .env loader, Gemini/OpenRouter key pool & fallback
├── agents/
│   ├── __init__.py
│   ├── stark_coder.py      # Software engineering specialist
│   ├── stark_publisher.py  # Documentation & publishing specialist
│   └── stark_trader.py     # Paper crypto trader (SQLite history in stark_memory.db)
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
Create a `.env` file in the repository root (already ignored by `.gitignore`):

```env
# Add one or more Gemini keys (any variable starting with GEMINI_API_KEY or GEMINI_KEY)
GEMINI_API_KEY=your_gemini_key_1
GEMINI_API_KEY_2=your_gemini_key_2

# Optional OpenRouter fallback keys (OPENROUTER_API_KEY* or OPENROUTER_KEY*)
OPENROUTER_API_KEY=your_openrouter_key_1
```

- Values containing `YOUR_` are automatically skipped.
- Fallback order: **Gemini** (`gemini-2.5-flash` → `gemini-2.0-flash` → `gemini-1.5-flash`) across all Gemini keys, then **OpenRouter** free models across all OpenRouter keys.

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
| `Draft a release note for v1.1` | Stark Publisher |
| `Start trading ETH` | Stark Trader (`start ETHUSDT`) |
| `Pause the trading bot` | Stark Trader (`stop`) |
| `What's my current trading balance?` | Stark Trader (`status`) |
| `Show my recent closed trades` | Stark Trader (`history`) |
| `How many API keys are loaded?` | Key status |
| `What can Stark Industry do?` | Stark Agent AI chat |

If all AI keys are temporarily rate-limited or offline, a conservative local fallback still handles clear read-only/safety commands (like pausing trading, checking status/balance, viewing history, and checking key counts).

### Explicit Commands (Classic Prefixes)
All original commands continue to work and **bypass the Auto-Router** for instant dispatch and fewer API calls:

| Command | Description |
|---|---|
| `code <task>` | Send `<task>` directly to Stark Coder |
| `publish <task>` | Send `<task>` directly to Stark Publisher |
| `trade start [COIN]` | Start Stark Trader on `[COIN]` (auto-appends `USDT`, default: `BTCUSDT`) |
| `trade stop` | Pause Stark Trader |
| `trade status` | Show live mode, coin, price, balance, and open position |
| `trade history` | Show the last 5 closed trades from `stark_memory.db` |
| `keys` | Display counts of loaded Gemini and OpenRouter keys |
| `help` | Show available commands and examples |
| `exit` / `quit` | Exit Stark Agent |

---

## About Stark Trader

> **Disclaimer:** Stark Trader is a **paper-trading simulator** only. It starts with a virtual balance of `$1,000.00`, fetches public Binance market data (no exchange API keys needed), and does **not** execute real orders.

- **Signals:** Evaluates 1m RSI(14), 1m EMA(10/20), 15m EMA(20) trend, and volume ratio every 60 seconds using the AI brain; opens `LONG`/`SHORT` only when confidence ≥ 75.
- **Exit rules:** Closes at `+0.6%` take-profit, `-0.3%` stop-loss, or trailing stop (when peak P&L ≥ `0.4%` and drops to ≤ 50% of peak).
- **Persistence:** Closed trades and your paper balance are stored locally in `stark_memory.db` (ignored by `.gitignore`), so your balance persists across restarts.
- **Safety Guard:** Switching to a different coin while a position is open is blocked until the current position closes.
