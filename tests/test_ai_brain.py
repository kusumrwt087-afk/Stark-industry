import json

from core import ai_brain


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return b'{"choices":[{"message":{"content":"OK"}}]}'


def test_openrouter_json_mode_requests_json_object(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)
    result = ai_brain._call_openrouter(
        "unit-test-key", "test/model", "prompt", json_mode=True
    )
    assert result == "OK"
    assert captured["payload"]["response_format"] == {"type": "json_object"}


def test_openrouter_non_json_mode_does_not_force_response_format(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)
    ai_brain._call_openrouter(
        "unit-test-key", "test/model", "prompt", json_mode=False
    )
    assert "response_format" not in captured["payload"]
