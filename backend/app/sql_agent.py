"""SQL agent: question -> SQL -> validate -> run as analyst_ro, retrying on errors.

Errors from the validator or the database are fed back to the model so it can fix its
query. At most MAX_RETRIES retries (CLAUDE.md), then it gives up with the last error.
"""
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import readonly_engine
from app.llm import complete
from app.schema import schema_context
from app.sql_validator import validate_sql

MAX_RETRIES = 2

SYSTEM_PROMPT = """You are a careful data analyst who writes PostgreSQL queries.

Write exactly one read-only SELECT query that answers the user's question using only the
tables and columns below. Return it in a single ```sql code block, with no other text.

Rules:
- Use only the listed tables and columns; never select personal data such as emails.
- Name columns explicitly (no SELECT * on base tables) and give computed columns clear aliases.
- Return the numbers that support the answer, not just labels: for comparisons, include
  each period's value and the change (absolute and percent), for all relevant groups,
  ordered so the answer comes first.
- Round money to 2 decimals.
- Relative dates ("last month", "this year") are relative to the date given with the question;
  "last month" means the previous full calendar month.
- If the question cannot be answered from this schema, return: SELECT 'unanswerable' AS reason

Schema:
{schema}"""

_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass
class AgentResult:
    question: str
    ok: bool
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    attempts: int = 0
    error: str | None = None


def extract_sql(reply: str) -> str:
    match = _SQL_BLOCK.search(reply)
    return (match.group(1) if match else reply).strip()


def run_sql(sql: str) -> tuple[list[str], list[list]]:
    with readonly_engine.connect() as conn:
        result = conn.execute(text(sql))
        return list(result.keys()), [list(r) for r in result.fetchall()]


def answer_question(
    question: str,
    llm: Callable[[str, list[dict]], str] = complete,
    run: Callable[[str], tuple[list[str], list[list]]] = run_sql,
    schema: Callable[[], str] = schema_context,
    today: date | None = None,
) -> AgentResult:
    system = SYSTEM_PROMPT.format(schema=schema())
    today = today or date.today()
    messages: list[dict] = [
        {"role": "user", "content": f"Today's date: {today.isoformat()}\nQuestion: {question}"}
    ]
    result = AgentResult(question=question, ok=False)

    for attempt in range(1, MAX_RETRIES + 2):
        result.attempts = attempt
        reply = llm(system, messages)
        candidate = extract_sql(reply)
        messages.append({"role": "assistant", "content": reply})

        check = validate_sql(candidate)
        if not check.ok:
            result.sql, result.error = candidate, f"Validation failed: {check.error}"
        else:
            result.sql = check.sql
            try:
                result.columns, result.rows = run(check.sql)
                result.ok, result.error = True, None
                return result
            except SQLAlchemyError as e:
                detail = str(getattr(e, "orig", e)).strip().splitlines()[0]
                result.error = f"Database error: {detail}"

        messages.append(
            {"role": "user",
             "content": f"That query failed. {result.error}\nFix it and return the corrected "
                        "query in a single ```sql code block."}
        )

    return result
