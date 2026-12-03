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
Dependencies (llm, run, schema) are injected so tests can use a fake LLM.
"""
from datetime import date
from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import SQLAlchemyError

from app.agents.insight import explain
from app.agents.planner import plan_as_text, plan_question
from app.agents.sql_writer import (
    SQL_WRITER_PROMPT, extract_sql, feedback_message, first_message, run_sql,
)
from app.llm import complete
from app.schema import schema_context
from app.sql_validator import validate_sql

MAX_RETRIES = 2  # CLAUDE.md: validator allows at most 2 retries


class AnalystState(TypedDict, total=False):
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
    chart: dict
    status: str  # "ok" | "unanswerable" | "failed"


def build_graph(
    llm: Callable[[str, list[dict]], str] = complete,
    run: Callable[[str], tuple[list[str], list[list]]] = run_sql,
    schema: Callable[[], str] = schema_context,
):
    # ---- nodes -------------------------------------------------------------
    def planner(state: AnalystState) -> dict:
        return {"plan": plan_question(llm, schema(), state["question"], state["today"])}

    def sql_writer(state: AnalystState) -> dict:
        messages = list(state.get("sql_messages") or [
            first_message(state["question"], state["today"], plan_as_text(state["plan"]))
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
        result = explain(llm, state["question"], state["sql"], state["columns"], state["rows"])
        return {"answer": result["answer"], "chart": result["chart"], "status": "ok"}

    def unanswerable(state: AnalystState) -> dict:
        reason = state["plan"].get("reason") or "This question can't be answered from the data."
        return {"answer": reason, "status": "unanswerable", "sql": None}

    def failed(state: AnalystState) -> dict:
        return {
            "answer": "Sorry, I couldn't build a working query for that question. "
                      "Try rephrasing it or making it more specific.",
            "status": "failed",
        }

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
    return g.compile()


def run_pipeline(question: str, today: date | None = None, graph=None) -> AnalystState:
    graph = graph or build_graph()
    return graph.invoke({
        "question": question,
        "today": (today or date.today()).isoformat(),
        "attempts": 0,
        "columns": [],
        "rows": [],
    })
