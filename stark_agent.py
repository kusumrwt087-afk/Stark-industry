import json
import re
from collections import deque
from core import ai_brain
from agents import stark_coder, stark_publisher, stark_trader

HELP_TEXT = """
=== STARK AGENT COMMANDS ===
Natural Language (Auto-Router enabled — no prefix needed!):
  Just chat naturally, for example:
    "Write a Python function to sort a list of dicts"    -> Stark Coder
    "Draft a release note for version 1.2"               -> Stark Publisher
    "Start trading ETH" / "Pause the trading bot"        -> Stark Trader
    "What is my trading balance?" / "Show closed trades" -> Stark Trader
    "Check which API keys are working"                   -> Key Health Test
    "How many API keys are loaded?"                      -> Key Status
    "What can Stark Industry do?"                        -> Stark Agent AI

Explicit Commands (bypass Auto-Router for instant dispatch):
  code <task>        -> Ask Stark Coder to write/debug/explain code
  publish <task>     -> Ask Stark Publisher to write README/docs/posts
  trade start [COIN] -> Start Stark Trader (default: BTCUSDT)
  trade stop         -> Pause Stark Trader
  trade status       -> Check live status, unrealized P&L & strategy state
  trade history      -> Show last 5 closed trades
  trade log          -> Show recent trader background events
  keys               -> Show loaded & ready Gemini/OpenRouter key counts
  keys test          -> Probe all API keys live and show exact status/errors
  clear              -> Clear short chat conversation memory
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
    "trader_log",
    "keys",
    "keys_test",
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
- "trader_status": Asking for live trading bot status, active coin, current price, paper balance, open position, strategy state, or current P&L.
- "trader_history": Asking to see past, recent, or closed trades / trade history.
- "trader_log": Asking to see recent trader activity logs or background bot events.
- "keys": Asking how many Gemini or OpenRouter API keys are currently loaded.
- "keys_test": Asking to test, check, verify, or diagnose which API keys are working or failing.
- "chat": Greetings, general questions, chitchat, questions about how Stark Agent works, or anything that does not clearly fit another route.

Respond ONLY with a valid JSON object using this schema:
{"route": "<one of the routes above>", "symbol": "<Binance USDT pair like BTCUSDT or ETHUSDT if trader_start, else null>"}

Rules for "symbol":
- Only set when route is "trader_start".
- Convert coin names to ticker + USDT (e.g. "bitcoin" -> "BTCUSDT", "ethereum" -> "ETHUSDT", "solana" -> "SOLUSDT", "eth" -> "ETHUSDT").
- If no coin is specified for "trader_start", use "BTCUSDT"."""

RATE_LIMIT_MSG = "All AI keys are currently busy/rate-limited. Try again in a moment."
CHAT_HISTORY_MAX_MESSAGES = 12  # 6 user/assistant exchanges
CHAT_HISTORY = deque(maxlen=CHAT_HISTORY_MAX_MESSAGES)


def clear_chat_history():
    CHAT_HISTORY.clear()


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
    if re.search(r"\b(trade|trading)\s+history\b|\b(closed|past|recent|last)\s+trades\b", low):
        return {"route": "trader_history", "symbol": None, "source": "fallback"}
    if re.search(r"\b(trade|trading|bot)\s+(logs?|events?)\b", low):
        return {"route": "trader_log", "symbol": None, "source": "fallback"}
    if re.search(r"\b(trade|trading)\s+status\b|\b(trading\s+)?balance\b|\bopen\s+position\b|\bp&l\b|\bpnl\b", low):
        return {"route": "trader_status", "symbol": None, "source": "fallback"}
    if re.search(r"\b(test|check|verify|diagnose)\b", low) and re.search(r"\b(api\s+)?keys?\b", low):
        return {"route": "keys_test", "symbol": None, "source": "fallback"}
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
    ks = ai_brain.status()
    return (
        f"Loaded Keys -> Gemini: {ks['gemini_keys']} ({ks.get('gemini_ready', ks['gemini_keys'])} ready) | "
        f"OpenRouter: {ks['openrouter_keys']} ({ks.get('openrouter_ready', ks['openrouter_keys'])} ready)\n"
        "Tip: Run 'keys test' to check live API health for every key."
    )


def _format_rate_limit_msg():
    err = ai_brain.last_error()
    if err:
        code = f"HTTP {err['code']}" if err.get("code") else "ERR"
        return (
            f"{RATE_LIMIT_MSG}\n"
            f"Last error: {err.get('provider', 'ai').upper()} ({err.get('model', '?')}) -> "
            f"{code} [{err.get('kind', 'error')}]: {err.get('message', '')}\n"
            "Tip: Run 'keys test' to inspect all loaded keys."
        )
    return RATE_LIMIT_MSG


def _run_chat(user_input):
    reply = ai_brain.ask(
        user_input,
        system_prompt=CHAT_SYSTEM_PROMPT,
        history=list(CHAT_HISTORY),
    )
    if not reply:
        return _format_rate_limit_msg()
    cleaned = reply.strip()
    CHAT_HISTORY.append({"role": "user", "content": user_input})
    CHAT_HISTORY.append({"role": "assistant", "content": cleaned})
    return cleaned


def handle_input(user_input):
    """Process one line of user input and return (should_exit, output_text)."""
    text = user_input.strip()
    if not text:
        return False, ""

    low = text.lower()

    # 1. Explicit legacy & utility commands (bypass Auto-Router)
    if low in ("exit", "quit"):
        return True, "Shutting down Stark Agent. Bye! 👋"
    if low == "help":
        return False, HELP_TEXT
    if low in ("clear", "reset"):
        clear_chat_history()
        return False, "Chat memory cleared."
    if low == "keys":
        return False, _format_keys()
    if low in ("keys test", "keys check", "test keys", "check keys"):
        return False, ai_brain.format_key_test_report()
    if low.startswith("code "):
        return False, "\n[Stark Coder]\n" + stark_coder.run(text[5:].strip())
    if low.startswith("publish "):
        return False, "\n[Stark Publisher]\n" + stark_publisher.run(text[8:].strip())
    if low == "trade start" or low.startswith("trade start "):
        parts = text.split()
        coin = parts[2] if len(parts) > 2 else "BTCUSDT"
        return False, "[Stark Trader]\n" + stark_trader.start(coin)
    if low == "trade stop":
        return False, "[Stark Trader] " + stark_trader.stop()
    if low == "trade status":
        return False, "[Stark Trader]\n" + stark_trader.status()
    if low == "trade history":
        return False, "[Stark Trader]\n" + stark_trader.history()
    if low in ("trade log", "trade events"):
        return False, "[Stark Trader Events]\n" + stark_trader.events()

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
        return False, f"[{tag} -> Stark Trader: start {coin}]\n" + stark_trader.start(coin)
    if route == "trader_stop":
        return False, f"[{tag} -> Stark Trader: stop] " + stark_trader.stop()
    if route == "trader_status":
        return False, f"[{tag} -> Stark Trader: status]\n" + stark_trader.status()
    if route == "trader_history":
        return False, f"[{tag} -> Stark Trader: history]\n" + stark_trader.history()
    if route == "trader_log":
        return False, f"[{tag} -> Stark Trader: events]\n" + stark_trader.events()
    if route == "keys_test":
        return False, f"[{tag} -> Key Health Test]\n" + ai_brain.format_key_test_report()
    if route == "keys":
        return False, f"[{tag} -> Keys]\n" + _format_keys()
    return False, _run_chat(text)


def _flush_trader_alerts():
    alerts = stark_trader.pop_alerts()
    if alerts:
        print("\n--- Stark Trader Alerts ---")
        for alert in alerts:
            print(f"  {alert}")
        print("---------------------------")


def main():
    ks = ai_brain.status()
    print("==========================================")
    print("   🤖 STARK AGENT — STARK INDUSTRY v1.2   ")
    print("==========================================")
    print(f"Keys Loaded -> Gemini: {ks['gemini_keys']} | OpenRouter: {ks['openrouter_keys']}")
    print(f"Gemini Models -> {', '.join(ks['gemini_models'])}")
    print("Auto-Router: ON — chat naturally, or type 'help' for all commands ('keys test' to check key health).")

    while True:
        _flush_trader_alerts()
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
