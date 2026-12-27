import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ENV_PATH = os.path.join(REPO_ROOT, ".env")

DEFAULT_GEMINI_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]

DEFAULT_OPENROUTER_MODELS = [
    "openrouter/free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
]

# Cooldown windows (seconds)
COOLDOWN_RATE_LIMIT = 60
COOLDOWN_INVALID_KEY = 300
COOLDOWN_MODEL_404 = 600
COOLDOWN_TRANSIENT = 20

_lock = threading.Lock()
_key_cooldowns = {}    # (provider, key) -> epoch timestamp
_model_cooldowns = {}  # (provider, key, model) -> epoch timestamp
_rr_index = {"gemini": 0, "openrouter": 0}
_last_error = None
_last_meta = {"provider": None, "model": None}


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


def _collect_key_entries(prefixes):
    entries = []
    seen = set()
    for k in sorted(os.environ.keys()):
        if any(k.startswith(p) for p in prefixes):
            v = os.environ[k].strip()
            if v and "YOUR_" not in v and v not in seen:
                seen.add(v)
                entries.append((k, v))
    return entries


def _parse_model_list(env_var, defaults):
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return list(defaults)
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models if models else list(defaults)


GEMINI_KEY_ENTRIES = _collect_key_entries(["GEMINI_API_KEY", "GEMINI_KEY"])
OPENROUTER_KEY_ENTRIES = _collect_key_entries(["OPENROUTER_API_KEY", "OPENROUTER_KEY"])

GEMINI_KEYS = [v for _, v in GEMINI_KEY_ENTRIES]
OPENROUTER_KEYS = [v for _, v in OPENROUTER_KEY_ENTRIES]

GEMINI_MODELS = _parse_model_list("GEMINI_MODELS", DEFAULT_GEMINI_MODELS)
OPENROUTER_MODELS = _parse_model_list("OPENROUTER_MODELS", DEFAULT_OPENROUTER_MODELS)


def _mask_key(key):
    """Never reveal key fragments in logs, API responses, or the dashboard."""
    return "********" if key else ""


def _redact_secret_text(value):
    """Remove any configured secret value from provider diagnostics."""
    message = str(value or "")
    secrets = set(GEMINI_KEYS + OPENROUTER_KEYS)
    for secret in sorted((item for item in secrets if item), key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    # Also remove generic bearer-token values if a provider echoes request details.
    message = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", message)
    message = re.sub(
        r"(?i)(authorization\s*:\s*)[^,;]+",
        r"\1[REDACTED]",
        message,
    )
    return " ".join(message.split())[:220]


def _parse_retry_after(headers):
    if not headers:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        val = float(raw.strip())
        return max(5.0, min(300.0, val))
    except Exception:
        return None


def _classify_error(exc):
    """Classify HTTP/network errors into structured diagnostics without leaking keys."""
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        retry_after = _parse_retry_after(exc.headers)
        raw_body = ""
        try:
            raw_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            raw_body = ""

        message = str(exc.reason or f"HTTP {code}")
        error_status = ""
        reasons = []
        if raw_body:
            try:
                data = json.loads(raw_body)
                err_obj = data.get("error", {})
                if isinstance(err_obj, dict):
                    message = str(err_obj.get("message") or message)
                    error_status = str(err_obj.get("status") or "")
                    for detail in err_obj.get("details", []) or []:
                        if isinstance(detail, dict) and detail.get("reason"):
                            reasons.append(str(detail["reason"]))
                elif isinstance(err_obj, str):
                    message = err_obj
            except Exception:
                message = raw_body.strip()[:200] or message

        low_msg = f"{message} {error_status} {' '.join(reasons)}".lower()
        if code in (401, 403) or (
            code == 400
            and any(
                tok in low_msg
                for tok in (
                    "api_key_invalid",
                    "api key not valid",
                    "invalid api key",
                    "invalid_api_key",
                    "unauthenticated",
                    "permission_denied",
                )
            )
        ):
            kind = "invalid_key"
        elif code == 429:
            kind = "rate_limit"
        elif code == 404:
            kind = "model_not_found"
        elif code == 400:
            kind = "bad_request"
        elif code >= 500:
            kind = "server_error"
        else:
            kind = "http_error"

        return {
            "code": code,
            "kind": kind,
            "message": _redact_secret_text(message),
            "retry_after": retry_after,
        }

    return {
        "code": None,
        "kind": "network_error",
        "message": _redact_secret_text(exc) or type(exc).__name__,
        "retry_after": None,
    }


def _apply_cooldown(provider, key, model, err):
    now = time.time()
    kind = err["kind"]
    with _lock:
        if kind == "invalid_key":
            _key_cooldowns[(provider, key)] = now + COOLDOWN_INVALID_KEY
        elif kind == "rate_limit":
            wait = err.get("retry_after") or COOLDOWN_RATE_LIMIT
            _model_cooldowns[(provider, key, model)] = now + wait
        elif kind == "model_not_found":
            _model_cooldowns[(provider, key, model)] = now + COOLDOWN_MODEL_404
        elif kind in ("server_error", "network_error"):
            _model_cooldowns[(provider, key, model)] = now + COOLDOWN_TRANSIENT


def _is_key_cooling(provider, key, now):
    with _lock:
        return _key_cooldowns.get((provider, key), 0) > now


def _is_model_cooling(provider, key, model, now):
    with _lock:
        return _model_cooldowns.get((provider, key, model), 0) > now


def _rotated_keys(provider, keys):
    if not keys:
        return []
    with _lock:
        start = _rr_index.get(provider, 0) % len(keys)
        _rr_index[provider] = (start + 1) % len(keys)
    return keys[start:] + keys[:start]


def reset_cooldowns():
    """Clear all temporary key/model cooldowns."""
    with _lock:
        _key_cooldowns.clear()
        _model_cooldowns.clear()


def _extract_gemini_text(data):
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    chunks = [
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    text = "".join(chunks).strip()
    return text or None


def _build_gemini_contents(prompt, history=None):
    contents = []
    if history:
        for msg in history:
            role = str(msg.get("role", "")).lower()
            text = str(msg.get("content", "")).strip()
            if not text:
                continue
            gem_role = "model" if role in ("assistant", "model") else "user"
            contents.append({"role": gem_role, "parts": [{"text": text}]})
    # Ensure final turn is always user (required by Gemini 3.5+ models)
    contents.append({"role": "user", "parts": [{"text": prompt}]})
    return contents


def _build_openrouter_messages(prompt, system_prompt="", history=None):
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    if history:
        for msg in history:
            role = str(msg.get("role", "")).lower()
            text = str(msg.get("content", "")).strip()
            if not text:
                continue
            or_role = "assistant" if role in ("assistant", "model") else "user"
            messages.append({"role": or_role, "content": text})
    messages.append({"role": "user", "content": prompt})
    return messages


def _call_gemini(key, model, prompt, system_prompt="", json_mode=False, history=None, timeout=20):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": _build_gemini_contents(prompt, history=history),
    }
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
    if json_mode:
        # Omit deprecated temperature/top_p/top_k for Gemini 3.5+ compatibility
        payload["generationConfig"] = {"responseMimeType": "application/json"}

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        return _extract_gemini_text(res)


def _call_openrouter(key, model, prompt, system_prompt="", temperature=0.3, history=None, timeout=25):
    url = "https://openrouter.ai/api/v1/chat/completions"
    payload = {
        "model": model,
        "messages": _build_openrouter_messages(prompt, system_prompt=system_prompt, history=history),
        "temperature": temperature,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "HTTP-Referer": "https://github.com/kusumrwt087-afk/Stark-industry",
            "X-Title": "Stark Agent",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        choices = res.get("choices") or []
        if not choices:
            return None
        content = choices[0].get("message", {}).get("content")
        return content.strip() if isinstance(content, str) and content.strip() else None


def _ready_key_count(provider, keys, models):
    now = time.time()
    count = 0
    for key in keys:
        if _is_key_cooling(provider, key, now):
            continue
        if any(not _is_model_cooling(provider, key, m, now) for m in models):
            count += 1
    return count


def status():
    with _lock:
        last_err = dict(_last_error) if _last_error else None
        meta = dict(_last_meta)
    return {
        "gemini_keys": len(GEMINI_KEYS),
        "openrouter_keys": len(OPENROUTER_KEYS),
        "gemini_ready": _ready_key_count("gemini", GEMINI_KEYS, GEMINI_MODELS),
        "openrouter_ready": _ready_key_count("openrouter", OPENROUTER_KEYS, OPENROUTER_MODELS),
        "gemini_models": list(GEMINI_MODELS),
        "openrouter_models": list(OPENROUTER_MODELS),
        "last_provider": meta["provider"],
        "last_model": meta["model"],
        "last_error": last_err,
    }


def last_error():
    with _lock:
        return dict(_last_error) if _last_error else None


def ask(prompt, system_prompt="", temperature=0.3, json_mode=False, history=None):
    global _last_error, _last_meta
    now = time.time()
    recorded_err = None

    # 1. Try Gemini keys (round-robin) + active models with cooldown handling
    for key in _rotated_keys("gemini", GEMINI_KEYS):
        if _is_key_cooling("gemini", key, now):
            continue
        for model in GEMINI_MODELS:
            if _is_model_cooling("gemini", key, model, now):
                continue
            try:
                text = _call_gemini(
                    key,
                    model,
                    prompt,
                    system_prompt=system_prompt,
                    json_mode=json_mode,
                    history=history,
                )
                if text:
                    with _lock:
                        _last_error = None
                        _last_meta = {"provider": "gemini", "model": model}
                    return text
            except Exception as exc:
                err = _classify_error(exc)
                _apply_cooldown("gemini", key, model, err)
                recorded_err = {"provider": "gemini", "model": model, **err}
                if err["kind"] == "invalid_key":
                    break

    # 2. Fallback to OpenRouter keys (round-robin) + free models
    for key in _rotated_keys("openrouter", OPENROUTER_KEYS):
        if _is_key_cooling("openrouter", key, now):
            continue
        for model in OPENROUTER_MODELS:
            if _is_model_cooling("openrouter", key, model, now):
                continue
            try:
                text = _call_openrouter(
                    key,
                    model,
                    prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    history=history,
                )
                if text:
                    with _lock:
                        _last_error = None
                        _last_meta = {"provider": "openrouter", "model": model}
                    return text
            except Exception as exc:
                err = _classify_error(exc)
                _apply_cooldown("openrouter", key, model, err)
                recorded_err = {"provider": "openrouter", "model": model, **err}
                if err["kind"] == "invalid_key":
                    break

    if recorded_err:
        with _lock:
            _last_error = recorded_err
    return None


def test_keys(timeout=15):
    """Probe every loaded Gemini and OpenRouter key and report exact health/error info."""
    results = []
    probe_prompt = "Reply with OK only."

    for label, key in GEMINI_KEY_ENTRIES:
        last_err = None
        ok_model = None
        t0 = time.perf_counter()
        for model in GEMINI_MODELS:
            try:
                text = _call_gemini(key, model, probe_prompt, timeout=timeout)
                if text:
                    ok_model = model
                    break
                last_err = {"code": 200, "kind": "empty_response", "message": "Empty response"}
            except Exception as exc:
                err = _classify_error(exc)
                _apply_cooldown("gemini", key, model, err)
                last_err = err
                if err["kind"] == "invalid_key":
                    break
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

        if ok_model:
            results.append({
                "provider": "gemini",
                "label": label,
                "masked_key": _mask_key(key),
                "ok": True,
                "model": ok_model,
                "status_code": 200,
                "error_kind": None,
                "message": "Working",
                "latency_ms": latency_ms,
            })
        else:
            err = last_err or {"code": None, "kind": "unknown", "message": "No models configured"}
            results.append({
                "provider": "gemini",
                "label": label,
                "masked_key": _mask_key(key),
                "ok": False,
                "model": None,
                "status_code": err.get("code"),
                "error_kind": err.get("kind"),
                "message": err.get("message", ""),
                "latency_ms": latency_ms,
            })

    for label, key in OPENROUTER_KEY_ENTRIES:
        last_err = None
        ok_model = None
        t0 = time.perf_counter()
        for model in OPENROUTER_MODELS:
            try:
                text = _call_openrouter(key, model, probe_prompt, temperature=0.0, timeout=timeout)
                if text:
                    ok_model = model
                    break
                last_err = {"code": 200, "kind": "empty_response", "message": "Empty response"}
            except Exception as exc:
                err = _classify_error(exc)
                _apply_cooldown("openrouter", key, model, err)
                last_err = err
                if err["kind"] == "invalid_key":
                    break
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

        if ok_model:
            results.append({
                "provider": "openrouter",
                "label": label,
                "masked_key": _mask_key(key),
                "ok": True,
                "model": ok_model,
                "status_code": 200,
                "error_kind": None,
                "message": "Working",
                "latency_ms": latency_ms,
            })
        else:
            err = last_err or {"code": None, "kind": "unknown", "message": "No models configured"}
            results.append({
                "provider": "openrouter",
                "label": label,
                "masked_key": _mask_key(key),
                "ok": False,
                "model": None,
                "status_code": err.get("code"),
                "error_kind": err.get("kind"),
                "message": err.get("message", ""),
                "latency_ms": latency_ms,
            })

    return results


def format_key_test_report(results=None):
    """Return a concise human-readable diagnostic report for all loaded keys."""
    if results is None:
        results = test_keys()
    if not results:
        return (
            "No API keys loaded. Add GEMINI_API_KEY and/or OPENROUTER_API_KEY to .env "
            f"(expected at {DEFAULT_ENV_PATH})."
        )

    lines = ["=== API KEY HEALTH CHECK ==="]
    ok_count = 0
    for r in results:
        provider = r["provider"].upper()
        if r["ok"]:
            ok_count += 1
            lines.append(
                f"  [OK]   {provider:10s} | {r['label']} ({r['masked_key']}) -> {r['model']}"
            )
        else:
            code = f"HTTP {r['status_code']}" if r["status_code"] else "ERR"
            kind = r["error_kind"] or "error"
            msg = r["message"]
            lines.append(
                f"  [FAIL] {provider:10s} | {r['label']} ({r['masked_key']}) -> {code} ({kind}): {msg}"
            )
    lines.append(f"Summary: {ok_count}/{len(results)} key(s) working.")
    return "\n".join(lines)


def parse_json(text):
    if not text:
        return None
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    start, end = text.find("{"), text.rfind("}") + 1
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end])
        except Exception:
            return None
    return None
