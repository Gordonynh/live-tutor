"""Exact vector geometry on SymPy 3x1 matrices: canonical forms, three-valued zero test,
constructors and measures. No names, no parsing; ``engine`` maps script terms onto these."""

from __future__ import annotations

import threading
from typing import Iterable, Sequence

import sympy as sp
from sympy import Matrix

Vec = Matrix
NUM_TOL = 1e-9

# Per-thread "fast" mode, switched on when an operator is retried after a timeout: ``canon`` stops
# simplifying and ``zero3`` only refutes numerically. Each operator runs in its own worker thread
# (see ``guard``), so the flag never leaks between operators or concurrent requests.
_mode = threading.local()


def set_fast(on: bool = True) -> None:
    _mode.fast = on


def is_fast() -> bool:
    return getattr(_mode, "fast", False)


def vec(x, y, z) -> Vec:
    return Matrix([sp.sympify(x), sp.sympify(y), sp.sympify(z)])


def canon(e) -> sp.Expr:
    """Canonical exact form: simplified, denominators rationalised (``2*sqrt(6)/3``)."""
    e = sp.sympify(e)
    if e.is_Rational or e.is_Symbol or is_fast():
        return e
    if not e.free_symbols and not e.has(sp.Function):
        r = sp.radsimp(sp.sqrtdenest(e))
        if r.is_Rational or _tidy(r):
            return r
    out = sp.radsimp(sp.simplify(e))
    return out


def _tidy(e: sp.Expr) -> bool:
    """Already of the form  rational * sqrt(integer)  (the common case: skip sp.simplify)."""
    c, rest = e.as_coeff_Mul()
    return c.is_Rational and rest.is_Pow and rest.exp == sp.Rational(1, 2) and rest.base.is_Integer


def canon_vec(v: Vec) -> Vec:
    return Matrix([canon(x) for x in v])


def dot(u: Vec, v: Vec) -> sp.Expr:
    return sp.expand(u.dot(v))


def cross(u: Vec, v: Vec) -> Vec:
    return u.cross(v).applyfunc(sp.expand)


def norm2(u: Vec) -> sp.Expr:
    return dot(u, u)


def norm(u: Vec) -> sp.Expr:
    return canon(sp.sqrt(norm2(u)))


# ---------------------------------------------------------------- three-valued zero test


def zero3(e, samples: Sequence[dict] = ()) -> bool | None:
    """Is ``e`` identically zero?  True = proved, False = refuted, None = undecided.

    Constants: SymPy's exact test, backed by high-precision evaluation for refutation.
    With parameters: symbolic simplification proves; a numeric instance that is clearly non-zero
    refutes (the claim does not hold for general parameter values); otherwise undecided.
    """
    e = sp.sympify(e)
    if e.is_zero:
        return True
    if e.is_zero is False:
        return False
    e = sp.expand(e)
    if e == 0:
        return True
    if is_fast():
        return numeric_zero(e, samples)
    if not e.free_symbols:
        if e.is_Rational:
            return False
        verdict = e.equals(0)
        if verdict is not None:
            return bool(verdict)
        return False if abs(sp.N(e, 60)) > sp.Float(10) ** -40 else None
    if sp.simplify(e) == 0:
        return True
    return numeric_zero(e, samples)


def numeric_zero(e, samples: Sequence[dict]) -> bool | None:
    """Refute numerically on parameter instances; never proves (returns False or None)."""
    e = sp.sympify(e)
    for inst in samples or ({},):
        try:
            v = complex(sp.N(e.subs(inst), 30))
        except (TypeError, ValueError):
            return None
        if abs(v) > NUM_TOL:
            return False
    return None


def all3(verdicts: Iterable[bool | None]) -> bool | None:
    """Conjunction: any False -> False, all True -> True, else None."""
    out: bool | None = True
    for v in verdicts:
        if v is False:
            return False
        if v is None:
            out = None
    return out


def not3(v: bool | None) -> bool | None:
    return None if v is None else not v


def and3(a: bool | None, b: bool | None) -> bool | None:
    return all3((a, b))


def zero_vec3(v: Vec, samples: Sequence[dict] = ()) -> bool | None:
    return all3(zero3(x, samples) for x in v)


# ---------------------------------------------------------------- constructors


def midpoint(a: Vec, b: Vec) -> Vec:
    return canon_vec((a + b) / 2)


def divide(a: Vec, b: Vec, t: sp.Expr) -> Vec:
    """The point X on line AB with AX = t * AB."""
    return canon_vec(a + (b - a) * t)


def foot_on_line(x: Vec, a: Vec, b: Vec) -> Vec:
    d = b - a
    return canon_vec(a + d * (dot(x - a, d) / norm2(d)))


def foot_on_plane(x: Vec, p0: Vec, n: Vec) -> Vec:
    return canon_vec(x - n * (dot(x - p0, n) / norm2(n)))


def line_line_param(a: Vec, b: Vec, c: Vec, d: Vec) -> sp.Expr | None:
    """t with  a + t*(b-a)  on line CD, for coplanar non-parallel lines; None if parallel."""
    u, v, w = b - a, d - c, c - a
    n = cross(u, v)
    n2 = norm2(n)
    if zero3(n2) is True:
        return None
    return dot(cross(w, v), n) / n2


def line_plane_point(a: Vec, b: Vec, p0: Vec, n: Vec) -> Vec | None:
    d = b - a
    den = dot(d, n)
    if zero3(den) is True:
        return None
    return canon_vec(a + d * (dot(p0 - a, n) / den))


# ---------------------------------------------------------------- measures (exact, radians)


def angle_between(u: Vec, v: Vec) -> sp.Expr:
    """Angle between two vectors, in [0, pi]."""
    return sp.acos(canon(dot(u, v) / sp.sqrt(norm2(u) * norm2(v))))


def dihedral(p: Vec, a: Vec, b: Vec, q: Vec) -> sp.Expr:
    """Dihedral angle P-AB-Q by the half-plane method: the angle between the perpendiculars
    dropped from P and Q onto the edge AB. In [0, pi], so obtuse angles come out obtuse."""
    u = p - foot_on_line(p, a, b)
    v = q - foot_on_line(q, a, b)
    return angle_between(u, v)


def line_plane_angle(d: Vec, n: Vec) -> sp.Expr:
    """Angle between a line (direction d) and a plane (normal n), in [0, pi/2]."""
    return sp.asin(canon(sp.Abs(dot(d, n)) / sp.sqrt(norm2(d) * norm2(n))))


def line_line_angle(u: Vec, v: Vec) -> sp.Expr:
    """Angle between two lines (possibly skew), in [0, pi/2]."""
    return sp.acos(canon(sp.Abs(dot(u, v)) / sp.sqrt(norm2(u) * norm2(v))))


def dist_point_plane(x: Vec, p0: Vec, n: Vec) -> sp.Expr:
    return canon(sp.Abs(dot(x - p0, n)) / sp.sqrt(norm2(n)))


def dist_point_line(x: Vec, a: Vec, b: Vec) -> sp.Expr:
    d = b - a
    return canon(sp.sqrt(norm2(cross(x - a, d)) / norm2(d)))


def dist_line_line(a: Vec, b: Vec, c: Vec, d: Vec) -> sp.Expr:
    """Distance between lines AB and CD (common perpendicular for skew lines)."""
    n = cross(b - a, d - c)
    if zero_vec3(n) is True:
        return dist_point_line(c, a, b)
    return canon(sp.Abs(dot(c - a, n)) / sp.sqrt(norm2(n)))


def polygon_area(pts: Sequence[Vec]) -> sp.Expr:
    """Area of a planar polygon given in order (norm of the vector area)."""
    s = sp.zeros(3, 1)
    for i in range(1, len(pts) - 1):
        s += cross(pts[i] - pts[0], pts[i + 1] - pts[0])
    return canon(sp.sqrt(norm2(s)) / 2)


def solid_volume(faces: Sequence[Sequence[Vec]]) -> sp.Expr:
    """Volume of a closed polyhedron whose faces are counter-clockwise seen from outside."""
    v = sp.Integer(0)
    for f in faces:
        for i in range(1, len(f) - 1):
            v += dot(f[0], cross(f[i], f[i + 1]))
    return canon(sp.Abs(v) / 6)


def tetra_volume(a: Vec, b: Vec, c: Vec, d: Vec) -> sp.Expr:
    return canon(sp.Abs(dot(b - a, cross(c - a, d - a))) / 6)
