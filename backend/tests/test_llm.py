"""LLM gateway tests: fallback when the main model is rate limited. No network calls."""
import litellm
import pytest

import app.llm as llm


def _rate_limit(model: str, wait: str = "9m30s") -> litellm.RateLimitError:
    return litellm.RateLimitError(f"Rate limit reached. Please try again in {wait}.",
                                  llm_provider="groq", model=model)


class Reply:
    def __init__(self, text):
        self.choices = [type("C", (), {"finish_reason": "stop",
                                       "message": type("M", (), {"content": text})()})()]


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    monkeypatch.setattr(llm, "LLM_API_KEY", "key")
    monkeypatch.setattr(llm, "LLM_MODEL", "main")
    monkeypatch.setattr(llm, "LLM_FALLBACK_MODEL", "backup")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def fake_completion(limited: set[str], calls: list[str]):
    def completion(model, **kwargs):
        calls.append(model)
        if model in limited:
            raise _rate_limit(model)
        return Reply(f"answer from {model}")
    return completion


def test_uses_main_model_when_it_works(monkeypatch):
    calls = []
    monkeypatch.setattr(llm.litellm, "completion", fake_completion(set(), calls))
    assert llm.complete("s", [{"role": "user", "content": "q"}]) == "answer from main"
    assert calls == ["main"]


def test_falls_back_when_main_quota_is_used_up(monkeypatch):
    calls = []
    monkeypatch.setattr(llm.litellm, "completion", fake_completion({"main"}, calls))
    assert llm.complete("s", []) == "answer from backup"
    assert calls == ["main", "backup"]  # a 9m30s wait is a daily quota: no pointless waiting


def test_raises_rate_limited_error_when_both_are_limited(monkeypatch):
    monkeypatch.setattr(llm.litellm, "completion", fake_completion({"main", "backup"}, []))
    with pytest.raises(llm.RateLimitedError):
        llm.complete("s", [])


def test_no_fallback_when_disabled(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "LLM_FALLBACK_MODEL", "")
    monkeypatch.setattr(llm.litellm, "completion", fake_completion({"main"}, calls))
    with pytest.raises(llm.RateLimitedError):
        llm.complete("s", [])
    assert calls == ["main"]


def test_other_errors_do_not_trigger_the_fallback(monkeypatch):
    calls = []

    def broken(model, **kwargs):
        calls.append(model)
        raise litellm.BadRequestError("bad", llm_provider="groq", model=model)

    monkeypatch.setattr(llm.litellm, "completion", broken)
    with pytest.raises(llm.LLMError) as e:
        llm.complete("s", [])
    assert not isinstance(e.value, llm.RateLimitedError) and calls == ["main"]
