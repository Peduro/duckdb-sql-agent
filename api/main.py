"""HTTP API for the agent, plus the demo page at /.

    uvicorn api.main:app --reload
    curl -X POST localhost:8000/ask -H "content-type: application/json" \
         -d '{"question": "How many orders were placed in 1996?"}'

The same app runs on Vercel (see index.py at the repo root). The agent is built on the first request,
not at startup, so the page loads straight away on a cold instance.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sqlagent.agent import SQLAgent
from sqlagent.config import Settings
from sqlagent.data import ensure_tpch
from sqlagent.db import Database
from sqlagent.llm import GroqLLM, LLMError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_QUESTION_CHARS = 300
RATE_LIMIT_PER_MIN = int(os.getenv("SQLAGENT_RATE_LIMIT", "8"))
MAX_CONCURRENT_RUNS = int(os.getenv("SQLAGENT_MAX_CONCURRENT", "2"))
# a visitor shouldn't sit through minutes of backoff: past this, say "try again in a minute" instead
MAX_RATE_LIMIT_WAIT_S = float(os.getenv("SQLAGENT_MAX_WAIT", "20"))


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=MAX_QUESTION_CHARS)
    explain: bool = Field(True, description="also return a one or two sentence answer")


class AttemptOut(BaseModel):
    sql: str | None
    stage: str
    error: str | None


class AskResponse(BaseModel):
    question: str
    status: str
    sql: str | None
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    answer: str | None
    reason: str | None
    repaired: bool
    attempts: list[AttemptOut]
    chart: dict | None
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    wait_ms: float = 0.0


class RateLimiter:
    """Sliding window per key, in memory. Best effort: each server instance counts on its own."""

    def __init__(self, limit: int, window_s: float = 60.0, clock=time.monotonic):
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """Records a hit and returns 0, or returns the seconds to wait if the key is over the limit."""
        now = self.clock()
        with self._lock:
            if len(self._hits) > 10_000:  # forget idle keys so memory stays bounded
                self._hits = {k: q for k, q in self._hits.items() if q and now - q[-1] < self.window_s}
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(self.window_s - (now - hits[0]), 1.0)
            hits.append(now)
            return 0.0


def build_agent(settings: Settings) -> SQLAgent:
    # fails fast if the key is missing
    llm = GroqLLM(settings.groq_api_key, model=settings.model, max_wait_s=MAX_RATE_LIMIT_WAIT_S)
    return SQLAgent(Database(ensure_tpch(settings.db_path)), llm, settings)


app = FastAPI(title="duckdb-sql-agent", version="0.1.0")
app.state.agent = None
app.state.limiter = RateLimiter(RATE_LIMIT_PER_MIN)
app.state.runs = threading.BoundedSemaphore(MAX_CONCURRENT_RUNS)
app.state.run_wait_s = 8.0  # how long a request waits for a free slot before giving up
_build_lock = threading.Lock()


def get_agent(request: Request) -> SQLAgent:
    state = request.app.state
    if state.agent is None:
        with _build_lock:
            if state.agent is None:
                try:
                    state.agent = build_agent(Settings())
                except LLMError as e:
                    raise HTTPException(503, str(e)) from e
    return state.agent


def client_ip(request: Request) -> str:
    # behind Vercel's proxy the client address is in these headers; locally it's the socket peer
    forwarded = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
    return forwarded.strip() or (request.client.host if request.client else "unknown")


def rate_limit(request: Request) -> None:
    wait = request.app.state.limiter.check(client_ip(request))
    if wait:
        raise HTTPException(429, f"Too many questions, try again in {int(wait) + 1}s",
                            headers={"Retry-After": str(int(wait) + 1)})


@app.get("/health")
def health(request: Request) -> dict:
    agent = request.app.state.agent
    model = agent.llm.model if agent else Settings().model
    return {"status": "ok", "model": model, "ready": agent is not None}


@app.get("/schema")
def schema(agent: SQLAgent = Depends(get_agent)) -> dict:
    return {"tables": sorted(agent.allowed_tables), "schema_card": agent.schema_text}


@app.post("/ask", response_model=AskResponse, dependencies=[Depends(rate_limit)])
def ask(body: AskRequest, request: Request, agent: SQLAgent = Depends(get_agent)) -> dict:
    # sync endpoint: FastAPI runs it in a worker thread, and each query gets its own DuckDB cursor.
    # At most MAX_CONCURRENT_RUNS questions run at once, to stay inside the model's rate limit.
    runs = request.app.state.runs
    if not runs.acquire(timeout=request.app.state.run_wait_s):
        raise HTTPException(503, "Busy with other questions, try again in a few seconds")
    try:
        return agent.ask(body.question.strip(), explain=body.explain).to_dict()
    finally:
        runs.release()


# the demo page; mounted last so the API routes above take precedence
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
