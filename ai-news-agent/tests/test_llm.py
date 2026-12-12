"""LLM summary providers, with a fake network (no real API calls, no keys)."""
import dataclasses
import json
from types import SimpleNamespace

import httpx
import pytest

from ainews.config import load_settings
from ainews.models import Article
from ainews.summarizer import LLM_SYSTEM, Summarizer

ART = Article(id=1, url="https://e.com/a", title="OpenAI ships a model", source_id="s", source_name="Src",
              kind="news", region="us", score=1,
              text="OpenAI released a new model today. It is faster and cheaper than the last one. More text.")


def _settings(provider, model="", keys=None, base_url=""):
    return dataclasses.replace(load_settings(), llm_provider=provider, llm_model=model,
                               llm_api_keys=keys or {}, llm_base_url=base_url)


def _transport(captured, status=200, content="A short summary.", finish="stop"):
    def handler(request: httpx.Request):
        captured.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "API key not valid"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}]})
    return httpx.MockTransport(handler)


def test_gemini_request_shape_and_answer():
    seen = []
    sm = Summarizer(_settings("gemini", keys={"gemini": "k-123"}), transport=_transport(seen))
    assert sm.use_llm and sm.describe() == "gemini / gemini-3.5-flash-lite"
    assert sm.summarize(ART) == "A short summary."
    req = seen[0]
    assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert req.headers["Authorization"] == "Bearer k-123"
    body = json.loads(req.content)
    assert body["model"] == "gemini-3.5-flash-lite" and body["reasoning_effort"] == "low"
    assert body["messages"][0] == {"role": "system", "content": LLM_SYSTEM}
    assert "<article>" in body["messages"][1]["content"]            # article text sent as data
    assert "k-123" not in str(req.url) and "k-123" not in req.content.decode()


def test_provider_error_falls_back_to_free_summary():
    seen = []
    sm = Summarizer(_settings("gemini", keys={"gemini": "bad"}), transport=_transport(seen, status=400))
    out = sm.summarize(ART)
    assert out.startswith("OpenAI released a new model today.")    # extractive fallback
    with pytest.raises(Exception, match="HTTP 400"):
        sm.llm_summary(ART)                                         # check-llm shows the real error
    assert len(seen) == 2                                           # one call each: a bad key is not retried


def test_rate_limit_is_retried_once():
    seen = []
    sm = Summarizer(_settings("gemini", keys={"gemini": "k"}), transport=_transport(seen, status=429))
    sm._openai_compatible.retry.wait = lambda *a, **k: 0             # don't sleep in tests
    assert sm.summarize(ART).startswith("OpenAI released")
    assert len(seen) == 2


def test_empty_answer_falls_back():
    sm = Summarizer(_settings("gemini", keys={"gemini": "k"}), transport=_transport([], content="", finish="length"))
    assert sm.summarize(ART).startswith("OpenAI released")


def test_ollama_needs_no_key_and_uses_custom_address():
    seen = []
    sm = Summarizer(_settings("ollama", model="llama3.2", base_url="http://gpu-box:11434/v1/"),
                    transport=_transport(seen))
    assert sm.summarize(ART) == "A short summary."
    assert str(seen[0].url) == "http://gpu-box:11434/v1/chat/completions"
    assert "Authorization" not in seen[0].headers
    assert "reasoning_effort" not in json.loads(seen[0].content)    # Gemini-only field


@pytest.mark.parametrize("provider,model,keys", [
    ("none", "", {}),
    ("gemini", "", {}),                                   # key missing
    ("gemini", "claude-haiku-5-5", {"gemini": "k"}),      # old LLM_MODEL left in .env
    ("anthropic", "gemini-3.5-flash-lite", {"anthropic": "k"}),
    ("groq", "", {"groq": "k"}),                          # no default model
    ("mystery", "", {}),
])
def test_bad_config_uses_free_summaries(provider, model, keys):
    sm = Summarizer(_settings(provider, model, keys))
    assert not sm.use_llm
    assert sm.summarize(ART).startswith("OpenAI released")


def test_claude_uses_sdk_with_low_effort():
    calls = []

    class FakeMessages:
        def create(self, **kw):
            calls.append(kw)
            return SimpleNamespace(stop_reason="end_turn",
                                   usage=SimpleNamespace(input_tokens=50, output_tokens=9),
                                   content=[SimpleNamespace(type="thinking", thinking=""),
                                            SimpleNamespace(type="text", text="Claude summary.")])

    sm = Summarizer(_settings("anthropic", keys={"anthropic": "k"}))
    assert sm.describe() == "anthropic / claude-haiku-5-5"
    sm._anthropic = SimpleNamespace(messages=FakeMessages())
    assert sm.summarize(ART) == "Claude summary."
    assert calls[0]["output_config"] == {"effort": "low"} and calls[0]["max_tokens"] >= 1024
    assert calls[0]["system"] == LLM_SYSTEM


def test_claude_refusal_falls_back():
    class FakeMessages:
        def create(self, **kw):
            return SimpleNamespace(stop_reason="refusal", content=[])

    sm = Summarizer(_settings("anthropic", keys={"anthropic": "k"}))
    sm._anthropic = SimpleNamespace(messages=FakeMessages())
    assert sm.summarize(ART).startswith("OpenAI released")


# ---------------------------------------------------------------- what gets saved
def test_only_llm_summaries_are_saved(monkeypatch):
    from test_fixes import _big_pipeline
    p = _big_pipeline(3)
    p.run_ingest()
    p.prepare_digest()                                    # no LLM configured: extractive, not saved
    assert all(not a.summary for a in p.db.candidates(0))
    assert all(m for m in p.prepare_digest().messages)    # still shown in the digest

    monkeypatch.setattr(p.summarizer, "use_llm", True)
    monkeypatch.setattr(p.summarizer, "llm_summary", lambda a: f"LLM: {a.title}")
    p.prepare_digest()
    assert all(a.summary.startswith("LLM: ") for a in p.db.candidates(0))


def test_failed_llm_call_is_not_saved_so_it_is_retried_later(monkeypatch):
    from test_fixes import _big_pipeline
    p = _big_pipeline(1)
    p.run_ingest()
    monkeypatch.setattr(p.summarizer, "use_llm", True)

    def down(a):
        raise RuntimeError("gemini down")
    monkeypatch.setattr(p.summarizer, "llm_summary", down)
    p.prepare_digest()
    (art,) = p.db.candidates(0)
    assert not art.summary                                # fallback shown, not stored
    monkeypatch.setattr(p.summarizer, "llm_summary", lambda a: "LLM ok")
    p.prepare_digest()
    (art,) = p.db.candidates(0)
    assert art.summary == "LLM ok"
