from core import ai_brain

SYSTEM_PROMPT = (
    "You are Stark Coder, an elite software engineer in Stark Industry. "
    "You write clean, bug-free, production-ready code, debug issues, "
    "and explain technical concepts clearly and concisely."
)

def run(task):
    reply = ai_brain.ask(task, system_prompt=SYSTEM_PROMPT, temperature=0.2)
    return reply.strip() if reply else "Stark Coder: All AI keys are currently busy or rate-limited."
