"""The agent loop: question -> SQL -> guard -> run -> (repair on error) -> result."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field

from . import guard, prompts
from .charts import suggest_chart
from .config import Settings
from .db import Database, QueryError
from .llm import LLM, LLMError
from .schema import load_notes, render

_SQL_BLOCK = re.compile(r"```(?:sql|duckdb)?\s*(.*?)```", re.S | re.I)
_CANNOT = re.compile(r"CANNOT_ANSWER\s*:?\s*(.*)", re.I)


@dataclass
class Attempt:
    sql: str | None
    stage: str  # "guard" | "execute" | "ok"
    error: str | None = None


@dataclass
class AgentResult:
    question: str
    status: str  # "ok" | "unanswerable" | "failed"
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False
    answer: str | None = None
    reason: str | None = None
    attempts: list[Attempt] = field(default_factory=list)
    chart: dict | None = None
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    wait_ms: float = 0.0  # part of latency_ms spent waiting on the model's rate limit

    @property
    def repaired(self) -> bool:
        return self.status == "ok" and len(self.attempts) > 1

    def to_dict(self) -> dict:
        d = asdict(self)
        d["rows"] = [list(r) for r in self.rows]
        d["repaired"] = self.repaired
        return d


def extract_sql(text: str) -> tuple[str | None, str | None]:
    """Returns (sql, cannot_answer_reason)."""
    text = (text or "").strip()
    m = _CANNOT.search(text)
    block = _SQL_BLOCK.search(text)
    if m and not block:
        return None, m.group(1).strip() or "not answerable from this schema"
    if block:
        return block.group(1).strip(), None
    # no fence: accept a bare query
    if re.match(r"(?is)^\s*(with|select)\b", text):
        return text, None
    return None, None


class SQLAgent:
    def __init__(self, db: Database, llm: LLM, settings: Settings | None = None, notes: dict | None = None):
        self.db = db
        self.llm = llm
        self.settings = settings or Settings()
        self.notes = load_notes() if notes is None else notes
        self.schema_text = render(db.tables(), self.notes)
        self.allowed_tables = db.table_names()

    def ask(self, question: str, explain: bool = False) -> AgentResult:
        start = time.perf_counter()
        result = AgentResult(question=question, status="failed")
        messages = [
            {"role": "system", "content": prompts.SYSTEM},
            {"role": "user", "content": prompts.USER.format(schema=self.schema_text, question=question)},
        ]
        try:
            for _ in range(self.settings.max_attempts):
                reply = self._call(messages, result)
                sql, cannot = extract_sql(reply)
                if cannot:
                    result.status, result.reason = "unanswerable", cannot
                    break
                if not sql:
                    error = "No SQL found in the reply. Reply with one query in a ```sql block."
                    result.attempts.append(Attempt(None, "guard", error))
                    messages += [{"role": "assistant", "content": reply},
                                 {"role": "user", "content": prompts.REPAIR.format(error=error)}]
                    continue

                checked = guard.check(sql, self.allowed_tables, self.settings.row_limit)
                if not checked.ok:
                    error = f"Rejected by the SQL guard: {checked.reason}"
                    result.attempts.append(Attempt(sql, "guard", error))
                    messages += [{"role": "assistant", "content": reply},
                                 {"role": "user", "content": prompts.REPAIR.format(error=error)}]
                    continue

                try:
                    res = self.db.run(checked.sql, self.settings.timeout_s, self.settings.row_limit)
                except QueryError as e:
                    result.attempts.append(Attempt(checked.sql, "execute", str(e)))
                    messages += [{"role": "assistant", "content": reply},
                                 {"role": "user", "content": prompts.REPAIR.format(error=str(e))}]
                    continue

                result.attempts.append(Attempt(checked.sql, "ok"))
                result.status, result.sql = "ok", checked.sql
                result.columns, result.rows, result.truncated = res.columns, res.rows, res.truncated
                result.chart = suggest_chart(res.columns, res.types, res.rows)
                break
            else:
                result.reason = result.attempts[-1].error if result.attempts else "no attempts"
                result.sql = next((a.sql for a in reversed(result.attempts) if a.sql), None)

            if explain and result.status == "ok":
                result.answer = self._answer(result)
        except LLMError as e:
            result.status, result.reason = "failed", f"model error: {e}"
        result.latency_ms = (time.perf_counter() - start) * 1000
        return result

    def _call(self, messages: list[dict], result: AgentResult) -> str:
        c = self.llm.complete(messages)
        result.llm_calls += 1
        result.prompt_tokens += c.prompt_tokens
        result.completion_tokens += c.completion_tokens
        result.wait_ms += c.waited_s * 1000
        return c.text

    def _answer(self, result: AgentResult) -> str:
        table = _as_text(result.columns, result.rows[:20])
        msg = prompts.ANSWER.format(question=result.question, sql=result.sql, n=len(result.rows), table=table)
        text = self._call([{"role": "user", "content": msg}], result).strip()
        # some models use narrow/no-break spaces in numbers ("14 805 580"); keep plain ASCII spaces
        return re.sub(r"[   ]", " ", text)


def _as_text(columns: list[str], rows: list[tuple]) -> str:
    if not rows:
        return "(no rows)"
    lines = [" | ".join(columns)]
    lines += [" | ".join("" if v is None else str(v) for v in r) for r in rows]
    return "\n".join(lines)
