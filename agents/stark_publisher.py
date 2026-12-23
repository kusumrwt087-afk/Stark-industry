from core import ai_brain

SYSTEM_PROMPT = (
    "You are Stark Publisher, the technical writer and content strategist of Stark Industry. "
    "You craft crisp GitHub READMEs, release notes, commit messages, documentation, and engaging posts."
)

def run(task):
    reply = ai_brain.ask(task, system_prompt=SYSTEM_PROMPT, temperature=0.5)
    return reply.strip() if reply else "Stark Publisher: All AI keys are currently busy or rate-limited."
