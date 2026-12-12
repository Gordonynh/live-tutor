"""Numeric side of a plot2d figure: the window, the axis ticks and the sampled curves
(docs/V02-ARCH.md §4.1 "图"). None of these numbers is normative one by one; the properties they
keep are listed there and tested in tests/test_func_golden.py and tests/test_func_plot.py.

Everything exact (points, piece boundaries, span ends) is computed by ``func.py`` and arrives here
as floats; this module only chooses what to show and how densely to sample it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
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


# ---------------------------------------------------------------- key points (v0.5, general tier)
#
# docs/V05-ARCH.md §2.4.2, revision 5 (TEACH §20.2.4 item 5): in a general-tier lesson the kernel works
# out the real zeros and stationary points of every ``func`` of a plot2d figure and widens the window
# until they are all inside, at most to 4 times its width; what still does not fit makes the figure
# open (why plot) and is recorded in ``warnings``. Only ``Kernel.cover_keys`` calls this; exact-tier
# figures are built by ``func.py`` alone and never change.

KEY_TIMEOUT = 0.3  # s per solveset
MAX_WIDEN = 4.0


@dataclass
class Keys:
    """Key points of one function: real zeros and stationary points inside its domain, ascending (exact,
    or ``CRootOf`` for a polynomial root without radicals: only the position matters here).
    ``done`` is False when one of the two could not be listed (infinitely many, no closed form,
    timeout); those are then not required to be visible."""

    zeros: list[sp.Expr] = field(default_factory=list)
    stationary: list[sp.Expr] = field(default_factory=list)
    done: bool = True
    gaps: list[str] = field(default_factory=list)


@dataclass
class Cover:
    """Result of ``cover_keys``: the (possibly widened) kernel result, the key points per function as
    floats ``[(x, y)]``, and whether every listed key point is inside the window."""

    result: object  # KernelResult
    keys: dict[str, list[tuple[float, float]]]
    covered: bool
    widened: bool
    warnings: list[str]


def _fx(v: sp.Expr) -> float:
    return float(sp.N(v, 20)) + 0.0


def _real_points(e: sp.Expr, seconds: float | None, what: str) -> tuple[list[sp.Expr] | None, str | None]:
    from .guard import call_with_timeout
    from .errors import KernelTimeout

    def solve():
        if e.is_polynomial(X):
            poly = sp.Poly(e, X)
            if poly.domain.is_ZZ or poly.domain.is_QQ:  # positions only: CRootOf is fine here
                return sp.FiniteSet(*set(sp.real_roots(poly)))
        return sp.solveset(e, X, sp.S.Reals)

    try:
        sol = call_with_timeout(solve, seconds, what)
    except KernelTimeout:
        return None, f"{what}: timed out"
    except (NotImplementedError, ValueError, TypeError):
        return None, f"{what}: no exact method"
    if sol is sp.S.EmptySet:
        return [], None
    if not isinstance(sol, sp.FiniteSet):
        return None, f"{what}: not a finite set"
    vals = list(sol)
    if any(v.free_symbols or (v.has(sp.I) and not v.has(sp.CRootOf)) or v.is_real is False for v in vals):
        return None, f"{what}: no closed form"
    return sorted(vals, key=lambda v: float(sp.N(v, 20))), None


def key_points(expr: sp.Expr, seconds: float | None = KEY_TIMEOUT) -> Keys:
    """Real zeros and stationary points of an expression in x (``solveset`` under ``seconds`` each);
    points where the function is not defined are dropped."""
    out = Keys()
    val = numeric(expr)
    for attr, e, what in (("zeros", expr, "zeros"), ("stationary", sp.diff(expr, X), "stationary points")):
        if e == 0 or not e.has(X):
            continue  # a constant function: no zeros to show / stationary everywhere
        vals, why = _real_points(e, seconds, what)
        if vals is None:
            out.done = False
            out.gaps.append(why or what)
            continue
        setattr(out, attr, [v for v in vals if val(float(sp.N(v, 20))) is not None])
    return out


def cover(win: dict[str, float], pts: list[tuple[float, float]], max_widen: float = MAX_WIDEN) -> tuple[dict[str, float], bool]:
    """Widen the window so the points are inside (padding ``PAD`` of the content on each side), at most to
    ``max_widen`` times the width and height. Returns (window, all inside)."""
    inside = lambda w: all(w["x0"] <= x <= w["x1"] and w["y0"] <= y <= w["y1"] for x, y in pts)  # noqa: E731
    if inside(win):
        return dict(win), True
    xs = [win["x0"], win["x1"]] + [x for x, _ in pts]
    ys = [win["y0"], win["y1"]] + [y for _, y in pts]
    lo_x, hi_x = min(xs), max(xs)
    lo_y, hi_y = min(ys), max(ys)
    pad_x, pad_y = PAD * (hi_x - lo_x), PAD * (hi_y - lo_y)
    want = {"x0": lo_x - (pad_x if lo_x < win["x0"] else 0), "x1": hi_x + (pad_x if hi_x > win["x1"] else 0),
            "y0": lo_y - (pad_y if lo_y < win["y0"] else 0), "y1": hi_y + (pad_y if hi_y > win["y1"] else 0)}
    out = {}
    for a, b in (("x0", "x1"), ("y0", "y1")):
        cap = max_widen * (win[b] - win[a])
        lo, hi = want[a], want[b]
        if hi - lo > cap:  # keep the original window and grow towards the side that needs it, up to the cap
            extra = cap - (win[b] - win[a])
            need_lo, need_hi = win[a] - lo, hi - win[b]
            share = need_lo / (need_lo + need_hi) if need_lo + need_hi > 0 else 0.5
            lo, hi = win[a] - extra * share, win[b] + extra * (1 - share)
        out[a], out[b] = round(lo, 2) + 0.0, round(hi, 2) + 0.0
    return out, inside(out)


def cover_keys(scene, result, seconds: float | None = KEY_TIMEOUT) -> Cover:
    """Key points of every ``func`` of a solved plot2d scene and the figure widened to show them
    (curves resampled, ticks redone; points, pieces, span and tables unchanged). v0.8: with a slider the key
    points are those of the default value (what the lesson says), and every curve family is resampled in the
    widened window too."""
    from .func import body_at, family_of, family_paths, slider_of
    from .func_expr import parse_number

    fig = result.fig
    win = fig.window.model_dump()
    slider = slider_of(scene)
    exprs: dict[str, sp.Expr] = {}
    fams: dict[str, list[sp.Expr]] = {}
    for d in scene.funcs:
        if isinstance(d.expr, str):
            exprs[d.name], uses = body_at(d.expr, slider, slider and slider.default, d.line)
            if uses:
                fams[d.name] = family_of(d.expr, slider, d.name, d.line)
        elif d.expr.fn == "deriv" and d.expr.args and d.expr.args[0] in exprs:
            exprs[d.name] = sp.expand(sp.diff(exprs[d.expr.args[0]], X))
            if d.expr.args[0] in fams:
                fams[d.name] = [sp.expand(sp.diff(e, X)) for e in fams[d.expr.args[0]]]
    declared = [d.name for d in scene.funcs if isinstance(d.expr, str)]
    warnings: list[str] = []
    keys: dict[str, list[tuple[float, float]]] = {}
    exact: dict[str, list[sp.Expr]] = {}
    for name in declared:
        k = key_points(exprs[name], seconds)
        warnings += [f"key points of {name}: {n}, not required to be visible" for n in k.gaps]
        zeros = set(k.zeros)
        xs = sorted(zeros | set(k.stationary), key=lambda v: float(sp.N(v, 20)))
        exact[name] = xs
        keys[name] = [(_fx(x), 0.0 if x in zeros else _fx(exprs[name].subs(X, x))) for x in xs]
    need = [p for ps in keys.values() for p in ps]
    new, ok = cover(win, need)
    if not ok:
        warnings.append("figure: some key points stay outside the window even at 4 times its size")
    if new == win:
        return Cover(result, keys, ok, False, warnings)
    span = scene.span
    ends = []
    if span is not None:
        lo, hi = parse_number(span.lo, {}), parse_number(span.hi, {})
        ends = [lo, hi]
    out = result.model_copy(deep=True)
    curves = {}
    for name, curve in fig.curves.items():
        e = exprs.get(name)
        if e is None:
            curves[name] = curve
            continue
        val = numeric(e)
        marks = [(p.x, p.y) for p in fig.pts.values() if p.on == name]
        on_curve = dict(keys.get(name, []))
        for x in exact.get(name, []) + ends:
            if val(_fx(x)) is not None:
                marks.append((_fx(x), on_curve.get(_fx(x), _fx(e.subs(X, x)))))
        curves[name] = {"tex": curve.tex, "paths": sample_curve(val, new, dict(marks))}
        if curve.family is not None and name in fams:
            fam = curve.family.model_dump()
            fam["paths"] = family_paths(fams[name], fam["at"], curves[name]["paths"], ends, new)
            curves[name]["family"] = fam
    data = out.fig.model_dump()
    data.update(window=new, xticks=int_ticks(new["x0"], new["x1"]), yticks=int_ticks(new["y0"], new["y1"]),
                curves={k: (v if isinstance(v, dict) else v.model_dump()) for k, v in curves.items()})
    out.fig = type(out.fig).model_validate(data)
    out.warnings = list(out.warnings) + ["figure: window widened to show the zeros and stationary points"] + warnings
    return Cover(out, keys, ok, True, warnings)
