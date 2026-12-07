"""Numeric side of a plot2d figure: the window, the axis ticks and the sampled curves
(docs/V02-ARCH.md §4.1 "图"). None of these numbers is normative one by one; the properties they
keep are listed there and tested in tests/test_func_golden.py and tests/test_func_plot.py.

Everything exact (points, piece boundaries, span ends) is computed by ``func.py`` and arrives here
as floats; this module only chooses what to show and how densely to sample it.
"""

from __future__ import annotations

import math
from typing import Callable

import sympy as sp

from .func_expr import X

Val = Callable[[float], "float | None"]
GRID = 64  # uniform samples across the window before refinement (the spec asks for 40 at least)
DEPTH = 4  # halvings of one grid cell where the curve bends
BEND = 0.004  # a cell is flat when its midpoint is within this share of the window height of the chord
JUMP = 0.064  # two neighbouring samples further apart than this share of the height are tested for a break
PLAIN, EDGE, KEY = 0, 1, 2  # rank of a sample: grid, window border / end of the domain, exact key point
PAD = 0.15  # the window is the content box widened by this share on every side


def r4(v: float) -> float:
    return round(float(v), 4) + 0.0


def numeric(expr: sp.Expr) -> Val:
    """``x -> float`` of an expression in x; None where it is undefined, complex or overflows.
    ``lambdify`` prints the SymPy tree (whitelisted nodes only, see ``func_expr``) for ``math``."""
    f = sp.lambdify(X, expr, "math")

    def val(x: float) -> float | None:
        try:
            y = f(x)
        except (ValueError, ZeroDivisionError, OverflowError, TypeError):
            return None
        if isinstance(y, complex) or not math.isfinite(y):
            return None
        return float(y)

    return val


def _widen(vals: list[float], flat: float) -> tuple[float, float]:
    lo, hi = min(vals), max(vals)
    pad = PAD * (hi - lo) if hi > lo else flat
    return round(lo - pad, 2), round(hi + pad, 2)


def window(xs: list[float], ys: list[float], curves: list[Val], guided: bool) -> dict[str, float]:
    """The part of the plane to show: ``xs`` / ``ys`` are the things that must be visible (named
    points, span ends, stationary points, the origin's 0). ``guided`` says the script placed points
    or a span; without that, or with nothing to go by vertically, the declared curves are looked
    at across the x range, capped so the picture stays in proportion."""
    x0, x1 = _widen(xs, 3.0)
    if not guided or max(ys) == min(ys):
        cap = x1 - x0
        seen = [y for f in curves for i in range(25) if (y := f(x0 + (x1 - x0) * i / 24)) is not None]
        ys = ys + [max(min(ys) - cap, min(max(ys) + cap, y)) for y in seen]
    y0, y1 = _widen(ys, 3.0)
    return {"x0": x0, "x1": x1, "y0": y0, "y1": y1}


def int_ticks(a: float, b: float) -> list[dict]:
    """Integer ticks inside [a, b] without 0; the step grows when the range is long."""
    lo, hi = math.ceil(a - 1e-9), math.floor(b + 1e-9)
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if (hi - lo) / s <= 12), 10 ** max(0, len(str(hi - lo)) - 1))
    return [{"v": float(v), "tex": sp.latex(sp.Integer(v))} for v in range(-(-lo // step) * step, hi + 1, step) if v != 0]


def sample_curve(val: Val, win: dict[str, float], keys: dict[float, float]) -> list[list[list[float]]]:
    """Polylines of ``y = val(x)`` inside the window, one per continuous branch, x ascending.

    * a uniform grid, halved up to ``DEPTH`` times wherever the visible curve bends or the
      function stops being defined between two samples;
    * ``keys`` (x -> y, both exact values turned into floats) are samples as they are, unrounded,
      so they compare equal to ``pts`` / ``pieces`` / ``span`` of the figure; every other
      coordinate has four decimals;
    * where the curve leaves through the top or the bottom the path ends on the border itself.
    """
    x0, x1, y0, y1 = win["x0"], win["x1"], win["y0"], win["y1"]
    height, width = y1 - y0, x1 - x0
    inside = lambda y: y is not None and y0 <= y <= y1  # noqa: E731

    slots: dict[float, tuple[float, float | None, int]] = {}  # rounded x -> (x, y, rank)
    for i in range(GRID + 1):
        x = r4(x0 + width * i / GRID)
        slots[x] = (x, val(x), PLAIN)
    for x, y in keys.items():
        if x0 <= x <= x1:
            slots[r4(x)] = (x, y, KEY)
    base = [slots[k] for k in sorted(slots)]

    def refine(a, b, depth: int) -> list:
        if depth == 0:
            return []
        m = r4((a[0] + b[0]) / 2)
        if not a[0] < m < b[0]:
            return []
        ys = a[1], val(m), b[1]
        if not any(inside(y) for y in ys):
            return []
        if None not in ys and abs(ys[1] - (ys[0] + ys[2]) / 2) <= BEND * height:
            return []  # straight enough, also where it runs out of the window
        ym = ys[1]
        mid = (m, ym, PLAIN)
        return refine(a, mid, depth - 1) + [mid] + refine(mid, b, depth - 1)

    samples = [base[0]]
    for a, b in zip(base, base[1:]):
        samples += refine(a, b, DEPTH) + [b]

    def crossing(a: float, b: float) -> tuple[float, float, int]:
        """Where the curve stops being drawable between an inside and an outside sample: on the
        border when it leaves through it, else the last defined point (the end of the domain)."""
        lo, hi = (a, b) if inside(val(a)) else (b, a)  # lo stays inside
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if inside(val(mid)) else (lo, mid)
        beyond, inner, x = val(hi), val(lo), r4(lo)
        if beyond is not None:
            edge = y1 if beyond > y1 else y0
            if abs(inner - edge) <= JUMP * height:  # left through the top or the bottom
                return x, edge, EDGE
        y = val(x)  # the end of the domain, or a jump out of the window
        return x, r4(y if inside(y) else inner), EDGE

    def jump(a: float, ya: float, b: float, yb: float) -> bool:
        """Two inside samples far apart in y: a steep slope shrinks when the cell is halved again
        and again, a discontinuity does not."""
        for _ in range(14):
            m = (a + b) / 2
            ym = val(m)
            if not inside(ym):
                return True
            if abs(ym - ya) >= abs(yb - ym):
                b, yb = m, ym
            else:
                a, ya = m, ym
        return abs(yb - ya) > JUMP * height / 2

    def put(path: list, p: tuple[float, float, int]) -> None:
        """Keep x strictly ascending; of two samples on one x the higher rank stays."""
        while path and p[0] <= path[-1][0]:
            if path[-1][2] > p[2] or (path[-1][2] == p[2] and p[0] < path[-1][0]):
                return
            path.pop()
        path.append(p)

    paths: list[list] = []
    cur: list = []
    prev = None
    for s in samples:
        x, y, rank = s
        if inside(y):
            if cur and abs(y - prev[1]) > JUMP * height and jump(prev[0], prev[1], x, y):
                paths.append(cur)
                cur = []
            elif not cur and prev is not None:
                put(cur, crossing(prev[0], x))
            put(cur, (x, y if rank == KEY else r4(y), rank))
        elif cur:
            put(cur, crossing(prev[0], x))
            paths.append(cur)
            cur = []
        prev = s
    if cur:
        paths.append(cur)
    return [[[px, py] for px, py, _ in path] for path in paths if len(path) > 1]
