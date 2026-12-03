"""Output guardrail: runs on the final answer before it reaches the user.

1. PII masking: emails / phone numbers in the answer or result cells are masked.
   (The SQL validator already blocks the email column; this is defence in depth.)
2. Grounding: every number in the answer must be traceable to the result rows, either
   directly or as a simple derivation (difference, percent change, share, column total).
   Ungrounded numbers suggest the model made something up.
"""
import re
from itertools import combinations

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\w.])\+?\d{1,3}?[\s.-]?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\d])")

_DASHES = str.maketrans({"‑": "-", "‒": "-", "–": "-", "−": "-"})
_NUMBER = re.compile(
    # Commas only as thousands separators ("1,974"), so "2026," at a clause end stays "2026".
    r"(?<![\w.])\$?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(%|k\b|thousand\b|m\b|million\b|bn\b|b\b|billion\b)?",
    re.IGNORECASE,
)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6,
          "b": 1e9, "bn": 1e9, "billion": 1e9}
MAX_ROWS_CHECKED = 50


# ---- PII ---------------------------------------------------------------------

def mask_pii(text: str) -> tuple[str, int]:
    text, n1 = EMAIL.subn("[email hidden]", text)
    text, n2 = PHONE.subn("[phone hidden]", text)
    return text, n1 + n2


def mask_rows(rows: list[list]) -> tuple[list[list], int]:
    total, masked = 0, []
    for row in rows:
        new_row = []
        for value in row:
            if isinstance(value, str):
                value, n = mask_pii(value)
                total += n
            new_row.append(value)
        masked.append(new_row)
    return masked, total


# ---- grounding -----------------------------------------------------------------

def _numbers_in(text: str) -> list[tuple[str, float, float]]:
    """(original text, value, tolerance) for each number worth checking."""
    found = []
    for m in _NUMBER.finditer(text.translate(_DASHES)):
        raw, unit = m.group(1).replace(",", ""), (m.group(2) or "").lower()
        try:
            value = float(raw)
        except ValueError:
            continue
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        scale = _SCALE.get(unit, 1.0)
        # Skip things that are rarely data: years, and small whole numbers like
        # "top 5", "3 months", day-of-month. (Trade-off: small counts aren't checked.)
        # A thousands separator means it's not a year: "1,974" is checked.
        is_year = 1900 <= value <= 2100 and "," not in m.group(1)
        if not unit and decimals == 0 and (value <= 31 or is_year):
            continue
        found.append((m.group(0).strip(), value * scale, 0.5 * 10 ** -decimals * scale))
    return found


def _candidates(rows: list[list]) -> set[float]:
    rows = rows[:MAX_ROWS_CHECKED]
    numeric_rows = [[float(v) for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)]
                    for r in rows]
    values: set[float] = set()
    for nums in numeric_rows:
        values.update(abs(v) for v in nums)
        for a, b in combinations(nums, 2):  # within a row: diff, % change, ratio
            values.add(abs(a - b))
            for x, y in ((a, b), (b, a)):
                if y:
                    values.add(abs((x - y) / y * 100))
                    values.add(abs(x / y * 100))
    width = max((len(r) for r in numeric_rows), default=0)
    for col in range(width):  # within a column: totals, shares, gaps between rows
        column = [r[col] for r in numeric_rows if len(r) > col]
        total = sum(column)
        values.add(abs(total))
        for a, b in combinations(column, 2):
            values.add(abs(a - b))
            if b:
                values.add(abs((a - b) / b * 100))
                values.add(abs(a / b))
        if total:
            values.update(abs(v / total * 100) for v in column)
    return values


def _strict_candidates(rows: list[list]) -> set[float]:
    """Only values that appear in the rows, and differences between two values of one row.
    For evidence tables that already contain every number the answer needs (change, change %):
    the broad derivations above get so dense there that an invented percentage would match."""
    values: set[float] = set()
    for r in rows[:MAX_ROWS_CHECKED]:
        nums = [float(v) for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)]
        values.update(abs(v) for v in nums)
        values.update(abs(a - b) for a, b in combinations(nums, 2))
    return values


def ungrounded_numbers(answer: str, rows: list[list], question: str = "",
                       strict: bool = False) -> list[str]:
    """Numbers in the answer that can't be traced to the rows (or the question).
    strict=True accepts only values present in the rows (see _strict_candidates)."""
    candidates = _strict_candidates(rows) if strict else _candidates(rows)
    in_question = {v for _, v, _ in _numbers_in(question)}
    missing = []
    for text, value, tol in _numbers_in(answer):
        value = abs(value)
        if value in in_question:
            continue
        tolerance = lambda c: max(tol, 0.005 * c)  # noqa: E731 - rounding in prose
        if not any(abs(value - c) <= tolerance(c) for c in candidates):
            missing.append(text)
    return missing
