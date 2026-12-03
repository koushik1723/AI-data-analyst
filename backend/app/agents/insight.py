"""Insight agent: explains the query result in plain English and picks a chart."""
import json
from typing import Callable

from app.llm_json import parse_json_reply

MAX_ROWS_FOR_LLM = 50
CHART_TYPES = {"bar", "line", "pie", "kpi", "table"}

INSIGHT_PROMPT = """You explain database query results to busy business managers.

You get a question, the SQL that was run, and its result rows. Return a JSON object:

{
  "answer": "1-3 plain-English sentences that directly answer the question",
  "chart": {"type": "bar|line|pie|kpi|table", "x": "column for categories or time",
            "y": ["numeric column(s) to plot"], "title": "short chart title"}
}

Rules for the answer:
- Lead with the direct answer, then the key supporting number(s).
- Use only numbers that appear in the rows. Never invent or estimate values.
- Name the time period. Format money like $12,345 and percentages like -37.1%.
- If the rows are empty, say no matching data was found.

Rules for the chart:
- line: values over time (x is a date/month column).
- bar: comparing categories or groups.
- pie: share of a total, only with 2-6 categories.
- kpi: a single number (one row, one value); x is null, y is that column.
- table: anything else, or when no chart helps.
- x and y must be column names from the result exactly as given.

Return only the JSON object."""


DIAGNOSE_PROMPT = """You explain to busy business managers WHY a business metric changed.

You get the question, the SQL that was run, and evidence rows from a fixed investigation of
revenue between a previous and a current period. Columns: dimension, segment, previous,
current, change, change_pct. Dimensions: "driver (overall)" (revenue, completed orders,
average order value, cancelled/returned orders), "region", and drill-downs "driver (within X)"
and "category (within X)" for the region that moved most. Return a JSON object:

{
  "answer": "3-5 plain-English sentences",
  "chart": {"type": "table", "x": null, "y": [], "title": ""}
}

Rules for the answer:
- Say what changed first, with the periods and the numbers (previous, current, change %).
- Then WHERE: which segments moved and which way. If the company total moved the opposite way
  from the question (e.g. total up, one region down), say so plainly.
- Then HOW: revenue = orders x average order value, so say whether the move came mostly from
  fewer/more orders or from smaller/bigger orders, and whether it is spread across
  categories or concentrated in one. Mention cancellations or returns only if they changed a lot.
- Be honest about limits: the data shows where and how the change happened, not outside
  causes (marketing, pricing, stock, competitors, seasonality). Say what you can't tell, in
  one short sentence, and suggest one thing to check next.
- Use only numbers that appear in the rows, or simple differences of them. Never invent values.
  Format money like $12,345 and percentages like -37.1%.

Return only the JSON object."""


def _fallback(rows: list[list]) -> dict:
    answer = "No matching data was found." if not rows else "Here are the results."
    return {"answer": answer, "chart": {"type": "table", "x": None, "y": [], "title": ""}}


def _clean_chart(chart, columns: list[str]) -> dict:
    """Keep the chart only if it references real columns; otherwise show a table."""
    table = {"type": "table", "x": None, "y": [], "title": ""}
    if not isinstance(chart, dict) or chart.get("type") not in CHART_TYPES:
        return table
    y = chart.get("y") or []
    y = [y] if isinstance(y, str) else y
    x = chart.get("x")
    if chart["type"] != "table":
        if not y or any(col not in columns for col in y):
            return table
        if chart["type"] != "kpi" and x not in columns:
            return table
    return {"type": chart["type"], "x": x, "y": y, "title": str(chart.get("title") or "")}


def explain(
    llm: Callable[[str, list[dict]], str],
    question: str,
    sql: str,
    columns: list[str],
    rows: list[list],
    feedback: str | None = None,
    prompt: str = INSIGHT_PROMPT,
) -> dict:
    shown = rows[:MAX_ROWS_FOR_LLM]
    content = (
        f"Question: {question}\n\nSQL:\n{sql}\n\n"
        f"Columns: {json.dumps(columns)}\n"
        f"Rows ({len(shown)} of {len(rows)}):\n{json.dumps(shown, default=str)}"
    )
    if feedback:
        content += f"\n\nYour previous answer was rejected: {feedback}"
    parsed = parse_json_reply(llm(prompt, [{"role": "user", "content": content}]))
    if not parsed or not isinstance(parsed.get("answer"), str) or not parsed["answer"].strip():
        return _fallback(rows)
    return {"answer": parsed["answer"].strip(), "chart": _clean_chart(parsed.get("chart"), columns)}
