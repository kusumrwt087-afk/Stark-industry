from core import ai_brain
from agents import stark_coder, stark_publisher, stark_trader

HELP_TEXT = """
=== STARK AGENT COMMANDS ===
  code <task>        -> Ask Stark Coder to write/debug/explain code
  publish <task>     -> Ask Stark Publisher to write README/docs/posts
  trade start <COIN> -> Start Stark Trader (e.g., trade start BTCUSDT)
  trade stop         -> Pause Stark Trader
  trade status       -> Check live trading status & balance
  trade history      -> Show last 5 closed trades
  keys               -> Show loaded Gemini & OpenRouter key counts
  help               -> Show this menu
  exit               -> Quit Stark Agent
  <anything else>    -> Chat directly with Stark Agent AI
"""

def main():
    ks = ai_brain.status()
    print("==========================================")
    print("   🤖 STARK AGENT — STARK INDUSTRY v1.0   ")
    print("==========================================")
    print(f"Keys Loaded -> Gemini: {ks['gemini_keys']} | OpenRouter: {ks['openrouter_keys']}")
    print("Type 'help' to see all agents & commands.")

    while True:
        try:
            user_input = input("\nStark > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nShutting down Stark Agent. Bye! 👋")
            break

        if not user_input:
            continue

        low = user_input.lower()
        if low in ("exit", "quit"):
            print("Shutting down Stark Agent. Bye! 👋")
            break
        elif low == "help":
            print(HELP_TEXT)
        elif low == "keys":
            print(f"Loaded Keys -> {ai_brain.status()}")
        elif low.startswith("code "):
            print("\n[Stark Coder]\n" + stark_coder.run(user_input[5:].strip()))
        elif low.startswith("publish "):
            print("\n[Stark Publisher]\n" + stark_publisher.run(user_input[8:].strip()))
        elif low.startswith("trade start"):
            parts = user_input.split()
            coin = parts[2] if len(parts) > 2 else "BTCUSDT"
            print("[Stark Trader] " + stark_trader.start(coin))
        elif low == "trade stop":
            print("[Stark Trader] " + stark_trader.stop())
        elif low == "trade status":
            print("[Stark Trader] " + stark_trader.status())
        elif low == "trade history":
            print("[Stark Trader]\n" + stark_trader.history())
        else:
            reply = ai_brain.ask(
                user_input,
                system_prompt="You are Stark Agent, the central AI orchestrator of Stark Industry. Answer concisely and helpfully.",
            )
            print(reply.strip() if reply else "All AI keys are currently busy/rate-limited. Try again in a moment.")

if __name__ == "__main__":
    main()
