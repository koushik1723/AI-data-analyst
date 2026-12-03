"""Schema context for the SQL agent: only tables/columns the agent is allowed to use."""
from functools import lru_cache

from sqlalchemy import text

from app.db import readonly_engine
from app.sql_validator import ALLOWED_TABLES, BLOCKED_COLUMNS

_COLUMNS = text(
    """
    SELECT table_name, column_name, data_type
    FROM information_schema.columns
    WHERE table_schema = 'public'
    ORDER BY table_name, ordinal_position
    """
)

# information_schema only shows constraints to the table owner, so foreign keys come
# from pg_catalog, which the read-only role can read.
_FOREIGN_KEYS = text(
    """
    SELECT src.relname, a.attname, dst.relname, b.attname
    FROM pg_constraint c
    JOIN pg_class src ON src.oid = c.conrelid
    JOIN pg_class dst ON dst.oid = c.confrelid
    JOIN pg_namespace n ON n.oid = src.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    JOIN pg_attribute b ON b.attrelid = c.confrelid AND b.attnum = c.confkey[1]
    WHERE c.contype = 'f' AND n.nspname = 'public'
    """
)

NOTES = (
    "Notes: orders.status is one of 'completed', 'cancelled', 'returned'; "
    "revenue/sales means SUM(orders.total) over completed orders unless asked otherwise. "
    "products.price is the selling price customers pay; products.cost is our own unit cost. "
    "\"How much a product costs\" or \"products that cost more than $X\" means price; "
    "use cost only for margin/profit or when our cost is explicitly asked for."
)


@lru_cache(maxsize=1)
def schema_context() -> str:
    with readonly_engine.connect() as conn:
        fks = {(t, c): f"{rt}.{rc}" for t, c, rt, rc in conn.execute(_FOREIGN_KEYS)}
        tables: dict[str, list[str]] = {}
        for table, col, dtype in conn.execute(_COLUMNS):
            if table not in ALLOWED_TABLES or col in BLOCKED_COLUMNS:
                continue
            entry = f"{col} {dtype}"
            if (table, col) in fks:
                entry += f" -> {fks[(table, col)]}"
            tables.setdefault(table, []).append(entry)
    lines = [f"{t}({', '.join(cols)})" for t, cols in sorted(tables.items())]
    return "\n".join(lines) + "\n\n" + NOTES
