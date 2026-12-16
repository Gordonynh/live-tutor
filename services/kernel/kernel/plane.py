"""plane2d kernel: ``PlaneScene`` -> ``KernelResult`` with a ``PlaneFig`` (v0.8; TEACH §20.3 and OPS §19.3 as adapted
in docs/V05-ARCH.md §2.3 精确平面构图 and §9.4 WP8-C; handoff docs/handoff/V08-0.md §5, docs/handoff/V08-C.md).
``engine.Kernel`` routes every scene whose ``kind`` is ``plane2d`` here and calls exactly ``evaluate`` and ``holds``.

Exact part (SymPy, ``geom.py`` with z = 0, every statement under ``guard.call_with_timeout`` with one retry in fast
mode, like the solid pipeline). Statements run in source order (``line``), checks last:

* ``pt A (x, y)``: a free point; coordinates are scalar expressions (``func_expr`` whitelist: ``sqrt exp ln sin cos
  tan abs pi e``, earlier asks, segment names as lengths);
* ``let`` constructors: ``mid(P, Q)`` / ``mid(PQ)``; ``foot(P, AB)``; ``divide(A, B; t=…)`` = A + t(B − A);
  ``meet(AB, CD)`` (parallel lines and one line twice are a ``KernelError``); ``meet`` of a line and a circle, two
  circles, or a line and a polynomial curve, and ``touch(c1, P)`` (tangent points from P), each choosing one point with
  ``pick=1|2`` (sorted by x, then y), ``other=P`` (the one that is not P) or ``near=Q`` (the one closer to Q); without
  a keyword only a single point is accepted;
* circles: ``circle(O, A)``, ``circle(O; r=…)``, ``circle(A, B, C)`` (circumcircle; collinear points are an error);
* curves: ``implicit(<expression in x and y>)``, the zero set (drawn below);
* ``flat F BDE O`` (v1.1, live drawing only): the points of a solid laid flat by an exact isometry (``lay_flat``), the
  polygon one ``poly`` item; ``net F …`` (2026-12): faces of a solid unfolded (``unfold``, ``unfold_round``);
* ``angle th P V Q right`` is proved here (dot product zero); not a right angle, or not provably one, is a
  ``KernelError`` on that line (rule 3 wording);
* asks ``len ang dist area slope radius xof yof cos sin tan val`` (fact kinds ``length angle area scalar``),
  proves ``perp parallel eq collinear concyclic on tangent``, ``check`` as in the other figures.

``holds`` is three-valued (True / False / None) on the same vocabulary plus the mark forms the compiler sends
(``perp(HA, HB)``, ``parallel(AB, CD)``, ``eq(len(A,B), len(C,D))``) and ``rt(X,V,Y)`` / ``ang(X,V,Y)``.

Numeric part (the figure; floats, deterministic):

1. window: every point, every whole circle, the closed components of each curve (found by marching squares on a search
   square around the points) and, for each open component, its point nearest the origin (with ``axes``) or the centre
   of the points (the vertex of a parabola, both vertices of a hyperbola); the origin with ``axes``; a margin of 12 % of
   the larger extent (at least 1 unit) on every side;
2. one scale into at most 520 × 360 board px, rounded down to 0.01 (three significant digits below 1); coordinates
   rounded to 0.1 px; y up;
3. lines clipped to the window; circles as closed polylines; curves by marching squares on a 200 × 200 grid over the
   window (numpy; saddles split by the centre value; a change from − to + across a pole is dropped), simplified to 0.3 px;
4. labels: each point name goes to one of 8 compass sides (never centred) whose box crosses the drawn lines least,
   then overlaps the other names and dots least, then stays inside the drawing; ties go to the side pointing away from
   the point's neighbours, then its nearer neighbours (counter-clockwise first), so the choice is deterministic.
   Circles get their name and curves their equation (with ``axes``) or name, beside them, chosen the same way.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import sympy as sp

from contracts import Call, CheckResult, Fact, FlatDecl, KernelResult, NetDecl, PlaneFig, PlaneItemDecl, PlaneScene, Proof

from . import geom as g
from . import plane_read as pr
from . import reader_zh as rd
from .diagram import label_size, runs
from .errors import KernelError, KernelTimeout
from .func_expr import CONSTS as EXPR_CONSTS
from .func_expr import FUNCS as EXPR_FUNCS
from .func_expr import parse as parse_text
from .guard import call_with_timeout

BOX_W, BOX_H = 520.0, 360.0  # the drawing fits in this many board px (renderer: figs/plane2d.ts)
MARGIN = 0.12  # share of the larger extent (at least 1 maths unit) added around everything on every side
GRID = 200  # marching squares cells per side
SIMPLIFY_PX = 0.3  # Douglas–Peucker tolerance of a curve polyline, board px
CIRCLE_STEP_PX = 6.0  # about this many px per side of a circle polyline (24 … 144 sides)
SEARCH_MIN = 6.0  # half side of the curve search square, at least (maths units)
TICKS_MAX = 8  # at most this many steps of the tick spacing across the larger extent

POINT = rd.POINT
NAME = re.compile(r"[a-z][A-Za-z0-9_]*")
RESERVED = frozenset({"x", "y", "e", "pi", "axes", "all", *EXPR_FUNCS, *EXPR_CONSTS})
X, Y = pr.X, pr.Y
CONSTRUCTORS = ("mid", "foot", "meet", "divide", "touch")
SELECTORS = ("pick", "other", "near")
KIND = {"len": "length", "dist": "length", "radius": "length", "ang": "angle", "area": "area",
        "slope": "scalar", "xof": "scalar", "yof": "scalar", "cos": "scalar", "sin": "scalar", "tan": "scalar",
        "val": "scalar"}
RELATIONS = ("perp", "parallel", "eq", "collinear", "concyclic", "on", "tangent")
REL_ALIASES = {"par": "parallel", "equal": "eq"}
TRIG = {"cos": sp.cos, "sin": sp.sin, "tan": sp.tan}

# label placement
SIDES = ("e", "ne", "n", "nw", "w", "sw", "s", "se")  # counter-clockwise from east: index k is k * 45 degrees
_DIR = {"n": (0, 1), "ne": (1, 1), "e": (1, 0), "se": (1, -1), "s": (0, -1), "sw": (-1, -1), "w": (-1, 0), "nw": (-1, 1)}
GAP = 4.0  # px between an anchor and its label box
INK = 3.0  # cost per px of a drawn line inside a label box
DOT = 3.0  # px: half side of the box a point's dot takes
ANGLE_PX = 16.0  # radius of an angle arc as the renderer draws it (an obstacle for labels)
RIGHT_PX = 10.0  # side of a right-angle square
ROOM = 8.0  # px a label may stick out of the drawing before it costs


# ---------------------------------------------------------------- exact state


@dataclass
class Circle:
    centre: g.Vec
    r2: sp.Expr  # radius squared (exact)
    r: sp.Expr
    centre_name: str | None
    line: int


@dataclass
class Curve:
    expr: sp.Expr  # in X, Y; the curve is expr = 0
    line: int


@dataclass
class Solved:
    """One evaluated plane scene. Points are exact 3-vectors with z = 0, so ``geom`` applies unchanged."""

    scene: PlaneScene
    pts: dict[str, g.Vec] = field(default_factory=dict)
    circles: dict[str, Circle] = field(default_factory=dict)
    curves: dict[str, Curve] = field(default_factory=dict)
    angles: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    polys: dict[str, list[str]] = field(default_factory=dict)
    values: dict[str, tuple[str, sp.Expr]] = field(default_factory=dict)
    ask_src: dict[str, Call] = field(default_factory=dict)
    verdicts: dict[str, bool | None] = field(default_factory=dict)
    names: dict[str, int] = field(default_factory=dict)  # every name -> its line (one namespace per figure)
    warnings: list[str] = field(default_factory=list)
    # 2026-12, the lateral net of a cone / frustum: item name -> corners and the arc pieces {i: (cx, cy, r, a0, a1)}
    # (numeric, the arc from angle a0 to a1 about (cx, cy), maths units)
    sectors: dict[str, tuple[list[str], dict[int, tuple[float, float, float, float, float]]]] = \
        field(default_factory=dict)
    sector_area: dict[str, sp.Expr] = field(default_factory=dict)  # exact area of each sector item

    # ------------------------------------------------------------ terms

    def scalar(self, text: str, line: int | None = None) -> sp.Expr:
        """A real constant: numbers, ``pi e``, the whitelisted functions, earlier asks, angle names (their value) and
        segment names (their length)."""

        def resolve(name: str):
            if name in self.values:
                return self.values[name][1]
            if name in self.angles:
                return self.angle_of(name)
            if self.is_line(name):
                p, q = self.line(name)
                return g.norm(p - q)
            return None

        out = parse_text(str(text), resolve, line)
        if out.free_symbols or out.is_real is False:
            raise KernelError(f"'{text}' 不是一个实数", line)
        return out

    def point(self, t) -> g.Vec:
        if not isinstance(t, str) or not POINT.fullmatch(t):
            raise KernelError(f"这里要一个点名，而不是 '{rd.show_term(t)}'")
        if t not in self.pts:
            raise KernelError(f"点 {t} 还没有定义")
        return self.pts[t]

    def is_line(self, t) -> bool:
        """Two point names run together (``AB``, ``A1B``); lower-case names (circles, asks…) never are."""
        if not isinstance(t, str):
            return False
        ends = rd.split_points(t)
        return len(ends) == 2 and "".join(ends) == t

    def line(self, t) -> tuple[g.Vec, g.Vec]:
        if not self.is_line(t):
            raise KernelError(f"这里要一条直线（两个点名连写，如 AB），而不是 '{rd.show_term(t)}'")
        a, b = rd.split_points(t)
        if a == b:
            raise KernelError(f"直线 {t} 要两个不同的点")
        pa, pb = self.point(a), self.point(b)
        if g.zero_vec3(pa - pb) is True:
            raise KernelError(f"直线 {t} 的两个点重合")
        return pa, pb

    def circle(self, t) -> Circle:
        if not isinstance(t, str) or t not in self.circles:
            raise KernelError(f"这里要一个圆的名字，而不是 '{rd.show_term(t)}'")
        return self.circles[t]

    def kind_of(self, t) -> str:
        """point / line / circle / curve / value: what a text argument names."""
        if isinstance(t, str):
            if POINT.fullmatch(t) and t in self.pts:
                return "point"
            if t in self.circles:
                return "circle"
            if t in self.curves:
                return "curve"
            if self.is_line(t):
                return "line"
        return "value"

    def angle_of(self, name: str) -> sp.Expr:
        p, v, q = (self.pts[x] for x in self.angles[name])
        return g.angle_between(p - v, q - v)

    # ------------------------------------------------------------ circles and curves

    def make_circle(self, c: Call, line: int) -> Circle:
        a, kw = c.args, c.kw
        if c.fn != "circle":
            raise KernelError(f"圆要写成 circle(…)，而不是 {rd.show_term(c)}")
        if len(a) == 1 and set(kw) == {"r"}:
            o = self.point(a[0])
            r = g.canon(self.scalar(kw["r"]))
            if _polarity(r) <= 0:
                raise KernelError(f"{rd.show_term(c)}：半径要大于 0")
            return Circle(o, g.canon(r**2), r, a[0], line)
        if kw:
            raise KernelError(f"{rd.show_term(c)}：只有 circle(O; r=…) 带命名参数 r")
        if len(a) == 2:
            o, p = self.point(a[0]), self.point(a[1])
            if g.zero_vec3(o - p) is True:
                raise KernelError(f"{rd.show_term(c)}：圆心和圆上的点重合")
            r2 = g.canon(g.norm2(p - o))
            return Circle(o, r2, g.canon(sp.sqrt(r2)), a[0], line)
        if len(a) == 3:
            p, q, s = (self.point(t) for t in a)
            den = 2 * _cross2(q - p, s - p)
            if g.zero3(den) is not False:
                raise KernelError(f"{rd.show_term(c)}：三个点共线，过它们没有圆")
            bq, bs = g.norm2(q - p), g.norm2(s - p)
            ux = ((s - p)[1] * bq - (q - p)[1] * bs) / den
            uy = ((q - p)[0] * bs - (s - p)[0] * bq) / den
            o = g.canon_vec(p + g.vec(ux, uy, 0))
            r2 = g.canon(g.norm2(p - o))
            return Circle(o, r2, g.canon(sp.sqrt(r2)), None, line)
        raise KernelError(f"圆要写成 circle(O, A)、circle(O; r=…) 或 circle(A, B, C)，而不是 {rd.show_term(c)}")

    def make_curve(self, c: Call, line: int) -> Curve:
        if c.fn != "implicit" or len(c.args) != 1 or c.kw or not isinstance(c.args[0], str):
            raise KernelError(f"曲线要写成 implicit(<x 和 y 的式子>)，而不是 {rd.show_term(c)}")

        def resolve(name: str):
            if name == "x":
                return X
            if name == "y":
                return Y
            return self.values[name][1] if name in self.values else None

        e = sp.expand(parse_text(c.args[0], resolve, line))
        if not e.has(X) and not e.has(Y):
            raise KernelError(f"{rd.show_term(c)}：式子里没有 x 也没有 y")
        return Curve(e, line)

    # ------------------------------------------------------------ constructors

    def build(self, c: Call) -> g.Vec:
        a, kw = c.args, c.kw
        if c.fn not in CONSTRUCTORS:
            raise KernelError(f"不认识的构造 {c.fn}(…)，可用：{'、'.join(CONSTRUCTORS)}")
        if c.fn not in ("meet", "touch") and set(kw) - ({"t"} if c.fn == "divide" else set()):
            raise KernelError(f"{rd.show_term(c)}：不认识的命名参数")
        if c.fn == "mid":
            if len(a) == 2:
                return g.midpoint(self.point(a[0]), self.point(a[1]))
            if len(a) == 1:
                return g.midpoint(*self.line(a[0]))
        if c.fn == "divide":
            if len(a) == 2 and "t" in kw:
                t = kw["t"]
            elif len(a) == 3 and "t" not in kw:
                t = a[2]
            else:
                raise KernelError(f"定比分点要写成 divide(A, B; t=…)，而不是 {rd.show_term(c)}")
            return g.divide(self.point(a[0]), self.point(a[1]), self.scalar(t))
        if c.fn == "foot" and len(a) == 2:
            return g.foot_on_line(self.point(a[0]), *self.line(a[1]))
        if c.fn == "meet" and len(a) == 2:
            kinds = [self.kind_of(t) for t in a]
            if kinds == ["line", "line"]:
                if set(kw) & set(SELECTORS):
                    raise KernelError(f"{rd.show_term(c)}：两条直线只有一个交点，不写 pick / other / near")
                return self.meet_lines(a[0], a[1])
            if "line" in kinds and "circle" in kinds:
                ln, ci = (a[0], a[1]) if kinds[0] == "line" else (a[1], a[0])
                return self.select(_line_circle(*self.line(ln), self.circle(ci)), c, f"直线 {ln} 与圆 {ci}")
            if kinds == ["circle", "circle"]:
                if a[0] == a[1]:
                    raise KernelError(f"{rd.show_term(c)}：同一个圆不能和自己求交")
                return self.select(_circle_circle(self.circle(a[0]), self.circle(a[1])), c, f"圆 {a[0]} 与圆 {a[1]}")
            if "line" in kinds and "curve" in kinds:
                ln, cu = (a[0], a[1]) if kinds[0] == "line" else (a[1], a[0])
                return self.select(_line_curve(*self.line(ln), self.curves[cu]), c, f"直线 {ln} 与曲线 {cu}")
            raise KernelError(f"{rd.show_term(c)}：meet 求两条直线、直线与圆、两个圆或直线与曲线的交点")
        if c.fn == "touch" and len(a) == 2:
            ci, p = self.circle(a[0]), self.point(a[1])
            return self.select(_tangent_points(ci, p, a[1], a[0]), c, f"过 {a[1]} 作圆 {a[0]} 的切线，切点")
        raise KernelError(f"参数不对：{rd.show_term(c)}")

    def meet_lines(self, l1: str, l2: str) -> g.Vec:
        (p, q), (r, s) = self.line(l1), self.line(l2)
        if g.zero3(_cross2(q - p, s - r)) is True:
            if g.zero3(_cross2(r - p, q - p)) is True:
                raise KernelError(f"meet({l1}, {l2})：{l1} 和 {l2} 是同一条直线，交点不唯一")
            raise KernelError(f"meet({l1}, {l2})：直线 {l1} 与 {l2} 平行，没有交点")
        t = g.line_line_param(p, q, r, s)
        if t is None:  # cannot happen after the test above; kept for the fast mode
            raise KernelError(f"meet({l1}, {l2})：直线 {l1} 与 {l2} 平行，没有交点")
        return g.canon_vec(p + (q - p) * t)

    def select(self, cands: list[g.Vec], c: Call, what: str) -> g.Vec:
        """One of the candidate points by the call's ``pick`` / ``other`` / ``near``."""
        keys = [k for k in SELECTORS if k in c.kw]
        extra = set(c.kw) - set(SELECTORS)
        if extra or len(keys) > 1:
            raise KernelError(f"{rd.show_term(c)}：pick= / other= / near= 只能写一个")
        pts: list[g.Vec] = []
        for v in cands:
            if not any(g.zero_vec3(v - w) is True for w in pts):
                pts.append(v)
        if not pts:
            raise KernelError(f"{rd.show_term(c)}：{what}没有交点" if "切点" not in what
                              else f"{rd.show_term(c)}：点在圆内，没有切线")
        pts.sort(key=_order_key)
        if not keys:
            if len(pts) == 1:
                return pts[0]
            raise KernelError(f"{rd.show_term(c)}：{what}有两个，用 pick=1|2（按 x 从小到大，x 相同按 y）、"
                              f"other=P（不是 P 的那个）或 near=Q（离 Q 近的那个）指明")
        key, val = keys[0], c.kw[keys[0]]
        if key == "pick":
            if val.strip() not in ("1", "2"):
                raise KernelError(f"{rd.show_term(c)}：pick 只能是 1 或 2")
            n = int(val)
            if n > len(pts):
                raise KernelError(f"{rd.show_term(c)}：{what}只有一个，pick 只能是 1")
            return pts[n - 1]
        if key == "other":
            p = self.point(val.strip())
            rest = [v for v in pts if g.zero_vec3(v - p) is not True]
            if len(rest) == len(pts):
                raise KernelError(f"{rd.show_term(c)}：{val} 不在这些交点里，other= 要写其中一个")
            if not rest:
                raise KernelError(f"{rd.show_term(c)}：{what}只有 {val} 一个，没有另一个")
            return rest[0]
        q = self.point(val.strip())
        if len(pts) == 1:
            return pts[0]
        s = _polarity(g.norm2(pts[0] - q) - g.norm2(pts[1] - q))
        if s == 0:
            raise KernelError(f"{rd.show_term(c)}：两个交点离 {val} 一样近，near= 选不出来")
        return pts[0] if s < 0 else pts[1]

    # ------------------------------------------------------------ measures

    def measure(self, c: Call) -> tuple[str, sp.Expr]:
        if c.fn not in KIND:
            raise KernelError(f"不认识的量 {c.fn}(…)，可用：{'、'.join(KIND)}")
        v = self._measure(c.fn, c.args, c)
        if v.has(sp.zoo, sp.nan, sp.oo, sp.I):
            raise KernelError(f"{rd.show_term(c)} 没有定义")
        return KIND[c.fn], g.canon(v)

    def _measure(self, fn: str, a: list, c: Call) -> sp.Expr:
        bad = KernelError(f"参数不对：{rd.show_term(c)}")
        if c.kw:
            raise bad
        if fn == "len":
            if len(a) == 1:
                p, q = self.line(a[0])
            elif len(a) == 2:
                p, q = self.point(a[0]), self.point(a[1])
            else:
                raise bad
            return g.norm(p - q)
        if fn == "ang":
            if len(a) == 1 and isinstance(a[0], str) and a[0] in self.angles:
                return self.angle_of(a[0])
            if len(a) != 3:
                raise bad
            x, v, y = (self.point(t) for t in a)
            if g.zero_vec3(x - v) is True or g.zero_vec3(y - v) is True:
                raise KernelError(f"{rd.show_term(c)}：角的一边退化成一个点")
            return g.angle_between(x - v, y - v)
        if fn == "dist":
            if len(a) != 2:
                raise bad
            kinds = [self.kind_of(t) for t in a]
            if kinds == ["line", "line"]:
                (p, q), (r, s) = self.line(a[0]), self.line(a[1])
                if g.zero3(_cross2(q - p, s - r)) is not True:
                    raise KernelError(f"{rd.show_term(c)}：两条直线相交，距离是 0；dist 只量平行线之间的距离")
                return g.dist_point_line(r, p, q)
            if kinds == ["line", "point"]:
                a, kinds = [a[1], a[0]], ["point", "line"]
            if kinds == ["point", "line"]:
                return g.dist_point_line(self.point(a[0]), *self.line(a[1]))
            if kinds == ["point", "point"]:
                return g.norm(self.point(a[0]) - self.point(a[1]))
            raise bad
        if fn == "area":
            if len(a) == 1 and isinstance(a[0], str) and a[0] in self.circles:
                return sp.pi * self.circles[a[0]].r2
            if len(a) == 1 and isinstance(a[0], str) and a[0] in self.sector_area:
                return self.sector_area[a[0]]
            names = rd.split_points(a[0]) if len(a) == 1 and isinstance(a[0], str) else a
            if len(names) < 3 or (len(a) == 1 and "".join(names) != a[0]):
                raise bad
            ps = [self.point(t) for t in names]
            if len(ps) > 3 and _self_crossing(ps) is not None:  # FIX8 #7: a bow-tie has no area to speak
                raise KernelError(f"{rd.show_term(c)}：多边形 {''.join(names)} 的边自相交，没有面积")
            return _shoelace(ps)
        if fn == "slope":
            if len(a) != 1:
                raise bad
            p, q = self.line(a[0])
            dx = q[0] - p[0]
            if g.zero3(dx) is True:
                raise KernelError(f"{rd.show_term(c)}：直线 {a[0]} 是竖直的，没有斜率")
            return (q[1] - p[1]) / dx
        if fn == "radius":
            if len(a) != 1:
                raise bad
            return self.circle(a[0]).r
        if fn in ("xof", "yof"):
            if len(a) != 1:
                raise bad
            return self.point(a[0])[0 if fn == "xof" else 1]
        if fn in TRIG:
            if len(a) != 1:
                raise bad
            t = a[0]
            if isinstance(t, str) and t in self.angles:
                ang = self.angle_of(t)
            elif isinstance(t, str) and t in self.values and self.values[t][0] == "angle":
                ang = self.values[t][1]
            else:
                ang = self.scalar(rd.show_term(t))
            out = TRIG[fn](ang)
            if fn == "tan" and g.zero3(sp.cos(ang)) is True:
                raise KernelError(f"{rd.show_term(c)}：直角的正切没有定义")
            return out
        if len(a) != 1:  # val
            raise bad
        return self.scalar(rd.show_term(a[0]))

    # ------------------------------------------------------------ relations (three-valued)

    def value_of(self, t) -> sp.Expr:
        """One side of ``eq``: a measure call, an ask, an angle name, a segment (its length) or a scalar expression."""
        if isinstance(t, Call):
            trig_of_number = t.fn in TRIG and len(t.args) == 1 and isinstance(t.args[0], str) \
                and t.args[0] not in self.values and t.args[0] not in self.angles
            if t.fn in KIND and t.fn != "val" and not trig_of_number:
                return self.measure(t)[1]
            return self.scalar(rd.show_term(t))
        if t in self.values:
            return self.values[t][1]
        if t in self.angles:
            return self.angle_of(t)
        if self.is_line(t):
            p, q = self.line(t)
            return g.norm(p - q)
        return self.scalar(t)

    def equal3(self, a: sp.Expr, b: sp.Expr) -> bool | None:
        v = g.zero3(a - b)
        if v is None and not g.is_fast() and (a - b).has(sp.acos, sp.asin, sp.atan):
            if g.zero3(sp.cos(a) - sp.cos(b)) is True:
                return True
        return v

    def points_of(self, args: list) -> list[g.Vec]:
        out: list[g.Vec] = []
        for t in args:
            if isinstance(t, str) and not POINT.fullmatch(t) and rd.split_points(t) and "".join(rd.split_points(t)) == t:
                out += [self.point(p) for p in rd.split_points(t)]
            else:
                out.append(self.point(t))
        return out

    def relation(self, c: Call) -> bool | None:
        fn, a = REL_ALIASES.get(c.fn, c.fn), c.args
        bad = KernelError(f"参数不对：{rd.show_term(c)}")
        if c.kw:
            raise bad
        if fn in ("rt", "ang"):  # the solid3d mark forms
            if len(a) != 3:
                raise bad
            x, v, y = (self.point(t) for t in a)
            proper = g.and3(g.not3(g.zero_vec3(x - v)), g.not3(g.zero_vec3(y - v)))
            return proper if fn == "ang" else g.and3(proper, g.zero3(g.dot(x - v, y - v)))
        if fn == "perp" or fn == "parallel":
            if len(a) != 2:
                raise bad
            (p, q), (r, s) = self.line(a[0]), self.line(a[1])
            if fn == "perp":
                return g.zero3(g.dot(q - p, s - r))
            same = g.zero3(_cross2(r - p, q - p))
            return g.and3(g.zero3(_cross2(q - p, s - r)), g.not3(same))
        if fn == "eq":
            if len(a) != 2:
                raise bad
            return self.equal3(self.value_of(a[0]), self.value_of(a[1]))
        if fn == "collinear":
            ps = self.points_of(a)
            if len(ps) < 3:
                raise bad
            return g.all3(g.zero3(_cross2(p - ps[0], ps[1] - ps[0])) for p in ps[2:])
        if fn == "concyclic":
            ps = self.points_of(a)
            if len(ps) < 4:
                raise bad
            base = next(((i, j) for i in range(1, len(ps)) for j in range(i + 1, len(ps))
                         if g.zero3(_cross2(ps[i] - ps[0], ps[j] - ps[0])) is False), None)
            if base is None:
                return False  # distinct points on one line are never on one circle
            o = _circumcentre(ps[0], ps[base[0]], ps[base[1]])
            r2 = g.norm2(ps[0] - o)
            return g.all3(g.zero3(g.norm2(p - o) - r2) for p in ps[1:])
        if fn == "on":
            if len(a) != 2:
                raise bad
            kinds = [self.kind_of(t) for t in a]
            if kinds[1] == "point" and kinds[0] != "point":
                a, kinds = a[::-1], kinds[::-1]
            if kinds[0] != "point":
                raise bad
            p = self.point(a[0])
            if kinds[1] == "line":
                r, s = self.line(a[1])
                return g.zero3(_cross2(p - r, s - r))
            if kinds[1] == "circle":
                ci = self.circle(a[1])
                return g.zero3(g.norm2(p - ci.centre) - ci.r2)
            if kinds[1] == "curve":
                return g.zero3(self.curves[a[1]].expr.subs({X: p[0], Y: p[1]}))
            raise bad
        if fn == "tangent":
            if len(a) != 2:
                raise bad
            kinds = [self.kind_of(t) for t in a]
            if kinds == ["circle", "line"]:
                a, kinds = a[::-1], kinds[::-1]
            if kinds == ["line", "circle"]:
                (p, q), ci = self.line(a[0]), self.circle(a[1])
                cr = _cross2(q - p, ci.centre - p)
                return g.zero3(cr**2 - ci.r2 * g.norm2(q - p))
            if kinds == ["circle", "circle"]:
                c1, c2 = self.circle(a[0]), self.circle(a[1])
                d2 = g.norm2(c2.centre - c1.centre)
                if g.zero3(d2) is True:
                    return False  # concentric circles do not touch (or are the same circle)
                outer = g.zero3(d2 - (c1.r + c2.r) ** 2)
                inner = g.zero3(d2 - (c1.r - c2.r) ** 2)
                return True if True in (outer, inner) else (False if outer is False and inner is False else None)
            raise bad
        raise KernelError(f"不认识的关系：{rd.show_term(c)}，可用：{'、'.join(RELATIONS)}")

    # ------------------------------------------------------------ readings

    def operand_reading(self, t) -> tuple[str, str, str]:
        """(spoken, board prefix, tex) of one side of ``eq``; scalar sides are read by value."""
        if isinstance(t, str) and t in self.ask_src and self.ask_src[t].fn in ("len", "ang"):
            return rd.operand(self.ask_src[t])
        if isinstance(t, str) and t in self.angles:
            return rd.operand(Call(fn="ang", args=list(self.angles[t])))
        scalar_call = isinstance(t, Call) and t.fn not in ("len", "ang")
        if scalar_call or (isinstance(t, str) and (t in self.values or not self.is_line(t))):
            v = self.value_of(t)
            return say(v), "", rd.latex(v)
        return rd.operand(t)


# ---------------------------------------------------------------- exact helpers


def _cross2(u: g.Vec, v: g.Vec) -> sp.Expr:
    """z of u × v: the 2D cross product."""
    return sp.expand(u[0] * v[1] - u[1] * v[0])


def _perp(v: g.Vec) -> g.Vec:
    return g.vec(-v[1], v[0], 0)


def _polarity(e) -> int:
    """-1 / 0 / 1 of a real constant. Exact zero test first; an undecided zero test with a value that vanishes to 40
    digits counts as zero (the same threshold as ``geom.zero3``)."""
    v = g.zero3(e)
    if v is not False:
        return 0
    n = sp.N(e, 50)
    return 1 if n > 0 else -1


def _num(e) -> float:
    return float(sp.N(e, 30))


def _order_key(v: g.Vec) -> tuple[float, float]:
    """pick order: x ascending, then y (x values within 1e-12 count as equal)."""
    return round(_num(v[0]), 12) + 0.0, round(_num(v[1]), 12) + 0.0


def _circumcentre(p: g.Vec, q: g.Vec, s: g.Vec) -> g.Vec:
    den = 2 * _cross2(q - p, s - p)
    bq, bs = g.norm2(q - p), g.norm2(s - p)
    ux = ((s - p)[1] * bq - (q - p)[1] * bs) / den
    uy = ((q - p)[0] * bs - (s - p)[0] * bq) / den
    return p + g.vec(ux, uy, 0)


def _line_circle(p: g.Vec, q: g.Vec, ci: Circle) -> list[g.Vec]:
    """Points of line PQ on the circle: solve |p + t d - o|^2 = r^2 for t (exact)."""
    d, w = q - p, p - ci.centre
    a, b, c = g.norm2(d), 2 * g.dot(d, w), g.norm2(w) - ci.r2
    disc = g.canon(b**2 - 4 * a * c)
    s = _polarity(disc)
    if s < 0:
        return []
    if s == 0:
        return [g.canon_vec(p + d * (-b / (2 * a)))]
    root = sp.sqrt(disc)
    return [g.canon_vec(p + d * ((-b + k * root) / (2 * a))) for k in (-1, 1)]


def _circle_circle(c1: Circle, c2: Circle) -> list[g.Vec]:
    """Common points of two circles, through their radical line."""
    d = c2.centre - c1.centre
    d2 = g.norm2(d)
    if g.zero3(d2) is True:
        raise KernelError("两个圆同心，没有交点（或是同一个圆）")
    f = (c1.r2 - c2.r2 + d2) / (2 * d2)  # the foot of the common chord is c1 + f d
    h2 = g.canon(c1.r2 / d2 - f**2)  # (half chord / |d|)^2
    s = _polarity(h2)
    base = c1.centre + d * f
    if s < 0:
        return []
    if s == 0:
        return [g.canon_vec(base)]
    k = sp.sqrt(h2)
    return [g.canon_vec(base + _perp(d) * (sgn * k)) for sgn in (-1, 1)]


def _tangent_points(ci: Circle, p: g.Vec, pname: str, cname: str) -> list[g.Vec]:
    """Points where the tangents from P touch the circle: o + (r^2/d^2) w ± (r sqrt(d^2 - r^2)/d^2) w⊥, w = p - o."""
    w = p - ci.centre
    d2 = g.canon(g.norm2(w))
    s = _polarity(d2 - ci.r2)
    if s < 0:
        return []
    if s == 0:
        return [p]
    base = ci.centre + w * (ci.r2 / d2)
    k = sp.sqrt(ci.r2 * (d2 - ci.r2)) / d2
    return [g.canon_vec(base + _perp(w) * (sgn * k)) for sgn in (-1, 1)]


def _line_curve(p: g.Vec, q: g.Vec, cu: Curve) -> list[g.Vec]:
    """Points of line PQ on a polynomial curve: the real roots of expr(p + t d) in t, exactly (degree ≤ 4)."""
    t = sp.Symbol("t", real=True)
    d = q - p
    e = sp.expand(cu.expr.subs({X: p[0] + t * d[0], Y: p[1] + t * d[1]}, simultaneous=True))
    try:
        poly = sp.Poly(e, t)
    except sp.PolynomialError:
        raise KernelError("直线与曲线求交只支持多项式曲线（圆锥曲线等）") from None
    if poly.is_zero:
        raise KernelError("直线整条落在曲线上，交点不唯一")
    if poly.degree() > 4:
        raise KernelError("直线与曲线的交点方程超过 4 次，内核不求")
    if poly.degree() == 0:
        return []
    roots = sp.roots(poly)
    if sum(roots.values()) != poly.degree():
        raise KernelError("直线与曲线的交点求不出精确值")
    out = []
    for r in roots:
        if g.zero3(sp.im(r)) is True:
            out.append(g.canon_vec(p + d * sp.re(r)))
    return out


def _shoelace(ps: list[g.Vec]) -> sp.Expr:
    s = sum((_cross2(ps[i], ps[(i + 1) % len(ps)]) for i in range(len(ps))), sp.Integer(0))
    return g.canon(sp.Abs(s) / 2)


def _self_crossing(ps: list[g.Vec]) -> tuple[int, int] | None:
    """FIX8 #7: the first pair of non-neighbouring edges of the closed polygon ``ps`` that cross or touch (edge i
    runs from ps[i] to ps[i+1]); None for a simple polygon. Numeric, with a relative tolerance: only for refusing
    a figure, never for a value that is spoken."""
    q = [(float(sp.N(p[0], 30)), float(sp.N(p[1], 30))) for p in ps]
    n = len(q)
    span = max(max(abs(x) for x, _ in q), max(abs(y) for _, y in q), 1e-300)
    eps = 1e-12 * span * span

    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) <= eps else (1 if v > 0 else -1)

    def on(a, b, c):  # c on segment ab (already collinear)
        return min(a[0], b[0]) - 1e-12 * span <= c[0] <= max(a[0], b[0]) + 1e-12 * span and \
            min(a[1], b[1]) - 1e-12 * span <= c[1] <= max(a[1], b[1]) + 1e-12 * span

    for i in range(n):
        a, b = q[i], q[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue  # neighbours share a vertex
            c, d = q[j], q[(j + 1) % n]
            o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
            if (o1 * o2 < 0 and o3 * o4 < 0) or (o1 == 0 and on(a, b, c)) or (o2 == 0 and on(a, b, d)) \
                    or (o3 == 0 and on(c, d, a)) or (o4 == 0 and on(c, d, b)):
                return i, j
    return None


def say(v: sp.Expr) -> str:
    try:
        return rd.spoken(v)
    except rd.ReaderError:
        return rd.approx_spoken(round(_num(v), 9))


# ---------------------------------------------------------------- statements


def _run(st: Solved, label: str, line: int | None, fn: Callable, seconds: float | None, warn: bool = True):
    """One statement under the time limit, retried once in fast mode; every error leaves with the line."""
    try:
        try:
            return call_with_timeout(fn, seconds, label)
        except KernelTimeout:
            if warn:
                st.warnings.append(f"{label}: exact computation timed out after {seconds:g}s, "
                                   "fell back to unsimplified / numeric evaluation")

            def fast():
                g.set_fast(True)
                return fn()

            return call_with_timeout(fast, seconds, label)
    except KernelTimeout as e:
        raise KernelTimeout(e.label, e.seconds, line) from None
    except KernelError as e:
        if e.line is None and line is not None:
            raise KernelError(e.msg, line) from None
        raise
    except RecursionError:
        raise KernelError(f"{label}: expression too deep", line) from None
    except (NotImplementedError, TypeError, ValueError, ZeroDivisionError) as e:
        raise KernelError(f"{label}: 算不出来（{str(e).strip()[:80] or type(e).__name__}）", line) from None


def _claim(st: Solved, name: str, line: int, point: bool = False) -> None:
    """Register a name of the figure (one namespace): points are capitals, the rest lower-case."""
    if point:
        if not POINT.fullmatch(name):
            raise KernelError(f"'{name}' 不是点名（一个大写字母加可选数字）", line)
    elif not NAME.fullmatch(name) or name in RESERVED:
        raise KernelError(f"名字 '{name}' 不能用（小写字母开头；{'、'.join(sorted(RESERVED))} 除外）", line)
    if name in st.names:
        raise KernelError(f"名字 {name} 在第 {st.names[name]} 行已经定义过", line)
    st.names[name] = line


def _fact(st: Solved, name: str, kind: str, v: sp.Expr) -> Fact:
    try:
        flt = round(_num(v), 9) + 0.0
    except (TypeError, ValueError):
        raise KernelError(f"ask {name}: {v} 不是实数") from None
    try:
        spoken = rd.spoken(v)
    except rd.ReaderError:
        spoken = rd.approx_spoken(flt)
        st.warnings.append(f"ask {name}: no exact reading for {v}, spoken form is approximate")
    deg = rd.degree_form(v, round(_num(v * 180 / sp.pi), 9)) if kind == "angle" else None
    return Fact(name=name, kind=kind, expr=rd.show_term(st.ask_src[name]), exact=str(v), latex=rd.latex(v),
                spoken=spoken, float=flt, deg=deg)


def _solve(scene: PlaneScene, seconds: float | None) -> tuple[Solved, KernelResult]:
    t0 = time.perf_counter()
    st = Solved(scene)
    run = lambda label, line, fn, warn=True: _run(st, label, line, fn, seconds, warn)  # noqa: E731
    steps = ([(scene.net.line, "net", scene.net)] if scene.net is not None else []) \
        + ([(scene.flat.line, "flat", scene.flat)] if scene.flat is not None else []) \
        + [(d.line, "pt", d) for d in scene.pts] + [(d.line, "let", d) for d in scene.lets] \
        + [(d.line, "item", d) for d in scene.items] + [(d.line, "ask", d) for d in scene.asks] \
        + [(d.line, "prove", d) for d in scene.proves]
    facts: dict[str, Fact] = {}
    proofs: dict[str, Proof] = {}
    items: list = []

    for line, what, d in sorted(steps, key=lambda s: s[0]):  # source order; the sort is stable
        if what == "net" and d.cut:  # 2026-12: the lateral surface of a cylinder / cone / frustum
            placed, outline, arcs, area = run(f"net {d.solid}", line, lambda d=d: unfold_round(st, d))
            for name, v in placed.items():
                _claim(st, name, line, point=True)
                st.pts[name] = v
            kind = "sector" if arcs else "poly"
            item = PlaneItemDecl(name="".join(outline), kind=kind, pts=outline, expr=None, right=False, line=line)
            if arcs:
                st.sectors[item.name] = (outline, arcs)
                st.sector_area[item.name] = area
                st.polys[item.name] = list(outline)
            else:
                _item(st, item, run)
            items.append(item)
        elif what == "net":
            placed = run(f"net {d.solid}", line, lambda d=d: unfold(st, d))
            for name, v in placed.items():
                _claim(st, name, line, point=True)
                st.pts[name] = v
            for face in d.names:
                poly = PlaneItemDecl(name="".join(face), kind="poly", pts=list(face), expr=None, right=False, line=line)
                _item(st, poly, run)
                items.append(poly)
        elif what == "flat":  # v1.1: points of a solid laid flat in their true shape
            placed = run(f"flat {d.solid}", line, lambda d=d: lay_flat(st, d))
            for name, v in placed.items():
                _claim(st, name, line, point=True)
                st.pts[name] = v
            poly = PlaneItemDecl(name="".join(d.poly), kind="poly", pts=list(d.poly), expr=None, right=False, line=line)
            _item(st, poly, run)
            items.append(poly)
        elif what == "pt":
            _claim(st, d.name, line, point=True)
            st.pts[d.name] = run(f"pt {d.name}", line, lambda d=d: g.vec(
                g.canon(st.scalar(d.at[0])), g.canon(st.scalar(d.at[1])), 0))
        elif what == "let":
            _claim(st, d.name, line, point=True)
            st.pts[d.name] = run(f"let {d.name}", line, lambda d=d: st.build(d.expr))
        elif what == "item":
            _item(st, d, run)
            items.append(d)
        elif what == "ask":
            _claim(st, d.name, line)
            kind, v = run(f"ask {d.name}", line, lambda d=d: st.measure(d.expr))
            st.values[d.name], st.ask_src[d.name] = (kind, v), d.expr
            facts[d.name] = run(f"ask {d.name}", line, lambda d=d, kind=kind, v=v: _fact(st, d.name, kind, v))
        else:
            _claim(st, d.name, line)
            fn = REL_ALIASES.get(d.expr.fn, d.expr.fn)
            if fn not in RELATIONS:
                raise KernelError(f"不认识的关系 {d.expr.fn}(…)，可用：{'、'.join(RELATIONS)}", line)
            verdict = run(f"prove {d.name}", line, lambda d=d: st.relation(d.expr))
            st.verdicts[d.name] = verdict
            rel = Call(fn=fn, args=d.expr.args, kw=d.expr.kw)

            def reading(rel=rel) -> tuple[str, str]:
                ops = [st.operand_reading(x) for x in rel.args] if rel.fn == "eq" else None
                kinds = {x: st.kind_of(x) for x in rel.args if isinstance(x, str)}
                try:
                    return pr.relation_reading(rel, kinds, ops)
                except rd.ReaderError as e:
                    raise KernelError(str(e)) from None

            spoken, board = run(f"prove {d.name}", line, reading, warn=False)
            proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), spoken=spoken, board=board,
                                   status={True: "proved", False: "refuted", None: "unknown"}[verdict])

    checks: dict[str, CheckResult] = {}
    for d in scene.checks:
        if d.name not in st.values:
            raise KernelError(f"check {d.name}：没有叫 {d.name} 的 ask", d.line)
        got = st.values[d.name][1]
        want = run(f"check {d.name}", d.line, lambda d=d: st.scalar(d.expr), warn=False)
        same = run(f"check {d.name}", d.line, lambda got=got, want=want: st.equal3(got, want))
        if same is None:
            st.warnings.append(f"check {d.name}: equality with {want} only verified numerically")
        elif same is False:
            st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
        checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same is not False)

    if not st.pts:
        raise KernelError("plane2d 至少要有一个点（pt 行）", None)
    fig = _run(st, "figure", None, lambda: figure(st, items), seconds, warn=False)
    result = KernelResult(name=scene.name, fig=fig, pts_exact={k: (str(v[0]), str(v[1])) for k, v in st.pts.items()},
                          params={}, facts=facts, proofs=proofs, checks=checks, warnings=list(st.warnings),
                          elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))
    return st, result


def unfold(st: Solved, net: NetDecl) -> dict[str, g.Vec]:
    """The exact 2D positions of the vertices of an unfolded chain of faces (``NetDecl``), keyed by their 2D names.

    Each face is laid out isometrically from the solid's exact edge lengths: the first shared edge (between faces 1
    and 2) stands upright with its higher end (larger z in the solid) on top and face 1 on its left; when both ends are
    equally high it lies flat, with face 1 below it when face 1 hangs below the edge in the solid. Every later face is
    turned about the edge it shares with the face before it, so its new vertices land on the other side of that edge.
    A vertex is placed from its distances to the two ends of the edge, so only lengths of the solid are used."""
    if len(net.faces) < 2 or len(net.names) != len(net.faces):
        raise KernelError("net 至少要两个面（编译器没有填好 names）", net.line)
    given = {k: st.scalar(v, net.line) for k, v in net.given.items()}
    P3: dict[str, g.Vec] = {}
    for v, xyz in net.coords.items():
        try:
            P3[v] = g.vec(*(parse_text(c, given.get, net.line) for c in xyz))
        except KernelError:
            P3[v] = None
        if P3[v] is None or any(c.free_symbols for c in P3[v]):
            raise KernelError(f"net：立体图 {net.solid} 的点 {v} 还含参数，展开图要给出参数的值（如 h=…）", net.line)
    for face in net.faces:
        for v in face:
            if v not in P3:
                raise KernelError(f"net：没有点 {v} 的坐标", net.line)

    def d2(a: str, b: str) -> sp.Expr:
        return g.canon(g.norm2(P3[a] - P3[b]))

    def place(pa: g.Vec, pb: g.Vec, da2: sp.Expr, db2: sp.Expr, side: int) -> g.Vec:
        L2 = g.canon(g.norm2(pb - pa))
        L = g.canon(sp.sqrt(L2))
        along = g.canon((da2 - db2 + L2) / (2 * L))
        h2 = g.canon(da2 - along ** 2)
        if _polarity(h2) <= 0:
            raise KernelError("net：有一个面退化（点落在棱上），展不开", net.line)
        u = (pb - pa) / L
        return g.canon_vec(pa + along * u + side * g.canon(sp.sqrt(h2)) * _perp(u))

    def hinge(f: list[str], h: list[str]) -> tuple[str, str]:
        both = [v for v in f if v in h]
        if len(both) != 2:
            raise KernelError(f"net：面 {''.join(f)} 和 {''.join(h)} 没有公共棱", net.line)
        return both[0], both[1]

    out: dict[str, g.Vec] = {}
    first, second = net.faces[0], net.faces[1]
    a, b = hinge(first, second)
    za, zb = _num(P3[a][2]), _num(P3[b][2])
    L = g.canon(sp.sqrt(d2(a, b)))
    rest = [v for v in first if v not in (a, b)]
    if abs(za - zb) > 1e-9 * (1 + abs(za) + abs(zb)):
        low, high = (a, b) if za < zb else (b, a)
        out[net.names[0][first.index(low)]] = g.vec(0, 0, 0)
        out[net.names[0][first.index(high)]] = g.vec(0, L, 0)
        side = 1  # u points up, its left normal points to -x: face 1 on the left
        a, b = low, high
    else:
        out[net.names[0][first.index(a)]] = g.vec(0, 0, 0)
        out[net.names[0][first.index(b)]] = g.vec(L, 0, 0)
        below = sum(_num(P3[v][2]) for v in rest) / len(rest) < za
        side = -1 if below else 1
    pa, pb = out[net.names[0][first.index(a)]], out[net.names[0][first.index(b)]]
    for v in rest:
        out[net.names[0][first.index(v)]] = place(pa, pb, d2(v, a), d2(v, b), side)
    for k in range(1, len(net.faces)):
        prev, face = net.faces[k - 1], net.faces[k]
        a, b = hinge(prev, face)
        name = {v: net.names[k][i] for i, v in enumerate(face)}
        pname = {v: net.names[k - 1][i] for i, v in enumerate(prev)}
        if name[a] != pname[a] or name[b] != pname[b]:
            raise KernelError(f"net：面 {''.join(face)} 的公共棱的点名和前一个面不一致", net.line)
        pa, pb = out[name[a]], out[name[b]]
        ref = next(v for v in prev if v not in (a, b))
        side = -_polarity(_cross2(pb - pa, out[pname[ref]] - pa))
        for v in face:
            if v in (a, b):
                continue
            if name[v] in out:
                raise KernelError(f"net：点名 {name[v]} 用了两次", net.line)
            out[name[v]] = place(pa, pb, d2(v, a), d2(v, b), side)
    return out


def lay_flat(st: Solved, flat: FlatDecl) -> dict[str, g.Vec]:
    """The exact 2D positions of the points of a ``flat`` line (v1.1, docs/V11-ARCH.md §3.4): the polygon ``flat.poly``
    and the single points ``flat.extra`` of the solid, mapped into the plane by an isometry. ``poly[0]`` goes to the
    origin, ``poly[1]`` onto the positive x axis, and the first vertex off the line ``poly[0] poly[1]`` (``poly[2]``
    unless it lies on that line) into the upper half plane. With u = P1 − P0 and n = u × (R − P0) the plane's normal,
    a point V lands at ((V − P0)·u / |u|, (V − P0)·(n × u) / (|n| |u|)): exact, so every length and angle of the solid
    comes back. The compiler has checked the points (``plane.flat_pts``); what a scene written by hand gets wrong (a
    param without a value, a point off the plane, collinear vertices) is a ``KernelError`` here."""
    line = flat.line
    if len(flat.poly) < 3:
        raise KernelError("flat 的多边形至少要三个顶点", line)
    given = {k: st.scalar(v, line) for k, v in flat.given.items()}
    P3: dict[str, g.Vec] = {}
    for v in [*flat.poly, *flat.extra]:
        xyz = flat.coords.get(v)
        if xyz is None:
            raise KernelError(f"flat：没有点 {v} 的坐标（编译器没有填好 coords）", line)
        try:
            P3[v] = g.vec(*(parse_text(c, given.get, line) for c in xyz))
        except KernelError:
            P3[v] = None
        if P3[v] is None or any(c.free_symbols for c in P3[v]):
            raise KernelError(f"flat：立体图 {flat.solid} 的点 {v} 还含参数，摊平的图要给出参数的值（如 h=…）", line)
    p0 = P3[flat.poly[0]]
    u = P3[flat.poly[1]] - p0
    L2 = g.canon(g.norm2(u))
    if g.zero3(L2) is True:
        raise KernelError(f"flat：点 {flat.poly[0]} 和 {flat.poly[1]} 重合", line)
    n = None
    for v in flat.poly[2:]:
        c = g.cross(u, P3[v] - p0)
        if g.zero_vec3(c) is False:
            n = c
            break
    if n is None:
        raise KernelError(f"flat：{''.join(flat.poly)} 的点都在一条直线上，摊不成多边形", line)
    for v in [*flat.poly[3:], *flat.extra]:
        off = g.zero3(g.dot(P3[v] - p0, n))
        if off is not True:
            what = "不在" if off is False else "证不出在"
            raise KernelError(f"flat：点 {v} {what}平面 {''.join(flat.poly[:3])} 上", line)
    L = g.canon(sp.sqrt(L2))
    w = g.cross(n, u)  # in the plane, perpendicular to u, towards the reference vertex
    W = g.canon(sp.sqrt(g.canon(g.norm2(n)) * L2))  # |n × u| = |n| |u|
    out: dict[str, g.Vec] = {}
    for v, p in P3.items():
        d = p - p0
        out[v] = g.vec(g.canon(g.dot(d, u) / L), g.canon(g.dot(d, w) / W), 0)
    return out


def _exact_angle(x: sp.Expr, y: sp.Expr) -> sp.Expr:
    """The polar angle of (x, y), exact: a rational multiple of pi when it is one (an angle written in whole or decimal
    degrees comes back as one even when ``atan2`` cannot simplify cos / sin of it), else ``atan2``."""
    raw = sp.atan2(y, x)
    if raw.is_Rational or (raw / sp.pi).is_Rational or g.is_fast():
        return g.canon(raw)
    v = sp.N(raw, 40)
    q = sp.nsimplify(float(v / sp.pi), rational=True, tolerance=1e-13)
    if q.q <= 3600 and abs(sp.N(q * sp.pi - v, 40)) < 1e-30:
        return q * sp.pi
    return raw


def unfold_round(st: Solved, net: NetDecl) -> tuple[dict[str, g.Vec], list[str], dict[int, tuple], sp.Expr]:
    """The lateral surface of a cylinder, cone or frustum cut along one generatrix (``net F side PA``) and laid flat,
    ``laps`` copies side by side. Returns the exact 2D position of every name of ``net.names[0]`` (a point of the
    solid on the lateral surface, the copy on lap k carrying k primes; a point on the cut also gets the copy at the far
    end, laps primes), the corners of the outline in order, its arc pieces (empty for the cylinder's rectangle) and its
    exact area.

    Layout: going round the solid counter-clockwise seen from above is going right in the net. Cylinder: the cut's
    base end at the origin, the rectangle 2·pi·r·laps wide and h high. Cone: the apex at the origin, the sector (radius
    the slant height l, angle 2·pi·r/l per lap) opening downwards, symmetric about the vertical; frustum: the annular
    sector about the apex of the cone it was cut from (opening upwards when the top circle is the larger)."""
    line = net.line
    if len(net.cut) != 2 or len(net.axis) != 3 or len(net.names) != 1:
        raise KernelError("net 侧面展开：编译器没有填好 cut / axis / names", line)
    given = {k: st.scalar(v, line) for k, v in net.given.items()}
    P3: dict[str, g.Vec] = {}
    for v, xyz in net.coords.items():
        try:
            P3[v] = g.vec(*(parse_text(c, given.get, line) for c in xyz))
        except KernelError:
            P3[v] = None
        if P3[v] is None or any(c.free_symbols for c in P3[v]):
            raise KernelError(f"net：立体图 {net.solid} 的点 {v} 还含参数，展开图要给出参数的值（如 h=…）", line)
    bottom, top, kind = net.axis
    for v in (bottom, top, *net.cut):
        if v not in P3:
            raise KernelError(f"net：没有点 {v} 的坐标", line)
    laps = net.laps or 1
    O, T = P3[bottom], P3[top]
    h = g.canon(T[2] - O[2])

    def radial(p: g.Vec) -> sp.Expr:
        return g.canon(sp.sqrt((p[0] - O[0]) ** 2 + (p[1] - O[1]) ** 2))

    a, b = net.cut
    base = b if kind == "cone" else a
    r = radial(P3[base])
    r2 = sp.Integer(0) if kind == "cone" else radial(P3[b]) if kind == "frustum" else r
    theta0 = _exact_angle(P3[base][0] - O[0], P3[base][1] - O[1])
    slant = g.canon(sp.sqrt(h**2 + (r - r2) ** 2))
    two_pi = 2 * sp.pi

    def where(name: str) -> tuple[sp.Expr, sp.Expr]:
        """(u, t): the angle walked round the axis from the cut, laps included, and the height share 0..1."""
        src = name.rstrip("'")
        k = len(name) - len(src)
        if src not in P3:
            raise KernelError(f"net：{name} 不是立体图 {net.solid} 的点", line)
        p = P3[src]
        t = g.canon((p[2] - O[2]) / h)
        if _polarity(t) < 0 or _polarity(t - 1) > 0 or g.zero3(radial(p) - (r + (r2 - r) * t)) is not True:
            raise KernelError(f"net：点 {src} 不在{'圆柱' if kind == 'cylinder' else '圆锥' if kind == 'cone' else '圆台'}的侧面上", line)
        if kind == "cone" and g.zero3(t - 1) is True:
            if k:
                raise KernelError(f"net：顶点 {src} 在展开图里只有一个", line)
            return sp.Integer(0), sp.Integer(1)
        d = g.canon(sp.Mod(_exact_angle(p[0] - O[0], p[1] - O[1]) - theta0, two_pi))
        on_cut = g.zero3(d) is True
        if k > laps or (k == laps and not on_cut):
            raise KernelError(f"net：{name} 的撇太多（展开 {laps} 圈，点在第几圈就带几撇）", line)
        return g.canon((0 if on_cut else d) + two_pi * k), t

    out: dict[str, g.Vec] = {}
    arcs: dict[int, tuple] = {}
    end = "'" * laps
    if kind == "cylinder":
        for name in net.names[0]:
            u, t = where(name)
            out[name] = g.vec(g.canon(r * u), g.canon(h * t), 0)
        outline = [a, a + end, b + end, b]
        area = g.canon(two_pi * r * laps * h)
    else:
        tilt = 1 if _polarity(r - r2) > 0 else -1  # the apex is above the base: the fan opens downwards
        R0 = g.canon(slant * r / sp.Abs(r - r2))  # apex to the base rim (the cone's slant height)
        R1 = g.canon(slant * r2 / sp.Abs(r - r2))
        alpha = g.canon(two_pi * r / R0)  # angle of one lap in the net
        start = -tilt * sp.pi / 2 - tilt * laps * alpha / 2

        def at(u: sp.Expr, t: sp.Expr) -> g.Vec:
            psi = start + tilt * u * alpha / two_pi
            rho = g.canon(R0 + (R1 - R0) * t)
            return g.canon_vec(g.vec(rho * sp.cos(psi), rho * sp.sin(psi), 0))

        for name in net.names[0]:
            out[name] = at(*where(name))
        a0, a1 = _num(start), _num(start + tilt * laps * alpha)
        area = g.canon(laps * alpha * (R0**2 - R1**2) / 2)
        if kind == "cone":
            outline = [a, b, b + end]
            arcs[1] = (0.0, 0.0, _num(R0), a0, a1)
        else:
            outline = [a, a + end, b + end, b]
            arcs[0] = (0.0, 0.0, _num(R0), a0, a1)
            arcs[2] = (0.0, 0.0, _num(R1), a1, a0)
    for v in outline:
        if v not in out:
            raise KernelError(f"net：展开图的角上的点 {v} 没有算出来（编译器没有填好 names）", line)
    return out, outline, arcs, area


def _arc_line(arc: tuple[float, float, float, float, float]) -> list[tuple[float, float]]:
    cx, cy, rr, a0, a1 = arc
    n = max(12, min(144, math.ceil(abs(a1 - a0) / (2 * math.pi) * 144)))
    return [(cx + rr * math.cos(a0 + (a1 - a0) * k / n), cy + rr * math.sin(a0 + (a1 - a0) * k / n)) for k in range(n + 1)]


def _item(st: Solved, d, run) -> None:
    """One drawn object: checked and registered (the drawing itself is ``figure``)."""
    line = d.line
    if d.kind in ("seg", "line", "poly", "angle"):
        need = {"seg": 2, "line": 2, "angle": 3}.get(d.kind)
        if (need and len(d.pts) != need) or len(d.pts) < 2 or (d.kind == "poly" and len(d.pts) < 3):
            raise KernelError(f"{d.kind} {d.name} 的点数不对", line)
        if len(set(d.pts)) != len(d.pts):
            raise KernelError(f"{d.kind} {d.name} 的点要互不相同", line)
        for p in d.pts:
            if p not in st.pts:
                raise KernelError(f"点 {p} 还没有定义（先写 pt 或 let 行）", line)
    if d.kind in ("seg", "line", "poly"):
        if d.name in st.polys:
            raise KernelError(f"「{d.name}」在这张图里画了两次", line)
        for p, q in zip(d.pts, d.pts[1:] + ([d.pts[0]] if d.kind == "poly" else [])):
            if g.zero_vec3(st.pts[p] - st.pts[q]) is True:
                raise KernelError(f"{d.kind} {d.name}：点 {p} 和 {q} 重合", line)
        if d.kind == "poly":  # FIX8 #7: a flat triangle / polygon, or one whose edges cross, is not a figure
            ps = [st.pts[p] for p in d.pts]
            if all(g.zero3(_cross2(x - ps[0], ps[1] - ps[0])) is True for x in ps[2:]):
                raise KernelError(f"{''.join(d.pts)} 的点都在一条直线上（面积为 0），画不成"
                                  f"{'三角形' if len(ps) == 3 else '多边形'}", line)
            cut = _self_crossing(ps) if len(ps) > 3 else None
            if cut is not None:
                n = len(d.pts)
                e1, e2 = (d.pts[cut[0]] + d.pts[(cut[0] + 1) % n]), (d.pts[cut[1]] + d.pts[(cut[1] + 1) % n])
                raise KernelError(f"多边形 {''.join(d.pts)} 的边 {e1} 和 {e2} 相交（自相交），换一个点的顺序", line)
        st.polys[d.name] = list(d.pts)
        return
    _claim(st, d.name, line)
    if d.kind == "angle":
        p, v, q = (st.pts[x] for x in d.pts)
        if g.zero_vec3(p - v) is True or g.zero_vec3(q - v) is True:
            raise KernelError(f"angle {d.name}：角的一边退化成一个点", line)
        st.angles[d.name] = (d.pts[0], d.pts[1], d.pts[2])
        if d.right:
            verdict = run(f"angle {d.name}", line, lambda: g.zero3(g.dot(p - v, q - v)))
            if verdict is not True:
                why = "不是直角" if verdict is False else "证不出是直角"
                raise KernelError(f"angle {d.name} right：角 {''.join(d.pts)} {why}，不能画直角记号", line)
        return
    if d.expr is None:
        raise KernelError(f"{d.kind} {d.name} 要写右边（circle(…) / implicit(…)）", line)
    if d.kind == "circ":
        st.circles[d.name] = run(f"circ {d.name}", line, lambda: st.make_circle(d.expr, line))
    elif d.kind == "curve":
        st.curves[d.name] = run(f"curve {d.name}", line, lambda: st.make_curve(d.expr, line))
    else:
        raise KernelError(f"不认识的图形 {d.kind}", line)


# ---------------------------------------------------------------- numeric: curves


def _numeric(expr: sp.Expr) -> Callable:
    """A numpy function of (x, y) for a curve. ``lambdify`` prints the SymPy tree, whose nodes all come from the
    ``func_expr`` whitelist, so no script text reaches Python's evaluator."""
    f = sp.lambdify((X, Y), expr, "numpy")

    def run(xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        with np.errstate(all="ignore"):
            v = np.asarray(f(xs, ys), dtype=float)
        return np.broadcast_to(v, np.broadcast(xs, ys).shape).astype(float)

    return run


# marching squares: corners bl=1, br=2, tr=4, tl=8; edges 0 bottom, 1 right, 2 top, 3 left
_CASES = {1: ((3, 0),), 2: ((0, 1),), 3: ((3, 1),), 4: ((1, 2),), 6: ((0, 2),), 7: ((3, 2),), 8: ((2, 3),),
          9: ((0, 2),), 11: ((1, 2),), 12: ((1, 3),), 13: ((0, 1),), 14: ((3, 0),)}
_SADDLE = {(5, True): ((0, 1), (2, 3)), (5, False): ((3, 0), (1, 2)),
           (10, True): ((3, 0), (1, 2)), (10, False): ((0, 1), (2, 3))}


def contour(f: Callable, win: tuple[float, float, float, float], n: int = GRID) -> list[tuple[list[tuple[float, float]], bool]]:
    """Zero set of ``f`` in the window by marching squares on ``n`` × ``n`` cells: ``(polyline, closed)`` pairs in
    maths coordinates, deterministic (cells in row order, chains started from the smallest free edge)."""
    x0, x1, y0, y1 = win
    xs, ys = np.linspace(x0, x1, n + 1), np.linspace(y0, y1, n + 1)
    gx, gy = np.meshgrid(xs, ys)  # [j, i] = (xs[i], ys[j])
    v = f(gx, gy)
    v = np.where(np.isfinite(v), v, np.nan)
    v = np.where(v == 0.0, 1e-300, v)  # a zero corner counts as positive: the crossing lands on it
    pos = v > 0
    ok = np.isfinite(v)
    cell_ok = ok[:-1, :-1] & ok[:-1, 1:] & ok[1:, 1:] & ok[1:, :-1]
    idx = pos[:-1, :-1] * 1 + pos[:-1, 1:] * 2 + pos[1:, 1:] * 4 + pos[1:, :-1] * 8
    js, is_ = np.nonzero(cell_ok & (idx > 0) & (idx < 15))
    if len(js) == 0:
        return []

    def edge(j: int, i: int, e: int) -> tuple[int, int, int]:
        return ((0, j, i), (1, j, i + 1), (0, j + 1, i), (1, j, i))[e]  # (0 = horizontal, row, col) / (1 = vertical, …)

    segs: list[tuple[tuple, tuple]] = []
    for j, i in zip(js.tolist(), is_.tolist()):
        k = int(idx[j, i])
        if k in (5, 10):
            centre = (v[j, i] + v[j, i + 1] + v[j + 1, i + 1] + v[j + 1, i]) / 4
            pairs = _SADDLE[(k, bool(centre > 0))]
        else:
            pairs = _CASES[k]
        for a, b in pairs:
            segs.append((edge(j, i, a), edge(j, i, b)))

    keys = sorted({e for s in segs for e in s})
    pts = {}
    for key in keys:
        hv, j, i = key
        if hv == 0:
            va, vb, (pa, pb) = v[j, i], v[j, i + 1], ((xs[i], ys[j]), (xs[i + 1], ys[j]))
        else:
            va, vb, (pa, pb) = v[j, i], v[j + 1, i], ((xs[i], ys[j]), (xs[i], ys[j + 1]))
        t = va / (va - vb)
        pts[key] = (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]), max(abs(va), abs(vb)))
    # a change from − to + across a pole (1/x at x = 0) is not a crossing: |f| at the interpolated point stays large
    px = np.array([pts[k][0] for k in keys])
    py = np.array([pts[k][1] for k in keys])
    at = f(px, py)
    bad = {k for k, val in zip(keys, at.tolist()) if not math.isfinite(val) or abs(val) > 0.5 * pts[k][2]}

    nbr: dict[tuple, list[tuple]] = {}
    for a, b in segs:
        if a in bad or b in bad or a == b:
            continue
        nbr.setdefault(a, []).append(b)
        nbr.setdefault(b, []).append(a)
    out: list[tuple[list[tuple[float, float]], bool]] = []
    used: set[frozenset] = set()

    def walk(start: tuple) -> tuple[list[tuple], bool]:
        chain, cur, prev = [start], start, None
        while True:
            nxt = next((m for m in nbr[cur] if m != prev and frozenset((cur, m)) not in used), None)
            if nxt is None:
                return chain, False
            used.add(frozenset((cur, nxt)))
            if nxt == start:
                return chain + [start], True
            chain.append(nxt)
            prev, cur = cur, nxt

    order = sorted(nbr)
    for start in [k for k in order if len(nbr[k]) == 1] + order:  # open chains from their ends first
        if all(frozenset((start, m)) in used for m in nbr[start]):
            continue
        chain, closed = walk(start)
        if len(chain) >= 2:
            out.append(([(float(pts[k][0]), float(pts[k][1])) for k in chain], closed))
    return out


def _simplify(line: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Douglas–Peucker, iterative (keeps the first and last point)."""
    if len(line) < 3:
        return line
    keep = [False] * len(line)
    keep[0] = keep[-1] = True
    stack = [(0, len(line) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = line[a], line[b]
        dx, dy = bx - ax, by - ay
        n = math.hypot(dx, dy)
        best, k = -1.0, -1
        for i in range(a + 1, b):
            px, py = line[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / n if n > 0 else math.hypot(px - ax, py - ay)
            if d > best:
                best, k = d, i
        if k > 0 and best > eps:
            keep[k] = True
            stack += [(a, k), (k, b)]
    return [p for p, f in zip(line, keep) if f]


def _curve_extent(curves: list[Curve], box: tuple[float, float, float, float], ref: tuple[float, float]) -> list:
    """Maths points the window must hold for the curves: every closed component inside the search square whole, and
    for an open component its point nearest ``ref``."""
    cx, cy = (box[0] + box[1]) / 2, (box[2] + box[3]) / 2
    half = max(1.5 * max(box[1] - box[0], box[3] - box[2]), SEARCH_MIN)
    search = (cx - half, cx + half, cy - half, cy + half)
    out = []
    for cu in curves:
        for line, closed in contour(_numeric(cu.expr), search):
            if closed:
                out += [min(line), max(line), min(line, key=lambda p: p[1]), max(line, key=lambda p: p[1])]
            else:
                out.append(min(line, key=lambda p: ((p[0] - ref[0]) ** 2 + (p[1] - ref[1]) ** 2, p)))
    return out


# ---------------------------------------------------------------- numeric: the figure


def snap(v: float) -> float:
    return round(v * 10) / 10 + 0.0


def quantise_scale(s: float) -> float:
    """Round down to 0.01 from 1 up, to three significant digits below 1; rounding down keeps the drawing in the box."""
    if not math.isfinite(s) or s <= 0:
        return 1.0
    if s >= 1:
        return math.floor(s * 100 + 1e-9) / 100
    k = math.floor(math.log10(s)) - 2
    return round(math.floor(s / 10**k + 1e-9) * 10**k, 12)


def point_tex(name: str) -> str:
    return pr.point_tex(name)


def nice_step(span: float) -> float:
    """Tick spacing: 1, 2 or 5 times a power of ten, at most ``TICKS_MAX`` steps across ``span``."""
    k = 10 ** math.floor(math.log10(max(span, 1e-9) / TICKS_MAX))
    for m in (1, 2, 5, 10):
        if span / (m * k) <= TICKS_MAX:
            return m * k
    return 10 * k


def _tick_tex(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _ticks(lo: float, hi: float, step: float) -> list[dict]:
    out = []
    for n in range(math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9) + 1):
        if n:
            v = round(n * step, 9) + 0.0
            out.append({"v": v, "tex": _tick_tex(v)})
    return out


def clip_line(a: tuple[float, float], b: tuple[float, float], win: tuple[float, float, float, float]):
    """The part of the infinite line AB inside the window, as two points; None when it misses the window."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    x0, x1, y0, y1 = win
    lo, hi = -math.inf, math.inf
    for p, d, q0, q1 in ((ax, dx, x0, x1), (ay, dy, y0, y1)):
        if abs(d) < 1e-12:
            if not q0 <= p <= q1:
                return None
            continue
        t0_, t1_ = (q0 - p) / d, (q1 - p) / d
        lo, hi = max(lo, min(t0_, t1_)), min(hi, max(t0_, t1_))
    if lo > hi:
        return None
    return (ax + lo * dx, ay + lo * dy), (ax + hi * dx, ay + hi * dy)


def figure(st: Solved, items: list) -> PlaneFig:
    """The drawing (see the module docstring, numeric part)."""
    scene = st.scene
    num = {k: (_num(v[0]), _num(v[1])) for k, v in st.pts.items()}
    circ = {k: ((_num(c.centre[0]), _num(c.centre[1])), _num(c.r)) for k, c in st.circles.items()}
    xs = [p[0] for p in num.values()] + [c[0] + s * r for c, r in circ.values() for s in (-1, 1)]
    ys = [p[1] for p in num.values()] + [c[1] + s * r for c, r in circ.values() for s in (-1, 1)]
    for _, arcs in st.sectors.values():
        for arc in arcs.values():
            xs += [p[0] for p in _arc_line(arc)]
            ys += [p[1] for p in _arc_line(arc)]
    if scene.axes:
        xs.append(0.0)
        ys.append(0.0)
    base = (min(xs), max(xs), min(ys), max(ys))
    if st.curves:
        ref = (0.0, 0.0) if scene.axes else ((base[0] + base[1]) / 2, (base[2] + base[3]) / 2)
        more = _curve_extent(list(st.curves.values()), base, ref)
        xs += [p[0] for p in more]
        ys += [p[1] for p in more]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    pad = span * MARGIN
    win = tuple(round(v, 6) + 0.0 for v in (min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad))
    x0, x1, y0, y1 = win
    scale = quantise_scale(min(BOX_W / (x1 - x0), BOX_H / (y1 - y0)))
    w, h = snap((x1 - x0) * scale), snap((y1 - y0) * scale)

    def px(p: tuple[float, float]) -> tuple[float, float]:
        return snap((p[0] - x0) * scale), snap((p[1] - y0) * scale)

    pts = {k: px(v) for k, v in num.items()}
    out_items: dict[str, dict] = {}
    for d in items:
        it = {"kind": d.kind, "pts": list(d.pts), "path": [], "r": None, "right": bool(d.right) and d.kind == "angle",
              "label": None, "at": None, "side": None}
        if d.kind == "line":
            ends = clip_line(num[d.pts[0]], num[d.pts[1]], win)
            it["path"] = [[px(ends[0]), px(ends[1])]] if ends else []
        elif d.kind == "circ":
            (cx, cy), r = circ[d.name]
            rp = r * scale
            n = max(24, min(144, math.ceil(2 * math.pi * rp / CIRCLE_STEP_PX)))
            ring = [px((cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n))) for k in range(n)]
            it.update(pts=[st.circles[d.name].centre_name] if st.circles[d.name].centre_name else [],
                      path=[ring + [ring[0]]], r=snap(rp))
        elif d.kind == "sector":
            corners, arcs = st.sectors[d.name]
            ring: list[tuple[float, float]] = []
            for i, v in enumerate(corners):
                piece = _arc_line(arcs[i]) if i in arcs else [num[v], num[corners[(i + 1) % len(corners)]]]
                ring += [px(p) for p in piece]
            ring = _dedupe(ring)
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            it.update(path=[ring], arcs=sorted(arcs))
        elif d.kind == "curve":
            paths = []
            for line, closed in contour(_numeric(st.curves[d.name].expr), win):
                poly = _dedupe([px(p) for p in line])
                poly = _simplify(poly, SIMPLIFY_PX)
                if closed and poly[0] != poly[-1]:
                    poly.append(poly[0])
                if len(poly) >= 2:
                    paths.append(poly)
            if not paths:
                raise KernelError(f"curve {d.name}：图里没有这条曲线的点（式子等于 0 没有实数解？）", d.line)
            it["path"] = paths
        out_items[d.name] = it

    sides = _labels(st, scene, items, pts, out_items, w, h, win, scale)
    step = nice_step(max(x1 - x0, y1 - y0))
    return PlaneFig.model_validate({
        "kind": "plane2d", "w": w, "h": h, "scale": scale, "window": {"x0": x0, "x1": x1, "y0": y0, "y1": y1},
        "axes": scene.axes,
        "xticks": _ticks(x0, x1, step) if scene.axes else [], "yticks": _ticks(y0, y1, step) if scene.axes else [],
        "pts": {k: {"x": p[0], "y": p[1], "tex": pr.point_tex(k), "side": sides[k],
                    "xtex": rd.latex(st.pts[k][0]), "ytex": rd.latex(st.pts[k][1])} for k, p in pts.items()},
        "items": out_items})


def _dedupe(line: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in line:
        if not out or p != out[-1]:
            out.append(p)
    return out


# ---------------------------------------------------------------- labels


def _box(at: tuple[float, float], side: str, size: tuple[float, float]) -> tuple[float, float, float, float]:
    w, hh = size
    dx, dy = _DIR[side]
    cx = at[0] + dx * (GAP + w / 2)
    cy = at[1] + dy * (GAP + hh / 2)
    return cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2


def ink(box: tuple[float, float, float, float], segs: np.ndarray) -> float:
    """Total length of the segments (m × 4 array: x0 y0 x1 y1) inside the box (Liang–Barsky, vectorised)."""
    if len(segs) == 0:
        return 0.0
    x0, y0, x1, y1 = segs[:, 0], segs[:, 1], segs[:, 2], segs[:, 3]
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = np.zeros(len(segs)), np.ones(len(segs))
    alive = np.ones(len(segs), dtype=bool)
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0), (-dy, y0 - box[1]), (dy, box[3] - y0)):
        flat = p == 0
        alive &= ~(flat & (q < 0))
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(flat, 0.0, q / np.where(flat, 1.0, p))
        t0 = np.where(~flat & (p < 0), np.maximum(t0, t), t0)
        t1 = np.where(~flat & (p > 0), np.minimum(t1, t), t1)
    keep = alive & (t1 > t0)
    return float(np.sum((t1 - t0)[keep] * np.hypot(dx, dy)[keep]))


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    hh = min(a[3], b[3]) - max(a[1], b[1])
    return w * hh if w > 0 and hh > 0 else 0.0


def _outside(box, w: float, h: float) -> float:
    inner = (-ROOM, -ROOM, w + ROOM, h + ROOM)
    area = (box[2] - box[0]) * (box[3] - box[1])
    return area - _overlap(box, inner)


def _compass(dx: float, dy: float) -> int:
    """Index into SIDES of the direction nearest the vector."""
    return int(round(math.degrees(math.atan2(dy, dx)) / 45.0)) % 8


def _order(k: int) -> list[str]:
    """The 8 sides starting at index k, then its nearer neighbours, counter-clockwise first."""
    seq = [0, 1, -1, 2, -2, 3, -3, 4]
    return [SIDES[(k + s) % 8] for s in seq]


def _obstacles(scene: PlaneScene, items: list, pts: dict, out_items: dict, w: float, h: float,
               win: tuple, scale: float) -> np.ndarray:
    segs: list[tuple[float, float, float, float]] = []

    def add(line: list) -> None:
        segs.extend((a[0], a[1], b[0], b[1]) for a, b in zip(line, line[1:]))

    for d in items:
        it = out_items[d.name]
        if d.kind == "seg":
            add([pts[d.pts[0]], pts[d.pts[1]]])
        elif d.kind == "poly":
            add([pts[p] for p in d.pts] + [pts[d.pts[0]]])
        elif d.kind in ("line", "circ", "curve", "sector"):
            for line in it["path"]:
                add(line)
        elif d.kind == "angle":
            p, v, q = (pts[x] for x in d.pts)
            a1, a2 = math.atan2(p[1] - v[1], p[0] - v[0]), math.atan2(q[1] - v[1], q[0] - v[0])
            if d.right:
                u1 = (math.cos(a1) * RIGHT_PX, math.sin(a1) * RIGHT_PX)
                u2 = (math.cos(a2) * RIGHT_PX, math.sin(a2) * RIGHT_PX)
                add([(v[0] + u1[0], v[1] + u1[1]), (v[0] + u1[0] + u2[0], v[1] + u1[1] + u2[1]),
                     (v[0] + u2[0], v[1] + u2[1])])
            else:
                sweep = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi  # the smaller way round
                add([(v[0] + ANGLE_PX * math.cos(a1 + sweep * k / 6), v[1] + ANGLE_PX * math.sin(a1 + sweep * k / 6))
                     for k in range(7)])
    if scene.axes:
        x0, x1, y0, y1 = win
        oy, ox = -y0 * scale, -x0 * scale
        if 0 <= oy <= h:
            add([(0.0, oy), (w, oy)])
        if 0 <= ox <= w:
            add([(ox, 0.0), (ox, h)])
    return np.array(segs, dtype=float).reshape(-1, 4)


def _labels(st: Solved, scene: PlaneScene, items: list, pts: dict, out_items: dict, w: float, h: float,
            win: tuple, scale: float) -> dict[str, str]:
    """The side of every point name (returned) and the labels of circles and curves (written into ``out_items``)."""
    segs = _obstacles(scene, items, pts, out_items, w, h, win, scale)
    dots = {k: (p[0] - DOT, p[1] - DOT, p[0] + DOT, p[1] + DOT) for k, p in pts.items()}
    placed: list[tuple[float, float, float, float]] = []
    nbrs: dict[str, set[str]] = {k: set() for k in pts}
    for d in items:
        if d.kind in ("seg", "line", "angle", "poly", "sector"):
            ring = d.pts + [d.pts[0]] if d.kind in ("poly", "sector") else d.pts
            for a, b in zip(ring, ring[1:]):
                nbrs[a].add(b)
                nbrs[b].add(a)
    allc = (sum(p[0] for p in pts.values()) / len(pts), sum(p[1] for p in pts.values()) / len(pts))

    def cost(box, skip: str | None = None) -> float:
        c = ink(box, segs) * INK + sum(_overlap(box, b) for b in placed) * 1.0
        c += sum(_overlap(box, b) for k, b in dots.items() if k != skip) * 2.0
        return c + _outside(box, w, h) * 2.0

    sides: dict[str, str] = {}
    for k, p in pts.items():
        near = [pts[n] for n in sorted(nbrs[k])] or [q for n, q in pts.items() if n != k]
        c = (sum(q[0] for q in near) / len(near), sum(q[1] for q in near) / len(near)) if near else allc
        dx, dy = p[0] - c[0], p[1] - c[1]
        first = _compass(dx, dy) if abs(dx) + abs(dy) > 1e-9 else SIDES.index("ne")
        size = label_size(f"${pr.point_tex(k)}$")
        best, best_cost = None, math.inf
        for side in _order(first):
            v = cost(_box(p, side, size), skip=k)
            if v < best_cost - 1e-9:
                best, best_cost = side, v
        placed.append(_box(p, best, size))
        sides[k] = best

    for d in items:
        it = out_items[d.name]
        if d.kind == "circ":
            text = f"${pr.name_tex(d.name)}$"
            (cx, cy), r = _centre_px(st.circles[d.name], win, scale), it["r"]
            cands = [((cx + r * math.cos(math.radians(45 * i)), cy + r * math.sin(math.radians(45 * i))), SIDES[i])
                     for i in (1, 2, 3, 0, 4, 7, 6, 5)]
        elif d.kind == "curve":
            expr = st.curves[d.name].expr
            text = f"${pr.equation_tex(expr)}$" if scene.axes else f"${pr.name_tex(d.name)}$"
            longest = max(it["path"], key=len)
            picks = sorted({min(len(longest) - 1, round(i * (len(longest) - 1) / 8)) for i in range(9)})
            cands = [(longest[i], s) for i in picks for s in _order(1)]
        else:
            continue
        size = label_size(text)
        best, best_cost = cands[0], math.inf
        for at, side in cands:
            at = (snap(at[0]), snap(at[1]))
            v = cost(_box(at, side, size))
            if v < best_cost - 1e-9:
                best, best_cost = (at, side), v
        at, side = best
        at = (snap(at[0]), snap(at[1]))
        placed.append(_box(at, side, size))
        it.update(label=runs(text), at=at, side=side)
    return sides


def _centre_px(ci: Circle, win: tuple, scale: float) -> tuple[float, float]:
    return snap((_num(ci.centre[0]) - win[0]) * scale), snap((_num(ci.centre[1]) - win[2]) * scale)


# ---------------------------------------------------------------- public API

_cache: dict[str, tuple[Solved, KernelResult]] = {}
_CACHE_SIZE = 16


def _solved(scene: PlaneScene | dict, seconds: float | None) -> tuple[Solved, KernelResult]:
    """Solve, or take the scene from the small content-keyed cache (``holds`` after ``evaluate`` on the same scene then
    costs one relation test). Failed scenes are not cached."""
    scene = scene if isinstance(scene, PlaneScene) else PlaneScene.model_validate(scene)
    key = f"{seconds}|{scene.model_dump_json()}"
    hit = _cache.get(key)
    if hit is None:
        hit = _solve(scene, seconds)
        while len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)), None)
        _cache[key] = hit
    return hit


def solved(scene: PlaneScene | dict, op_timeout_s: float | None = 2.0) -> Solved:
    """Exact internal state (points as SymPy 3-vectors with z = 0), for tests and debugging."""
    return _solved(scene, op_timeout_s)[0]


def evaluate(scene: PlaneScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> plane2d`` block: points, constructions, circles, curves, asks and proves in source order,
    then checks, then the figure (window, scale, paths, label sides, ticks)."""
    return _solved(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: PlaneScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Three-valued test of a plane relation in the solved scene: ``perp parallel eq collinear concyclic on tangent``
    (aliases ``par``, ``equal``), plus the mark forms ``rt(X,V,Y)`` and ``ang(X,V,Y)``. True / False / None."""
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    st = _solved(scene, op_timeout_s)[0]
    return _run(st, f"holds {rd.show_term(rel)}", None, lambda: st.relation(rel), op_timeout_s, warn=False)
