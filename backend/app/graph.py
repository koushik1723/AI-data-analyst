"""LangGraph pipeline: planner -> sql_writer -> validator -> insight.

    START -> planner --(unanswerable)--> END
               |
           sql_writer <------------------+
               |                         | error, retries left
           validator --------------------+
               | ok            | out of retries
           insight           failed -> END
               |
              END

Each node reads the shared AnalystState and returns only the keys it changes.
Dependencies (llm, run, schema, checkpointer) are injected so tests can use fakes.

Memory: with a checkpointer, state is saved per thread_id. `history` accumulates finished
turns (via its reducer); every other key is per-turn and reset by new_turn().
"""
from datetime import date
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import SQLAlchemyError

from app.agents.insight import explain
from app.agents.planner import history_as_text, plan_as_text, plan_question
from app.agents.sql_writer import (
    SQL_WRITER_PROMPT, extract_sql, feedback_message, first_message, run_sql,
)
from app.llm import complete
from app.schema import schema_context
from app.sql_validator import validate_sql

MAX_RETRIES = 2  # CLAUDE.md: validator allows at most 2 retries
MAX_HISTORY_TURNS = 10


def keep_recent_turns(existing: list[dict] | None, new: list[dict] | None) -> list[dict]:
    """Reducer for `history`: append new turns, keep only the most recent ones."""
    return ((existing or []) + (new or []))[-MAX_HISTORY_TURNS:]


class AnalystState(TypedDict, total=False):
    # conversation memory (survives across turns in a thread)
    history: Annotated[list[dict], keep_recent_turns]
    # per-turn fields (reset by new_turn)
    question: str
    today: str
    plan: dict
    sql_messages: list[dict]  # the SQL writer's conversation, incl. error feedback
    attempts: int
    sql: str | None
    columns: list[str]
    rows: list[list]
    error: str | None
    answer: str
    chart: dict | None
    status: str  # "ok" | "unanswerable" | "failed"


def new_turn(question: str, today: date | None = None) -> dict:
    """Input for one question. Resets every per-turn key so nothing leaks from the
    previous turn of the same thread; `history` is left alone (it accumulates)."""
    return {
        "question": question.strip(),
        "today": (today or date.today()).isoformat(),
        "plan": {}, "sql_messages": [], "attempts": 0, "sql": None,
        "columns": [], "rows": [], "error": None, "answer": "", "chart": None, "status": "",
    }


def _turn_record(state: AnalystState, answer: str, sql: str | None) -> list[dict]:
    return [{"question": _standalone(state), "sql": sql, "answer": answer}]


def _standalone(state: AnalystState) -> str:
    return (state.get("plan") or {}).get("standalone_question") or state["question"]


def build_graph(
    llm: Callable[[str, list[dict]], str] = complete,
    run: Callable[[str], tuple[list[str], list[list]]] = run_sql,
    schema: Callable[[], str] = schema_context,
    checkpointer=None,
):
    # ---- nodes -------------------------------------------------------------
    def planner(state: AnalystState) -> dict:
        plan = plan_question(llm, schema(), state["question"], state["today"],
                             state.get("history"))
        return {"plan": plan}

    def sql_writer(state: AnalystState) -> dict:
        messages = list(state.get("sql_messages") or [
            first_message(_standalone(state), state["today"], plan_as_text(state["plan"]),
                          history_as_text(state.get("history")))
        ])
        reply = llm(SQL_WRITER_PROMPT.format(schema=schema()), messages)
        messages.append({"role": "assistant", "content": reply})
        return {
            "sql_messages": messages,
            "sql": extract_sql(reply),
            "attempts": state.get("attempts", 0) + 1,
        }

    def validator(state: AnalystState) -> dict:
        check = validate_sql(state["sql"])
        if not check.ok:
            error = f"Validation failed: {check.error}"
        else:
            try:
                columns, rows = run(check.sql)
                return {"sql": check.sql, "columns": columns, "rows": rows, "error": None}
            except SQLAlchemyError as e:
                detail = str(getattr(e, "orig", e)).strip().splitlines()[0]
                error = f"Database error: {detail}"
        return {
            "error": error,
            "sql_messages": state["sql_messages"] + [feedback_message(error)],
        }

    def insight(state: AnalystState) -> dict:
        result = explain(llm, _standalone(state), state["sql"], state["columns"], state["rows"])
        return {"answer": result["answer"], "chart": result["chart"], "status": "ok",
                "history": _turn_record(state, result["answer"], state["sql"])}

    def unanswerable(state: AnalystState) -> dict:
        reason = state["plan"].get("reason") or "This question can't be answered from the data."
        return {"answer": reason, "status": "unanswerable", "sql": None,
                "history": _turn_record(state, reason, None)}

    def failed(state: AnalystState) -> dict:
        answer = ("Sorry, I couldn't build a working query for that question. "
                  "Try rephrasing it or making it more specific.")
        return {"answer": answer, "status": "failed",
                "history": _turn_record(state, answer, None)}

    # ---- routing -----------------------------------------------------------
    def after_planner(state: AnalystState) -> str:
        return "sql_writer" if state["plan"].get("answerable", True) else "unanswerable"

    def after_validator(state: AnalystState) -> str:
        if state.get("error") is None:
            return "insight"
        return "sql_writer" if state["attempts"] <= MAX_RETRIES else "failed"

    # ---- wiring ------------------------------------------------------------
    g = StateGraph(AnalystState)
    for name, fn in [("planner", planner), ("sql_writer", sql_writer), ("validator", validator),
                     ("insight", insight), ("unanswerable", unanswerable), ("failed", failed)]:
        g.add_node(name, fn)

    g.add_edge(START, "planner")
    g.add_conditional_edges("planner", after_planner, ["sql_writer", "unanswerable"])
    g.add_edge("sql_writer", "validator")
    g.add_conditional_edges("validator", after_validator, ["insight", "sql_writer", "failed"])
    g.add_edge("insight", END)
    g.add_edge("unanswerable", END)
    g.add_edge("failed", END)
    return g.compile(checkpointer=checkpointer)


def run_pipeline(question: str, today: date | None = None, graph=None,
                 thread_id: str | None = None) -> AnalystState:
    graph = graph or build_graph()
    config = {"configurable": {"thread_id": thread_id}} if thread_id else None
    return graph.invoke(new_turn(question, today), config)
