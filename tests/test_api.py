import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import RateLimiter, app
from sqlagent.agent import SQLAgent
from sqlagent.llm import ScriptedLLM

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(db, settings, notes):
    llm = ScriptedLLM(["```sql\nSELECT country, COUNT(*) AS n FROM customers GROUP BY 1 ORDER BY n DESC, country\n```",
                       "India has the most customers (2)."])
    app.state.agent = SQLAgent(db, llm, settings, notes=notes)
    app.state.limiter = RateLimiter(100)
    app.state.runs = threading.BoundedSemaphore(2)
    with TestClient(app) as c:
        yield c
    app.state.agent = None


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "model": "scripted", "ready": True}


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
    assert client.post("/ask", json={"question": "x" * 301}).status_code == 422


def test_ask_is_rate_limited_per_client(client):
    app.state.limiter = RateLimiter(1)
    assert client.post("/ask", json={"question": "Which country has the most customers?"}).status_code == 200
    r = client.post("/ask", json={"question": "And again?"})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    # a different client address has its own budget (it gets past the limiter, then runs out of scripted replies)
    other = client.post("/ask", json={"question": "Which country?"}, headers={"x-forwarded-for": "203.0.113.9"})
    assert other.status_code == 200


def test_ask_when_all_run_slots_are_taken(client):
    app.state.runs = threading.BoundedSemaphore(1)
    app.state.runs.acquire()
    app.state.run_wait_s = 0.01
    try:
        r = client.post("/ask", json={"question": "Which country has the most customers?"})
    finally:
        app.state.run_wait_s = 8.0
    assert r.status_code == 503
    assert "busy" in r.json()["detail"].lower()


def test_missing_api_key_gives_503_not_a_crash(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    app.state.agent = None
    app.state.limiter = RateLimiter(100)
    with TestClient(app) as c:
        assert c.get("/health").json()["ready"] is False
        r = c.post("/ask", json={"question": "How many orders are there?"})
    assert r.status_code == 503
    assert "GROQ_API_KEY" in r.json()["detail"]


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(2, window_s=60, clock=lambda: now[0])
    assert limiter.check("a") == 0 and limiter.check("a") == 0
    assert limiter.check("a") == pytest.approx(60)
    assert limiter.check("b") == 0  # separate key
    now[0] = 30.0
    assert limiter.check("a") == pytest.approx(30)
    now[0] = 60.0  # the first two hits have left the window
    assert limiter.check("a") == 0


def test_demo_page_is_served_at_root(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "Ask a database" in r.text
    for path in ("/app.js", "/style.css", "/fonts/schibsted-grotesk-var.woff2"):
        assert client.get(path).status_code == 200, path
    # API routes still win over the static mount
    assert client.get("/health").headers["content-type"].startswith("application/json")


def test_runtime_requirements_match_pyproject():
    tomllib = pytest.importorskip("tomllib")
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    listed = [x.strip() for x in lines if x.strip() and not x.startswith(("#", "-"))]
    assert sorted(declared) == sorted(listed)
