"""Execution-based comparison: is the agent's result the same answer as the gold query's result?

Matching rules (documented in the README):
- column names and column order don't matter; extra columns in the prediction are allowed
  (a query that also returns the count you didn't ask for is still right)
- row order only matters when the question asks for an ordering (`ordered: true` in the question set)
- numbers match within a small tolerance, so ROUND(x, 2) vs ROUND(x, 1) or 0.1 vs 0.10000001 is fine
- everything else must match exactly
"""

from __future__ import annotations

import math
from itertools import permutations

ABS_TOL = 0.06  # covers rounding to 1 decimal vs 2
REL_TOL = 1e-5  # covers rounding of large totals


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def values_match(a, b) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        if math.isnan(na) and math.isnan(nb):
            return True
        return math.isclose(na, nb, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if a is None or b is None:
        return a is None and b is None
    return str(a).strip() == str(b).strip()


def _sort_key(row: tuple) -> tuple:
    out = []
    for v in row:
        n = _num(v)
        out.append((0, round(n), "") if n is not None else (1, 0, "" if v is None else str(v)))
    return tuple(out)


def _rows_equal(gold: list[tuple], pred: list[tuple], ordered: bool) -> bool:
    if len(gold) != len(pred):
        return False
    if not ordered:
        gold, pred = sorted(gold, key=_sort_key), sorted(pred, key=_sort_key)
    return all(all(values_match(g, p) for g, p in zip(gr, pr)) for gr, pr in zip(gold, pred))


def results_match(gold_rows: list, pred_rows: list, ordered: bool = False, max_columns: int = 8) -> bool:
    gold = [tuple(r) for r in gold_rows]
    pred = [tuple(r) for r in pred_rows]
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    g_cols, p_cols = len(gold[0]), len(pred[0])
    if p_cols < g_cols:
        return False
    # try each way of picking/ordering prediction columns to line up with the gold columns
    candidates = range(p_cols)
    if p_cols > max_columns:  # keep the search small; fall back to the prediction's own order
        mappings = [tuple(range(g_cols))]
    else:
        mappings = permutations(candidates, g_cols)
    for mapping in mappings:
        # cheap pre-check on the first row's column types before comparing everything
        if any((_num(gold[0][j]) is None) != (_num(pred[0][k]) is None)
               for j, k in enumerate(mapping) if gold[0][j] is not None and pred[0][k] is not None):
            continue
        projected = [tuple(r[k] for k in mapping) for r in pred]
        if _rows_equal(gold, projected, ordered):
            return True
    return False
