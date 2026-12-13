"""``Scene`` -> ``KernelResult``: the operator layer that maps script terms onto exact geometry.

Pipeline: params -> solid template -> ``let`` constructors -> ``seg`` -> ``ask`` measures ->
``prove`` relations -> ``check`` -> camera. Every statement runs under a time limit; on a timeout
it is retried once in "fast" mode (no symbolic simplification, relations only refuted numerically)
and the downgrade is recorded in ``warnings``.

Terms (leaves are raw strings, see ``contracts.kernel``):

    point    ``B``, ``A1``, or a nested constructor ``mid(B,C)``
    line     two point names run together: ``PC``, ``A1M``
    plane    ``plane(P,A,C)`` / ``face(B,C,C1,B1)`` (3+ points, verified coplanar)
    scalar   ``2*pi/3``, a param, an earlier ``ask`` name, a segment name (= its length)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

import sympy as sp

from contracts import (AnyScene, CalcScene, Call, Camera, CheckResult, ChemScene, Claim, DiagramScene, Fact, Fig, KernelResult,
                       LineScene, MolScene, PedScene, PlaneScene, PlotScene, Proof, RoundBody, Scene, VetBasis, VetVerdict)

from . import geom as g
from . import reader_zh as rd
from .camera import choose_camera
from .errors import KernelError, KernelTimeout
from .exprs import CONSTS, FUNCS, parse_scalar
from .guard import call_with_timeout
from .templates import ROUND, Round, build_round, build_solid

POINT = rd.POINT
IDENT = re.compile(r"[A-Za-z_]\w*")
ANGLE_FNS = ("dihedral", "line_plane", "ang", "line_line")
KIND = {"len": "length", "dist": "length", "area": "area", "volume": "volume",
        "lateral": "area", "slant": "length", "arc": "length",
        "cos": "scalar", "sin": "scalar", "tan": "scalar", **{f: "angle" for f in ANGLE_FNS}}
CONSTRUCTORS = ("mid", "foot", "meet", "divide")
RELATIONS = ("perp", "parallel", "coplanar", "collinear", "eq")
REL_ALIASES = {"par": "parallel", "equal": "eq"}
_BOUND = re.compile(r"(>=|<=|>|<)\s*([^<>=,]+)")
_SAMPLE_OFFSETS = (sp.Rational(17, 10), sp.Rational(29, 13), sp.Rational(7, 3))
_SAMPLE_FRACS = (sp.Rational(3, 11), sp.Rational(7, 13), sp.Rational(9, 17))


@dataclass
class Plane:
    p0: g.Vec
    n: g.Vec
    pts: list[g.Vec]


@dataclass
class Solved:
    """One evaluated scene. ``pts`` is exact; ``values`` holds each ask as (kind, exact value)."""

    scene: Scene
    syms: dict[str, sp.Symbol] = field(default_factory=dict)
    instance: dict[sp.Symbol, sp.Expr] = field(default_factory=dict)
    samples: list[dict] = field(default_factory=list)
    pts: dict[str, g.Vec] = field(default_factory=dict)
    faces: list[list[str]] = field(default_factory=list)
    segs: dict[str, tuple[str, str]] = field(default_factory=dict)
    values: dict[str, tuple[str, sp.Expr]] = field(default_factory=dict)
    ask_src: dict[str, Call] = field(default_factory=dict)
    verdicts: dict[str, bool | None] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    round: Round | None = None  # 2026-12: a cylinder / cone / frustum (no faces)

    # ------------------------------------------------------------ term resolution

    def scalar(self, text: str, line: int | None = None) -> sp.Expr:
        def resolve(name: str):
            if name in self.syms:
                return self.syms[name]
            if name in self.values:
                return self.values[name][1]
            ends = rd.split_points(name)
            if len(ends) == 2 and "".join(ends) == name and all(p in self.pts for p in ends) and ends[0] != ends[1]:
                return g.norm(self.pts[ends[0]] - self.pts[ends[1]])
            return None

        return parse_scalar(text, resolve, line)

    def point(self, t) -> g.Vec:
        if isinstance(t, Call):
            if t.fn not in CONSTRUCTORS:
                raise KernelError(f"expected a point, got {rd.show_term(t)}")
            return self.construct(t)
        if not POINT.fullmatch(t):
            raise KernelError(f"expected a point name, got '{t}'")
        if t not in self.pts:
            raise KernelError(f"unknown point {t}")
        return self.pts[t]

    def is_line(self, t) -> bool:
        if not isinstance(t, str) or t in self.values or t in self.syms:
            return False
        ends = rd.split_points(t)
        return len(ends) == 2 and "".join(ends) == t

    def line(self, t) -> tuple[g.Vec, g.Vec]:
        if not self.is_line(t):
            raise KernelError(f"expected a line such as PC, got '{rd.show_term(t)}'")
        a, b = rd.split_points(t)
        if a == b:
            raise KernelError(f"line {t} needs two different points")
        pa, pb = self.point(a), self.point(b)
        if g.zero_vec3(pa - pb, self.samples) is True:
            raise KernelError(f"line {t}: the two points coincide")
        return pa, pb

    def is_plane(self, t) -> bool:
        return isinstance(t, Call) and t.fn in ("plane", "face")

    def plane(self, t) -> Plane:
        if not self.is_plane(t):
            raise KernelError(f"expected plane(…), got '{rd.show_term(t)}'")
        if len(t.args) < 3:
            raise KernelError(f"{rd.show_term(t)} needs at least three points")
        ps = [self.point(a) for a in t.args]
        normal = None
        for i in range(1, len(ps) - 1):
            for j in range(i + 1, len(ps)):
                n = g.cross(ps[i] - ps[0], ps[j] - ps[0])
                if g.zero_vec3(n, self.samples) is not True:
                    normal = n
                    break
            if normal is not None:
                break
        if normal is None:
            raise KernelError(f"{rd.show_term(t)}: the points are collinear")
        for p in ps[1:]:
            v = g.zero3(g.dot(p - ps[0], normal), self.samples)
            if v is not True:
                why = "are not coplanar" if v is False else "could not be shown coplanar"
                raise KernelError(f"{rd.show_term(t)}: the points {why}")
        return Plane(ps[0], normal, ps)

    # ------------------------------------------------------------ constructors

    def construct(self, c: Call) -> g.Vec:
        a = c.args
        if c.fn == "mid" and len(a) == 2:
            return g.midpoint(self.point(a[0]), self.point(a[1]))
        if c.fn == "mid" and len(a) == 1 and self.is_line(a[0]):
            return g.midpoint(*self.line(a[0]))
        if c.fn == "divide" and len(a) == 3:
            return g.divide(self.point(a[0]), self.point(a[1]), self.scalar(rd.show_term(a[2])))
        if c.fn == "foot" and len(a) == 2:
            x = self.point(a[0])
            if self.is_plane(a[1]):
                pl = self.plane(a[1])
                return g.foot_on_plane(x, pl.p0, pl.n)
            return g.foot_on_line(x, *self.line(a[1]))
        if c.fn == "meet" and len(a) == 2:
            p, q = self.line(a[0])
            if self.is_plane(a[1]):
                pl = self.plane(a[1])
                hit = g.line_plane_point(p, q, pl.p0, pl.n)
                if hit is None:
                    raise KernelError(f"{rd.show_term(c)}: the line is parallel to the plane")
                return hit
            r, s = self.line(a[1])
            if g.zero3(g.dot(r - p, g.cross(q - p, s - r)), self.samples) is not True:
                raise KernelError(f"{rd.show_term(c)}: the lines are skew, they do not meet")
            t = g.line_line_param(p, q, r, s)
            if t is None:
                raise KernelError(f"{rd.show_term(c)}: the lines are parallel")
            return g.canon_vec(p + (q - p) * t)
        raise KernelError(f"unknown constructor or wrong arguments: {rd.show_term(c)}")

    # ------------------------------------------------------------ measures

    def angle_value(self, t) -> sp.Expr:
        if isinstance(t, Call):
            kind, v = self.measure(t)
        elif t in self.values:
            kind, v = self.values[t]
        else:
            raise KernelError(f"'{t}' is not a known angle")
        if kind != "angle":
            raise KernelError(f"'{rd.show_term(t)}' is not an angle")
        return v

    def measure(self, c: Call) -> tuple[str, sp.Expr]:
        fn, a = c.fn, c.args
        if fn not in KIND:
            raise KernelError(f"unknown measure {fn}()")
        v = self._measure(fn, a, c)
        if v.has(sp.zoo, sp.nan, sp.oo, sp.I):
            raise KernelError(f"{rd.show_term(c)} is undefined")
        return KIND[fn], v

    def _measure(self, fn: str, a: list, c: Call) -> sp.Expr:
        bad = KernelError(f"wrong arguments: {rd.show_term(c)}")
        if fn == "len":
            if len(a) == 1:
                p, q = self.line(a[0])
            elif len(a) == 2:
                p, q = self.point(a[0]), self.point(a[1])
            else:
                raise bad
            return g.norm(p - q)
        if fn == "ang":
            if len(a) != 3:
                raise bad
            x, v, y = (self.point(t) for t in a)
            self._distinct(c, (x, v), (y, v))
            return g.angle_between(x - v, y - v)
        if fn == "dihedral":
            if len(a) == 3:
                p, (e1, e2), q = self.point(a[0]), self.line(a[1]), self.point(a[2])
            elif len(a) == 4:
                p, e1, e2, q = (self.point(t) for t in a)
                self._distinct(c, (e1, e2))
            else:
                raise bad
            for x in (p, q):
                if g.zero_vec3(g.cross(x - e1, e2 - e1), self.samples) is True:
                    raise KernelError(f"{rd.show_term(c)}: a face point lies on the edge")
            return g.dihedral(p, e1, e2, q)
        if fn == "line_plane":
            if len(a) != 2:
                raise bad
            (p, q), pl = self.line(a[0]), self.plane(a[1])
            return g.line_plane_angle(q - p, pl.n)
        if fn == "line_line":
            if len(a) != 2:
                raise bad
            (p, q), (r, s) = self.line(a[0]), self.line(a[1])
            return g.line_line_angle(q - p, s - r)
        if fn == "dist":
            if len(a) != 2:
                raise bad
            if self.is_line(a[0]) and self.is_line(a[1]):
                return g.dist_line_line(*self.line(a[0]), *self.line(a[1]))
            if self.is_line(a[0]) or self.is_plane(a[0]):
                a = [a[1], a[0]]
            x = self.point(a[0])
            if self.is_plane(a[1]):
                pl = self.plane(a[1])
                return g.dist_point_plane(x, pl.p0, pl.n)
            if self.is_line(a[1]):
                return g.dist_point_line(x, *self.line(a[1]))
            return g.norm(x - self.point(a[1]))
        if fn in ("lateral", "slant") or (fn in ("area", "volume") and a == ["body"] and self.round is not None):
            if a != ["body"] or self.round is None:
                raise KernelError(f"{fn}(body) is for a cylinder, cone or frustum: {rd.show_term(c)}")
            return {"lateral": self.round.lateral, "area": self.round.area, "volume": self.round.volume,
                    "slant": lambda: self.round.slant}[fn]()
        if fn == "arc":
            return self.arc(a, c)
        if fn == "area":
            if a == ["body"]:  # total surface of a polyhedron
                return g.canon(sum((g.polygon_area([self.pts[p] for p in f]) for f in self.faces), sp.Integer(0)))
            if len(a) == 1 and self.is_plane(a[0]):
                return g.polygon_area(self.plane(a[0]).pts)
            if len(a) >= 3:
                return g.polygon_area(self.plane(Call(fn="face", args=a)).pts)
            raise bad
        if fn == "volume":
            if len(a) == 1 and a[0] == "body":
                return g.solid_volume([[self.pts[p] for p in f] for f in self.faces])
            if len(a) == 4:
                return g.tetra_volume(*(self.point(t) for t in a))
            raise bad
        if len(a) != 1:  # cos / sin / tan of an angle
            raise bad
        return g.canon(FUNCS[fn](self.angle_value(a[0])))

    def arc(self, a: list, c: Call) -> sp.Expr:
        """``arc(A, B)``: the shorter arc between two points of one rim of a round solid (the half circle when they are
        opposite). Only points the solid line puts on a rim (``rim=`` / ``rim2=``)."""
        rims = self.round.rims if self.round is not None else {}
        if len(a) != 2 or not all(isinstance(t, str) and t in rims for t in a):
            raise KernelError(f"arc(A, B) takes two points on a rim of a cylinder, cone or frustum: {rd.show_term(c)}")
        (r1, t1), (r2, t2) = rims[a[0]], rims[a[1]]
        if r1 != r2:
            raise KernelError(f"{rd.show_term(c)}: {a[0]} and {a[1]} are not on the same circle")
        d = sp.Mod(t1 - t2, 2 * sp.pi)
        d = g.canon(d if float(d) <= float(sp.pi) else 2 * sp.pi - d)
        return g.canon((self.round.r if r1 == 0 else self.round.r2) * d)

    def _distinct(self, c: Call, *pairs) -> None:
        for p, q in pairs:
            if g.zero_vec3(p - q, self.samples) is True:
                raise KernelError(f"{rd.show_term(c)}: two of the points coincide")

    # ------------------------------------------------------------ relations (three-valued)

    def value_of(self, t) -> sp.Expr:
        """One side of ``eq``: a segment (its length), a measure, an ask name or a scalar expression."""
        if isinstance(t, Call):
            trig_of_number = t.fn in ("cos", "sin", "tan") and len(t.args) == 1 and \
                isinstance(t.args[0], str) and t.args[0] not in self.values
            if t.fn in KIND and not trig_of_number:
                return self.measure(t)[1]
            return self.scalar(rd.show_term(t))  # a parser may hand over sqrt(2) as a Call
        if t in self.values:
            return self.values[t][1]
        if self.is_line(t) and all(p in self.pts for p in rd.split_points(t)):
            return g.norm(self.line(t)[0] - self.line(t)[1])
        return self.scalar(t)

    def equal3(self, a: sp.Expr, b: sp.Expr) -> bool | None:
        """Three-valued a == b. Two inverse-trig forms of one angle (acos(…) vs atan(…)) often defeat
        simplification; if they agree numerically on every sample and their cosines are identical,
        they are equal."""
        v = g.zero3(a - b, self.samples)
        if v is None and not g.is_fast() and (a - b).has(sp.acos, sp.asin, sp.atan):
            if g.zero3(sp.cos(a) - sp.cos(b), self.samples) is True:
                return True
        return v

    def relation(self, c: Call) -> bool | None:
        fn, a, z = REL_ALIASES.get(c.fn, c.fn), c.args, self.samples
        bad = KernelError(f"wrong arguments: {rd.show_term(c)}")
        if fn == "rt":  # right angle at the middle point
            if len(a) != 3:
                raise bad
            x, v, y = (self.point(t) for t in a)
            self._distinct(c, (x, v), (y, v))
            return g.zero3(g.dot(x - v, y - v), z)
        if fn == "ang":  # an angle mark only needs a proper angle
            if len(a) != 3:
                raise bad
            x, v, y = (self.point(t) for t in a)
            return g.and3(g.not3(g.zero_vec3(x - v, z)), g.not3(g.zero_vec3(y - v, z)))
        if fn == "eq":
            if len(a) != 2:
                raise bad
            return self.equal3(self.value_of(a[0]), self.value_of(a[1]))
        if fn in ("coplanar", "collinear"):
            ps = []
            for t in a:
                ps += [self.point(p) for p in rd.split_points(t)] if self.is_line(t) else [self.point(t)]
            if fn == "collinear":
                if len(ps) < 3:
                    raise bad
                return g.all3(g.zero_vec3(g.cross(p - ps[0], ps[1] - ps[0]), z) for p in ps[2:])
            if len(ps) < 4:
                raise bad
            base = next(((i, j) for i in range(1, len(ps)) for j in range(i + 1, len(ps))
                         if g.zero_vec3(g.cross(ps[i] - ps[0], ps[j] - ps[0]), z) is not True), None)
            if base is None:
                return True  # all collinear
            n = g.cross(ps[base[0]] - ps[0], ps[base[1]] - ps[0])
            return g.all3(g.zero3(g.dot(p - ps[0], n), z) for p in ps[1:])
        if fn not in ("perp", "parallel") or len(a) != 2:
            raise KernelError(f"unknown relation: {rd.show_term(c)}")
        planes = [self.plane(t) if self.is_plane(t) else None for t in a]
        lines = [None if pl else self.line(t) for t, pl in zip(a, planes)]
        if planes[0] and not planes[1]:  # put the line first
            planes.reverse(), lines.reverse()
        if not planes[1]:  # line, line
            (p, q), (r, s) = lines
            if fn == "perp":
                return g.zero3(g.dot(q - p, s - r), z)
            same = g.zero_vec3(g.cross(r - p, q - p), z)
            return g.and3(g.zero_vec3(g.cross(q - p, s - r), z), g.not3(same))
        if not planes[0]:  # line, plane
            (p, q), pl = lines[0], planes[1]
            if fn == "perp":
                return g.zero_vec3(g.cross(q - p, pl.n), z)
            inside = g.zero3(g.dot(p - pl.p0, pl.n), z)
            return g.and3(g.zero3(g.dot(q - p, pl.n), z), g.not3(inside))
        p1, p2 = planes  # plane, plane
        if fn == "perp":
            return g.zero3(g.dot(p1.n, p2.n), z)
        same = g.zero3(g.dot(p2.p0 - p1.p0, p1.n), z)
        return g.and3(g.zero_vec3(g.cross(p1.n, p2.n), z), g.not3(same))

    # ------------------------------------------------------------ readings

    def operand_reading(self, t) -> tuple[str, str, str]:
        """(spoken, board prefix, tex) of one side of ``eq``; scalar sides are read by value."""
        if isinstance(t, str) and t in self.ask_src and self.ask_src[t].fn in ("len", "ang"):
            return rd.operand(self.ask_src[t])
        scalar_call = isinstance(t, Call) and t.fn not in ("len", "ang", "plane", "face")
        if scalar_call or (isinstance(t, str) and (t in self.values or not self.is_line(t))):
            v = self.value_of(t)
            return self.say(v), "", rd.latex(v)
        return rd.operand(t)

    def number(self, v: sp.Expr) -> float:
        return round(float(sp.N(v.subs(self.instance), 20)), 9)

    def say(self, v: sp.Expr) -> str:
        try:
            return rd.spoken(v)
        except rd.ReaderError:
            return rd.approx_spoken(self.number(v))


# ---------------------------------------------------------------- round solids (2026-12)


def _round_segs(b: Round) -> dict[str, tuple[str, str]]:
    """The segments of a round solid a lesson may show without a ``seg`` line: the axis (the height), each generatrix
    through a named rim point (apex to a base point; a base point to the top point at the same angle) and each
    radius from a centre to a named point of its rim."""
    out: dict[str, tuple[str, str]] = {b.bottom + b.top: (b.bottom, b.top)}
    for p, (rim, t) in b.rims.items():
        if rim == 0:
            out[b.bottom + p] = (b.bottom, p)
            if b.kind == "cone":
                out[b.top + p] = (b.top, p)
        elif b.kind != "cone":
            out[b.top + p] = (b.top, p)
        if rim == 0:
            for q, (rim2, t2) in b.rims.items():
                if rim2 == 1 and sp.simplify(sp.Mod(t - t2, 2 * sp.pi)) == 0:
                    out[p + q] = (p, q)
    return out


# ---------------------------------------------------------------- params


def _declare_params(st: Solved) -> None:
    for i, p in enumerate(st.scene.params):
        if not IDENT.fullmatch(p.name) or p.name in CONSTS or p.name in FUNCS:
            raise KernelError(f"bad param name '{p.name}'", p.line)
        if p.name in st.syms:
            raise KernelError(f"param {p.name} is declared twice", p.line)
        lo = hi = None
        strict_lo = True
        cond = (p.cond or "").strip()
        bounds = _BOUND.findall(cond)
        if cond and not bounds:
            raise KernelError(f"cannot read the condition on {p.name}: '{cond}' (use e.g. > 0)", p.line)
        for op, text in bounds:
            v = parse_scalar(text, None, p.line)
            if not v.is_real or v.free_symbols:
                raise KernelError(f"param bound must be a constant: '{text}'", p.line)
            if op in (">", ">="):
                lo, strict_lo = v, op == ">"
            else:
                hi = v
        if lo is not None and hi is not None and not lo < hi:
            raise KernelError(f"param {p.name}: empty range", p.line)
        assume: dict[str, bool] = {"real": True}
        if lo is not None and lo >= 0:
            assume["positive" if (lo > 0 or strict_lo) else "nonnegative"] = True
        if hi is not None and hi <= 0:
            assume["negative"] = True
        sym = sp.Symbol(p.name, **assume)
        st.syms[p.name] = sym
        k = 1 + sp.Rational(i, 5)  # different params get different sample values
        if lo is not None and hi is not None:
            picks = [lo + (hi - lo) * f for f in (sp.Rational(1, 2), *_SAMPLE_FRACS)]
        elif lo is not None:
            picks = [lo + 2, *(lo + o * k for o in _SAMPLE_OFFSETS)]
        elif hi is not None:
            picks = [hi - 2, *(hi - o * k for o in _SAMPLE_OFFSETS)]
        else:
            picks = [sp.Integer(2), *(o * k for o in _SAMPLE_OFFSETS)]
        st.instance[sym] = picks[0]
        for j, v in enumerate(picks[1:]):
            if len(st.samples) <= j:
                st.samples.append({})
            st.samples[j][sym] = v


# ---------------------------------------------------------------- kernel


def _route(scene: AnyScene | dict):
    """``(module, validated scene)`` for the figure kinds solved outside this file, else None.
    The modules are imported on first use, so a solid-only caller never loads them."""
    kind = scene.get("kind") if isinstance(scene, dict) else getattr(scene, "kind", None)
    if kind == "plot2d":
        from . import func

        return func, scene if isinstance(scene, PlotScene) else PlotScene.model_validate(scene)
    if kind == "chem":
        from . import chem

        return chem, scene if isinstance(scene, ChemScene) else ChemScene.model_validate(scene)
    if kind == "pedigree":
        from . import bio

        return bio, scene if isinstance(scene, PedScene) else PedScene.model_validate(scene)
    if kind == "mol3d":
        from . import mol

        return mol, scene if isinstance(scene, MolScene) else MolScene.model_validate(scene)
    if kind == "calc":
        from . import calc

        return calc, scene if isinstance(scene, CalcScene) else CalcScene.model_validate(scene)
    if kind == "line1d":
        from . import line1d

        return line1d, scene if isinstance(scene, LineScene) else LineScene.model_validate(scene)
    if kind == "diagram":
        from . import diagram

        return diagram, scene if isinstance(scene, DiagramScene) else DiagramScene.model_validate(scene)
    if kind == "plane2d":  # v0.8 (WP8-0 dispatch; kernel/plane.py is WP8-C's)
        from . import plane

        return plane, scene if isinstance(scene, PlaneScene) else PlaneScene.model_validate(scene)
    return None


class Kernel:
    """Implements ``contracts.KernelPort``. Thread-safe for independent calls; results are cached
    by scene content, so ``holds`` after ``evaluate`` on the same scene costs one relation test."""

    def __init__(self, op_timeout_s: float | None = 2.0, cache_size: int = 16):
        self.op_timeout_s = op_timeout_s
        self._cache: dict[str, tuple[Solved, KernelResult]] = {}
        self._cache_size = cache_size

    # -- public API

    def evaluate(self, scene: AnyScene | dict) -> KernelResult:
        """Solve one fig block of any kind. Raises ``KernelError`` (with ``.line``) on bad input.

        ``solid3d`` is solved here; ``plot2d`` goes to ``kernel.func`` and ``chem`` to
        ``kernel.chem`` (v0.2, docs/V02-ARCH.md §2), ``pedigree`` to ``kernel.bio`` and ``mol3d``
        to ``kernel.mol`` (v0.3, docs/V03-ARCH.md §4), ``calc`` to ``kernel.calc``, ``line1d`` to
        ``kernel.line1d`` and ``diagram`` to ``kernel.diagram`` (v0.5, docs/V05-ARCH.md §2.3), and ``plane2d``
        to ``kernel.plane`` (v0.8, docs/handoff/V08-0.md §5), which share nothing with the solid pipeline but the
        result type."""
        other = _route(scene)
        if other is not None:
            module, scene = other
            return module.evaluate(scene, self.op_timeout_s)
        return self._solve(scene)[1].model_copy(deep=True)

    def holds(self, scene: AnyScene | dict, rel: Call | dict) -> bool | None:
        """Three-valued test of a relation in the solved scene: ``perp``, ``parallel`` (``par``),
        ``coplanar``, ``collinear``, ``eq`` (``equal``), plus the mark forms ``rt(X,V,Y)`` (right
        angle at V) and ``ang(X,V,Y)`` (a proper angle). True / False / None = unknown.
        For the other kinds the relation vocabulary is that kind's (see ``_route`` and the modules)."""
        rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
        other = _route(scene)
        if other is not None:
            module, scene = other
            return module.holds(scene, rel, self.op_timeout_s)
        st = self._solve(scene)[0]
        return self._guarded(st, f"holds {rd.show_term(rel)}", None, lambda: st.relation(rel), warn=False)

    def solved(self, scene: Scene | dict) -> Solved:
        """Exact internal state (points as SymPy matrices), for debugging and tests."""
        return self._solve(scene)[0]

    # -- v0.5 (docs/V05-ARCH.md §2.3, §2.4)

    def vet(self, basis: VetBasis | dict, claims: list[Claim] | list[dict], budget_ms: int) -> list[VetVerdict]:
        """``contracts.VetPort``: judge the claims of a lesson against its basis (§2.4). A thin shell over
        ``kernel.vet.run`` (WP5-C) that keeps the port's promises whatever happens inside: exactly one
        verdict per claim, in order; a claim the vet layer did not answer (or a vet layer that is missing
        or fails) is ``open`` / ``timeout``, never ``bad``."""
        basis = basis if isinstance(basis, VetBasis) else VetBasis.model_validate(basis)
        claims = [c if isinstance(c, Claim) else Claim.model_validate(c) for c in claims]
        got: list = []
        try:
            from .vet import run  # WP5-C; imported on first use like the other kinds
        except ImportError:
            run = None
        if run is not None:
            try:
                got = list(run(basis, claims, budget_ms))
            except Exception:  # noqa: BLE001 - a broken vet layer must not let anything through as checked
                got = []
        by_id = {}
        for v in got:
            v = v if isinstance(v, VetVerdict) else VetVerdict.model_validate(v)
            by_id.setdefault(v.claim, v)
        return [by_id.get(c.id) or VetVerdict(claim=c.id, state="open", why="timeout") for c in claims]

    def same_answer(self, scene_a: CalcScene | dict, name_a: str, scene_b: CalcScene | dict, name_b: str = "goal") -> bool | None:
        """``dual@v1``: is ask ``name_a`` of one calc block the same answer as ask ``name_b`` of another?
        True / False / None (undecided; treat as differ). See ``kernel.calc.same_answer``."""
        from . import calc

        return calc.same_answer(scene_a, name_a, scene_b, name_b, self.op_timeout_s)

    def cover_keys(self, scene: PlotScene | dict, key_timeout_s: float = 0.3):
        """General tier plot2d (§2.4.2, revision 5): the real zeros and stationary points of each ``func``,
        and the figure with its window widened (up to 4× the width) so they are all inside. Returns
        ``func_plot.Cover``; ``covered`` False means some key point stays outside (the figure is open,
        why plot). The exact tier never calls this, so its figures do not change."""
        from . import func_plot

        scene = scene if isinstance(scene, PlotScene) else PlotScene.model_validate(scene)
        return func_plot.cover_keys(scene, self.evaluate(scene), key_timeout_s)

    # -- internals

    def _guarded(self, st: Solved, label: str, line: int | None, fn: Callable, warn: bool = True):
        """Run one operator under the time limit; retry once in fast mode."""
        try:
            try:
                return call_with_timeout(fn, self.op_timeout_s, label)
            except KernelTimeout:
                if warn:
                    st.warnings.append(f"{label}: exact computation timed out after {self.op_timeout_s:g}s, "
                                       "fell back to unsimplified / numeric evaluation")

                def fast():
                    g.set_fast(True)
                    return fn()

                return call_with_timeout(fast, self.op_timeout_s, label)
        except KernelTimeout as e:
            raise KernelTimeout(e.label, e.seconds, line) from None
        except KernelError as e:
            if e.line is None and line is not None:
                raise KernelError(e.msg, line) from None
            raise
        except RecursionError:
            raise KernelError(f"{label}: expression too deep", line) from None

    def _solve(self, scene: Scene | dict) -> tuple[Solved, KernelResult]:
        scene = scene if isinstance(scene, Scene) else Scene.model_validate(scene)
        key = scene.model_dump_json()
        hit = self._cache.get(key)
        if hit:
            return hit
        t0 = time.perf_counter()
        st = Solved(scene)
        run = lambda label, line, fn: self._guarded(st, label, line, fn)  # noqa: E731

        _declare_params(st)
        solid = scene.solid
        if solid.template in ROUND:
            st.pts, st.round = run("solid", solid.line, lambda: build_round(solid, lambda s: st.scalar(s, solid.line)))
            st.segs.update(_round_segs(st.round))
        else:
            st.pts, st.faces = run("solid", solid.line, lambda: build_solid(solid, lambda s: st.scalar(s, solid.line)))

        for d in scene.lets:
            if not POINT.fullmatch(d.name):
                raise KernelError(f"'{d.name}' is not a point name (one capital letter, optional digits)", d.line)
            if d.name in st.pts:
                raise KernelError(f"point {d.name} is defined twice", d.line)
            if d.expr.fn not in CONSTRUCTORS:
                raise KernelError(f"unknown constructor {d.expr.fn}()", d.line)
            st.pts[d.name] = run(f"let {d.name}", d.line, lambda d=d: st.construct(d.expr))

        for s in scene.segs:
            ends = rd.split_points(s)
            if len(ends) != 2 or "".join(ends) != s or ends[0] == ends[1]:
                raise KernelError(f"seg {s}: expected two point names", solid.line)
            for p in ends:
                if p not in st.pts:
                    raise KernelError(f"seg {s}: unknown point {p}", solid.line)
            st.segs[s] = (ends[0], ends[1])

        facts: dict[str, Fact] = {}
        for d in scene.asks:
            self._fresh_name(st, d.name, d.line)
            kind, v = run(f"ask {d.name}", d.line, lambda d=d: st.measure(d.expr))
            st.values[d.name], st.ask_src[d.name] = (kind, v), d.expr
            facts[d.name] = run(f"ask {d.name}", d.line, lambda d=d, kind=kind, v=v:
                                self._fact(st, d.name, kind, rd.show_term(d.expr), v))

        proofs: dict[str, Proof] = {}
        for d in scene.proves:
            self._fresh_name(st, d.name, d.line)
            if REL_ALIASES.get(d.expr.fn, d.expr.fn) not in RELATIONS:
                raise KernelError(f"unknown relation {d.expr.fn}()", d.line)
            verdict = run(f"prove {d.name}", d.line, lambda d=d: st.relation(d.expr))
            st.verdicts[d.name] = verdict

            def reading(d=d) -> tuple[str, str]:
                rel = Call(fn=REL_ALIASES.get(d.expr.fn, d.expr.fn), args=d.expr.args, kw=d.expr.kw)
                ops = [st.operand_reading(a) for a in rel.args] if rel.fn == "eq" else None
                try:
                    return rd.relation_reading(rel, ops)
                except rd.ReaderError as e:
                    raise KernelError(str(e)) from None

            say, board = self._guarded(st, f"prove {d.name}", d.line, reading, warn=False)
            proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), spoken=say, board=board,
                                   status={True: "proved", False: "refuted", None: "unknown"}[verdict])

        checks: dict[str, CheckResult] = {}
        for d in scene.checks:
            if d.name not in st.values:
                raise KernelError(f"check {d.name}: there is no ask named {d.name}", d.line)
            got = st.values[d.name][1]
            want = self._guarded(st, f"check {d.name}", d.line, lambda d=d: st.scalar(d.expr), warn=False)
            same = run(f"check {d.name}", d.line, lambda got=got, want=want: st.equal3(got, want))
            if same is None:
                st.warnings.append(f"check {d.name}: equality with {want} only verified numerically")
            elif same is False:
                st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
            checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same is not False)

        num = {k: tuple(round(float(sp.N(x.subs(st.instance), 20)), 6) + 0.0 for x in v) for k, v in st.pts.items()}
        rb = None
        if st.round is not None:
            b = st.round
            rb = RoundBody(kind=b.kind, bottom=b.bottom, top=b.top, r=st.number(b.r), r2=st.number(b.r2), pts=b.names)
        fig = Fig(kind="solid3d", convex=True, pts=num, faces=st.faces, segs=st.segs,
                  camera=Camera(**choose_camera(num, st.faces, st.segs)), round=rb)
        result = KernelResult(
            name=scene.name, fig=fig,
            pts_exact={k: tuple(str(x) for x in v) for k, v in st.pts.items()},
            params={k: float(st.instance[s]) for k, s in st.syms.items()},
            facts=facts, proofs=proofs, checks=checks, warnings=list(st.warnings),
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 3),
        )
        if len(self._cache) >= self._cache_size:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (st, result)
        return st, result

    @staticmethod
    def _fresh_name(st: Solved, name: str, line: int) -> None:
        if not IDENT.fullmatch(name) or name in CONSTS or name in FUNCS or name == "body":
            raise KernelError(f"bad name '{name}'", line)
        if name in st.values or name in st.verdicts or name in st.syms or name in st.pts:
            raise KernelError(f"name {name} is defined twice", line)

    @staticmethod
    def _fact(st: Solved, name: str, kind: str, src: str, v: sp.Expr) -> Fact:
        try:
            flt = st.number(v)
        except (TypeError, ValueError):
            raise KernelError(f"ask {name}: {v} is not a real number") from None
        try:
            say = rd.spoken(v)
        except rd.ReaderError:
            say = rd.approx_spoken(flt)
            st.warnings.append(f"ask {name}: no exact reading for {v}, spoken form is approximate")
        deg = rd.degree_form(v, st.number(v * 180 / sp.pi)) if kind == "angle" else None
        return Fact(name=name, kind=kind, expr=src, exact=str(v), latex=rd.latex(v), spoken=say, float=flt, deg=deg)


_default = Kernel()


def evaluate(scene: AnyScene | dict) -> KernelResult:
    """Module-level shortcut on a shared ``Kernel`` (default 2 s per operator)."""
    return _default.evaluate(scene)


def holds(scene: AnyScene | dict, rel: Call | dict) -> bool | None:
    return _default.holds(scene, rel)
