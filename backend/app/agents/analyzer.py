"""Analyzer agent: finds out WHY a metric changed between two periods.

Unlike the SQL writer, this agent does not ask an LLM for SQL. It runs a fixed set of
drill-down queries (built here, checked by the same validator, executed as the read-only user)
and computes the arithmetic in Python. The insight agent then only narrates the evidence.
That makes the investigation predictable, testable, and grounded: every number in the final
answer comes from the evidence rows.

Investigation (revenue = SUM(orders.total) of completed orders):
  1. drivers      revenue = orders x average order value; plus cancelled / returned orders
  2. by region    which regions moved, and which way
  3. drill-down   into the region that moved most in the direction the user asked about
                  (a "drop" question drills into the biggest decliner, even if the company
                  total rose): the drivers again, plus a product-category breakdown
If the question is already about one region, step 1 and a category breakdown run inside it.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable

from sqlalchemy.exc import SQLAlchemyError

from app.sql_validator import validate_sql

COLUMNS = ["dimension", "segment", "previous", "current", "change", "change_pct"]
DRILL_DOWN_MIN_PCT = 10.0  # a region must move at least this much (%) to be investigated
MAX_PERIOD_DAYS = 400
MAX_FOCUS_CHARS = 60

Period = tuple[date, date]
Run = Callable[[str], tuple[list[str], list[list]]]


class AnalysisError(Exception):
    pass


@dataclass
class Analysis:
    ok: bool
    sql: str = ""
    columns: list[str] = field(default_factory=lambda: list(COLUMNS))
    rows: list[list] = field(default_factory=list)
    error: str | None = None


# ---- inputs from the planner -------------------------------------------------

def _parse_range(value) -> Period | None:
    if not isinstance(value, dict):
        return None
    try:
        start, end = date.fromisoformat(value["start"]), date.fromisoformat(value["end"])
    except (KeyError, TypeError, ValueError):
        return None
    if start > end or (end - start).days >= MAX_PERIOD_DAYS:
        return None
    return start, end


def resolve_periods(plan: dict) -> tuple[Period, Period] | None:
    """(previous, current) periods from the plan, or None if they can't be trusted.
    With no usable compare_to, the previous period is the same length right before current."""
    current = _parse_range(plan.get("time_range"))
    if not current:
        return None
    previous = _parse_range(plan.get("compare_to"))
    if previous is None:
        length = (current[1] - current[0]).days + 1
        end = current[0] - timedelta(days=1)
        previous = (end - timedelta(days=length - 1), end)
    if previous[1] >= current[0]:  # overlapping or reversed: not a before/after comparison
        return None
    return previous, current


def resolve_focus_region(plan: dict) -> str | None:
    """The one region the question is about, if any (only region focus is supported)."""
    focus = plan.get("focus")
    if not isinstance(focus, dict) or focus.get("dimension") != "region":
        return None
    value = focus.get("value")
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_FOCUS_CHARS:
        return None
    return value.strip()


def describe_periods(previous: Period, current: Period, region: str | None = None) -> str:
    scope = f" for the {region} region" if region else ""
    return (f"Comparing {current[0]}..{current[1]} (current) with "
            f"{previous[0]}..{previous[1]} (previous){scope}.")


# ---- SQL builders ---------------------------------------------------------------

def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _between(period: Period) -> str:
    return f"o.order_date BETWEEN DATE '{period[0]}' AND DATE '{period[1]}'"


def _where(previous: Period, current: Period, region: str | None) -> str:
    lo, hi = min(previous[0], current[0]), max(previous[1], current[1])
    clause = f"o.order_date BETWEEN DATE '{lo}' AND DATE '{hi}'"
    return clause + (f" AND r.name = {_literal(region)}" if region else "")


_REGION_JOIN = "JOIN customers c ON c.id = o.customer_id JOIN regions r ON r.id = c.region_id"


def drivers_sql(previous: Period, current: Period, region: str | None) -> str:
    def total(status: str, period: Period, value: str) -> str:
        return (f"SUM(CASE WHEN o.status = '{status}' AND {_between(period)} "
                f"THEN {value} ELSE 0 END)")

    parts = []
    for name, status, value in [("revenue", "completed", "o.total"),
                                ("orders", "completed", "1"),
                                ("cancelled", "cancelled", "1"),
                                ("returned", "returned", "1")]:
        parts.append(f"{total(status, previous, value)} AS {name}_previous")
        parts.append(f"{total(status, current, value)} AS {name}_current")
    return (f"SELECT {', '.join(parts)} FROM orders o {_REGION_JOIN} "
            f"WHERE {_where(previous, current, region)}")


def by_region_sql(previous: Period, current: Period) -> str:
    def revenue(period: Period) -> str:
        return f"SUM(CASE WHEN {_between(period)} THEN o.total ELSE 0 END)"

    return (f"SELECT r.name AS segment, {revenue(previous)} AS previous, "
            f"{revenue(current)} AS current FROM orders o {_REGION_JOIN} "
            f"WHERE o.status = 'completed' AND {_where(previous, current, None)} "
            f"GROUP BY r.name")


def by_category_sql(previous: Period, current: Period, region: str | None) -> str:
    def revenue(period: Period) -> str:
        return (f"SUM(CASE WHEN {_between(period)} THEN oi.quantity * oi.unit_price "
                f"ELSE 0 END)")

    return (f"SELECT p.category AS segment, {revenue(previous)} AS previous, "
            f"{revenue(current)} AS current FROM orders o {_REGION_JOIN} "
            f"JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id "
            f"WHERE o.status = 'completed' AND {_where(previous, current, region)} "
            f"GROUP BY p.category")


# ---- running and shaping --------------------------------------------------------

def _query(run: Run, sql: str) -> tuple[list[str], list[list]]:
    check = validate_sql(sql)
    if not check.ok:
        raise AnalysisError(f"analyzer query rejected: {check.error}")
    try:
        return run(check.sql)
    except SQLAlchemyError as e:
        raise AnalysisError(f"database error: {str(getattr(e, 'orig', e)).strip().splitlines()[0]}")


def _row(dimension: str, segment: str, previous, current) -> list:
    previous, current = float(previous or 0), float(current or 0)
    change = round(current - previous, 2)
    pct = round(change / previous * 100, 2) if previous else None
    return [dimension, segment, round(previous, 2), round(current, 2), change, pct]


def _driver_rows(run: Run, label: str, previous: Period, current: Period,
                 region: str | None) -> tuple[list[list], str]:
    sql = drivers_sql(previous, current, region)
    columns, rows = _query(run, sql)
    if not rows:
        raise AnalysisError("no rows returned for the drivers query")
    v = dict(zip(columns, rows[0]))
    aov = {}
    for when in ("previous", "current"):
        aov[when] = round(v[f"revenue_{when}"] / v[f"orders_{when}"], 2) if v[f"orders_{when}"] else 0
    out = [
        _row(label, "Revenue", v["revenue_previous"], v["revenue_current"]),
        _row(label, "Completed orders", v["orders_previous"], v["orders_current"]),
        _row(label, "Average order value", aov["previous"], aov["current"]),
        _row(label, "Cancelled orders", v["cancelled_previous"], v["cancelled_current"]),
        _row(label, "Returned orders", v["returned_previous"], v["returned_current"]),
    ]
    return out, sql


def _direction(plan: dict, rows: list[list]) -> int:
    """-1 if the question is about a drop, +1 about a rise. Without a stated direction,
    follow the sign of the total movement."""
    stated = plan.get("direction")
    if stated in ("down", "up"):
        return -1 if stated == "down" else 1
    return -1 if sum(r[4] for r in rows) < 0 else 1


def _segment_rows(run: Run, label: str, sql: str, plan: dict) -> list[list]:
    """Breakdown rows, the biggest movers in the asked-about direction first."""
    columns, rows = _query(run, sql)
    out = [_row(label, d["segment"], d["previous"], d["current"])
           for d in (dict(zip(columns, r)) for r in rows)]
    return sorted(out, key=lambda r: _direction(plan, out) * r[4], reverse=True)


def analyze(run: Run, plan: dict) -> Analysis:
    """Run the investigation for the periods in `plan`. Never raises: failure is returned
    as Analysis(ok=False) so the graph can fall back to the normal SQL path."""
    periods = resolve_periods(plan)
    if periods is None:
        return Analysis(ok=False, error="no usable comparison periods in the plan")
    previous, current = periods
    region = resolve_focus_region(plan)

    steps: list[tuple[str, str]] = []  # (comment, sql) shown to the user
    rows: list[list] = []
    try:
        label = f"driver (within {region})" if region else "driver (overall)"
        driver_rows, sql = _driver_rows(run, label, previous, current, region)
        rows += driver_rows
        steps.append((label, sql))

        if region:
            sql = by_category_sql(previous, current, region)
            rows += _segment_rows(run, f"category (within {region})", sql, plan)
            steps.append((f"category (within {region})", sql))
        else:
            sql = by_region_sql(previous, current)
            region_rows = _segment_rows(run, "region", sql, plan)
            rows += region_rows
            steps.append(("region", sql))

            top = region_rows[0] if region_rows else None
            direction = _direction(plan, region_rows)
            moved_that_way = top is not None and top[4] * direction > 0
            if moved_that_way and (top[5] is None or abs(top[5]) >= DRILL_DOWN_MIN_PCT):
                name = top[1]
                inner, sql = _driver_rows(run, f"driver (within {name})", previous, current, name)
                rows += inner
                steps.append((f"driver (within {name})", sql))
                sql = by_category_sql(previous, current, name)
                rows += _segment_rows(run, f"category (within {name})", sql, plan)
                steps.append((f"category (within {name})", sql))
    except AnalysisError as e:
        return Analysis(ok=False, error=str(e))

    text = "\n\n".join(f"-- {comment}\n{sql};" for comment, sql in steps)
    return Analysis(ok=True, sql=text, rows=rows)


def diagnose_chart(rows: list[list], region: str | None = None) -> dict:
    """Bar chart of the revenue change for ONE breakdown of the evidence rows: the regions,
    or (when the question is about a single region) its product categories. Built here, not
    by the LLM, so it always references real columns. The spec's `filter` tells the UI which
    rows of the evidence table to plot."""
    dimension = "region" if any(r[0] == "region" for r in rows) else f"category (within {region})"
    if not any(r[0] == dimension for r in rows):
        return {"type": "table", "x": None, "y": [], "title": ""}
    title = "Revenue change by region" if dimension == "region" else         f"Revenue change by category in {region}"
    return {"type": "bar", "x": "segment", "y": ["change"], "title": title,
            "filter": {"column": "dimension", "equals": dimension}}
