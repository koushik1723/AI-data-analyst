import pytest

from app.sql_validator import MAX_ROWS, validate_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM regions",
        "SELECT r.name, SUM(o.total) FROM orders o JOIN customers c ON c.id = o.customer_id "
        "JOIN regions r ON r.id = c.region_id GROUP BY r.name",
        "WITH t AS (SELECT region_id, COUNT(*) n FROM customers GROUP BY region_id) "
        "SELECT * FROM t",
        "SELECT COUNT(*) FROM customers",
        "SELECT name FROM regions UNION SELECT category FROM products",
        "SELECT name FROM regions;",
    ],
)
def test_allows_safe_selects(sql):
    result = validate_sql(sql)
    assert result.ok, result.error


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET total = 0",
        "INSERT INTO regions(name) VALUES ('x')",
        "CREATE TABLE t(a int)",
        "TRUNCATE orders",
        "SELECT 1; DROP TABLE orders",
        "SELECT * INTO newt FROM regions",
        "SELECT * FROM regions FOR UPDATE",
        "SELECT pg_sleep(100)",
        "SELECT * FROM pg_catalog.pg_user",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM alembic_version",
        "SELECT email FROM customers",
        "SELECT c.email FROM customers c",
        "SELECT * FROM customers",
        "SELECT c.* FROM customers c",
        "SELEC name FROM",
    ],
)
def test_rejects_unsafe_or_invalid(sql):
    result = validate_sql(sql)
    assert not result.ok
    assert result.error


def test_adds_limit_when_missing():
    assert f"LIMIT {MAX_ROWS}" in validate_sql("SELECT name FROM regions").sql


def test_caps_large_limit():
    sql = validate_sql("SELECT name FROM products LIMIT 999999").sql
    assert f"LIMIT {MAX_ROWS}" in sql and "999999" not in sql


def test_keeps_small_limit():
    assert "LIMIT 5" in validate_sql("SELECT name FROM products LIMIT 5").sql
