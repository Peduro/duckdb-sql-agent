"""Checks model-written SQL before it runs.

The rule is an allow-list: exactly one statement, and it must be a query (SELECT, WITH ... SELECT,
UNION/INTERSECT/EXCEPT). Anything that writes, changes settings, attaches databases or touches files
is rejected, every table must exist in the schema, and a LIMIT is added or capped.

This is the first layer. The connection itself is also read-only with external access disabled
(see db.open_readonly), so one mistake here is not enough to do damage.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

# Node types that must never appear anywhere in the tree. Resolved by name so the list works across
# sqlglot versions (some classes only exist in newer releases).
_BLOCKED_NODE_NAMES = [
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterColumn", "TruncateTable",
    "Command", "Set", "SetItem", "Pragma", "Use", "Attach", "Detach", "Copy", "Transaction", "Commit",
    "Rollback", "Grant", "Revoke", "Install", "Load", "Export", "Import", "Describe", "Show", "Summarize",
]
_BLOCKED_NODES = tuple(getattr(exp, n) for n in _BLOCKED_NODE_NAMES if hasattr(exp, n))

# Table functions / scalar functions that read files, URLs or other databases, or run nested SQL.
BLOCKED_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json", "read_json_auto",
    "read_json_objects", "read_ndjson", "read_ndjson_auto", "read_text", "read_blob", "read_xlsx",
    "csv_scan", "json_scan", "glob", "sniff_csv", "parquet_metadata", "parquet_schema", "iceberg_scan",
    "delta_scan", "sqlite_scan", "sqlite_attach", "postgres_scan", "postgres_query", "mysql_scan",
    "query", "query_table", "getenv", "current_setting", "duckdb_settings", "duckdb_secrets",
    "duckdb_extensions", "pragma_database_list",
}

_QUERY_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)


@dataclass
class GuardResult:
    ok: bool
    sql: str = ""
    reason: str = ""


def check(sql: str, allowed_tables: set[str], row_limit: int = 500) -> GuardResult:
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        return GuardResult(False, reason="empty SQL")
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as e:
        return GuardResult(False, reason=f"could not parse SQL: {_first_line(str(e))}")
    if len(statements) != 1:
        return GuardResult(False, reason="only one statement is allowed")
    tree = statements[0]

    if not isinstance(tree, _QUERY_ROOTS):
        return GuardResult(False, reason=f"only SELECT queries are allowed, got {tree.key.upper()}")

    for node in tree.walk():
        if isinstance(node, _BLOCKED_NODES):
            return GuardResult(False, reason=f"{node.key.upper()} is not allowed")

    for fn in tree.find_all(exp.Func):
        name = _func_name(fn)
        if name in BLOCKED_FUNCTIONS:
            return GuardResult(False, reason=f"function {name}() is not allowed")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables} | cte_names
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            # FROM 'file.csv', FROM read_csv(...) and other non-name sources
            return GuardResult(False, reason="only tables from the schema can be queried")
        if table.args.get("catalog") or (table.db and table.db.lower() not in ("main",)):
            return GuardResult(False, reason=f"schema/database prefixes are not allowed: {table.sql()}")
        if table.name.lower() not in allowed:
            return GuardResult(False, reason=f"unknown table {table.name!r}")

    return GuardResult(True, sql=_apply_limit(tree, row_limit))


def _apply_limit(tree: exp.Expression, row_limit: int) -> str:
    limit = tree.args.get("limit")
    if isinstance(tree, exp.Select):
        if limit is None:
            return tree.limit(row_limit).sql(dialect="duckdb")
        value = limit.expression
        if isinstance(value, exp.Literal) and value.is_int and int(value.this) > row_limit:
            return tree.limit(row_limit).sql(dialect="duckdb")
        return tree.sql(dialect="duckdb")
    # set operations: wrap so the cap applies to the combined result
    if limit is None:
        return f"SELECT * FROM ({tree.sql(dialect='duckdb')}) AS q LIMIT {row_limit}"
    return tree.sql(dialect="duckdb")


def _func_name(fn: exp.Func) -> str:
    if isinstance(fn, exp.Anonymous):
        return str(fn.this).lower()
    return (fn.sql_name() or fn.key).lower()


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0][:300] if text.strip() else text
