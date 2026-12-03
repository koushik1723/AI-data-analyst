"""SQL writer agent: turns the question + plan into one PostgreSQL SELECT.

The retry loop lives in the graph (app/graph.py): when validation or execution fails,
the error is appended to this agent's conversation and it is called again.
"""
import re
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import text

from app.db import readonly_engine

SQL_WRITER_PROMPT = """You are a careful data analyst who writes PostgreSQL queries.

Write exactly one read-only SELECT query that answers the user's question using only the
tables and columns below. Return it in a single ```sql code block, with no other text.
A plan from a planning step is included with the question; follow it unless it is wrong.

Rules:
- Use only the listed tables and columns; never select personal data such as emails.
- Name columns explicitly (no SELECT * on base tables) and give computed columns clear aliases.
- Return the numbers that support the answer, not just labels: for comparisons, include
  each period's value and the change (absolute and percent), for all relevant groups,
  ordered so the answer comes first.
- Round money to 2 decimals.
- Relative dates ("last month", "this year") are relative to the date given with the question;
  "last month" means the previous full calendar month.

Schema:
{schema}"""

_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def first_message(question: str, today: str, plan_text: str, history_text: str = "") -> dict:
    return {
        "role": "user",
        "content": f"{history_text}Today's date: {today}\nQuestion: {question}\nPlan: {plan_text}",
    }


def feedback_message(error: str) -> dict:
    return {
        "role": "user",
        "content": f"That query failed. {error}\nFix it and return the corrected query "
                   "in a single ```sql code block.",
    }


def extract_sql(reply: str) -> str:
    match = _SQL_BLOCK.search(reply)
    return (match.group(1) if match else reply).strip()


def _jsonable(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def run_sql(sql: str) -> tuple[list[str], list[list]]:
    """Run as analyst_ro; values converted to JSON-friendly types."""
    with readonly_engine.connect() as conn:
        result = conn.execute(text(sql))
        return list(result.keys()), [[_jsonable(v) for v in r] for r in result.fetchall()]
