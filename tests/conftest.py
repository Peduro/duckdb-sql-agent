import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlagent.config import Settings  # noqa: E402
from sqlagent.db import Database  # noqa: E402


@pytest.fixture
def db():
    """A tiny shop database in memory. No files, no extensions, no network."""
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE customers (id INTEGER, name VARCHAR, country VARCHAR, segment VARCHAR);
        CREATE TABLE orders (id INTEGER, customer_id INTEGER, order_date DATE, amount DECIMAL(10,2), status VARCHAR);
        INSERT INTO customers VALUES
            (1, 'Asha', 'India', 'RETAIL'), (2, 'Ben', 'UK', 'WHOLESALE'),
            (3, 'Chen', 'India', 'RETAIL'), (4, 'Dana', 'US', 'WHOLESALE');
        INSERT INTO orders VALUES
            (10, 1, DATE '2025-01-05', 120.50, 'F'), (11, 1, DATE '2025-02-10', 80.00, 'O'),
            (12, 2, DATE '2025-02-11', 300.00, 'F'), (13, 3, DATE '2025-03-01', 45.25, 'F'),
            (14, 4, DATE '2025-03-15', 999.99, 'P');
    """)
    yield Database(con=con)
    con.close()


@pytest.fixture
def settings():
    return Settings(db_path=":memory:", model="scripted", max_attempts=3, row_limit=100, timeout_s=5,
                    groq_api_key="")


@pytest.fixture
def notes():
    return {
        "tables": {"orders": "One row per order."},
        "columns": {"status": "F = fulfilled, O = open, P = partial"},
        "joins": ["orders.customer_id = customers.id"],
        "definitions": {"revenue": "SUM(amount)"},
    }
