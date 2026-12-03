"""Ask the SQL agent a question from the terminal.

Run from backend/:  python ask.py "Which region's sales dropped last month?"
"""
import sys

from app.sql_agent import answer_question


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit('Usage: python ask.py "your question"')
    result = answer_question(" ".join(sys.argv[1:]))

    print(f"\nSQL (attempt {result.attempts}):\n{result.sql}\n")
    if not result.ok:
        sys.exit(f"Failed: {result.error}")

    print(" | ".join(result.columns))
    for row in result.rows[:20]:
        print(" | ".join(str(v) for v in row))
    if len(result.rows) > 20:
        print(f"... {len(result.rows) - 20} more rows")


if __name__ == "__main__":
    main()
