"""HTTP API for the agent.

    uvicorn api.main:app --reload
    curl -X POST localhost:8000/ask -H "content-type: application/json" \
         -d '{"question": "How many orders were placed in 1996?"}'
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from sqlagent.agent import SQLAgent
from sqlagent.config import Settings
from sqlagent.db import Database
from sqlagent.llm import GroqLLM, LLMError


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)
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


def build_agent(settings: Settings) -> SQLAgent:
    return SQLAgent(Database(settings.db_path), GroqLLM(settings.groq_api_key, model=settings.model), settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # tests set app.state.agent before startup; otherwise build the real one once
    if getattr(app.state, "agent", None) is None:
        try:
            app.state.agent = build_agent(Settings())
        except LLMError as e:
            app.state.agent = None
            app.state.startup_error = str(e)
    yield


app = FastAPI(title="duckdb-sql-agent", version="0.1.0", lifespan=lifespan)


def get_agent(request: Request) -> SQLAgent:
    agent = getattr(request.app.state, "agent", None)
    if agent is None:
        raise HTTPException(503, getattr(request.app.state, "startup_error", "agent not ready"))
    return agent


@app.get("/health")
def health(request: Request) -> dict:
    agent = getattr(request.app.state, "agent", None)
    return {"status": "ok" if agent else "degraded", "model": getattr(getattr(agent, "llm", None), "model", None)}


@app.get("/schema")
def schema(agent: SQLAgent = Depends(get_agent)) -> dict:
    return {"tables": sorted(agent.allowed_tables), "schema_card": agent.schema_text}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, agent: SQLAgent = Depends(get_agent)) -> dict:
    # sync endpoint: FastAPI runs it in a worker thread, and each query gets its own DuckDB cursor
    return agent.ask(body.question, explain=body.explain).to_dict()
