"""API tests: auth, rate limit, request IDs, chat (JSON + SSE) with a fake-LLM pipeline."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import auth_engine
from app.graph import build_graph
from app.main import app, get_graph
from app.ratelimit import chat_limiter
from app.security import User, create_access_token, hash_password

USERNAME, PASSWORD = "pytest_user", "pytest-password-123"

PLAN = json.dumps({"answerable": True, "metric": "region names"})
SQL = "```sql\nSELECT name FROM regions ORDER BY name\n```"
INSIGHT = json.dumps({"answer": "There are 5 regions.",
                      "chart": {"type": "table", "x": None, "y": [], "title": ""}})


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, system, messages):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


@pytest.fixture(scope="module", autouse=True)
def test_user():
    with auth_engine.begin() as conn:
        conn.execute(text("INSERT INTO auth.users (username, password_hash) VALUES (:u, :h) "
                          "ON CONFLICT (username) DO UPDATE SET password_hash = :h"),
                     {"u": USERNAME, "h": hash_password(PASSWORD)})
    yield
    with auth_engine.begin() as conn:
        conn.execute(text("DELETE FROM auth.users WHERE username = :u"), {"u": USERNAME})


@pytest.fixture(autouse=True)
def clean_state():
    chat_limiter._hits.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth():
    token = create_access_token(User(username=USERNAME, role="analyst"))
    return {"Authorization": f"Bearer {token}"}


def use_fake_pipeline(*replies):
    app.dependency_overrides[get_graph] = lambda: build_graph(llm=FakeLLM(*replies))


# ---- basics ---------------------------------------------------------------------

def test_health_is_public(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": "up"}


def test_request_id_generated_and_echoed(client):
    assert len(client.get("/health").headers["X-Request-ID"]) == 32
    r = client.get("/health", headers={"X-Request-ID": "my-trace-1"})
    assert r.headers["X-Request-ID"] == "my-trace-1"
    r = client.get("/health", headers={"X-Request-ID": "bad id with spaces"})
    assert r.headers["X-Request-ID"] != "bad id with spaces"


# ---- auth -----------------------------------------------------------------------

def test_login_success_returns_working_token(client):
    r = client.post("/v1/auth/token", data={"username": USERNAME, "password": PASSWORD})
    assert r.status_code == 200
    token = r.json()["access_token"]
    assert client.get("/v1/tables", headers={"Authorization": f"Bearer {token}"}).status_code == 200


@pytest.mark.parametrize("username,password", [(USERNAME, "wrong-password"), ("nobody", PASSWORD)])
def test_login_failure(client, username, password):
    r = client.post("/v1/auth/token", data={"username": username, "password": password})
    assert r.status_code == 401


def test_protected_routes_need_a_token(client):
    assert client.get("/v1/tables").status_code == 401
    assert client.post("/v1/chat", json={"question": "hello there"}).status_code == 401


def test_invalid_and_expired_tokens_rejected(client):
    bad = {"Authorization": "Bearer not-a-jwt"}
    assert client.get("/v1/tables", headers=bad).status_code == 401
    expired = create_access_token(User(USERNAME, "analyst"), minutes=-1)
    assert client.get("/v1/tables", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_tables_lists_ecommerce_schema(client, auth):
    names = {t["name"] for t in client.get("/v1/tables", headers=auth).json()}
    assert {"regions", "customers", "products", "orders", "order_items"} <= names
    assert "users" not in names  # auth schema is invisible to analyst_ro


# ---- chat -----------------------------------------------------------------------

def test_chat_returns_answer_sql_rows_chart(client, auth):
    use_fake_pipeline(PLAN, SQL, INSIGHT)
    r = client.post("/v1/chat", json={"question": "How many regions are there?"}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["answer"] == "There are 5 regions."
    assert "SELECT name FROM regions" in body["sql"]
    assert body["columns"] == ["name"] and len(body["rows"]) == 5
    assert body["chart_spec"]["type"] == "table"
    assert body["request_id"] == r.headers["X-Request-ID"]


def test_chat_validates_question_length(client, auth):
    assert client.post("/v1/chat", json={"question": "hi"}, headers=auth).status_code == 422
    assert client.post("/v1/chat", json={"question": "x" * 501}, headers=auth).status_code == 422


def test_chat_stream_sends_steps_then_result(client, auth):
    use_fake_pipeline(PLAN, SQL, INSIGHT)
    with client.stream("POST", "/v1/chat/stream", json={"question": "How many regions?"},
                       headers=auth) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        raw = "".join(r.iter_text())
    events = [(b.split("\n")[0].removeprefix("event: "), json.loads(b.split("\n")[1][6:]))
              for b in raw.strip().split("\n\n")]
    assert [e for e, _ in events] == ["step"] * 6 + ["result"]
    assert [d["node"] for _, d in events[:6]] == [
        "input_guard", "planner", "sql_writer", "validator", "insight", "output_guard"]
    assert events[-1][1]["answer"] == "There are 5 regions."


def test_rate_limit_returns_429(client, auth):
    for _ in range(chat_limiter.limit):
        use_fake_pipeline(PLAN, SQL, INSIGHT)
        assert client.post("/v1/chat", json={"question": "How many regions?"},
                           headers=auth).status_code == 200
    r = client.post("/v1/chat", json={"question": "How many regions?"}, headers=auth)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1


# ---- conversation memory --------------------------------------------------------

def test_thread_memory_is_per_user(client, auth):
    from langgraph.checkpoint.memory import InMemorySaver

    llm = FakeLLM(*[PLAN, SQL, INSIGHT] * 3)
    graph = build_graph(llm=llm, checkpointer=InMemorySaver())
    app.dependency_overrides[get_graph] = lambda: graph

    r1 = client.post("/v1/chat", json={"question": "How many regions?"}, headers=auth)
    thread_id = r1.json()["thread_id"]
    assert thread_id

    r2 = client.post("/v1/chat", json={"question": "and products?", "thread_id": thread_id},
                     headers=auth)
    assert r2.json()["thread_id"] == thread_id
    assert "Earlier in this conversation" in llm.calls[3][0]["content"]  # turn 2 planner

    other = create_access_token(User(username="someone_else", role="analyst"))
    client.post("/v1/chat", json={"question": "and products?", "thread_id": thread_id},
                headers={"Authorization": f"Bearer {other}"})
    assert "Earlier in this conversation" not in llm.calls[6][0]["content"]


def test_thread_id_must_be_safe(client, auth):
    r = client.post("/v1/chat", json={"question": "How many regions?", "thread_id": "../x y"},
                    headers=auth)
    assert r.status_code == 422
