"""Runs the question set through the agent and scores it by execution accuracy.

    python evals/run_eval.py                                  # default model from .env / config
    python evals/run_eval.py --model openai/gpt-oss-20b
    python evals/run_eval.py --ids e01,m07,h02 --sleep 2

Writes evals/results/<model>.json and rebuilds evals/results/README.md from every results file.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlagent.agent import SQLAgent  # noqa: E402
from sqlagent.config import Settings  # noqa: E402
from sqlagent.db import Database  # noqa: E402
from sqlagent.evaluation import results_match  # noqa: E402
from sqlagent.llm import GroqLLM  # noqa: E402

QUESTIONS = ROOT / "evals" / "questions.yaml"
RESULTS = ROOT / "evals" / "results"
LEVELS = ["easy", "medium", "hard", "unanswerable"]


def slug(model: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def score_one(agent: SQLAgent, db: Database, q: dict) -> dict:
    # A rate-limit or network failure says nothing about the model's SQL, so wait and ask again
    # instead of scoring it as a wrong answer.
    waited_before = getattr(agent.llm, "waited_s", 0.0)
    for wait in (30, 60, 90, None):
        res = agent.ask(q["question"], explain=False)
        if not (res.status == "failed" and str(res.reason).startswith("model error")) or wait is None:
            break
        print(f"        model error, retrying in {wait}s: {res.reason}")
        time.sleep(wait)
        waited_before = getattr(agent.llm, "waited_s", 0.0)
    # free-tier rate limits make the client sleep; report latency without those waits
    waited_ms = (getattr(agent.llm, "waited_s", 0.0) - waited_before) * 1000
    rec = {
        "id": q["id"], "level": q["level"], "question": q["question"], "status": res.status,
        "sql": res.sql, "reason": res.reason, "attempts": len(res.attempts),
        "guard_rejections": sum(1 for a in res.attempts if a.stage == "guard"),
        "execute_errors": sum(1 for a in res.attempts if a.stage == "execute"),
        "llm_calls": res.llm_calls, "tokens": res.prompt_tokens + res.completion_tokens,
        "latency_ms": round(max(res.latency_ms - waited_ms, 0)),
        "rate_limit_wait_ms": round(waited_ms),
        "model_error": res.status == "failed" and str(res.reason).startswith("model error"),
    }
    if q.get("expect") == "unanswerable":
        rec["correct"] = res.status == "unanswerable"
        rec["first_try"] = rec["correct"] and res.llm_calls == 1
        return rec
    if res.status != "ok":
        rec["correct"] = rec["first_try"] = False
        return rec
    gold = db.run(q["sql"], timeout_s=30, max_rows=10_000)
    rec["correct"] = results_match(gold.rows, res.rows, ordered=bool(q.get("ordered")))
    rec["first_try"] = rec["correct"] and len(res.attempts) == 1
    rec["rows"] = len(res.rows)
    return rec


def summarize(records: list[dict]) -> dict:
    def pct(xs):
        return round(100 * sum(xs) / len(xs), 1) if xs else None

    out = {"n": len(records), "accuracy": pct([r["correct"] for r in records]),
           "first_try": pct([r["first_try"] for r in records]),
           "repaired": sum(1 for r in records if r["correct"] and not r["first_try"]),
           "guard_rejections": sum(r["guard_rejections"] for r in records),
           "execute_errors": sum(r["execute_errors"] for r in records),
           "model_errors": sum(1 for r in records if r.get("model_error")),
           "median_latency_ms": round(statistics.median(r["latency_ms"] for r in records)) if records else None,
           "avg_tokens": round(statistics.mean(r["tokens"] for r in records)) if records else None,
           "by_level": {}}
    for level in LEVELS:
        rs = [r for r in records if r["level"] == level]
        if rs:
            out["by_level"][level] = {"n": len(rs), "correct": sum(r["correct"] for r in rs),
                                      "accuracy": pct([r["correct"] for r in rs])}
    return out


def write_report() -> None:
    rows = []
    for path in sorted(RESULTS.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        s = data["summary"]
        bl = s["by_level"]

        def cell(level, bl=bl):
            v = bl.get(level)
            return f"{v['correct']}/{v['n']}" if v else "-"

        rows.append(f"| `{data['model']}` | **{s['accuracy']}%** | {s['first_try']}% | {cell('easy')} | "
                    f"{cell('medium')} | {cell('hard')} | {cell('unanswerable')} | {s['repaired']} | "
                    f"{s['median_latency_ms'] / 1000:.1f}s | {s['avg_tokens']:,} |")
    lines = [
        "# Eval results",
        "",
        "Generated by `python evals/run_eval.py`. Execution accuracy on the question set in "
        "`evals/questions.yaml` (TPC-H, scale factor 0.01). Matching rules are in `sqlagent/evaluation.py`.",
        "",
        "| model | accuracy | first try | easy | medium | hard | unanswerable | fixed by repair | "
        "median latency | avg tokens |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *rows,
        "",
        "*first try* = correct with the first generated query, before any repair round.",
        "Per-question details (SQL, attempts, errors) are in the JSON files next to this one.",
    ]
    (RESULTS / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model")
    parser.add_argument("--ids", help="comma-separated question ids")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sleep", type=float, default=0.0, help="seconds between questions (rate limits)")
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    settings = Settings()
    model = args.model or settings.model
    questions = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        questions = [q for q in questions if q["id"] in wanted]
    if args.limit:
        questions = questions[: args.limit]

    db = Database(str(ROOT / settings.db_path) if not Path(settings.db_path).is_absolute() else settings.db_path)
    agent = SQLAgent(db, GroqLLM(settings.groq_api_key, model=model), settings)

    records = []
    for i, q in enumerate(questions, 1):
        rec = score_one(agent, db, q)
        records.append(rec)
        mark = "PASS" if rec["correct"] else "FAIL"
        extra = "" if rec["attempts"] <= 1 else f" ({rec['attempts']} attempts)"
        print(f"[{i:>2}/{len(questions)}] {mark} {q['id']} {rec['status']}{extra}  {q['question'][:70]}")
        if not rec["correct"] and rec.get("reason"):
            print(f"        reason: {str(rec['reason'])[:160]}")
        if args.sleep and i < len(questions):
            time.sleep(args.sleep)

    summary = summarize(records)
    print(json.dumps({k: v for k, v in summary.items() if k != "by_level"}, indent=1))
    for level, v in summary["by_level"].items():
        print(f"  {level:<13} {v['correct']}/{v['n']}  ({v['accuracy']}%)")

    if not args.no_save and not args.ids and not args.limit:
        RESULTS.mkdir(parents=True, exist_ok=True)
        payload = {"model": model, "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "settings": {"max_attempts": settings.max_attempts, "row_limit": settings.row_limit},
                   "summary": summary, "questions": records}
        (RESULTS / f"{slug(model)}.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
        write_report()
        print(f"saved evals/results/{slug(model)}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
