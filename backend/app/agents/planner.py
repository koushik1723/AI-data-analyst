"""Planner agent: understands the question before any SQL is written."""
import json
from typing import Callable

from app.llm_json import parse_json_reply

PLANNER_PROMPT = """You plan how to answer business questions from a sales database.
You do not write SQL. Read the question and the schema, then return a JSON object:

{{
  "standalone_question": "the question rewritten to make sense on its own (see below)",
  "answerable": true or false,
  "intent": "lookup" or "diagnose",
  "direction": "down" or "up" or null,
  "focus": {{"dimension": "region", "value": "the region name"}} or null,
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
- Earlier turns of the conversation may be included. If the question is a follow-up
  ("and the month before?", "break that down by category"), resolve it into a complete
  standalone_question using those turns, with explicit dates. Otherwise repeat the question.
- Dates are inclusive. Resolve relative dates against the date given with the question;
  "last month" is the previous full calendar month, and a "drop" or "change" compares it with
  the month before.
- intent "diagnose": the user asks WHY a number changed or what caused / drove / is behind a
  drop or rise ("why did sales drop?", "what is behind the decline in the West?", "reason for
  the fall"). Everything else is "lookup", including "which region dropped?" (that asks where,
  not why). For diagnose also fill time_range (the period that changed) and compare_to (the
  equal-length period right before it), with explicit dates. direction is "down" for a drop /
  decline / fall / low, "up" for a rise / growth / spike, else null. focus is set only when the
  question is about one specific region (a follow-up like "why?" after a West answer counts);
  otherwise null. If the question is about one product, category or customer, use "lookup".
- Not answerable: the data does not exist in the schema (e.g. marketing spend, website
  visits), the question asks for personal data such as customer emails, or it asks to change
  data. Do not refuse just because a question is vague; state your assumption in "notes".
- Return only the JSON object.

Schema:
{schema}"""

# If the planner's reply can't be parsed, let the SQL writer try on its own.
FALLBACK_PLAN = {"answerable": True, "notes": "planner output unavailable"}

HISTORY_TURNS_IN_PROMPT = 3
_MAX_SQL_CHARS = 1500


def history_as_text(history: list[dict] | None) -> str:
    """Compact text of the last few turns, for prompts. Empty string if no history."""
    turns = (history or [])[-HISTORY_TURNS_IN_PROMPT:]
    if not turns:
        return ""
    lines = ["Earlier in this conversation:"]
    for i, t in enumerate(turns, 1):
        lines.append(f"{i}. Question: {t.get('question')}")
        if t.get("sql"):
            lines.append(f"   SQL: {t['sql'][:_MAX_SQL_CHARS]}")
        lines.append(f"   Answer: {t.get('answer')}")
    return "\n".join(lines) + "\n\n"


def plan_question(
    llm: Callable[[str, list[dict]], str],
    schema: str,
    question: str,
    today: str,
    history: list[dict] | None = None,
) -> dict:
    reply = llm(
        PLANNER_PROMPT.format(schema=schema),
        [{"role": "user",
          "content": f"{history_as_text(history)}Today's date: {today}\nQuestion: {question}"}],
    )
    plan = parse_json_reply(reply)
    if not plan or not isinstance(plan.get("answerable"), bool):
        plan = dict(FALLBACK_PLAN)
    sq = plan.get("standalone_question")
    if not isinstance(sq, str) or not sq.strip():
        plan["standalone_question"] = question
    return plan


def plan_as_text(plan: dict) -> str:
    hidden = ("answerable", "reason", "standalone_question")
    return json.dumps({k: v for k, v in plan.items() if k not in hidden})
