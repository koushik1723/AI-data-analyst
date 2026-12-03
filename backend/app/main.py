"""FastAPI gateway. Swagger UI at /docs (use the Authorize button to log in)."""
import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import date
from functools import lru_cache
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.db import readonly_engine
from app.graph import build_graph
from app.llm import LLMError
from app.ratelimit import rate_limited_user
from app.security import User, authenticate, create_access_token, current_user

# ---- request IDs + logging ----------------------------------------------------

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_id_var.get()
        return True


_handler = logging.StreamHandler()
_handler.addFilter(RequestIdFilter())
_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(message)s"))
log = logging.getLogger("analyst.api")
log.addHandler(_handler)
log.setLevel(logging.INFO)
log.propagate = False

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

app = FastAPI(title="AI Data Analyst", version="0.2.0")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    incoming = request.headers.get("X-Request-ID", "")
    request_id = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
    token = request_id_var.set(request_id)
    start = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id
    log.info("%s %s -> %s in %.0f ms", request.method, request.url.path,
             response.status_code, (time.perf_counter() - start) * 1000,
             extra={"request_id": request_id})
    return response


# ---- models -------------------------------------------------------------------

class HealthResponse(BaseModel):
    status: str
    database: str


class Column(BaseModel):
    name: str
    type: str


class Table(BaseModel):
    name: str
    columns: list[Column]


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500,
                          examples=["Which region's sales dropped last month?"])


class ChatResponse(BaseModel):
    request_id: str
    status: str  # ok | unanswerable | failed
    answer: str
    sql: str | None = None
    columns: list[str] = []
    rows: list[list] = []
    chart_spec: dict | None = None
    attempts: int = 0


# ---- dependencies -------------------------------------------------------------

@lru_cache(maxsize=1)
def get_graph():
    """The compiled pipeline. Tests override this with a graph using a fake LLM."""
    return build_graph()


def _initial_state(question: str) -> dict:
    return {"question": question.strip(), "today": date.today().isoformat(),
            "attempts": 0, "columns": [], "rows": []}


def _to_response(state: dict, request_id: str) -> ChatResponse:
    return ChatResponse(
        request_id=request_id,
        status=state.get("status", "failed"),
        answer=state.get("answer", ""),
        sql=state.get("sql") if state.get("status") == "ok" else None,
        columns=state.get("columns") or [],
        rows=state.get("rows") or [],
        chart_spec=state.get("chart"),
        attempts=state.get("attempts", 0),
    )


# ---- routes -------------------------------------------------------------------

@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    try:
        with readonly_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return HealthResponse(status="ok", database="up")
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")


@app.post("/v1/auth/token", response_model=TokenResponse)
def login(form: OAuth2PasswordRequestForm = Depends()) -> TokenResponse:
    user = authenticate(form.username, form.password)
    if user is None:
        log.info("failed login for %r", form.username)
        raise HTTPException(status_code=401, detail="Incorrect username or password",
                            headers={"WWW-Authenticate": "Bearer"})
    return TokenResponse(access_token=create_access_token(user))


@app.get("/v1/tables", response_model=list[Table])
def list_tables(user: User = Depends(current_user)) -> list[Table]:
    """Tables and columns visible to the read-only role (schema context for agents)."""
    sql = text(
        """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    )
    tables: dict[str, list[Column]] = {}
    with readonly_engine.connect() as conn:
        for table, col, dtype in conn.execute(sql):
            tables.setdefault(table, []).append(Column(name=col, type=dtype))
    return [Table(name=n, columns=c) for n, c in tables.items()]


@app.post("/v1/chat", response_model=ChatResponse)
def chat(body: ChatRequest, user: User = Depends(rate_limited_user),
         graph=Depends(get_graph)) -> ChatResponse:
    request_id = request_id_var.get()
    log.info("chat user=%s question=%r", user.username, body.question)
    try:
        state = graph.invoke(_initial_state(body.question))
    except LLMError as e:
        log.error("LLM error: %s", e)
        raise HTTPException(status_code=502, detail="The language model is unavailable. "
                                                    "Please try again shortly.")
    response = _to_response(state, request_id)
    log.info("chat done status=%s attempts=%s", response.status, response.attempts)
    return response


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


_STEP_LABELS = {
    "planner": "Understanding the question",
    "sql_writer": "Writing SQL",
    "validator": "Checking and running the query",
    "insight": "Explaining the results",
    "unanswerable": "Question can't be answered from the data",
    "failed": "Couldn't build a working query",
}


@app.post("/v1/chat/stream")
def chat_stream(body: ChatRequest, user: User = Depends(rate_limited_user),
                graph=Depends(get_graph)) -> StreamingResponse:
    """Server-Sent Events: one `step` event per finished pipeline node, then `result`."""
    request_id = request_id_var.get()
    log.info("chat/stream user=%s question=%r", user.username, body.question)

    def events() -> Iterator[str]:
        state = _initial_state(body.question)
        try:
            for update in graph.stream(state, stream_mode="updates"):
                for node, changes in update.items():
                    state.update(changes or {})
                    step = {"node": node, "label": _STEP_LABELS.get(node, node)}
                    if node == "validator":
                        step["ok"] = changes.get("error") is None
                        if changes.get("error"):
                            step["error"] = changes["error"]
                    if node == "sql_writer":
                        step["attempt"] = changes.get("attempts")
                    yield _sse("step", step)
            yield _sse("result", _to_response(state, request_id).model_dump())
        except LLMError as e:
            log.error("LLM error: %s", e)
            yield _sse("error", {"request_id": request_id,
                                 "detail": "The language model is unavailable."})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Request-ID": request_id})
