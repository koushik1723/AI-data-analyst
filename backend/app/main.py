"""FastAPI gateway. Swagger UI at /docs (use the Authorize button to log in)."""
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import OAuth2PasswordRequestForm
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.config import ADMIN_DATABASE_URL
from app.db import readonly_engine
from app.graph import build_production_graph, new_turn
from app.llm import LLMError, RateLimitedError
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

SAFE_ID_PATTERN = r"^[A-Za-z0-9._-]{1,64}$"
_SAFE_ID = re.compile(SAFE_ID_PATTERN)

_checkpoint_pool: ConnectionPool | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if _checkpoint_pool is not None:
        _checkpoint_pool.close()


app = FastAPI(title="AI Data Analyst", version="0.3.0", lifespan=lifespan)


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
    thread_id: str | None = Field(
        default=None, pattern=SAFE_ID_PATTERN,
        description="Send the thread_id from a previous response to ask a follow-up. "
                    "Omit it to start a new conversation.")


class ChatResponse(BaseModel):
    request_id: str
    thread_id: str
    status: str  # ok | unanswerable | failed | blocked
    answer: str
    sql: str | None = None
    columns: list[str] = []
    rows: list[list] = []
    chart_spec: dict | None = None
    attempts: int = 0
    warnings: list[str] = []


# ---- dependencies -------------------------------------------------------------

@lru_cache(maxsize=1)
def get_graph():
    """The compiled pipeline with Postgres checkpoints (conversation memory).

    Checkpoint tables live in the `memory` schema (see its migration), which analyst_ro
    cannot read. Tests override this with a graph using a fake LLM + in-memory saver.
    """
    global _checkpoint_pool
    _checkpoint_pool = ConnectionPool(
        ADMIN_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://"),
        max_size=10,
        open=True,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row,
                "options": "-c search_path=memory"},
    )
    saver = PostgresSaver(_checkpoint_pool)
    saver.setup()  # creates/migrates checkpoint tables (idempotent)
    return build_production_graph(checkpointer=saver)


def _thread(user: User, thread_id: str | None) -> tuple[str, dict]:
    """Public thread id + graph config. The stored key is scoped to the user, so one
    user can never load another user's conversation by guessing its id."""
    thread_id = thread_id or uuid.uuid4().hex
    return thread_id, {"configurable": {"thread_id": f"{user.username}:{thread_id}"}}


def _to_response(state: dict, request_id: str, thread_id: str) -> ChatResponse:
    return ChatResponse(
        request_id=request_id,
        thread_id=thread_id,
        status=state.get("status", "failed"),
        answer=state.get("answer", ""),
        sql=state.get("sql") if state.get("status") == "ok" else None,
        columns=state.get("columns") or [],
        rows=state.get("rows") or [],
        chart_spec=state.get("chart"),
        attempts=state.get("attempts", 0),
        warnings=state.get("warnings") or [],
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
    thread_id, config = _thread(user, body.thread_id)
    log.info("chat user=%s thread=%s question=%r", user.username, thread_id, body.question)
    try:
        state = graph.invoke(new_turn(body.question), config)
    except LLMError as e:
        log.error("LLM error: %s", e)
        raise HTTPException(status_code=502, detail=_llm_message(e))
    response = _to_response(state, request_id, thread_id)
    log.info("chat done status=%s attempts=%s", response.status, response.attempts)
    return response


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _llm_message(error: LLMError) -> str:
    if isinstance(error, RateLimitedError):
        return ("The AI model's usage limit has been reached (free-tier quota). "
                "Please try again in a few minutes.")
    return "The language model is unavailable. Please try again shortly."


_STEP_LABELS = {
    "input_guard": "Checking the question",
    "blocked": "Question blocked by safety checks",
    "output_guard": "Checking the answer against the data",
    "planner": "Understanding the question",
    "analyzer": "Investigating what changed and why",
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
    thread_id, config = _thread(user, body.thread_id)
    log.info("chat/stream user=%s thread=%s question=%r", user.username, thread_id,
             body.question)

    def events() -> Iterator[str]:
        state = new_turn(body.question)
        try:
            for update in graph.stream(state, config, stream_mode="updates"):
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
            yield _sse("result", _to_response(state, request_id, thread_id).model_dump())
        except LLMError as e:
            log.error("LLM error: %s", e)
            yield _sse("error", {"request_id": request_id,
                                 "detail": _llm_message(e)})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Request-ID": request_id})
