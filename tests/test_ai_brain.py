import io
import json
import urllib.error

from core import ai_brain


def test_mask_key_never_reveals_prefix_or_suffix():
    assert ai_brain._mask_key("AIzaSyExampleSecret123456") == "********"
    assert ai_brain._mask_key("short") == "********"
    assert ai_brain._mask_key("") == ""


def test_provider_error_diagnostics_redact_configured_secrets(monkeypatch):
    secret = "test-secret-token-123456789"
    monkeypatch.setattr(ai_brain, "GEMINI_KEYS", [secret])
    body = json.dumps({
        "error": {"message": f"Authentication failed for {secret}"}
    }).encode()
    error = urllib.error.HTTPError(
        "https://provider.invalid", 400, "Bad Request", {}, io.BytesIO(body)
    )

    result = ai_brain._classify_error(error)

    assert secret not in result["message"]
    assert "[REDACTED]" in result["message"]


def test_provider_error_diagnostics_redact_bearer_tokens():
    result = ai_brain._classify_error(
        RuntimeError("request failed with Authorization: Bearer abcdefghijklmnop")
    )

    assert "abcdefghijklmnop" not in result["message"]
    assert "[REDACTED]" in result["message"]
