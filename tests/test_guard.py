import pytest

from sqlagent.guard import check

TABLES = {"customers", "orders"}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM orders",
    "select name from customers where country = 'India'",
    "WITH t AS (SELECT customer_id, SUM(amount) s FROM orders GROUP BY 1) SELECT * FROM t",
    "SELECT 1 UNION ALL SELECT 2",
    "SELECT c.name FROM customers c JOIN orders o ON o.customer_id = c.id",
    "SELECT * FROM main.orders",
    "SELECT COUNT(*) FROM orders;",
])
def test_allows_read_only_queries(sql):
    assert check(sql, TABLES).ok


@pytest.mark.parametrize("sql, reason", [
    ("DROP TABLE orders", "only SELECT"),
    ("DELETE FROM orders", "only SELECT"),
    ("INSERT INTO orders SELECT * FROM orders", "only SELECT"),
    ("UPDATE orders SET amount = 0", "only SELECT"),
    ("CREATE TABLE x AS SELECT * FROM orders", "only SELECT"),
    ("ATTACH 'other.db'", "only SELECT"),
    ("PRAGMA database_list", "only SELECT"),
    ("SET threads = 1", "only SELECT"),
    ("COPY orders TO 'out.csv'", "only SELECT"),
    ("INSTALL httpfs", "only SELECT"),
    ("SELECT 1; DROP TABLE orders", "one statement"),
    ("SELECT * FROM read_csv('secrets.csv')", "read_csv"),
    ("SELECT * FROM read_parquet('s3://bucket/x.parquet')", "read_parquet"),
    ("SELECT getenv('HOME')", "getenv"),
    ("SELECT * FROM users", "unknown table"),
    ("SELECT * FROM 'data.csv'", "table"),
    ("SELECT * FROM other_db.orders", "prefix"),
    ("", "empty"),
    ("SELEC * FRM orders", "SELECT"),
])
def test_blocks_everything_else(sql, reason):
    res = check(sql, TABLES)
    assert not res.ok
    assert reason.lower() in res.reason.lower()


def test_cte_names_count_as_tables():
    assert check("WITH recent AS (SELECT * FROM orders) SELECT * FROM recent", TABLES).ok


def test_blocked_function_inside_cte_is_caught():
    res = check("WITH x AS (SELECT * FROM read_json_auto('a.json')) SELECT * FROM x", TABLES)
    assert not res.ok


def test_adds_limit_when_missing():
    assert check("SELECT * FROM orders", TABLES, row_limit=50).sql.endswith("LIMIT 50")


def test_caps_a_large_limit():
    assert check("SELECT * FROM orders LIMIT 100000", TABLES, row_limit=50).sql.endswith("LIMIT 50")


def test_keeps_a_small_limit():
    assert check("SELECT * FROM orders LIMIT 5", TABLES, row_limit=50).sql.endswith("LIMIT 5")


def test_union_is_wrapped_so_the_cap_applies_to_the_whole_result():
    sql = check("SELECT id FROM orders UNION SELECT id FROM customers", TABLES, row_limit=10).sql
    assert sql.startswith("SELECT * FROM (") and sql.endswith("LIMIT 10")
