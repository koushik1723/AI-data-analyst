"""Planner agent: understands the question before any SQL is written."""
import json
from typing import Callable

from app.llm_json import parse_json_reply

PLANNER_PROMPT = """You plan how to answer business questions from a sales database.
You do not write SQL. Read the question and the schema, then return a JSON object:

{{
  "answerable": true or false,
  "reason": "if not answerable: one sentence the user will read explaining why",
  "metric": "what to measure, e.g. revenue = SUM(orders.total) of completed orders",
  "tables": ["tables needed"],
  "time_range": {{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}} or null,
  "compare_to": {{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}} or null,
  "group_by": ["dimensions, e.g. regions.name"],
  "filters": ["extra conditions"],
  "notes": "assumptions you made about an ambiguous question"
}}

Rules:
- Dates are inclusive. Resolve relative dates against the date given with the question;
  "last month" is the previous full calendar month, and a "drop" or "change" compares it with
  the month before.
- Not answerable: the data does not exist in the schema (e.g. marketing spend, website
  visits), the question asks for personal data such as customer emails, or it asks to change
  data. Do not refuse just because a question is vague; state your assumption in "notes".
- Return only the JSON object.

Schema:
{schema}"""

# If the planner's reply can't be parsed, let the SQL writer try on its own.
FALLBACK_PLAN = {"answerable": True, "notes": "planner output unavailable"}


def plan_question(
    llm: Callable[[str, list[dict]], str], schema: str, question: str, today: str
) -> dict:
    reply = llm(
        PLANNER_PROMPT.format(schema=schema),
        [{"role": "user", "content": f"Today's date: {today}\nQuestion: {question}"}],
    )
    plan = parse_json_reply(reply)
    if not plan or not isinstance(plan.get("answerable"), bool):
        return dict(FALLBACK_PLAN)
    return plan


def plan_as_text(plan: dict) -> str:
    return json.dumps({k: v for k, v in plan.items() if k not in ("answerable", "reason")})
