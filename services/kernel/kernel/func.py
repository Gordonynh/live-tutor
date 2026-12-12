"""plot2d kernel: ``PlotScene`` -> ``KernelResult`` (function graphs, derivative, monotonicity,
extrema). Specification: docs/V02-ARCH.md §2.1, §4.1; handoff: docs/handoff/V02-kernel-func.md.

``engine.Kernel`` routes every scene whose ``kind`` is ``plot2d`` here. The module is split in four:

    func_expr.py   whitelist grammar of function bodies and scalar expressions
    func_read.py   Chinese / LaTeX forms of expressions, intervals and point sets
    func_plot.py   window, ticks and curve sampling (floats only)
    func.py        this file: statements in source order, facts, proofs, checks, the figure

v0.8 slider (``param a in [lo, hi] step s [= v]``, docs/handoff/V08-0.md §2.2, §3.3; OPS §13.2): a function body
may use the figure's one parameter. Everything the kernel states (facts, points, pieces, tables, checks, proofs) is
computed at the default value only, as if the script had written that number into the body, so the narration's
slots stay default-value slots; besides that, every curve that uses the parameter is sampled once per value
``lo, lo+step, …, hi`` (at most ``SLIDER_MAX``) into ``PlotCurve.family``, all in one window that is chosen with
every value's curve in view (the page switches paths locally, the window never jumps).

Contract of both public functions:

* bad input raises ``kernel.errors.KernelError`` with the 1-based source ``line``;
* exact arithmetic with SymPy, nothing goes through ``eval`` / ``sympify`` / ``parse_expr`` on
  script text (function bodies are parsed with a whitelist grammar, see ``func_expr.py``);
* ``op_timeout_s`` is the per-statement time limit (``guard.call_with_timeout``); ``None`` = none;
* what cannot be computed exactly (zeros without a closed form, a domain that is not a finite
  union of intervals) is an error for the statement that needs it, never a guess.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

import sympy as sp
from sympy.calculus.util import continuous_domain

from contracts import Call, CheckResult, Fact, KernelResult, PlotFig, PlotScene, Proof

from . import func_plot as fp
from . import func_read as fr
from . import geom
from . import reader_zh as rd
from .errors import KernelError, KernelTimeout
from .func_expr import RESERVED, X, parse, parse_body, parse_number
from .guard import call_with_timeout

FN_NAME = re.compile(r"[a-z]\d*")
IDENT = re.compile(r"[A-Za-z_]\w*")
INDEX = re.compile(r"[1-9]\d{0,3}")
POINT = rd.POINT
# measure -> (kind of the fact, number of arguments)
MEASURES = {
    "expr": ("expr", 1), "factored": ("expr", 1), "root": ("scalar", 2), "value": ("scalar", 2),
    "val": ("scalar", 1), "piece": ("interval", 2), "incr": ("interval", 1), "decr": ("interval", 1),
    "interval": ("interval", 1), "max": ("scalar", 2), "min": ("scalar", 2),
    "argmax": ("points", 2), "argmin": ("points", 2),
}
RELATIONS = ("pos", "neg", "rising", "falling", "localmax", "localmin", "eq")
STATUS = {True: "proved", False: "refuted", None: "unknown"}
SLIDER_MAX = 41  # values of one slider, lo and hi included; more is an error that asks for a larger step
ARROW = {"up": r"\nearrow", "down": r"\searrow", "flat": r"\rightarrow"}
MARK = {"up": "+", "down": "-", "flat": "0"}


class Unsolved(KernelError):
    """The analysis has no finite exact answer (zeros without a closed form, a domain that is not
    a finite union of intervals…). An ``ask`` that needs it fails; a ``prove`` becomes unknown."""


@dataclass
class Fn:
    """One function of x: a ``func`` (order 0) or the ``order``-th derivative of the func ``base``."""

    name: str
    expr: sp.Expr
    tex: str
    say: str
    base: str
    order: int
    line: int
    family: list[sp.Expr] | None = None  # v0.8: the function at every slider value (None: it does not use it)


@dataclass
class Slider:
    """The figure's ``param`` line, checked: exact values ascending and the index of the default."""

    name: str
    values: list[sp.Expr]
    at: int
    line: int

    @property
    def default(self) -> sp.Expr:
        return self.values[self.at]


def _integer(e: sp.Expr) -> int | None:
    """The exact value as an int when it is a whole number (``(pi - (-pi)) / (pi/4)`` is 8), else None."""
    e = e if e.is_Rational else sp.simplify(e)
    return int(e) if e.is_Integer else None


def slider_of(scene: PlotScene) -> Slider | None:
    """The slider of a plot2d scene, checked (docs/handoff/V08-0.md §2.2): one per figure, ``lo < hi``,
    ``step > 0``, ``[lo, hi]`` a whole number of steps, at most ``SLIDER_MAX`` values, the default one of them.
    None when the figure has no ``param`` line. Raises ``KernelError`` with the line of the ``param``."""
    if not scene.sliders:
        return None
    if len(scene.sliders) > 1:
        raise KernelError("a plot2d figure has at most one param (one slider)", scene.sliders[1].line)
    d = scene.sliders[0]
    if not FN_NAME.fullmatch(d.name) or d.name in RESERVED:
        raise KernelError(f"bad param name '{d.name}' (one lower-case letter, optional digits; x and e are taken)", d.line)
    if any(f.name == d.name for f in scene.funcs):
        raise KernelError(f"param {d.name}: {d.name} is already a function name", d.line)
    lo, hi, step = (geom.canon(parse_number(t, {}, d.line)) for t in (d.lo, d.hi, d.step))
    if not _f(lo) < _f(hi):
        raise KernelError(f"param {d.name}: the smallest value {lo} is not smaller than the largest {hi}", d.line)
    if not _f(step) > 0:
        raise KernelError(f"param {d.name}: the step {step} must be positive", d.line)
    n = _integer((hi - lo) / step)
    if n is None:
        raise KernelError(f"param {d.name}: from {lo} to {hi} is not a whole number of steps of {step}; "
                          "choose a step that divides hi - lo", d.line)
    if n + 1 > SLIDER_MAX:
        raise KernelError(f"param {d.name}: {n + 1} values, at most {SLIDER_MAX}; use a larger step", d.line)
    k = 0
    if d.default is not None:
        want = geom.canon(parse_number(d.default, {}, d.line))
        k = _integer((want - lo) / step)
        if k is None or not 0 <= k <= n:
            raise KernelError(f"param {d.name}: the default {want} is not one of the values {lo}, {lo + step}, …, {hi}",
                              d.line)
    return Slider(d.name, [geom.canon(lo + i * step) for i in range(n + 1)], k, d.line)


def body_at(text: str, slider: Slider | None, value: sp.Expr | None, line: int | None = None) -> tuple[sp.Expr, bool]:
    """A function body in ``x`` with the slider's name read as ``value`` (exact), expanded; and whether the
    body uses the name. Same whitelist as ``parse_body``: with no slider it is ``parse_body``."""
    if slider is None:
        return parse_body(text, line), False
    used: list[bool] = []

    def resolve(name: str) -> sp.Expr | None:
        if name == "x":
            return X
        if name == slider.name:
            used.append(True)
            return value
        return None

    return sp.expand(parse(text, resolve, line)), bool(used)


def family_of(text: str, slider: Slider, name: str, line: int | None = None) -> list[sp.Expr]:
    """The body at every slider value; a value at which it is not a real function of x is an error that names it."""
    out = []
    for v in slider.values:
        try:
            out.append(body_at(text, slider, v, line)[0])
        except KernelError as e:
            raise KernelError(f"func {name}: at {slider.name} = {v}: {e.msg}; change the range of param {slider.name}",
                              line) from None
    return out


@dataclass
class Layout:
    """Monotonicity partition of a function's domain, left to right. ``cuts[i]`` is what separates
    ``pieces[i]`` from ``pieces[i + 1]``: a zero of the derivative, a single point missing from the
    domain (``gap``), or None when the two pieces do not touch."""

    pieces: list[tuple[sp.Interval, str]]
    cuts: list[tuple[sp.Expr, str] | None]

    def stationary(self) -> list[sp.Expr]:
        return [c[0] for c in self.cuts if c is not None and c[1] == "zero"]

    def runs(self, want: str) -> list[sp.Interval]:
        """The intervals on which the function goes ``want`` (``up`` / ``down``), left to right.
        Two neighbouring pieces of that direction are one interval when only a stationary point
        lies between them: the function is defined and continuous there, so it keeps rising (or
        falling) across it (x³ rises on the whole line, not on two halves). A point missing from
        the domain keeps them apart (1/x falls on each side of 0, not across it)."""
        out: list[sp.Interval] = []
        for i, (iv, way) in enumerate(self.pieces):
            if way != want:
                continue
            cut = self.cuts[i - 1] if i else None
            if out and cut is not None and cut[1] == "zero" and self.pieces[i - 1][1] == want:
                out[-1] = sp.Interval.open(out[-1].start, iv.end)
            else:
                out.append(iv)
        return out


# ---------------------------------------------------------------- exact helpers


def _f(v) -> float:
    """Float of an exact real (also ±oo); the one conversion used for every number of the figure."""
    return float(sp.N(v, 20)) + 0.0


def _show(t) -> str:
    return t if isinstance(t, str) else rd.show_term(t)


def _polarity(e: sp.Expr) -> int | None:
    """+1 / -1 / 0 for a real constant that is positive / negative / zero; None when undecided."""
    if e.is_positive:
        return 1
    if e.is_negative:
        return -1
    if e.is_zero or e.equals(0):
        return 0
    v = sp.N(e, 30)
    if not v.is_real:
        return None
    return 1 if v > 0 else -1


def _same(a: sp.Expr, b: sp.Expr) -> bool | None:
    """Three-valued a == b for exact reals."""
    return True if a == b else (a - b).equals(0)


def _probe(a: sp.Expr, b: sp.Expr) -> sp.Expr:
    """An exact point strictly between a and b (either may be infinite)."""
    if a == -sp.oo:
        return sp.Integer(0) if b == sp.oo else b - 1
    return a + 1 if b == sp.oo else (a + b) / 2


def _contains(iv: sp.Interval, z: sp.Expr) -> bool:
    a, b, v = _f(iv.start), _f(iv.end), _f(z)
    return a < v < b or (v == a and not iv.left_open) or (v == b and not iv.right_open)


def _within(iv: sp.Interval, comps: list[sp.Interval]) -> bool:
    """Is the interval inside one of the (disjoint) intervals ``comps``?"""
    a, b = _f(iv.start), _f(iv.end)
    for c in comps:
        ca, cb = _f(c.start), _f(c.end)
        left = ca < a or (ca == a and (iv.left_open or not c.left_open))
        right = b < cb or (b == cb and (iv.right_open or not c.right_open))
        if left and right:
            return True
    return False


def _domain(e: sp.Expr, what: str) -> list[sp.Interval]:
    """Where the expression is defined and continuous, as disjoint intervals in ascending order."""
    if e.is_polynomial(X):
        return [sp.S.Reals]
    try:
        dom = continuous_domain(e, X, sp.S.Reals)
    except (NotImplementedError, ValueError, TypeError):
        raise Unsolved(f"cannot determine the domain of {what}") from None
    parts = [dom] if isinstance(dom, sp.Interval) else list(dom.args) if isinstance(dom, sp.Union) else []
    if not parts or not all(isinstance(p, sp.Interval) for p in parts):
        raise Unsolved(f"the domain of {what} is not a finite union of intervals")
    return sorted(parts, key=lambda p: _f(p.start))


def _zeros(e: sp.Expr, comps: list[sp.Interval], what: str) -> list[sp.Expr]:
    """Real zeros of the expression inside ``comps``, ascending, each listed once."""
    if e == 0:
        raise Unsolved(f"{what} is zero everywhere")
    found: list[sp.Expr] | None = None
    if e.is_polynomial(X):
        poly = sp.Poly(e, X)
        if poly.degree() <= 0:
            return []
        if poly.domain.is_ZZ or poly.domain.is_QQ:
            found = list(set(sp.real_roots(poly)))  # exact count; CRootOf when there is no simple radical form
            if any(z.has(sp.CRootOf) for z in found):
                radical = [z for z in sp.roots(poly, filter="R") if not z.has(sp.I)]
                if len(radical) != len(found):
                    raise Unsolved(f"the zeros of {what} have no closed form")
                found = radical
    if found is None:
        try:
            sol = sp.solveset(e, X, sp.Union(*comps))
        except (NotImplementedError, TypeError, ValueError):  # what solveset raises when it gives up
            raise Unsolved(f"cannot solve {what} = 0") from None
        if not (sol is sp.S.EmptySet or isinstance(sol, sp.FiniteSet)):
            raise Unsolved(f"the zeros of {what} are not a finite set the kernel can list")
        found = list(sol)
        if any(z.free_symbols or z.has(sp.I, sp.CRootOf) or z.is_real is False for z in found):
            raise Unsolved(f"the zeros of {what} have no closed form")
    found = [geom.canon(z) for z in found]
    return sorted((z for z in found if any(_contains(c, z) for c in comps)), key=_f)


# ---------------------------------------------------------------- one solved scene


@dataclass
class Solved:
    """One evaluated plot2d scene: exact functions, points and the value of every ask."""

    scene: PlotScene
    slider: Slider | None = None
    fns: dict[str, Fn] = field(default_factory=dict)
    span: sp.Interval | None = None
    names: dict[str, sp.Expr] = field(default_factory=dict)  # scalars usable in expressions: lo, hi, scalar asks
    pts: dict[str, tuple[str, sp.Expr, sp.Expr]] = field(default_factory=dict)  # point -> (function, x, y)
    values: dict[str, tuple[str, object]] = field(default_factory=dict)  # ask -> (kind, value)
    verdicts: dict[str, bool | None] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    _domains: dict[str, list[sp.Interval]] = field(default_factory=dict)
    _layouts: dict[str, Layout] = field(default_factory=dict)

    # ------------------------------------------------------------ terms

    def fn(self, t) -> Fn:
        if not isinstance(t, str) or t not in self.fns:
            raise KernelError(f"unknown function {_show(t)}")
        return self.fns[t]

    def point(self, t) -> tuple[str, sp.Expr, sp.Expr]:
        if not isinstance(t, str) or t not in self.pts:
            raise KernelError(f"unknown point {_show(t)}")
        return self.pts[t]

    def number(self, t) -> sp.Expr:
        """A scalar expression: numbers, ``lo`` / ``hi``, earlier scalar asks."""
        try:
            return geom.canon(parse_number(_show(t), self.names))
        except KernelError as e:
            p = self.slider.name if self.slider else None
            if p and e.msg == f"unknown name '{p}' in expression":
                raise KernelError(f"the slider parameter {p} can only be used in func bodies; everything else is "
                                  f"stated at its default value {self.slider.default}, write that number") from None
            raise

    def operand(self, t) -> sp.Expr:
        """One side of ``eq``: a scalar ask or a scalar expression."""
        if isinstance(t, str) and t in self.values and self.values[t][0] != "scalar":
            raise KernelError(f"'{t}' is not a number")
        return self.number(t)

    def region(self, t) -> list[sp.Interval]:
        """``span`` or an interval ask (which may list several intervals)."""
        if t == "span":
            if self.span is None:
                raise KernelError("this figure has no span")
            return [self.span]
        if isinstance(t, str) and t in self.values and self.values[t][0] == "interval":
            return list(self.values[t][1])
        raise KernelError(f"'{_show(t)}' is not an interval (write span or the name of an interval ask)")

    def value_at(self, f: Fn, x: sp.Expr) -> sp.Expr:
        v = f.expr.subs(X, x)
        if v.has(sp.zoo, sp.nan, sp.oo, sp.I) or v.is_real is False:
            raise KernelError(f"{f.name} is not defined at x = {x}")
        return geom.canon(v)

    # ------------------------------------------------------------ analysis

    def domain(self, f: Fn) -> list[sp.Interval]:
        if f.name not in self._domains:
            self._domains[f.name] = _domain(f.expr, f.name)
        return self._domains[f.name]

    def layout(self, f: Fn) -> Layout:
        """The domain cut at the real zeros of the derivative; each piece gets the direction read
        off one inner point. Same-direction neighbours stay two pieces here (the trend table and
        ``arc`` / ``zone`` are per piece); ``incr`` / ``decr`` join them (``Layout.runs``)."""
        if f.name in self._layouts:
            return self._layouts[f.name]
        d = sp.expand(sp.diff(f.expr, X))
        if d.has(sp.Abs, sp.sign, sp.Piecewise, sp.Derivative):  # names-ok: SymPy API member
            raise Unsolved(f"{f.name} is not differentiable everywhere (piecewise functions are not supported)")
        comps = self.domain(f)
        if not f.expr.is_polynomial(X):
            smooth = _domain(d, f"the derivative of {f.name}")
            if not all(_within(c.interior, smooth) for c in comps):
                raise Unsolved(f"the derivative of {f.name} is not defined on the whole domain")
        zs = [] if d == 0 else _zeros(d, comps, f"the derivative of {f.name}")
        pieces: list[tuple[sp.Interval, str]] = []
        cuts: list[tuple[sp.Expr, str] | None] = []
        for i, c in enumerate(comps):
            marks = [c.start, *(z for z in zs if _f(c.start) < _f(z) < _f(c.end)), c.end]
            for a, b in zip(marks, marks[1:]):
                way = _polarity(d.subs(X, _probe(a, b)))
                if way is None:
                    raise Unsolved(f"cannot tell whether {f.name} rises or falls on ({a}, {b})")
                pieces.append((sp.Interval.open(a, b), {1: "up", -1: "down", 0: "flat"}[way]))
                cuts.append((b, "zero"))
            cuts.pop()
            if i + 1 < len(comps):
                cuts.append((c.end, "gap") if _f(comps[i + 1].start) == _f(c.end) else None)
        self._layouts[f.name] = Layout(pieces, cuts)
        return self._layouts[f.name]

    def extreme(self, f: Fn, iv: sp.Interval, top: bool) -> tuple[sp.Expr, list[sp.Expr]]:
        """Largest / smallest value on a bounded closed interval and every x where it is taken:
        the ends are compared with the stationary points inside."""
        if iv.left_open or iv.right_open or not (iv.start.is_finite and iv.end.is_finite):
            raise KernelError(f"a maximum or minimum needs a bounded closed interval, got {iv}")
        if not _within(iv, self.domain(f)):
            raise KernelError(f"{f.name} is not defined on the whole of {iv}")
        a, b = _f(iv.start), _f(iv.end)
        xs = [iv.start, *(z for z in self.layout(f).stationary() if a < _f(z) < b)] + ([iv.end] if b > a else [])
        vals = [self.value_at(f, x) for x in xs]
        nums = [_f(v) for v in vals]
        k = nums.index(max(nums) if top else min(nums))
        at = [x for x, v, n in zip(xs, vals, nums) if v == vals[k] or (abs(n - nums[k]) < 1e-9 and _same(v, vals[k]))]
        return vals[k], at

    # ------------------------------------------------------------ measures

    def measure(self, c: Call) -> tuple[str, object]:
        fn, a = c.fn, c.args
        if fn not in MEASURES:
            raise KernelError(f"unknown plot2d measure {fn}()")
        kind, arity = MEASURES[fn]
        if len(a) != arity:
            raise KernelError(f"wrong arguments: {rd.show_term(c)}")
        if fn == "val":
            return kind, self.number(a[0])
        if fn == "interval":
            return kind, self.region(a[0])
        f = self.fn(a[0])
        if fn == "expr":
            return kind, f.expr
        if fn == "factored":
            return kind, sp.factor(f.expr)
        if fn == "value":
            return kind, self.value_at(f, self.number(a[1]))
        if fn in ("root", "piece"):
            if not isinstance(a[1], str) or not INDEX.fullmatch(a[1]):
                raise KernelError(f"{rd.show_term(c)}: the second argument is a position 1, 2, 3…")
            i = int(a[1])
            if fn == "root":
                zs = _zeros(f.expr, self.domain(f), f.name)
                if i > len(zs):
                    raise KernelError(f"{rd.show_term(c)}: {f.name} has {len(zs) or 'no'} real zero{'s' * (len(zs) != 1)}")
                return kind, zs[i - 1]
            pieces = self.layout(f).pieces
            if i > len(pieces):
                raise KernelError(f"{rd.show_term(c)}: {f.name} has {len(pieces)} monotonic piece{'s' * (len(pieces) != 1)}")
            return kind, [pieces[i - 1][0]]
        if fn in ("incr", "decr"):
            want = "up" if fn == "incr" else "down"
            ivs = self.layout(f).runs(want)
            if not ivs:
                raise KernelError(f"{f.name} has no {'increasing' if fn == 'incr' else 'decreasing'} interval")
            return kind, ivs
        ivs = self.region(a[1])
        if len(ivs) != 1:
            raise KernelError(f"{rd.show_term(c)}: '{a[1]}' is more than one interval")
        best, at = self.extreme(f, ivs[0], fn in ("max", "argmax"))
        if fn in ("argmax", "argmin") and self._monotone(f, ivs[0], "flat"):
            raise KernelError(f"{rd.show_term(c)}: {f.name} is constant there, the value is taken at every x")
        return kind, best if fn in ("max", "min") else at

    def fact(self, name: str, kind: str, src: str, v) -> Fact:
        if kind == "expr":
            try:
                form = {"exact": str(v), "latex": fr.expr_latex(v), "spoken": fr.expr_spoken(v), "float": None}
            except rd.ReaderError:
                raise KernelError(f"ask {name}: there is no reading for {v}") from None
        elif kind == "scalar":
            say, exact = fr.number_spoken(v)
            if not exact:
                self.warnings.append(f"ask {name}: no exact reading for {v}, spoken form is approximate")
            form = {"exact": str(v), "latex": rd.latex(v), "spoken": say, "float": fr.number_float(v)}
        else:
            ends = [e for iv in v for e in (iv.start, iv.end) if e.is_finite] if kind == "interval" else list(v)
            if not all(fr.number_spoken(e)[1] for e in ends):
                self.warnings.append(f"ask {name}: no exact reading for some of {ends}, spoken form is approximate")
            form = fr.intervals_form(v) if kind == "interval" else fr.points_form(v)
        return Fact(name=name, kind=kind, expr=src, deg=None, **form)

    # ------------------------------------------------------------ relations (three-valued)

    def relation(self, c: Call) -> bool | None:
        fn, a = c.fn, c.args
        if fn not in RELATIONS:
            raise KernelError(f"unknown plot2d relation {fn}()")
        if len(a) != 2:
            raise KernelError(f"wrong arguments: {rd.show_term(c)}")
        if fn == "eq":
            return _same(self.operand(a[0]), self.operand(a[1]))
        f = self.fn(a[0])
        if fn in ("localmax", "localmin"):
            on, x, _ = self.point(a[1])
            if on != f.name:
                raise KernelError(f"point {a[1]} lies on {on}, not on {f.name}")
            try:
                lay = self.layout(f)
            except Unsolved:
                return None
            want = ("up", "down") if fn == "localmax" else ("down", "up")
            for i, cut in enumerate(lay.cuts):  # a turning point: the direction changes across a stationary point
                if cut is not None and cut[1] == "zero" and _same(cut[0], x):
                    return (lay.pieces[i][1], lay.pieces[i + 1][1]) == want
            return False
        ivs = self.region(a[1])
        try:
            if fn in ("pos", "neg"):
                each = [self._always(f, iv, 1 if fn == "pos" else -1) for iv in ivs]
            else:
                each = [self._monotone(f, iv, "up" if fn == "rising" else "down") for iv in ivs]
        except Unsolved:
            if fn in ("pos", "neg") and any(self._counterexample(f, iv, 1 if fn == "pos" else -1) for iv in ivs):
                return False
            return None
        return False if False in each else None if None in each else True

    def _always(self, f: Fn, iv: sp.Interval, want: int) -> bool | None:
        """Is f positive (``want`` = 1) / negative (-1) at every point of the interval? It is when
        f is continuous there, has no zero there, and one inner point has the wanted polarity."""
        comps = self.domain(f)
        if not _within(iv, comps) or f.expr == 0:
            return False
        if any(_contains(iv, z) for z in _zeros(f.expr, comps, f.name)):
            return False
        got = _polarity(f.expr.subs(X, _probe(iv.start, iv.end)))
        return None if got is None else got == want

    def _counterexample(self, f: Fn, iv: sp.Interval, want: int) -> bool:
        """Numeric refutation when the exact route is closed: a sample with the other polarity."""
        val = fp.numeric(f.expr)
        a, b = _f(iv.start), _f(iv.end)
        a, b = max(a, min(b, 0.0) - 50.0), min(b, max(a, 0.0) + 50.0)
        ys = [val(a + (b - a) * (i + 0.5) / 200) for i in range(200)]
        return any(y is not None and y * want < -1e-9 for y in ys)

    def _monotone(self, f: Fn, iv: sp.Interval, want: str) -> bool:
        """Is f increasing (``up``) / decreasing (``down``) / constant (``flat``) on the whole
        interval? Every monotonic piece the interval reaches into must go that way."""
        if not _within(iv, self.domain(f)):
            return False
        a, b = _f(iv.start), _f(iv.end)
        over = [way for p, way in self.layout(f).pieces if max(a, _f(p.start)) < min(b, _f(p.end))]
        return bool(over) and all(way == want for way in over)

    def reading(self, c: Call) -> tuple[str, str]:
        """(spoken, board) of a relation, docs/V02-ARCH.md §4.1."""
        fn, a = c.fn, c.args
        if fn == "eq":
            va, vb = self.operand(a[0]), self.operand(a[1])
            return (rd.space_latin(f"{fr.number_spoken(va)[0]}等于{fr.number_spoken(vb)[0]}"),
                    f"${rd.latex(va)}={rd.latex(vb)}$")
        f = self.fn(a[0])
        subject = f.say + (" " if f.say[-1].isascii() else "")  # "f(x) 在…", "f(x) 的导数在…"
        if fn in ("localmax", "localmin"):
            x = self.point(a[1])[1]
            word = "极大值" if fn == "localmax" else "极小值"
            return (rd.space_latin(f"{subject}在 x 等于{fr.number_spoken(x)[0]}处取得{word}"),
                    f"${f.tex}$ 在 $x={rd.latex(x)}$ 处取得{word}")
        ivs = self.region(a[1])
        ends, tex = fr.intervals_spoken(ivs), fr.intervals_tex(ivs)
        if fn in ("pos", "neg"):
            zh, op = ("大于零", ">0") if fn == "pos" else ("小于零", "<0")
            return rd.space_latin(f"在区间{ends}上，{f.say}{zh}"), f"在 ${tex}$ 上，${f.tex}{op}$"
        word = "单调递增" if fn == "rising" else "单调递减"
        return rd.space_latin(f"{subject}在区间{ends}上{word}"), f"${f.tex}$ 在 ${tex}$ 上{word}"


# ---------------------------------------------------------------- statements


def _run(fn: Callable, seconds: float | None, label: str, line: int | None):
    """One statement under the time limit; every ``KernelError`` leaves with the statement's line."""
    try:
        return call_with_timeout(fn, seconds, label)
    except KernelTimeout as e:
        raise KernelTimeout(e.label, e.seconds, line) from None
    except KernelError as e:
        if e.line is None and line is not None:
            raise KernelError(e.msg, line) from None
        raise
    except RecursionError:
        raise KernelError(f"{label}: expression too deep", line) from None
    except NotImplementedError as e:
        raise KernelError(f"{label}: no exact method for this ({str(e).strip() or 'SymPy'})", line) from None


def _fresh(st: Solved, name: str, line: int) -> None:
    if not IDENT.fullmatch(name) or name in RESERVED:
        raise KernelError(f"bad name '{name}'", line)
    if name in st.fns or name in st.pts or name in st.values or name in st.verdicts \
            or (st.slider is not None and name == st.slider.name):
        raise KernelError(f"name {name} is defined twice", line)


def _solve(scene: PlotScene, seconds: float | None) -> tuple[Solved, KernelResult]:
    t0 = time.perf_counter()
    slider = _run(lambda: slider_of(scene), seconds, "param", scene.sliders[0].line if scene.sliders else None)
    st = Solved(scene, slider)
    facts: dict[str, Fact] = {}
    proofs: dict[str, Proof] = {}
    steps = [("func", d) for d in scene.funcs] + ([("span", scene.span)] if scene.span else []) \
        + [("let", d) for d in scene.lets] + [("ask", d) for d in scene.asks] + [("prove", d) for d in scene.proves]

    for what, d in sorted(steps, key=lambda s: s[1].line):  # source order; the sort is stable
        run = lambda label, fn, line=d.line: _run(fn, seconds, label, line)  # noqa: E731
        if what == "func":
            if not FN_NAME.fullmatch(d.name) or d.name in RESERVED:
                raise KernelError(f"bad function name '{d.name}' (one lower-case letter, optional digits; "
                                  "x and e are taken)", d.line)
            _fresh(st, d.name, d.line)
            if d.var != "x":
                raise KernelError(f"the variable of {d.name} must be x", d.line)
            if isinstance(d.expr, str):
                body, uses = run(f"func {d.name}", lambda d=d: body_at(d.expr, slider, slider and slider.default))
                fam = run(f"func {d.name}", lambda d=d: family_of(d.expr, slider, d.name)) if uses else None
                st.fns[d.name] = Fn(d.name, body, *fr.fn_names(d.name, 0), base=d.name, order=0, line=d.line, family=fam)
            else:
                if d.expr.fn != "deriv" or len(d.expr.args) != 1:
                    raise KernelError(f"let {d.name}: a function is defined by deriv(<function>), "
                                      f"got {rd.show_term(d.expr)}", d.line)
                src = run(f"let {d.name}", lambda d=d: st.fn(d.expr.args[0]))
                body = run(f"let {d.name}", lambda src=src: sp.expand(sp.diff(src.expr, X)))
                fam = None if src.family is None else \
                    run(f"let {d.name}", lambda src=src: [sp.expand(sp.diff(e, X)) for e in src.family])
                st.fns[d.name] = Fn(d.name, body, *fr.fn_names(src.base, src.order + 1), base=src.base,
                                    order=src.order + 1, line=d.line, family=fam)
        elif what == "span":
            lo, hi = run("span", lambda d=d: (st.number(d.lo), st.number(d.hi)))
            if not _f(lo) < _f(hi):
                raise KernelError(f"span: the left end {lo} is not smaller than the right end {hi}", d.line)
            st.span = sp.Interval(lo, hi, left_open=not d.closed[0], right_open=not d.closed[1])
            st.names.update(lo=lo, hi=hi)
        elif what == "let":
            if not POINT.fullmatch(d.name):
                raise KernelError(f"'{d.name}' is not a point name (one capital letter, optional digits)", d.line)
            _fresh(st, d.name, d.line)
            if d.expr.fn != "at" or len(d.expr.args) != 2:
                raise KernelError(f"let {d.name}: a point is defined by at(<function>, <x>), got {rd.show_term(d.expr)}", d.line)

            def place(d=d):
                f = st.fn(d.expr.args[0])
                x = st.number(d.expr.args[1])
                return f.name, x, st.value_at(f, x)

            st.pts[d.name] = run(f"let {d.name}", place)
        elif what == "ask":
            _fresh(st, d.name, d.line)
            kind, v = run(f"ask {d.name}", lambda d=d: st.measure(d.expr))
            facts[d.name] = run(f"ask {d.name}", lambda d=d, kind=kind, v=v: st.fact(d.name, kind, rd.show_term(d.expr), v))
            st.values[d.name] = (kind, v)
            if kind == "scalar":
                st.names[d.name] = v
        else:
            _fresh(st, d.name, d.line)
            if d.expr.fn not in RELATIONS:
                raise KernelError(f"unknown plot2d relation {d.expr.fn}()", d.line)
            verdict = run(f"prove {d.name}", lambda d=d: st.relation(d.expr))
            say, board = run(f"prove {d.name}", lambda d=d: st.reading(d.expr))
            st.verdicts[d.name] = verdict
            proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), status=STATUS[verdict], spoken=say, board=board)

    checks: dict[str, CheckResult] = {}
    for d in scene.checks:
        if d.name not in st.values:
            raise KernelError(f"check {d.name}: there is no ask named {d.name}", d.line)
        kind, got = st.values[d.name]
        if kind != "scalar":
            raise KernelError(f"check {d.name}: only a number can be checked, {d.name} is of kind {kind}", d.line)
        want = _run(lambda d=d: st.number(d.expr), seconds, f"check {d.name}", d.line)
        same = _run(lambda got=got, want=want: _same(got, want), seconds, f"check {d.name}", d.line)
        if same is None:
            st.warnings.append(f"check {d.name}: equality with {want} could not be decided")
        elif same is False:
            st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
        checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same is not False)

    fig = _figure(st, seconds)
    result = KernelResult(
        name=scene.name, fig=fig, pts_exact={k: (str(x), str(y)) for k, (_, x, y) in st.pts.items()}, params={},
        facts=facts, proofs=proofs, checks=checks, warnings=list(st.warnings),
        elapsed_ms=round((time.perf_counter() - t0) * 1000, 3),
    )
    return st, result


# ---------------------------------------------------------------- the figure


def _trend(st: Solved, f: Fn, lay: Layout) -> dict:
    """Trend table of a function: intervals and the points between them alternate; rows x, d, f."""
    cell = lambda s: [{"t": "math", "s": s}]  # noqa: E731
    text = lambda s: [{"t": "text", "s": s}]  # noqa: E731
    row_x, row_d, row_f = [cell("x")], [cell(fr.fn_names(f.base, f.order + 1)[0])], [cell(f.tex)]
    for i, (iv, way) in enumerate(lay.pieces):
        row_x.append(cell(fr.interval_tex(iv)))
        row_d.append(cell(MARK[way]))
        row_f.append(cell(ARROW[way]))
        cut = lay.cuts[i] if i < len(lay.cuts) else None
        if cut is None:
            continue
        row_x.append(cell(rd.latex(cut[0])))
        if cut[1] == "gap":
            row_d.append(text("无定义"))
            row_f.append(text("无定义"))
            continue
        row_d.append(cell("0"))
        turn = (way, lay.pieces[i + 1][1])
        word = {("up", "down"): "极大值 ", ("down", "up"): "极小值 "}.get(turn)
        row_f.append(text(word) + cell(rd.latex(st.value_at(f, cut[0]))) if word else text("无极值"))
    return {"rows": [{"key": "x", "cells": row_x}, {"key": "d", "cells": row_d}, {"key": "f", "cells": row_f}]}


def family_paths(exprs: list[sp.Expr], at: int, default_paths: list, ends: list[sp.Expr], win: dict) -> list:
    """Sampled polylines of the function at every slider value, in the figure's window: the span ends are
    samples where the function is defined there; ``paths[at]`` is the default curve's ``paths`` itself."""
    out = []
    for i, e in enumerate(exprs):
        if i == at:
            out.append(default_paths)
            continue
        val = fp.numeric(e)
        keys = {_f(x): y for x in ends if (y := val(_f(x))) is not None}
        out.append(fp.sample_curve(val, win, keys))
    return out


def family_dict(slider: Slider, paths: list) -> dict:
    """``PlotFamily`` of one curve (docs/handoff/V08-0.md §3.3)."""
    name = slider.name
    tex = name[0] + (f"_{{{name[1:]}}}" if len(name) > 1 else "")
    return {"param": name, "tex": tex, "values": [_f(v) for v in slider.values],
            "labels": [re.sub(r"^- ", "-", sp.latex(v)) for v in slider.values], "at": slider.at, "paths": paths}


def _family(slider: Slider, exprs: list[sp.Expr], default_paths: list, ends: list[sp.Expr], win: dict) -> dict:
    return family_dict(slider, family_paths(exprs, slider.at, default_paths, ends, win))


def _figure(st: Solved, seconds: float | None) -> PlotFig:
    span = st.span
    ends = [span.start, span.end] if span is not None else []
    declared = [f for f in st.fns.values() if f.order == 0]
    layouts: dict[str, Layout] = {}
    for f in st.fns.values():
        try:
            layouts[f.name] = _run(lambda f=f: st.layout(f), seconds, f"pieces of {f.name}", f.line)
        except KernelError as e:  # the curve is still drawn; arc / zone / the trend table are not available
            st.warnings.append(f"figure: no monotonic pieces for {f.name}: {e.msg}")

    def value(f: Fn, x: sp.Expr) -> float | None:
        try:
            return _f(st.value_at(f, x))
        except KernelError:
            return None

    def build() -> dict:
        xs = [_f(x) for _, x, _ in st.pts.values()] + [_f(e) for e in ends] + [0.0]
        ys = [_f(y) for _, _, y in st.pts.values()] + [0.0]
        for f in declared:
            marks = (layouts[f.name].stationary() if f.name in layouts else []) + ends
            xs += [_f(x) for x in marks]
            ys += [y for x in marks if (y := value(f, x)) is not None]
        looks = [fp.numeric(f.expr) for f in declared]
        looks += [fp.numeric(e) for f in declared if f.family for e in f.family]  # v0.8: every slider value in view
        win = fp.window(xs, ys, looks, guided=bool(st.pts or ends))

        curves = {}
        for f in st.fns.values():
            marks = [x for on, x, _ in st.pts.values() if on == f.name] + ends
            marks += [c[0] for c in layouts[f.name].cuts if c is not None] if f.name in layouts else []
            keys = {_f(x): y for x in marks if (y := value(f, x)) is not None}
            curves[f.name] = {"tex": f.tex, "paths": fp.sample_curve(fp.numeric(f.expr), win, keys)}
            if f.family is not None:
                curves[f.name]["family"] = _family(st.slider, f.family, curves[f.name]["paths"], ends, win)

        pts = {}
        for name, (on, x, y) in st.pts.items():
            slope = sp.diff(st.fns[on].expr, X).subs(X, x)
            ok = not slope.has(sp.zoo, sp.nan, sp.oo, sp.I) and slope.is_real is not False
            pts[name] = {"x": _f(x), "y": _f(y), "on": on, "xtex": rd.latex(x), "ytex": rd.latex(y),
                         "slope": _f(slope) if ok else None}

        pieces = {name: [{"x0": None if iv.start == -sp.oo else _f(iv.start), "x1": None if iv.end == sp.oo else _f(iv.end),
                          "dir": way, "tex": fr.interval_tex(iv)} for iv, way in lay.pieces]
                  for name, lay in layouts.items()}
        tables = {}
        if declared and declared[0].name in layouts:  # the trend table belongs to the first func
            tables["trend"] = _trend(st, declared[0], layouts[declared[0].name])
        return {
            "kind": "plot2d", "window": win,
            "xticks": fp.int_ticks(win["x0"], win["x1"]), "yticks": fp.int_ticks(win["y0"], win["y1"]),
            "curves": curves, "pts": pts, "pieces": pieces,
            "span": None if span is None else {"x0": _f(span.start), "x1": _f(span.end), "tex": fr.interval_tex(span),
                                               "closed": [not span.left_open, not span.right_open]},
            "tables": tables,
        }

    return PlotFig.model_validate(_run(build, seconds, "figure", None))


# ---------------------------------------------------------------- public API

_cache: dict[str, tuple[Solved, KernelResult]] = {}
_CACHE_SIZE = 16


def _solved(scene: PlotScene | dict, seconds: float | None) -> tuple[Solved, KernelResult]:
    """Solve, or take the scene from the small content-keyed cache (``holds`` after ``evaluate``
    on the same scene then costs one relation test). Failed scenes are not cached."""
    scene = scene if isinstance(scene, PlotScene) else PlotScene.model_validate(scene)
    key = f"{seconds}|{scene.model_dump_json()}"
    hit = _cache.get(key)
    if hit is None:
        hit = _solve(scene, seconds)
        while len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)), None)
        _cache[key] = hit
    return hit


def evaluate(scene: PlotScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> plot2d`` block: funcs, span, lets, asks, proves in source order, then
    checks, then the figure (window, ticks, sampled curves, points, pieces, span, trend table)."""
    return _solved(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: PlotScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Three-valued test of a plot2d relation (``pos``, ``neg``, ``rising``, ``falling``,
    ``localmax``, ``localmin``, ``eq``) in the solved scene: True / False / None = unknown."""
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    st = _solved(scene, op_timeout_s)[0]
    return _run(lambda: st.relation(rel), op_timeout_s, f"holds {rd.show_term(rel)}", None)
