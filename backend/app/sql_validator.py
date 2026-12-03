"""SQL safety gate: every generated query must pass this before it runs.

Defence in depth: this catches problems early with messages the SQL agent can use to
retry; the analyst_ro database role is the final, unbypassable enforcement.
"""
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

ALLOWED_TABLES = {"regions", "customers", "products", "orders", "order_items"}
BLOCKED_COLUMNS = {"email"}  # PII
TABLES_WITH_BLOCKED_COLUMNS = {"customers"}
BLOCKED_FUNCTIONS = {
    "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file",
    "lo_import", "lo_export", "dblink", "set_config", "pg_terminate_backend",
    "pg_cancel_backend",
}
MAX_ROWS = 1000

_FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create, exp.Alter,
    exp.Command, exp.Into, exp.Lock, exp.Set, exp.Use, exp.Transaction, exp.Copy,
)


@dataclass
class ValidationResult:
    ok: bool
    sql: str | None = None  # safe SQL to run (with LIMIT enforced) when ok
    error: str | None = None  # message the SQL agent can use to retry when not ok


def _fail(msg: str) -> ValidationResult:
    return ValidationResult(ok=False, error=msg)


def validate_sql(sql: str) -> ValidationResult:
    if not sql or not sql.strip():
        return _fail("Empty query.")

    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except SqlglotError as e:
        return _fail(f"SQL could not be parsed: {str(e).splitlines()[0]}")

    if len(statements) != 1:
        return _fail("Exactly one SQL statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        return _fail("Only SELECT queries are allowed.")

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            return _fail(f"Forbidden operation: {type(node).__name__.upper()}.")

    for func in tree.find_all(exp.Func):
        names = {func.sql_name().lower(), (func.name or "").lower()}
        bad = names & BLOCKED_FUNCTIONS
        if bad:
            return _fail(f"Function not allowed: {sorted(bad)[0]}.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if name in cte_names and not table.db:
            continue
        if table.db and table.db.lower() != "public":
            return _fail(f"Schema '{table.db}' is not allowed; use public tables only.")
        if name not in ALLOWED_TABLES:
            return _fail(
                f"Table '{table.name}' is not allowed. "
                f"Allowed tables: {', '.join(sorted(ALLOWED_TABLES))}."
            )

    for col in tree.find_all(exp.Column):
        if col.name.lower() in BLOCKED_COLUMNS:
            return _fail(f"Column '{col.name}' is blocked (contains personal data).")

    # A * only matters for the tables in its own SELECT scope (a CTE or subquery that
    # already hides blocked columns is fine to SELECT * from).
    for star in tree.find_all(exp.Star):
        if isinstance(star.parent, exp.Count):
            continue
        scope = star.find_ancestor(exp.Select)
        scope_tables = {
            t.name.lower()
            for t in scope.find_all(exp.Table)
            if t.find_ancestor(exp.Select) is scope
        }
        if scope_tables & TABLES_WITH_BLOCKED_COLUMNS:
            return _fail(
                "SELECT * is not allowed on tables with blocked columns; "
                "list columns explicitly."
            )

    limit = tree.args.get("limit")
    if limit is None:
        tree = tree.limit(MAX_ROWS)
    else:
        value = limit.expression
        if isinstance(value, exp.Literal) and value.is_int and int(value.name) > MAX_ROWS:
            tree = tree.limit(MAX_ROWS)

    return ValidationResult(ok=True, sql=tree.sql(dialect="postgres"))
