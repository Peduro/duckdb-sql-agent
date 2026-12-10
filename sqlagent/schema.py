"""Turns the live schema + the YAML notes into the compact 'schema card' the model sees."""

from __future__ import annotations

from pathlib import Path

import yaml

from .db import Table

SEMANTIC_DIR = Path(__file__).parent / "semantic"


def load_notes(name: str = "tpch") -> dict:
    path = SEMANTIC_DIR / f"{name}.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def render(tables: list[Table], notes: dict | None = None) -> str:
    notes = notes or {}
    table_notes = notes.get("tables", {}) or {}
    column_notes = notes.get("columns", {}) or {}
    lines: list[str] = []
    for t in tables:
        head = f"TABLE {t.name} ({t.row_count:,} rows)"
        if t.name in table_notes:
            head += f"  -- {table_notes[t.name]}"
        lines.append(head)
        for c in t.columns:
            line = f"  {c.name} {c.type}"
            extras = []
            if c.samples:
                extras.append("values: " + ", ".join(repr(s) for s in c.samples))
            if c.value_range:
                extras.append(f"range: {c.value_range[0]} .. {c.value_range[1]}")
            if c.name in column_notes:
                extras.append(str(column_notes[c.name]))
            if extras:
                line += "  -- " + "; ".join(extras)
            lines.append(line)
        lines.append("")
    if notes.get("joins"):
        lines.append("JOINS")
        lines += [f"  {j}" for j in notes["joins"]]
        lines.append("")
    if notes.get("definitions"):
        lines.append("BUSINESS DEFINITIONS")
        lines += [f"  {k}: {v}" for k, v in notes["definitions"].items()]
    return "\n".join(lines).strip()
