"""Streamlit front end. Runs the agent in-process.

    streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlagent.agent import SQLAgent  # noqa: E402
from sqlagent.config import Settings  # noqa: E402
from sqlagent.data import ensure_tpch  # noqa: E402
from sqlagent.db import Database  # noqa: E402
from sqlagent.llm import GroqLLM, LLMError  # noqa: E402

SAMPLES = [
    "Which 5 nations brought in the most revenue from orders placed in 1995?",
    "How has yearly revenue changed, based on order date?",
    "What percentage of line items were returned, for each ship mode?",
    "Which 3 suppliers made the most profit in 1997?",
    "How many customers have never placed an order?",
    "What is the average age of our customers?",
]

st.set_page_config(page_title="duckdb-sql-agent", layout="wide")


@st.cache_resource
def get_agent(model: str) -> SQLAgent:
    settings = Settings()
    db_path = settings.db_path if Path(settings.db_path).is_absolute() else str(ROOT / settings.db_path)
    llm = GroqLLM(settings.groq_api_key, model=model)
    return SQLAgent(Database(ensure_tpch(db_path)), llm, settings)


def show_result(res) -> None:
    if res.status == "unanswerable":
        st.warning(f"This database can't answer that: {res.reason}")
        return
    if res.status != "ok":
        st.error(f"Couldn't get a working query: {res.reason}")
    else:
        if res.answer:
            st.markdown(f"#### {res.answer}")
        df = pd.DataFrame(res.rows, columns=res.columns)
        meta = f"{len(df)} rows" + (" (truncated)" if res.truncated else "")
        meta += f" · {res.llm_calls} model calls · {res.prompt_tokens + res.completion_tokens:,} tokens"
        meta += f" · {res.latency_ms / 1000:.1f}s"
        if res.repaired:
            meta += f" · fixed itself after {len(res.attempts) - 1} failed attempt(s)"
        st.caption(meta)
        if res.chart:
            chart_df = df.set_index(res.chart["x"])[res.chart["y"]]
            if pd.api.types.is_integer_dtype(chart_df.index):
                chart_df.index = chart_df.index.astype(str)  # years: show 1995, not 1,995
            (st.line_chart if res.chart["kind"] == "line" else st.bar_chart)(chart_df, height=280)
        st.dataframe(df, width="stretch", hide_index=True)

    with st.expander("SQL and attempts", expanded=res.status != "ok" or res.repaired):
        for i, a in enumerate(res.attempts, 1):
            label = "ran fine" if a.stage == "ok" else ("rejected by guard" if a.stage == "guard" else "failed to run")
            st.markdown(f"**Attempt {i}: {label}**")
            if a.sql:
                st.code(a.sql, language="sql")
            if a.error:
                st.caption(a.error)


def eval_tab() -> None:
    files = sorted((ROOT / "evals" / "results").glob("*.json"))
    if not files:
        st.info("No eval results yet. Run `python evals/run_eval.py`.")
        return
    rows, details = [], {}
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        s = data["summary"]
        row = {"model": data["model"], "accuracy %": s["accuracy"], "first try %": s["first_try"],
               "fixed by repair": s["repaired"], "median latency s": s["median_latency_ms"] / 1000}
        for level, v in s["by_level"].items():
            row[level] = f"{v['correct']}/{v['n']}"
        rows.append(row)
        details[data["model"]] = data["questions"]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    model = st.selectbox("Per-question results", list(details))
    df = pd.DataFrame(details[model])[["id", "level", "correct", "first_try", "attempts", "status", "question"]]
    st.dataframe(df, width="stretch", hide_index=True)


def main() -> None:
    settings = Settings()
    with st.sidebar:
        st.markdown("### duckdb-sql-agent")
        st.caption("Plain-English questions over the TPC-H sample database. Every query is checked "
                   "(read-only, known tables, row cap) before it runs.")
        model = st.selectbox("Model", ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
                             index=0 if settings.model == "openai/gpt-oss-120b" else 1)
        explain = st.toggle("Write a one-line answer", value=True)
    try:
        agent = get_agent(model)
    except LLMError as e:
        st.error(str(e))
        st.stop()
    with st.sidebar:
        with st.expander("Schema the model sees"):
            st.code(agent.schema_text, language="text")

    ask_tab, evals = st.tabs(["Ask", "Evaluation"])
    with ask_tab:
        st.markdown("## Ask the database")
        cols = st.columns(3)
        for i, q in enumerate(SAMPLES):
            if cols[i % 3].button(q, key=f"s{i}", width="stretch"):
                st.session_state["question"] = q
        question = st.text_input("Question", key="question", placeholder="e.g. Which market segment grew fastest?")
        if question:
            key = (question, model, explain)
            cached = st.session_state.get("last")
            if cached and cached[0] == key:
                res = cached[1]  # don't call the model again on unrelated reruns
            else:
                with st.spinner("Writing and checking SQL..."):
                    res = agent.ask(question, explain=explain)
                st.session_state["last"] = (key, res)
            show_result(res)
    with evals:
        eval_tab()


main()
