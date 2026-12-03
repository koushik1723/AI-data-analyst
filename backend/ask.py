"""Ask the analyst pipeline a question from the terminal.

Run from backend/:  python ask.py "Which region's sales dropped last month?"
"""
import json
import sys

from app.graph import run_pipeline


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit('Usage: python ask.py "your question"')
    state = run_pipeline(" ".join(sys.argv[1:]))

    print(f"\nPlan: {json.dumps(state.get('plan'), indent=2)}")
    if state.get("sql"):
        print(f"\nSQL (attempt {state.get('attempts')}):\n{state['sql']}")
    if state.get("rows"):
        print("\n" + " | ".join(state["columns"]))
        for row in state["rows"][:20]:
            print(" | ".join(str(v) for v in row))
        if len(state["rows"]) > 20:
            print(f"... {len(state['rows']) - 20} more rows")
    print(f"\nStatus: {state.get('status')}")
    print(f"Answer: {state.get('answer')}")
    if state.get("chart"):
        print(f"Chart:  {json.dumps(state['chart'])}")


if __name__ == "__main__":
    main()
