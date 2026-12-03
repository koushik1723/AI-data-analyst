"""SQL agent tests with a scripted fake LLM: no API key or cost needed."""
from datetime import date

from app.sql_agent import MAX_RETRIES, answer_question, extract_sql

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


class FakeLLM:
    """Returns scripted replies in order and records what it was sent."""

    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def __call__(self, system: str, messages: list[dict]) -> str:
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


def fake_schema() -> str:
    return "regions(id integer, name character varying)"


def test_extract_sql_from_code_block_and_plain_text():
    assert extract_sql("Here:\n```sql\nSELECT 1\n```") == "SELECT 1"
    assert extract_sql("```\nSELECT 2\n```") == "SELECT 2"
    assert extract_sql("  SELECT 3  ") == "SELECT 3"


def test_answers_on_first_try_against_real_db():
    llm = FakeLLM(WEST_DROP_SQL)
    result = answer_question("Which region's sales dropped last month?", llm=llm,
                             today=date(2026, 12, 3))
    assert result.ok, result.error
    assert result.attempts == 1
    assert result.columns == ["region", "prev", "last"]
    assert result.rows[0][0] == "West"  # biggest drop sorts first
    assert "Today's date: 2026-12-03" in llm.calls[0][0]["content"]


def test_retries_after_validator_rejection():
    llm = FakeLLM("```sql\nSELECT email FROM customers\n```",
                  "```sql\nSELECT name FROM regions\n```")
    result = answer_question("list regions", llm=llm, run=lambda sql: (["name"], [["West"]]),
                             schema=fake_schema)
    assert result.ok and result.attempts == 2
    feedback = llm.calls[1][-1]["content"]
    assert "Validation failed" in feedback and "email" in feedback


def test_retries_after_database_error():
    llm = FakeLLM("```sql\nSELECT nme FROM regions\n```",
                  "```sql\nSELECT name FROM regions\n```")
    result = answer_question("list regions", llm=llm, schema=fake_schema)
    assert result.ok and result.attempts == 2
    assert "Database error" in llm.calls[1][-1]["content"]
    assert len(result.rows) == 5


def test_gives_up_after_max_retries():
    llm = FakeLLM(*["```sql\nDROP TABLE orders\n```"] * (MAX_RETRIES + 1))
    result = answer_question("drop it", llm=llm, schema=fake_schema)
    assert not result.ok
    assert result.attempts == MAX_RETRIES + 1
    assert "Only SELECT" in result.error
