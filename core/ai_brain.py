import os
import json
import urllib.request
import urllib.error

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ENV_PATH = os.path.join(REPO_ROOT, ".env")

def load_env(path=None):
    env_path = path if path is not None else DEFAULT_ENV_PATH
    if not os.path.exists(env_path):
        return
    with open(env_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_env()

def _collect_keys(prefixes):
    keys = []
    for k, v in os.environ.items():
        if any(k.startswith(p) for p in prefixes) and v and "YOUR_" not in v:
            if v not in keys:
                keys.append(v)
    return keys

GEMINI_KEYS = _collect_keys(["GEMINI_API_KEY", "GEMINI_KEY"])
OPENROUTER_KEYS = _collect_keys(["OPENROUTER_API_KEY", "OPENROUTER_KEY"])

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-1.5-flash",
]

OPENROUTER_MODELS = [
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "deepseek/deepseek-chat-v3-0324:free",
]

def status():
    return {
        "gemini_keys": len(GEMINI_KEYS),
        "openrouter_keys": len(OPENROUTER_KEYS),
    }

def ask(prompt, system_prompt="", temperature=0.3, json_mode=False):
    full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt

    # 1. Try Gemini Keys + Models
    for key in GEMINI_KEYS:
        for model in GEMINI_MODELS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            cfg = {"temperature": temperature}
            if json_mode:
                cfg["responseMimeType"] = "application/json"
            payload = {
                "contents": [{"parts": [{"text": full_prompt}]}],
                "generationConfig": cfg,
            }
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    res = json.loads(resp.read().decode())
                    return res["candidates"][0]["content"]["parts"][0]["text"]
            except Exception:
                continue

    # 2. Fallback to OpenRouter Keys + Models
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    for key in OPENROUTER_KEYS:
        for model in OPENROUTER_MODELS:
            url = "https://openrouter.ai/api/v1/chat/completions"
            payload = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
            }
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {key}",
                        "HTTP-Referer": "https://github.com/stark-industry",
                        "X-Title": "Stark Agent",
                    },
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    res = json.loads(resp.read().decode())
                    return res["choices"][0]["message"]["content"]
            except Exception:
                continue

    return None

def parse_json(text):
    if not text:
        return None
    text = text.strip()
    if "```" in text:
        s, e = text.find("{"), text.rfind("}") + 1
        if s != -1 and e > s:
            text = text[s:e]
    try:
        return json.loads(text)
    except Exception:
        return None
