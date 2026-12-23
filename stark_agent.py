import json
import re
from core import ai_brain
from agents import stark_coder, stark_publisher, stark_trader

HELP_TEXT = """
=== STARK AGENT COMMANDS ===
Natural Language (Auto-Router enabled — no prefix needed!):
  Just chat naturally, for example:
    "Write a Python function to sort a list of dicts"   -> Stark Coder
    "Draft a release note for version 1.1"              -> Stark Publisher
    "Start trading ETH" / "Pause the trading bot"       -> Stark Trader
    "What is my trading balance?" / "Show closed trades"-> Stark Trader
    "How many API keys are loaded?"                     -> Key Status
    "What can Stark Industry do?"                       -> Stark Agent AI

Explicit Commands (bypass Auto-Router for instant dispatch):
  code <task>        -> Ask Stark Coder to write/debug/explain code
  publish <task>     -> Ask Stark Publisher to write README/docs/posts
  trade start [COIN] -> Start Stark Trader (default: BTCUSDT)
  trade stop         -> Pause Stark Trader
  trade status       -> Check live trading status & balance
  trade history      -> Show last 5 closed trades
  keys               -> Show loaded Gemini & OpenRouter key counts
  help               -> Show this menu
  exit               -> Quit Stark Agent
"""

VALID_ROUTES = (
    "coder",
    "publisher",
    "trader_start",
    "trader_stop",
    "trader_status",
    "trader_history",
    "keys",
    "chat",
)

CHAT_SYSTEM_PROMPT = (
    "You are Stark Agent, the central AI orchestrator of Stark Industry. "
    "Answer concisely and helpfully."
)

ROUTER_SYSTEM_PROMPT = """You are the Auto-Router for Stark Agent (Stark Industry).
Classify the user's message into exactly one route so the right specialist agent handles it.

Routes:
- "coder": Writing, debugging, fixing, refactoring, reviewing, or explaining code, scripts, SQL, regex, APIs, CLI commands, errors, or technical implementation tasks.
- "publisher": Writing or editing READMEs, documentation, release notes, changelogs, commit messages, PR descriptions, blog/social posts, announcements, or polished prose.
- "trader_start": Explicit request to START, launch, begin, resume, or run the crypto trading bot right now (optionally on a coin). Do NOT choose this for hypothetical questions or explanations.
- "trader_stop": Explicit request to STOP, pause, or halt the crypto trading bot right now. Do NOT choose this for hypothetical questions or explanations.
- "trader_status": Asking for live trading bot status, active coin, current price, paper balance, open position, or current P&L.
- "trader_history": Asking to see past, recent, or closed trades / trade log.
- "keys": Asking how many Gemini or OpenRouter API keys are currently loaded.
- "chat": Greetings, general questions, chitchat, questions about how Stark Agent works, or anything that does not clearly fit another route.

Respond ONLY with a valid JSON object using this schema:
{"route": "<one of the routes above>", "symbol": "<Binance USDT pair like BTCUSDT or ETHUSDT if trader_start, else null>"}

Rules for "symbol":
- Only set when route is "trader_start".
- Convert coin names to ticker + USDT (e.g. "bitcoin" -> "BTCUSDT", "ethereum" -> "ETHUSDT", "solana" -> "SOLUSDT", "eth" -> "ETHUSDT").
- If no coin is specified for "trader_start", use "BTCUSDT"."""

RATE_LIMIT_MSG = "All AI keys are currently busy/rate-limited. Try again in a moment."


def _sanitize_symbol(symbol):
    if not isinstance(symbol, str):
        return "BTCUSDT"
    cleaned = re.sub(r"[^A-Za-z0-9]", "", symbol).upper()
    if not cleaned:
        return "BTCUSDT"
    if not cleaned.endswith("USDT"):
        cleaned += "USDT"
    return cleaned


def _extract_json(text):
    parsed = ai_brain.parse_json(text)
    if isinstance(parsed, dict):
        return parsed
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}") + 1
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start:end])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
    return None


def _fallback_route(user_input):
    """Conservative offline/rate-limit fallback for safe local commands."""
    low = user_input.lower().strip()
    is_howto = low.startswith(("how ", "what is ", "why ", "when ", "explain "))

    if not is_howto and re.search(r"\b(stop|pause|halt)\b", low) and re.search(r"\b(trad\w*|bot)\b", low):
        if not re.search(r"\b(don't|do not|never|avoid)\b", low):
            return {"route": "trader_stop", "symbol": None, "source": "fallback"}
    if re.search(r"\b(trade|trading)\s+(history|logs?)\b|\b(closed|past|recent|last)\s+trades\b", low):
        return {"route": "trader_history", "symbol": None, "source": "fallback"}
    if re.search(r"\b(trade|trading)\s+status\b|\b(trading\s+)?balance\b|\bopen\s+position\b|\bp&l\b|\bpnl\b", low):
        return {"route": "trader_status", "symbol": None, "source": "fallback"}
    if re.search(r"\b(api\s+)?keys?\s+(count|status|loaded)\b|\bhow\s+many\s+(api\s+)?keys\b", low):
        return {"route": "keys", "symbol": None, "source": "fallback"}
    return {"route": "chat", "symbol": None, "source": "fallback"}


def route_intent(user_input):
    """Classify a natural-language message into a Stark Agent route."""
    raw = ai_brain.ask(
        user_input,
        system_prompt=ROUTER_SYSTEM_PROMPT,
        temperature=0.0,
        json_mode=True,
    )
    decision = _extract_json(raw)
    if decision:
        route = str(decision.get("route", "")).strip().lower()
        if route in VALID_ROUTES:
            symbol = _sanitize_symbol(decision.get("symbol")) if route == "trader_start" else None
            return {"route": route, "symbol": symbol, "source": "ai"}
    return _fallback_route(user_input)


def _format_keys():
    return f"Loaded Keys -> {ai_brain.status()}"


def _run_chat(user_input):
    reply = ai_brain.ask(user_input, system_prompt=CHAT_SYSTEM_PROMPT)
    return reply.strip() if reply else RATE_LIMIT_MSG


def handle_input(user_input):
    """Process one line of user input and return (should_exit, output_text)."""
    text = user_input.strip()
    if not text:
        return False, ""

    low = text.lower()

    # 1. Explicit legacy commands (exact/prefix match, zero router overhead)
    if low in ("exit", "quit"):
        return True, "Shutting down Stark Agent. Bye! 👋"
    if low == "help":
        return False, HELP_TEXT
    if low == "keys":
        return False, _format_keys()
    if low.startswith("code "):
        return False, "\n[Stark Coder]\n" + stark_coder.run(text[5:].strip())
    if low.startswith("publish "):
        return False, "\n[Stark Publisher]\n" + stark_publisher.run(text[8:].strip())
    if low == "trade start" or low.startswith("trade start "):
        parts = text.split()
        coin = parts[2] if len(parts) > 2 else "BTCUSDT"
        return False, "[Stark Trader] " + stark_trader.start(coin)
    if low == "trade stop":
        return False, "[Stark Trader] " + stark_trader.stop()
    if low == "trade status":
        return False, "[Stark Trader] " + stark_trader.status()
    if low == "trade history":
        return False, "[Stark Trader]\n" + stark_trader.history()

    # 2. Natural-language Auto-Router
    intent = route_intent(text)
    route = intent["route"]
    tag = "Auto-Router" if intent["source"] == "ai" else "Auto-Router (fallback)"

    if route == "coder":
        return False, f"\n[{tag} -> Stark Coder]\n" + stark_coder.run(text)
    if route == "publisher":
        return False, f"\n[{tag} -> Stark Publisher]\n" + stark_publisher.run(text)
    if route == "trader_start":
        coin = intent["symbol"] or "BTCUSDT"
        return False, f"[{tag} -> Stark Trader: start {coin}] " + stark_trader.start(coin)
    if route == "trader_stop":
        return False, f"[{tag} -> Stark Trader: stop] " + stark_trader.stop()
    if route == "trader_status":
        return False, f"[{tag} -> Stark Trader: status] " + stark_trader.status()
    if route == "trader_history":
        return False, f"[{tag} -> Stark Trader: history]\n" + stark_trader.history()
    if route == "keys":
        return False, f"[{tag} -> Keys] " + _format_keys()
    return False, _run_chat(text)


def main():
    ks = ai_brain.status()
    print("==========================================")
    print("   🤖 STARK AGENT — STARK INDUSTRY v1.1   ")
    print("==========================================")
    print(f"Keys Loaded -> Gemini: {ks['gemini_keys']} | OpenRouter: {ks['openrouter_keys']}")
    print("Auto-Router: ON — chat naturally, or type 'help' for all commands.")

    while True:
        try:
            user_input = input("\nStark > ")
        except (KeyboardInterrupt, EOFError):
            print("\nShutting down Stark Agent. Bye! 👋")
            break

        should_exit, output = handle_input(user_input)
        if output:
            print(output)
        if should_exit:
            break


if __name__ == "__main__":
    main()
