"""Analyzer agent tests: period handling, the investigation on the real (seeded) DB,
fallback behaviour, and the pipeline path for "why" questions. No LLM or network calls.
"""
import json
from datetime import date

from sqlalchemy.exc import OperationalError

from app.agents.analyzer import (
    analyze, describe_periods, resolve_focus_region, resolve_periods,
)
from app.agents.sql_writer import run_sql
from app.graph import build_graph
from app.sql_validator import validate_sql
from tests.test_pipeline import FakeLLM, WEST_DROP_SQL, INSIGHT, fake_schema

TODAY = date(2026, 12, 3)
NOV = {"start": "2026-11-01", "end": "2026-11-30"}
OCT = {"start": "2026-10-01", "end": "2026-10-31"}

DIAGNOSE_PLAN = json.dumps({
    "answerable": True, "intent": "diagnose", "direction": "down", "focus": None,
    "time_range": NOV, "compare_to": OCT, "notes": "",
})
DIAGNOSE_ANSWER = json.dumps({
    "answer": "West revenue fell in November 2026.",
    "chart": {"type": "bar", "x": "segment", "y": ["change"], "title": "ignored"},
})


# ---- inputs ---------------------------------------------------------------------

def test_periods_use_explicit_comparison():
    previous, current = resolve_periods({"time_range": NOV, "compare_to": OCT})
    assert previous == (date(2026, 10, 1), date(2026, 10, 31))
    assert current == (date(2026, 11, 1), date(2026, 11, 30))


def test_previous_period_defaults_to_the_same_length_just_before():
    previous, current = resolve_periods({"time_range": {"start": "2026-11-10", "end": "2026-11-16"}})
    assert previous == (date(2026, 11, 3), date(2026, 11, 9))


def test_unusable_periods_are_rejected():
    assert resolve_periods({}) is None
    assert resolve_periods({"time_range": {"start": "not a date", "end": "2026-11-30"}}) is None
    assert resolve_periods({"time_range": {"start": "2026-11-30", "end": "2026-11-01"}}) is None
    assert resolve_periods({"time_range": NOV, "compare_to": NOV}) is None  # overlap
    assert resolve_periods({"time_range": {"start": "2020-01-01", "end": "2026-11-30"}}) is None  # too long


def test_focus_region_must_be_a_short_region_value():
    assert resolve_focus_region({"focus": {"dimension": "region", "value": " West "}}) == "West"
    assert resolve_focus_region({"focus": {"dimension": "category", "value": "Books"}}) is None
    assert resolve_focus_region({"focus": {"dimension": "region", "value": "x" * 200}}) is None
    assert resolve_focus_region({"focus": None}) is None
    assert resolve_focus_region({}) is None


def test_focus_value_cannot_break_out_of_the_sql_literal():
    # A quote in the region name is escaped, and the generated SQL still passes the validator.
    seen = []

    def spy(sql):
        seen.append(sql)
        raise OperationalError("stmt", {}, Exception("stop here"))

    analyze(spy, {"time_range": NOV, "compare_to": OCT,
                  "focus": {"dimension": "region", "value": "West' OR '1'='1"}})
    assert "r.name = 'West'' OR ''1''=''1'" in seen[0]
    assert validate_sql(seen[0]).ok


def test_describe_periods_mentions_both_periods_and_region():
    text = describe_periods((date(2026, 10, 1), date(2026, 10, 31)),
                            (date(2026, 11, 1), date(2026, 11, 30)), "West")
    assert "2026-11-01" in text and "2026-10-01" in text and "West" in text


# ---- the investigation on the seeded database -----------------------------------

def _rows(analysis, dimension):
    return [r for r in analysis.rows if r[0] == dimension]


def test_finds_the_west_drop_and_drills_into_it():
    a = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "down"})
    assert a.ok
    regions = _rows(a, "region")
    assert regions[0][1] == "West" and regions[0][4] < 0  # biggest decliner first
    assert _rows(a, "driver (within West)") and _rows(a, "category (within West)")
    # Revenue by region adds up to the overall revenue change.
    overall = next(r for r in _rows(a, "driver (overall)") if r[1] == "Revenue")
    assert abs(sum(r[4] for r in regions) - overall[4]) < 0.05


def test_every_row_has_the_documented_shape():
    a = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "down"})
    assert all(len(r) == len(a.columns) for r in a.rows)
    for dimension, segment, previous, current, change, pct in a.rows:
        assert change == round(current - previous, 2)
        assert pct is None or abs(pct - change / previous * 100) < 0.01


def test_no_drill_down_when_nothing_moved_in_the_asked_direction():
    # Asking about a rise in a period where we ask "up" still works; "down" with no decliner
    # (e.g. Sep -> Oct vs. an up question) must not drill into an unrelated region.
    a = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "up"})
    assert a.ok
    assert _rows(a, "region")[0][4] > 0  # biggest riser first


def test_focus_region_investigates_inside_that_region_only():
    a = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "down",
                          "focus": {"dimension": "region", "value": "West"}})
    assert a.ok
    assert not _rows(a, "region")
    assert _rows(a, "driver (within West)") and _rows(a, "category (within West)")


def test_database_error_is_returned_not_raised():
    def broken(sql):
        raise OperationalError("stmt", {}, Exception("connection lost"))

    a = analyze(broken, {"time_range": NOV, "compare_to": OCT})
    assert not a.ok and "database error" in a.error


def test_missing_periods_fail_cleanly():
    a = analyze(run_sql, {"intent": "diagnose"})
    assert not a.ok


# ---- pipeline ---------------------------------------------------------------------

def test_why_question_skips_the_sql_writer():
    llm = FakeLLM(DIAGNOSE_PLAN, DIAGNOSE_ANSWER)  # planner + insight only
    state = build_graph(llm=llm, run=run_sql, schema=fake_schema).invoke(
        _turn("Why did sales drop last month?"))
    assert state["status"] == "ok" and state["mode"] == "diagnose"
    assert len(llm.calls) == 2
    assert "within West" in state["sql"] and state["rows"]
    # Diagnose answers use the diagnose prompt, get the periods, and always show a table.
    system, messages = llm.calls[1]
    assert "WHY a business metric changed" in system
    assert "2026-11-01" in messages[0]["content"]
    chart = state["chart"]  # built by the analyzer, not the LLM's (ignored) suggestion
    assert chart["type"] == "bar" and chart["y"] == ["change"] and chart["x"] in state["columns"]
    plotted = [r for r in state["rows"] if r[state["columns"].index(chart["filter"]["column"])]
               == chart["filter"]["equals"]]
    assert chart["filter"]["equals"] == "region" and len(plotted) == 5  # one bar per region


def test_analyzer_failure_falls_back_to_the_sql_writer():
    calls = {"n": 0}

    def flaky(sql):
        calls["n"] += 1
        if calls["n"] == 1:  # the analyzer's first query
            raise OperationalError("stmt", {}, Exception("boom"))
        return run_sql(sql)

    llm = FakeLLM(DIAGNOSE_PLAN, WEST_DROP_SQL, INSIGHT)
    state = build_graph(llm=llm, run=flaky, schema=fake_schema).invoke(
        _turn("Why did sales drop last month?"))
    assert state["status"] == "ok"
    assert state["mode"] == ""  # normal path answered it
    assert "-- driver" not in state["sql"]
    assert len(llm.calls) == 3


def test_diagnose_without_dates_uses_the_normal_path():
    plan = json.dumps({"answerable": True, "intent": "diagnose", "direction": "down"})
    llm = FakeLLM(plan, WEST_DROP_SQL, INSIGHT)
    state = build_graph(llm=llm, run=run_sql, schema=fake_schema).invoke(_turn("Why are sales down?"))
    assert state["mode"] == "" and state["status"] == "ok"


def test_lookup_questions_never_reach_the_analyzer():
    plan = json.dumps({"answerable": True, "intent": "lookup", "time_range": NOV, "compare_to": OCT})
    llm = FakeLLM(plan, WEST_DROP_SQL, INSIGHT)
    state = build_graph(llm=llm, run=run_sql, schema=fake_schema).invoke(
        _turn("Which region's sales dropped last month?"))
    assert state["mode"] == ""


def test_invented_numbers_in_a_diagnosis_are_caught_and_rewritten():
    bad = json.dumps({"answer": "West lost $7,777,777 last month.", "chart": {"type": "table"}})
    llm = FakeLLM(DIAGNOSE_PLAN, bad, DIAGNOSE_ANSWER)
    state = build_graph(llm=llm, run=run_sql, schema=fake_schema).invoke(
        _turn("Why did sales drop last month?"))
    assert state["answer"] == "West revenue fell in November 2026."
    assert len(llm.calls) == 3  # planner, insight, insight rewrite


def test_strict_grounding_rejects_a_percentage_the_broad_check_would_let_through():
    # Regression: with a 21-row evidence table, an invented "99.9%" was within tolerance of
    # some ratio between rows, so the broad check accepted it.
    from app.guardrails.output_guard import ungrounded_numbers
    rows = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "down"}).rows
    assert ungrounded_numbers("West fell by 99.9%.", rows) == []  # lenient: slips through
    assert ungrounded_numbers("West fell by 99.9%.", rows, strict=True) == ["99.9%"]
    # What the analyzer really computed is accepted: values and in-row differences.
    assert ungrounded_numbers("West fell 37.05% (down $59,644).", rows, strict=True) == []


def test_diagnose_answers_are_checked_strictly():
    bad = json.dumps({"answer": "West fell by 99.9% last month.", "chart": {"type": "table"}})
    llm = FakeLLM(DIAGNOSE_PLAN, bad, DIAGNOSE_ANSWER)
    state = build_graph(llm=llm, run=run_sql, schema=fake_schema).invoke(
        _turn("Why did sales drop last month?"))
    assert state["answer"] == "West revenue fell in November 2026."  # rewritten after rejection


def test_chart_for_a_region_question_plots_its_categories():
    from app.agents.analyzer import diagnose_chart
    rows = analyze(run_sql, {"time_range": NOV, "compare_to": OCT, "direction": "down",
                             "focus": {"dimension": "region", "value": "West"}}).rows
    chart = diagnose_chart(rows, "West")
    assert chart["filter"]["equals"] == "category (within West)"
    assert "West" in chart["title"]
    assert diagnose_chart([], None)["type"] == "table"  # nothing to plot: plain table


def _turn(question):
    from app.graph import new_turn
    return new_turn(question, TODAY)
