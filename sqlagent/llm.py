"""Chat model clients. GroqLLM talks to Groq's OpenAI-compatible API; ScriptedLLM replays canned replies
so the tests (and CI) never need a key or the network."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


@dataclass
class Completion:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    waited_s: float = 0.0  # part of latency_ms spent backing off on rate limits


class LLM(Protocol):
    model: str

    def complete(self, messages: list[dict]) -> Completion: ...


class LLMError(RuntimeError):
    pass


class GroqLLM:
    def __init__(self, api_key: str, model: str = "openai/gpt-oss-120b", timeout_s: float = 60.0,
                 max_retries: int = 6, max_wait_s: float | None = None):
        if not api_key:
            raise LLMError("GROQ_API_KEY is not set (copy .env.example to .env and add a key)")
        self.model = model
        self.max_retries = max_retries
        # per call: give up instead of backing off longer than this (the public API sets it; evals don't)
        self.max_wait_s = max_wait_s
        self.waited_s = 0.0  # total time spent backing off on rate limits (the eval subtracts it)
        self._client = httpx.Client(timeout=timeout_s, headers={"Authorization": f"Bearer {api_key}"})

    def complete(self, messages: list[dict]) -> Completion:
        body: dict = {"model": self.model, "messages": messages, "temperature": 0}
        if self.model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "medium"
            body["include_reasoning"] = False
        elif self.model.startswith("qwen/"):
            body["reasoning_format"] = "hidden"  # keep <think> text out of the reply
        start = time.perf_counter()
        waited = 0.0
        for attempt in range(self.max_retries + 1):
            try:
                r = self._client.post(GROQ_URL, json=body)
            except httpx.HTTPError as e:
                delay = 2 ** attempt
                if attempt == self.max_retries or self._over_budget(waited, delay):
                    raise LLMError(f"network error: {e}") from e
                waited += self._wait(delay)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                delay = _retry_after(r) or min(2 ** attempt, 30)
                if attempt == self.max_retries or self._over_budget(waited, delay):
                    kind = "rate limit reached" if r.status_code == 429 else "server error"
                    raise LLMError(f"Groq {kind} ({r.status_code}), try again in a minute")
                waited += self._wait(delay)
                continue
            if r.status_code != 200:
                raise LLMError(f"Groq returned {r.status_code}: {_error_message(r)}")
            data = r.json()
            usage = data.get("usage", {}) or {}
            return Completion(
                text=data["choices"][0]["message"].get("content") or "",
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
                latency_ms=(time.perf_counter() - start) * 1000,
                waited_s=waited,
            )
        raise LLMError("unreachable")

    def _over_budget(self, waited: float, delay: float) -> bool:
        return self.max_wait_s is not None and waited + delay > self.max_wait_s

    def _wait(self, seconds: float) -> float:
        self.waited_s += seconds
        time.sleep(seconds)
        return seconds


def _error_message(r: httpx.Response) -> str:
    """The provider's error text, without account identifiers."""
    try:
        msg = r.json().get("error", {}).get("message", "")
    except ValueError:
        msg = r.text
    return re.sub(r"org_[A-Za-z0-9]+", "org_***", msg)[:300]


def _retry_after(r: httpx.Response) -> float | None:
    value = r.headers.get("retry-after")
    try:
        return min(float(value), 60.0) if value else None
    except ValueError:
        return None


@dataclass
class ScriptedLLM:
    """Returns the given replies in order and records what it was sent."""

    replies: list[str]
    model: str = "scripted"
    calls: list[list[dict]] = field(default_factory=list)

    def complete(self, messages: list[dict]) -> Completion:
        self.calls.append([dict(m) for m in messages])
        if not self.replies:
            raise LLMError("ScriptedLLM ran out of replies")
        return Completion(text=self.replies.pop(0), prompt_tokens=100, completion_tokens=20, latency_ms=1.0)
