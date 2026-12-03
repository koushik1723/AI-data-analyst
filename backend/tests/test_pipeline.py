"""Pipeline tests with a scripted fake LLM: no API key or cost needed.

Replies are consumed in call order: planner, sql_writer (once per attempt), insight.
"""
import json
from datetime import date

from app.agents.sql_writer import extract_sql
from app.graph import MAX_RETRIES, build_graph, run_pipeline
from app.llm_json import parse_json_reply

TODAY = date(2026, 12, 3)

PLAN = json.dumps({
    "answerable": True, "metric": "revenue", "tables": ["orders", "customers", "regions"],
    "time_range": {"start": "2026-11-01", "end": "2026-11-30"},
    "compare_to": {"start": "2026-10-01", "end": "2026-10-31"},
    "group_by": ["regions.name"], "filters": [], "notes": "",
})

WEST_DROP_SQL = """```sql
WITH monthly AS (
  SELECT r.name AS region,
         ROUND(SUM(o.total) FILTER (WHERE o.order_date >= DATE '2026-10-01'
                                      AND o.order_date <  DATE '2026-11-01'), 2) AS prev,
         ROUND(SUM(o.total) FILTER (WHERE o.order_date >= DATE '2026-11-01'
                                      AND o.order_date <  DATE '2026-12-01'), 2) AS last
  FROM orders o
  JOIN customers c ON c.id = o.customer_id
  JOIN regions r ON r.id = c.region_id
  WHERE o.status = 'completed'
  GROUP BY r.name
)
SELECT region, prev, last FROM monthly ORDER BY last - prev
```"""

INSIGHT = json.dumps({
    "answer": "West had the biggest sales drop in November 2026.",
    "chart": {"type": "bar", "x": "region", "y": ["prev", "last"], "title": "Sales by region"},
})


class FakeLLM:
    """Returns scripted replies in order and records (system, messages) per call."""

    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict]]] = []

    def __call__(self, system: str, messages: list[dict]) -> str:
        self.calls.append((system, [dict(m) for m in messages]))
        return self.replies.pop(0)


def fake_schema() -> str:
    return "regions(id integer, name character varying)"


def regions_only(sql: str):
    return ["name"], [["West"]]


# ---- helpers -----------------------------------------------------------------

def test_extract_sql_from_code_block_and_plain_text():
    assert extract_sql("Here:\n```sql\nSELECT 1\n```") == "SELECT 1"
    assert extract_sql("```\nSELECT 2\n```") == "SELECT 2"
    assert extract_sql("  SELECT 3  ") == "SELECT 3"


def test_parse_json_reply_variants():
    assert parse_json_reply('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_reply('Sure! {"a": 2} hope that helps') == {"a": 2}
    assert parse_json_reply("no json here") is None


# ---- graph paths -------------------------------------------------------------

def test_happy_path_against_real_db():
    llm = FakeLLM(PLAN, WEST_DROP_SQL, INSIGHT)
    state = run_pipeline("Which region's sales dropped last month?", TODAY, build_graph(llm=llm))

    assert state["status"] == "ok"
    assert state["attempts"] == 1
    assert state["columns"] == ["region", "prev", "last"]
    assert state["rows"][0][0] == "West"
    assert isinstance(state["rows"][0][1], float)  # Decimal converted for JSON
    assert state["answer"].startswith("West")
    assert state["chart"]["type"] == "bar"
    # planner saw the date; SQL writer saw the plan
    assert "Today's date: 2026-12-03" in llm.calls[0][1][0]["content"]
    assert "Plan:" in llm.calls[1][1][0]["content"]


def test_retries_after_validator_rejection():
    llm = FakeLLM(PLAN, "```sql\nSELECT email FROM customers\n```",
                  "```sql\nSELECT name FROM regions\n```", INSIGHT)
    state = run_pipeline("list regions", TODAY,
                         build_graph(llm=llm, run=regions_only, schema=fake_schema))
    assert state["status"] == "ok" and state["attempts"] == 2
    feedback = llm.calls[2][1][-1]["content"]
    assert "Validation failed" in feedback and "email" in feedback


def test_retries_after_database_error():
    llm = FakeLLM(PLAN, "```sql\nSELECT nme FROM regions\n```",
                  "```sql\nSELECT name FROM regions\n```", INSIGHT)
    state = run_pipeline("list regions", TODAY, build_graph(llm=llm, schema=fake_schema))
    assert state["status"] == "ok" and state["attempts"] == 2
    assert "Database error" in llm.calls[2][1][-1]["content"]
    assert len(state["rows"]) == 5


def test_fails_after_max_retries_without_calling_insight():
    bad = "```sql\nDROP TABLE orders\n```"
    llm = FakeLLM(PLAN, *[bad] * (MAX_RETRIES + 1))
    state = run_pipeline("drop it", TODAY, build_graph(llm=llm, schema=fake_schema))
    assert state["status"] == "failed"
    assert state["attempts"] == MAX_RETRIES + 1
    assert len(llm.calls) == 1 + MAX_RETRIES + 1  # planner + attempts, no insight call


def test_unanswerable_stops_before_sql():
    plan = json.dumps({"answerable": False, "reason": "We don't track marketing spend."})
    llm = FakeLLM(plan)
    state = run_pipeline("What was our ad spend?", TODAY, build_graph(llm=llm, schema=fake_schema))
    assert state["status"] == "unanswerable"
    assert state["answer"] == "We don't track marketing spend."
    assert len(llm.calls) == 1


def test_bad_chart_columns_fall_back_to_table():
    insight = json.dumps({"answer": "Regions listed.",
                          "chart": {"type": "bar", "x": "made_up", "y": ["nope"]}})
    llm = FakeLLM(PLAN, "```sql\nSELECT name FROM regions\n```", insight)
    state = run_pipeline("list regions", TODAY,
                         build_graph(llm=llm, run=regions_only, schema=fake_schema))
    assert state["chart"]["type"] == "table"


def test_unparseable_planner_output_still_answers():
    llm = FakeLLM("I think you want revenue!", "```sql\nSELECT name FROM regions\n```", INSIGHT)
    state = run_pipeline("list regions", TODAY,
                         build_graph(llm=llm, run=regions_only, schema=fake_schema))
    assert state["status"] == "ok"


# ---- conversation memory -------------------------------------------------------

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app.graph import MAX_HISTORY_TURNS, keep_recent_turns  # noqa: E402


def test_follow_up_sees_history_and_turn_state_is_reset():
    plan2 = json.dumps({"answerable": True,
                        "standalone_question": "Which region's sales dropped in October 2026?"})
    llm = FakeLLM(
        # turn 1: one rejected query, then a good one
        PLAN, "```sql\nSELECT email FROM customers\n```", "```sql\nSELECT name FROM regions\n```",
        INSIGHT,
        # turn 2: follow-up
        plan2, "```sql\nSELECT name FROM regions\n```", INSIGHT,
    )
    graph = build_graph(llm=llm, run=regions_only, schema=fake_schema,
                        checkpointer=InMemorySaver())

    s1 = run_pipeline("Which region's sales dropped last month?", TODAY, graph, thread_id="t1")
    assert s1["attempts"] == 2

    s2 = run_pipeline("and the month before?", TODAY, graph, thread_id="t1")
    planner_input = llm.calls[4][1][0]["content"]
    assert "Earlier in this conversation" in planner_input
    assert "Which region's sales dropped last month?" in planner_input
    writer_messages = llm.calls[5][1]
    assert len(writer_messages) == 1                     # previous turn's retries not carried over
    assert "October 2026" in writer_messages[0]["content"]  # standalone question used
    assert s2["attempts"] == 1
    assert len(s2["history"]) == 2


def test_separate_threads_do_not_share_history():
    llm = FakeLLM(PLAN, "```sql\nSELECT name FROM regions\n```", INSIGHT,
                  PLAN, "```sql\nSELECT name FROM regions\n```", INSIGHT)
    graph = build_graph(llm=llm, run=regions_only, schema=fake_schema,
                        checkpointer=InMemorySaver())
    run_pipeline("list regions", TODAY, graph, thread_id="a")
    run_pipeline("list regions again", TODAY, graph, thread_id="b")
    assert "Earlier in this conversation" not in llm.calls[3][1][0]["content"]


def test_history_is_capped():
    turns = [{"question": str(i)} for i in range(MAX_HISTORY_TURNS + 5)]
    kept = keep_recent_turns(turns[:-1], turns[-1:])
    assert len(kept) == MAX_HISTORY_TURNS and kept[-1]["question"] == turns[-1]["question"]
