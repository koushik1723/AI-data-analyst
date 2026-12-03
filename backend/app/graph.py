"""LangGraph pipeline with guardrails.

    START -> input_guard --(blocked)--> blocked -> END
                 |
              planner --(unanswerable)--> unanswerable -> END
                 |  \\--("why" question)--> analyzer --(can't investigate)--+
                 |                              | evidence rows               |
             sql_writer <-------------------------------------------------- +
                 |                        | error, retries left
             validator -------------------+
                 | ok           | out of retries
              insight <----+   failed -> END   (analyzer also goes straight to insight)
                 |         | ungrounded numbers, one rewrite
            output_guard --+
                 |
                END

Each node reads the shared AnalystState and returns only the keys it changes.
Dependencies (llm, run, schema, guard classifier, checkpointer) are injected so tests can
use fakes.

Memory: with a checkpointer, state is saved per thread_id. `history` accumulates finished
turns (via its reducer); every other key is per-turn and reset by new_turn().
"""
from datetime import date
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import SQLAlchemyError

from app.agents.analyzer import (
    analyze, describe_periods, diagnose_chart, resolve_focus_region, resolve_periods,
)
from app.agents.insight import DIAGNOSE_PROMPT, INSIGHT_PROMPT, explain
from app.agents.planner import history_as_text, plan_as_text, plan_question
from app.agents.sql_writer import (
    SQL_WRITER_PROMPT, extract_sql, feedback_message, first_message, run_sql,
)
from app.guardrails.input_guard import check_input, prompt_guard_score
from app.guardrails.output_guard import mask_pii, mask_rows, ungrounded_numbers
from app.llm import complete
from app.schema import schema_context
from app.sql_validator import validate_sql

MAX_RETRIES = 2  # CLAUDE.md: validator allows at most 2 retries
MAX_INSIGHT_ATTEMPTS = 2  # first answer + one rewrite if numbers aren't grounded
MAX_HISTORY_TURNS = 10

UNGROUNDED_FALLBACK = (
    "Here are the results. (The written summary was withheld because it contained "
    "numbers that could not be verified against the data. Please read the table.)"
)


def keep_recent_turns(existing: list[dict] | None, new: list[dict] | None) -> list[dict]:
    """Reducer for `history`: append new turns, keep only the most recent ones."""
    return ((existing or []) + (new or []))[-MAX_HISTORY_TURNS:]


class AnalystState(TypedDict, total=False):
    # conversation memory (survives across turns in a thread)
    history: Annotated[list[dict], keep_recent_turns]
    # per-turn fields (reset by new_turn)
    question: str
    today: str
    input_check: dict
    plan: dict
    sql_messages: list[dict]  # the SQL writer's conversation, incl. error feedback
    attempts: int
    sql: str | None
    columns: list[str]
    rows: list[list]
    error: str | None
    answer: str
    chart: dict | None
    insight_attempts: int
    insight_feedback: str | None
    warnings: list[str]
    status: str  # ok | unanswerable | failed | blocked
    mode: str  # "diagnose" when the analyzer produced the rows, else ""


def new_turn(question: str, today: date | None = None) -> dict:
    """Input for one question. Resets every per-turn key so nothing leaks from the
    previous turn of the same thread; `history` is left alone (it accumulates)."""
    return {
        "question": question.strip(),
        "today": (today or date.today()).isoformat(),
        "input_check": {}, "plan": {}, "sql_messages": [], "attempts": 0, "sql": None,
        "columns": [], "rows": [], "error": None, "answer": "", "chart": None,
        "insight_attempts": 0, "insight_feedback": None, "warnings": [], "status": "",
        "mode": "",
    }


def _standalone(state: AnalystState) -> str:
    return (state.get("plan") or {}).get("standalone_question") or state["question"]


def _turn_record(state: AnalystState, answer: str, sql: str | None) -> list[dict]:
    return [{"question": _standalone(state), "sql": sql, "answer": answer}]


def build_graph(
    llm: Callable[[str, list[dict]], str] = complete,
    run: Callable[[str], tuple[list[str], list[list]]] = run_sql,
    schema: Callable[[], str] = schema_context,
    guard: Callable[[str], float] | None = None,
    checkpointer=None,
):
    """`guard` is the input classifier (None = rules only). Production passes
    prompt_guard_score; tests leave it out so they make no network calls."""

    # ---- nodes -------------------------------------------------------------
    def input_guard(state: AnalystState) -> dict:
        check = check_input(state["question"], guard)
        return {"input_check": {"allowed": check.allowed, "category": check.category,
                                "score": check.score, "message": check.message}}

    def blocked(state: AnalystState) -> dict:
        # Not added to history: a blocked message shouldn't shape follow-up questions.
        return {"answer": state["input_check"]["message"], "status": "blocked", "sql": None}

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

    def analyzer(state: AnalystState) -> dict:
        result = analyze(run, state["plan"])
        if not result.ok:  # fall back to the normal SQL path
            return {"error": result.error, "mode": ""}
        return {"sql": result.sql, "columns": result.columns, "rows": result.rows,
                "error": None, "mode": "diagnose"}

    def insight(state: AnalystState) -> dict:
        question = _standalone(state)
        prompt = INSIGHT_PROMPT
        if state.get("mode") == "diagnose":
            prompt = DIAGNOSE_PROMPT
            previous, current = resolve_periods(state["plan"])
            question += "\n" + describe_periods(previous, current,
                                                 resolve_focus_region(state["plan"]))
        result = explain(llm, question, state["sql"], state["columns"], state["rows"],
                         feedback=state.get("insight_feedback"), prompt=prompt)
        if state.get("mode") == "diagnose":  # the analyzer knows which rows make a clean chart
            result["chart"] = diagnose_chart(state["rows"], resolve_focus_region(state["plan"]))
        return {"answer": result["answer"], "chart": result["chart"],
                "insight_attempts": state.get("insight_attempts", 0) + 1}

    def output_guard(state: AnalystState) -> dict:
        warnings = list(state.get("warnings") or [])
        answer, n_answer = mask_pii(state["answer"])
        rows, n_rows = mask_rows(state["rows"])
        if n_answer + n_rows:
            warnings.append(f"Masked {n_answer + n_rows} personal data value(s).")

        missing = ungrounded_numbers(answer, rows, _standalone(state),
                                     strict=state.get("mode") == "diagnose")
        if missing and state["insight_attempts"] < MAX_INSIGHT_ATTEMPTS:
            return {"insight_feedback": (
                f"it contains numbers not found in or derivable from the rows: "
                f"{', '.join(missing)}. Use only numbers that appear in the rows.")}
        if missing:
            warnings.append("Summary withheld: it contained numbers not found in the data "
                            f"({', '.join(missing)}).")
            answer = UNGROUNDED_FALLBACK

        return {"answer": answer, "rows": rows, "warnings": warnings, "status": "ok",
                "insight_feedback": None,
                "history": _turn_record(state, answer, state["sql"])}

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
    def after_input_guard(state: AnalystState) -> str:
        return "planner" if state["input_check"]["allowed"] else "blocked"

    def after_planner(state: AnalystState) -> str:
        plan = state["plan"]
        if not plan.get("answerable", True):
            return "unanswerable"
        if plan.get("intent") == "diagnose" and resolve_periods(plan):
            return "analyzer"
        return "sql_writer"

    def after_analyzer(state: AnalystState) -> str:
        return "sql_writer" if state.get("error") else "insight"

    def after_validator(state: AnalystState) -> str:
        if state.get("error") is None:
            return "insight"
        return "sql_writer" if state["attempts"] <= MAX_RETRIES else "failed"

    def after_output_guard(state: AnalystState) -> str:
        return "insight" if state.get("insight_feedback") else END

    # ---- wiring ------------------------------------------------------------
    g = StateGraph(AnalystState)
    for name, fn in [("input_guard", input_guard), ("blocked", blocked), ("planner", planner),
                     ("analyzer", analyzer), ("sql_writer", sql_writer), ("validator", validator),
                     ("insight", insight),
                     ("output_guard", output_guard), ("unanswerable", unanswerable),
                     ("failed", failed)]:
        g.add_node(name, fn)

    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", after_input_guard, ["planner", "blocked"])
    g.add_conditional_edges("planner", after_planner, ["analyzer", "sql_writer", "unanswerable"])
    g.add_conditional_edges("analyzer", after_analyzer, ["sql_writer", "insight"])
    g.add_edge("sql_writer", "validator")
    g.add_conditional_edges("validator", after_validator, ["insight", "sql_writer", "failed"])
    g.add_edge("insight", "output_guard")
    g.add_conditional_edges("output_guard", after_output_guard, ["insight", END])
    for terminal in ("blocked", "unanswerable", "failed"):
        g.add_edge(terminal, END)
    return g.compile(checkpointer=checkpointer)


def build_production_graph(checkpointer=None):
    """Real LLM, real DB, and the Prompt Guard classifier on the input guardrail."""
    return build_graph(guard=prompt_guard_score, checkpointer=checkpointer)


def run_pipeline(question: str, today: date | None = None, graph=None,
                 thread_id: str | None = None) -> AnalystState:
    graph = graph or build_production_graph()
    config = {"configurable": {"thread_id": thread_id}} if thread_id else None
    return graph.invoke(new_turn(question, today), config)
