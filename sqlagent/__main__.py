"""Ask one question from the command line.

    python -m sqlagent "Which 5 nations had the most revenue in 1995?"
"""

import argparse
import sys

from .agent import SQLAgent
from .config import Settings
from .db import Database
from .llm import GroqLLM, LLMError


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the database in plain English.")
    parser.add_argument("question", nargs="+")
    parser.add_argument("--model", help="override SQLAGENT_MODEL")
    parser.add_argument("--no-answer", action="store_true", help="skip the one-line summary")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252

    settings = Settings()
    try:
        llm = GroqLLM(settings.groq_api_key, model=args.model or settings.model)
    except LLMError as e:
        print(e, file=sys.stderr)
        return 2
    agent = SQLAgent(Database(settings.db_path), llm, settings)
    res = agent.ask(" ".join(args.question), explain=not args.no_answer)

    for i, a in enumerate(res.attempts, 1):
        mark = "ok" if a.stage == "ok" else f"{a.stage} error"
        print(f"-- attempt {i}: {mark}")
        if a.error:
            print(f"--   {a.error[:200]}")
    if res.status != "ok":
        print(f"{res.status}: {res.reason}")
        return 1
    print(res.sql, end="\n\n")
    widths = [max(len(str(c)), *(len(str(r[i])) for r in res.rows[:20])) for i, c in enumerate(res.columns)]
    print("  ".join(str(c).ljust(w) for c, w in zip(res.columns, widths)))
    for row in res.rows[:20]:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths)))
    if len(res.rows) > 20:
        print(f"... {len(res.rows) - 20} more rows")
    if res.answer:
        print("\n" + res.answer)
    print(f"\n{res.llm_calls} model calls, {res.prompt_tokens + res.completion_tokens} tokens, {res.latency_ms:.0f} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
