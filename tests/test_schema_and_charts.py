from sqlagent.charts import suggest_chart
from sqlagent.schema import load_notes, render


def test_introspection_profiles_columns(db):
    tables = {t.name: t for t in db.tables()}
    assert set(tables) == {"customers", "orders"}
    assert tables["orders"].row_count == 5
    cols = {c.name: c for c in tables["orders"].columns}
    assert cols["status"].samples == ["F", "O", "P"]
    assert cols["order_date"].value_range == ("2025-01-05", "2025-03-15")


def test_schema_card_includes_notes(db, notes):
    card = render(db.tables(), notes)
    assert "TABLE orders (5 rows)  -- One row per order." in card
    assert "values: 'F', 'O', 'P'" in card and "F = fulfilled" in card
    assert "range: 2025-01-05 .. 2025-03-15" in card
    assert "JOINS" in card and "orders.customer_id = customers.id" in card
    assert "revenue: SUM(amount)" in card


def test_bundled_tpch_notes_load():
    notes = load_notes("tpch")
    assert "revenue" in notes["definitions"]
    assert any("lineitem.l_orderkey" in j for j in notes["joins"])


def test_query_timeout_is_a_query_error(db):
    import pytest

    from sqlagent.db import QueryError
    with pytest.raises(QueryError, match="timed out"):
        db.run("SELECT COUNT(*) FROM range(100000000) a, range(100000000) b", timeout_s=0.5)


def test_chart_line_for_time_series():
    c = suggest_chart(["year", "revenue"], ["BIGINT", "DOUBLE"], [(1995, 1.0), (1996, 2.0)])
    assert c == {"kind": "line", "x": "year", "y": ["revenue"]}


def test_chart_bar_for_categories():
    c = suggest_chart(["segment", "n"], ["VARCHAR", "BIGINT"], [("A", 1), ("B", 2)])
    assert c["kind"] == "bar"


def test_no_chart_for_single_values_or_text():
    assert suggest_chart(["n"], ["BIGINT"], [(5,)]) is None
    assert suggest_chart(["a", "b"], ["VARCHAR", "VARCHAR"], [("x", "y"), ("z", "w")]) is None
    assert suggest_chart(["seg", "n"], ["VARCHAR", "BIGINT"], [("x", 1)]) is None
