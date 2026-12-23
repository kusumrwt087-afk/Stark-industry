import os
import json
import urllib.request
import urllib.error
from pathlib import Path

DEFAULT_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"

def load_env(env_path=None):
    path = Path(env_path) if env_path else DEFAULT_ENV_PATH
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ[k.strip()] = v.strip().strip("'\"")

load_env()

def get_keys():
    load_env()
    gemini_keys = []
    openrouter_keys = []
    
    for k, v in os.environ.items():
        if "GEMINI" in k.upper() and v and len(v) > 10:
            if v not in gemini_keys:
                gemini_keys.append(v)
        elif "OPENROUTER" in k.upper() and v and len(v) > 10:
            if v not in openrouter_keys:
                openrouter_keys.append(v)
                
    return gemini_keys, openrouter_keys

def status():
    g, o = get_keys()
    return {"gemini_keys": len(g), "openrouter_keys": len(o)}

def ask_gemini(api_key, prompt, system_prompt="", temperature=0.7):
    # Updated to v1beta and gemini-2.5-flash for modern stability
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    contents = []
    if system_prompt:
        contents.append({"role": "user", "parts": [{"text": f"System Instruction:\n{system_prompt}"}]})
        contents.append({"role": "model", "parts": [{"text": "Understood."}]})
    contents.append({"role": "user", "parts": [{"text": prompt}]})
    
    payload = {
        "contents": contents,
        "generationConfig": {"temperature": temperature}
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res_json = json.loads(resp.read().decode("utf-8"))
            candidates = res_json.get("candidates", [])
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "")
    except urllib.error.HTTPError as e:
        print(f"[Debug] Gemini HTTPError {e.code}: {e.reason}")
    except Exception as e:
        print(f"[Debug] Gemini error: {e}")
    return None

def ask_openrouter(api_key, prompt, system_prompt="", temperature=0.7, json_mode=False):
    url = "https://openrouter.ai/api/v1/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    
    payload = {
        "model": "deepseek/deepseek-chat",
        "messages": messages,
        "temperature": temperature
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
        
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, 
        data=data, 
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": "https://github.com/kusumrwt087-afk/Stark-industry",
            "X-Title": "Stark Industry"
        }, 
        method="POST"
    )
    
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res_json = json.loads(resp.read().decode("utf-8"))
            choices = res_json.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "")
    except urllib.error.HTTPError as e:
        print(f"[Debug] OpenRouter HTTPError {e.code}: {e.reason}")
    except Exception as e:
        print(f"[Debug] OpenRouter error: {e}")
    return None

def ask(prompt, system_prompt="", temperature=0.7, json_mode=False):
    gemini_keys, openrouter_keys = get_keys()
    
    for key in gemini_keys:
        res = ask_gemini(key, prompt, system_prompt, temperature)
        if res:
            return res
            
    for key in openrouter_keys:
        res = ask_openrouter(key, prompt, system_prompt, temperature, json_mode)
        if res:
            return res
            
    return None

def parse_json(text):
    if not text:
        return {}
    cleaned = text.strip()
    if "```json" in cleaned:
        try:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        except Exception:
            pass
    elif "```" in cleaned:
        try:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()
        except Exception:
            pass
    try:
        return json.loads(cleaned)
    except Exception:
        return {}
