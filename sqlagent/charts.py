"""Picks a sensible default chart for a result, or none."""

from __future__ import annotations

_NUMERIC = ("INT", "BIGINT", "HUGEINT", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "REAL", "DECIMAL", "UBIGINT")
_TIME = ("DATE", "TIMESTAMP")
_TIME_NAMES = ("year", "month", "quarter", "date", "week", "day")


def _is_numeric(t: str) -> bool:
    return t.upper().startswith(_NUMERIC)


def suggest_chart(columns: list[str], types: list[str], rows: list[tuple]) -> dict | None:
    """Returns {"kind": "line"|"bar", "x": col, "y": [cols]} or None.

    - a date/year-like first column with numeric columns -> line
    - a text first column with numeric columns and at most 30 rows -> bar
    """
    if len(columns) < 2 or len(rows) < 2:
        return None
    x, xt = columns[0], types[0].upper()
    ys = [c for c, t in zip(columns[1:], types[1:]) if _is_numeric(t)]
    if not ys:
        return None
    time_like = xt.startswith(_TIME) or any(k in x.lower() for k in _TIME_NAMES)
    if time_like:
        return {"kind": "line", "x": x, "y": ys}
    if not _is_numeric(xt) and len(rows) <= 30:
        return {"kind": "bar", "x": x, "y": ys[:1]}
    return None
