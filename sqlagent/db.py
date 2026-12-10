"""DuckDB access: read-only connection, query timeout, schema introspection."""

from __future__ import annotations

import datetime as dt
import decimal
import threading
import time
from dataclasses import dataclass, field

import duckdb


class QueryError(Exception):
    """A query failed or was interrupted. The message is what the model sees when it repairs the SQL."""


@dataclass
class QueryResult:
    columns: list[str]
    types: list[str]
    rows: list[tuple]
    elapsed_ms: float
    truncated: bool = False


@dataclass
class Column:
    name: str
    type: str
    samples: list[str] = field(default_factory=list)
    value_range: tuple[str, str] | None = None


@dataclass
class Table:
    name: str
    row_count: int
    columns: list[Column]


def open_readonly(path: str) -> duckdb.DuckDBPyConnection:
    # Defense in depth: even if a bad statement got past the guard, the connection
    # can't write, can't read local files or URLs, and can't change its own settings.
    con = duckdb.connect(path, read_only=True, config={"enable_external_access": False})
    con.execute("SET lock_configuration = true")
    return con


class Database:
    def __init__(self, path: str | None = None, con: duckdb.DuckDBPyConnection | None = None):
        if con is None:
            if path is None:
                raise ValueError("pass a database path or an open connection")
            con = open_readonly(path)
        self.con = con
        self._schema: list[Table] | None = None

    def run(self, sql: str, timeout_s: float = 10.0, max_rows: int = 500) -> QueryResult:
        cur = self.con.cursor()  # own cursor per call, so API requests can run in parallel threads
        timer = threading.Timer(timeout_s, cur.interrupt)
        start = time.perf_counter()
        timer.start()
        try:
            cur.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            types = [str(d[1]) for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows + 1)
        except duckdb.InterruptException as e:
            raise QueryError(f"Query timed out after {timeout_s:g}s. Simplify it or aggregate more.") from e
        except duckdb.Error as e:
            raise QueryError(_short(str(e))) from e
        finally:
            timer.cancel()
            cur.close()
        elapsed = (time.perf_counter() - start) * 1000
        truncated = len(rows) > max_rows
        return QueryResult(columns, types, [_plain(r) for r in rows[:max_rows]], elapsed, truncated)

    def tables(self) -> list[Table]:
        if self._schema is None:
            self._schema = self._introspect()
        return self._schema

    def table_names(self) -> set[str]:
        return {t.name.lower() for t in self.tables()}

    def _introspect(self) -> list[Table]:
        q = """
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'main'
            ORDER BY table_name, ordinal_position
        """
        by_table: dict[str, list[Column]] = {}
        for table, col, typ in self.con.execute(q).fetchall():
            by_table.setdefault(table, []).append(Column(col, typ))
        tables = []
        for name, cols in by_table.items():
            n = self.con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            for c in cols:
                self._profile(name, c)
            tables.append(Table(name, n, cols))
        return tables

    def _profile(self, table: str, col: Column) -> None:
        """Low-cardinality text columns get example values, dates get their range.
        Both help the model write correct filters (e.g. 'BUILDING', not 'building')."""
        t = col.type.upper()
        ident = f'"{col.name}"'
        if t.startswith("VARCHAR"):
            distinct, longest = self.con.execute(
                f'SELECT count(DISTINCT {ident}), max(length({ident})) FROM "{table}"'
            ).fetchone()
            # skip free text (comments, addresses): long values are noise in the prompt
            if 0 < distinct <= 25 and (longest or 0) <= 30:
                vals = self.con.execute(
                    f'SELECT DISTINCT {ident} FROM "{table}" WHERE {ident} IS NOT NULL ORDER BY 1 LIMIT 25'
                ).fetchall()
                col.samples = [str(v[0]) for v in vals]
        elif t in ("DATE", "TIMESTAMP"):
            lo, hi = self.con.execute(f'SELECT min({ident}), max({ident}) FROM "{table}"').fetchone()
            if lo is not None:
                col.value_range = (str(lo), str(hi))


def _short(msg: str, limit: int = 700) -> str:
    msg = " ".join(msg.split())
    return msg if len(msg) <= limit else msg[:limit] + " ..."


def _plain(row: tuple) -> tuple:
    """JSON-friendly values (Decimal -> float, dates -> ISO strings)."""
    out = []
    for v in row:
        if isinstance(v, decimal.Decimal):
            v = float(v)
        elif isinstance(v, (dt.date, dt.datetime)):
            v = v.isoformat()
        out.append(v)
    return tuple(out)
