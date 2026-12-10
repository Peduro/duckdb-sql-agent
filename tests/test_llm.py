"""GroqLLM against a fake transport: no key, no network, no real sleeping."""

import httpx
import pytest

from sqlagent import llm as llm_mod
from sqlagent.llm import GroqLLM, LLMError

OK = {"choices": [{"message": {"content": "SELECT 1"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
MESSAGES = [{"role": "user", "content": "hi"}]


def fake_groq(responses, monkeypatch, **kwargs):
    sleeps = []
    monkeypatch.setattr(llm_mod.time, "sleep", sleeps.append)
    replies = iter(responses)
    model = GroqLLM("test-key", **kwargs)
    model._client = httpx.Client(transport=httpx.MockTransport(lambda request: next(replies)))
    return model, sleeps


def test_backs_off_on_429_and_reports_the_wait(monkeypatch):
    model, sleeps = fake_groq([httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(200, json=OK)],
                              monkeypatch)
    c = model.complete(MESSAGES)
    assert c.text == "SELECT 1"
    assert (c.prompt_tokens, c.completion_tokens) == (10, 2)
    assert c.waited_s == 3 and sleeps == [3.0]
    assert model.waited_s == 3


def test_gives_up_instead_of_waiting_past_the_budget(monkeypatch):
    model, sleeps = fake_groq([httpx.Response(429, headers={"retry-after": "30"})], monkeypatch, max_wait_s=20)
    with pytest.raises(LLMError, match="rate limit"):
        model.complete(MESSAGES)
    assert sleeps == []


def test_error_messages_hide_account_ids(monkeypatch):
    model, _ = fake_groq([httpx.Response(400, json={"error": {"message": "bad request for org_01abcDEF"}})],
                         monkeypatch)
    with pytest.raises(LLMError) as err:
        model.complete(MESSAGES)
    assert "org_01abcDEF" not in str(err.value)
    assert "org_***" in str(err.value)


def test_missing_key_fails_fast():
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        GroqLLM("")
