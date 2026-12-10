import pytest
from fastapi.testclient import TestClient

from api.main import app
from sqlagent.agent import SQLAgent
from sqlagent.llm import ScriptedLLM


@pytest.fixture
def client(db, settings, notes):
    llm = ScriptedLLM(["```sql\nSELECT country, COUNT(*) AS n FROM customers GROUP BY 1 ORDER BY n DESC, country\n```",
                       "India has the most customers (2)."])
    app.state.agent = SQLAgent(db, llm, settings, notes=notes)
    with TestClient(app) as c:
        yield c
    app.state.agent = None


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "model": "scripted"}


def test_schema(client):
    body = client.get("/schema").json()
    assert body["tables"] == ["customers", "orders"]
    assert "TABLE customers" in body["schema_card"]


def test_ask(client):
    r = client.post("/ask", json={"question": "Which country has the most customers?"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["rows"][0] == ["India", 2]
    assert body["answer"].startswith("India")
    assert body["attempts"][0]["stage"] == "ok"
    assert body["chart"]["kind"] == "bar"


def test_ask_validates_input(client):
    assert client.post("/ask", json={"question": ""}).status_code == 422
