"""line1d kernel: ``LineScene`` -> ``KernelResult`` with a ``LineFig`` (a number line, docs/V05-ARCH.md
§2.3.2). ``engine.Kernel`` routes every scene whose ``kind`` is ``line1d`` here.

A number line shows sets and points that come from other figures (``from W.s``, ``pt A = W.r:1``) or
are written literally (``span [-2, 5]``, ``pt B = 3/2``). The compiler copies every fact the scene
names into ``scene.given`` before the call; this module reads only ``given``.

What the kernel decides (and the client then only maps):

* every set as disjoint segments, left to right; a finite set is a run of closed one-point segments;
  ±∞ is ``None`` with an open end; exact ends keep their LaTeX (``lo_tex`` / ``hi_tex``);
* the ticks: a 1 / 2 / 5 × 10^k step over the finite ends and points, plus every finite end and
  point itself (with its exact LaTeX), grid ticks too close to one of those dropped;
* the window: one step beyond the outermost tick on each side, so every end and point is inside
  and an infinite end has room for its arrow.

Fact values arrive as SymPy ``str()`` text (``Fact.exact``: ``Interval.open(-1, 4)``, ``{1, 3}``,
``2*sqrt(6)/3``). They are read back with a small whitelist reader (sets) on top of ``func_expr``
(numbers); nothing goes through ``sympify``. ``lo > hi`` in a literal span is an error.
"""

from __future__ import annotations

import math
import re
import time

import sympy as sp

from contracts import Call, Fact, KernelResult, LineFig, LineScene

from . import func_read as fr
from . import reader_zh as rd
from .errors import KernelError
from .func_expr import CALC_FUNCS, Dialect, parse

INF = {"inf": sp.oo, "+inf": sp.oo, "oo": sp.oo, "-inf": -sp.oo, "-oo": -sp.oo}
# the functions SymPy's str() writes in an exact value (log is ln; floor / ceiling keep their names)
_READ = Dialect({**CALC_FUNCS, "log": (sp.log, 1), "ceiling": (sp.ceiling, 1), "binomial": (sp.binomial, 2),
                 "factorial": (sp.factorial, 1), "Abs": (sp.Abs, 1)}, max_len=400, max_exponent=100)
_NAMES = {"E": sp.E, "pi": sp.pi, "e": sp.E}
_INTERVAL = re.compile(r"Interval(?:\.(open|Lopen|Ropen))?\(")
STEPS = (1, 2, 5)
TARGET = 8  # about this many grid steps across the finite content
CLOSE = 0.3  # a grid tick nearer than this share of a step to an end or point is dropped
DEFAULT_SPAN = (-5, 5)  # a line with nothing finite on it (the whole real line)


# ---------------------------------------------------------------- reading exact values back


def number(text: str, line: int | None = None) -> sp.Expr:
    """A real constant written as SymPy prints it (``2*sqrt(6)/3``, ``-3/2``, ``E``, ``log(2)``) or as a
    script literal (``3/2``, ``sqrt(2)``, ``pi``); ``inf`` / ``-inf`` / ``oo`` / ``-oo`` for ±∞."""
    t = text.strip().replace(" ", "")
    if t in INF:
        return INF[t]
    v = parse(t, _NAMES.get, line, dialect=_READ)
    if v.free_symbols or v.is_real is False:
        raise KernelError(f"「{text.strip()}」不是一个实数", line)
    return v


def _split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch in "({") - (ch in ")}")
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out]


def read_set(text: str, line: int | None = None) -> sp.Set:
    """``Fact.exact`` of an interval / points / finite-set fact -> a SymPy set."""
    t = text.strip()
    if t in ("EmptySet", "∅", "{}"):
        return sp.S.EmptySet
    if t == "Reals":
        return sp.Interval(-sp.oo, sp.oo)
    if t.startswith("{") and t.endswith("}"):
        vals = [number(x, line) for x in _split_top(t[1:-1]) if x]
        if any(v.is_infinite for v in vals):
            raise KernelError("有限集里不能有无穷", line)
        return sp.FiniteSet(*vals)
    m = _INTERVAL.match(t)
    if m and t.endswith(")"):
        ends = _split_top(t[m.end():-1])
        if len(ends) != 2:
            raise KernelError(f"看不懂区间「{t}」", line)
        lo, hi = number(ends[0], line), number(ends[1], line)
        lopen, ropen = {None: (False, False), "open": (True, True), "Lopen": (True, False),
                        "Ropen": (False, True)}[m.group(1)]
        return sp.Interval(lo, hi, lopen or lo == -sp.oo, ropen or hi == sp.oo)
    if t.startswith("Union(") and t.endswith(")"):
        return sp.Union(*(read_set(p, line) for p in _split_top(t[len("Union("):-1])))
    raise KernelError(f"这个事实不是区间或有限解集，数轴画不了（{t[:40]}）", line)


# ---------------------------------------------------------------- segments


def _f(v: sp.Expr) -> float:
    return fr.number_float(v)


def _pieces(s: sp.Set, line: int | None) -> list[sp.Set]:
    if s is sp.S.EmptySet:
        return []
    if isinstance(s, sp.Interval):
        return [s]
    if isinstance(s, sp.FiniteSet):
        return [sp.FiniteSet(v) for v in s]
    if isinstance(s, sp.Union):
        return [p for a in s.args for p in _pieces(a, line)]
    raise KernelError(f"这个集合数轴画不了（{str(s)[:40]}）", line)


def _seg(p: sp.Set) -> dict:
    if isinstance(p, sp.FiniteSet):
        v = next(iter(p))
        tex = rd.latex(v)
        return {"lo": _f(v), "hi": _f(v), "lo_open": False, "hi_open": False, "lo_tex": tex, "hi_tex": tex}
    lo_inf, hi_inf = p.start == -sp.oo, p.end == sp.oo
    return {"lo": None if lo_inf else _f(p.start), "hi": None if hi_inf else _f(p.end),
            "lo_open": bool(p.left_open or lo_inf), "hi_open": bool(p.right_open or hi_inf),
            "lo_tex": None if lo_inf else rd.latex(p.start), "hi_tex": None if hi_inf else rd.latex(p.end)}


def _segments(s: sp.Set, line: int | None) -> tuple[list[dict], list[sp.Expr]]:
    parts = _pieces(s, line)
    parts.sort(key=lambda p: (-math.inf if p.inf == -sp.oo else _f(p.inf)))
    ends = [e for p in parts for e in ((p.start, p.end) if isinstance(p, sp.Interval) else tuple(p)) if e.is_finite]
    return [_seg(p) for p in parts], ends


# ---------------------------------------------------------------- ticks and window


def nice_step(width: float, whole: bool = False) -> sp.Rational:
    """The smallest 1 / 2 / 5 × 10^k step that cuts ``width`` into at most ``TARGET`` steps (exact);
    ``whole``: everything on the line is an integer, so the step is at least 1."""
    if width <= 0:
        return sp.Integer(1)
    k = math.floor(math.log10(width / TARGET))
    for e in (k, k + 1):
        for m in STEPS:
            step = sp.Integer(m) * sp.Integer(10) ** e
            if whole and step < 1:
                continue
            if width / float(step) <= TARGET + 1e-9:
                return step
    return sp.Integer(10) ** (k + 2)


def _grid_tex(v: sp.Rational) -> str:
    if v.is_Integer:
        return str(v)
    s = f"{float(v):.10f}".rstrip("0").rstrip(".")
    return s


def axis(keys: list[tuple[float, str]]) -> tuple[tuple[float, float], list[dict]]:
    """``keys``: (value, LaTeX) of every finite end and point. Returns the window and the ticks."""
    if keys:
        lo, hi = min(k[0] for k in keys), max(k[0] for k in keys)
    else:
        lo, hi = DEFAULT_SPAN
    width = hi - lo if hi > lo else max(4.0, abs(lo))
    step = nice_step(width, whole=all(float(k[0]).is_integer() for k in keys))
    s = float(step)
    n0 = math.floor(lo / s + 1e-9) - 1
    n1 = math.ceil(hi / s - 1e-9) + 1
    x0, x1 = float(step * n0), float(step * n1)
    ticks: dict[float, str] = {}
    for n in range(n0, n1 + 1):
        v = step * n
        fv = round(float(v), 9) + 0.0
        if any(abs(fv - k[0]) < CLOSE * s and fv != k[0] for k in keys):
            continue
        ticks[fv] = _grid_tex(v)
    for v, tex in keys:
        ticks[v] = tex  # an end or a point keeps its exact label
    return (round(x0, 9) + 0.0, round(x1, 9) + 0.0), [{"v": v, "tex": ticks[v]} for v in sorted(ticks)]


# ---------------------------------------------------------------- the scene


def _given(scene: LineScene, src: str, line: int) -> Fact:
    fact = scene.given.get(src)
    if fact is None:
        raise KernelError(f"数轴用到的事实 {src} 不存在（或编译器没有把它放进 given）", line)
    return fact


def _set_of(fact: Fact, src: str, line: int) -> sp.Set:
    if fact.kind in ("interval", "set", "points"):
        s = read_set(fact.exact, line)
        if isinstance(s, sp.FiniteSet) and any(isinstance(v, sp.Tuple) for v in s):
            raise KernelError(f"{src} 是方程组的解，数轴画不了", line)
        return s
    if fact.kind in ("scalar", "length", "area", "volume", "count"):
        return sp.FiniteSet(number(fact.exact, line))
    raise KernelError(f"{src} 是{fact.kind}，数轴只画区间、有限解集和数", line)


def _span(d, line: int) -> sp.Set:
    lo, hi = number(d.lo, line), number(d.hi, line)
    closed = d.closed or (True, True)
    if lo == sp.oo or hi == -sp.oo:
        raise KernelError("span 左端不能是 inf，右端不能是 -inf", line)
    if lo.is_finite and hi.is_finite:
        if _f(lo) > _f(hi):
            raise KernelError(f"span 的左端 {d.lo} 大于右端 {d.hi}", line)
        if lo == hi and not all(closed):
            raise KernelError("span 两端相同时要写成闭区间 [a, a]（一个点）", line)
    return sp.Interval(lo, hi, not closed[0] or lo == -sp.oo, not closed[1] or hi == sp.oo)


def _point(scene: LineScene, d) -> sp.Expr:
    if d.src is None:
        if d.expr is None:
            raise KernelError(f"点 {d.name} 没有值", d.line)
        v = number(d.expr, d.line)
        if not v.is_finite:
            raise KernelError(f"点 {d.name} 不能在无穷远处", d.line)
        return v
    fact = _given(scene, d.src, d.line)
    s = _set_of(fact, d.src, d.line)
    if not isinstance(s, sp.FiniteSet):
        raise KernelError(f"{d.src} 是区间，不是一个数；点要取有限解集里的一个值（W.r:1）或一个数", d.line)
    vals = sorted(s, key=_f)
    if d.index is None:
        if len(vals) != 1:
            raise KernelError(f"{d.src} 有 {len(vals)} 个值，要写第几个：{d.src}:1", d.line)
        return vals[0]
    if not 1 <= d.index <= len(vals):
        raise KernelError(f"{d.src} 只有 {len(vals)} 个值，没有第 {d.index} 个", d.line)
    return vals[d.index - 1]


def evaluate(scene: LineScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> line1d`` block (only reads ``scene.given`` for facts of other figures)."""
    scene = scene if isinstance(scene, LineScene) else LineScene.model_validate(scene)
    t0 = time.perf_counter()
    sets: dict[str, list[dict]] = {}
    keys: dict[float, str] = {}
    for d in scene.sets:
        if d.name in sets:
            raise KernelError(f"集合「{d.name}」在这条数轴上写了两次", d.line)
        s = _set_of(_given(scene, d.src, d.line), d.src, d.line) if d.src else _span(d, d.line)
        segs, ends = _segments(s, d.line)
        sets[d.name] = segs
        for e in ends:
            keys.setdefault(_f(e), rd.latex(e))
    pts: dict[str, dict] = {}
    for d in scene.pts:
        if d.name in pts:
            raise KernelError(f"点 {d.name} 在这条数轴上写了两次", d.line)
        v = _point(scene, d)
        pts[d.name] = {"x": _f(v), "tex": rd.latex(v)}
        keys.setdefault(_f(v), rd.latex(v))
    window, ticks = axis(sorted(keys.items()))
    fig = LineFig(kind="line1d", window=window, ticks=ticks, sets=sets, pts=pts)
    return KernelResult(name=scene.name, fig=fig, pts_exact={}, params={}, facts={}, proofs={}, checks={},
                        warnings=[], elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))


def holds(scene: LineScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    raise KernelError("数轴不承载关系结论（关系请在 calc 里用 prove 证）")
