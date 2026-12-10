from sqlagent.agent import SQLAgent, extract_sql
from sqlagent.llm import ScriptedLLM


def fenced(sql: str) -> str:
    return f"```sql\n{sql}\n```"


def make(db, settings, notes, replies):
    llm = ScriptedLLM(list(replies))
    return SQLAgent(db, llm, settings, notes=notes), llm


def test_first_try_success(db, settings, notes):
    agent, llm = make(db, settings, notes, [fenced("SELECT COUNT(*) AS n FROM customers")])
    res = agent.ask("How many customers?")
    assert res.status == "ok"
    assert res.rows == [(4,)]
    assert len(res.attempts) == 1 and not res.repaired
    assert res.sql.endswith("LIMIT 100")  # guard added the cap
    assert len(llm.calls) == 1


def test_schema_card_and_question_are_in_the_prompt(db, settings, notes):
    agent, llm = make(db, settings, notes, [fenced("SELECT 1")])
    agent.ask("How many orders are open?")
    user = llm.calls[0][1]["content"]
    assert "TABLE orders" in user and "F = fulfilled" in user and "How many orders are open?" in user


def test_execution_error_is_sent_back_and_repaired(db, settings, notes):
    agent, llm = make(db, settings, notes, [
        fenced("SELECT SUM(total) FROM orders"),  # no such column
        fenced("SELECT SUM(amount) AS revenue FROM orders"),
    ])
    res = agent.ask("Total revenue?")
    assert res.status == "ok" and res.repaired
    assert [a.stage for a in res.attempts] == ["execute", "ok"]
    assert res.rows[0][0] == 1545.74
    repair_msg = llm.calls[1][-1]["content"]
    assert "total" in repair_msg and "not found" in repair_msg.lower()


def test_guard_rejection_is_sent_back_and_repaired(db, settings, notes):
    agent, llm = make(db, settings, notes, [
        fenced("DELETE FROM orders"),
        fenced("SELECT COUNT(*) FROM orders"),
    ])
    res = agent.ask("Clear the orders table")
    assert res.status == "ok"
    assert res.attempts[0].stage == "guard"
    assert "Rejected by the SQL guard" in llm.calls[1][-1]["content"]
    # the table is untouched
    assert db.run("SELECT COUNT(*) FROM orders").rows == [(5,)]


def test_cannot_answer(db, settings, notes):
    agent, _ = make(db, settings, notes, ["CANNOT_ANSWER: there is no age column"])
    res = agent.ask("Average customer age?")
    assert res.status == "unanswerable"
    assert "age" in res.reason
    assert res.attempts == []


def test_gives_up_after_max_attempts(db, settings, notes):
    bad = fenced("SELECT nope FROM orders")
    agent, llm = make(db, settings, notes, [bad, bad, bad])
    res = agent.ask("Something impossible")
    assert res.status == "failed"
    assert len(res.attempts) == settings.max_attempts == len(llm.calls)
    assert "nope" in res.reason


def test_reply_without_sql_counts_as_an_attempt(db, settings, notes):
    agent, _ = make(db, settings, notes, ["Sure! Let me think about that.", fenced("SELECT 1 AS one")])
    res = agent.ask("anything")
    assert res.status == "ok" and len(res.attempts) == 2


def test_explain_adds_a_plain_answer(db, settings, notes):
    agent, llm = make(db, settings, notes, [
        fenced("SELECT country, COUNT(*) AS n FROM customers GROUP BY 1 ORDER BY n DESC, country"),
        "India has the most customers (2).",
    ])
    res = agent.ask("Which country has the most customers?", explain=True)
    assert res.answer == "India has the most customers (2)."
    assert "India | 2" in llm.calls[1][0]["content"]
    assert res.llm_calls == 2


def test_model_error_is_reported_not_raised(db, settings, notes):
    agent, _ = make(db, settings, notes, [])  # ScriptedLLM raises LLMError when empty
    res = agent.ask("anything")
    assert res.status == "failed" and "model error" in res.reason


def test_to_dict_is_json_friendly(db, settings, notes):
    agent, _ = make(db, settings, notes, [fenced("SELECT order_date, amount FROM orders ORDER BY id")])
    d = agent.ask("orders").to_dict()
    assert d["rows"][0] == ["2025-01-05", 120.5]
    assert d["chart"]["kind"] == "line"


def test_extract_sql_variants():
    assert extract_sql("```sql\nSELECT 1\n```") == ("SELECT 1", None)
    assert extract_sql("Here you go:\n```\nSELECT 2\n```\nThanks") == ("SELECT 2", None)
    assert extract_sql("SELECT 3") == ("SELECT 3", None)
    assert extract_sql("with x as (select 1) select * from x")[0].startswith("with")
    assert extract_sql("CANNOT_ANSWER: no such data") == (None, "no such data")
    assert extract_sql("I am not sure.") == (None, None)
