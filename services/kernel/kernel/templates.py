"""Solid templates: ``solid pyramid|prism|cube|cuboid …`` -> exact vertices and outward faces.

Coordinate convention (docs/handoff/WP0.md §6): the first base point is the origin, the second
lies on +x, the base is in z = 0 and counter-clockwise seen from above, the solid is in z > 0.

    square(A,B,C,D; side=s)            A(0,0,0) B(s,0,0) C(s,s,0) D(0,s,0)
    rect(A,B,C,D; AB=w, AD=h)          A(0,0,0) B(w,0,0) C(w,h,0) D(0,h,0)      (CD / BC also accepted)
    rtri(A,B,C; right=A, AB=p, AC=q)   right angle at ``right``; any two of the three sides
    regtri(A,B,C; side=s)              A(0,0,0) B(s,0,0) C(s/2, s*sqrt(3)/2, 0)

    pyramid apex=P base=… over=A|center height=h     apex on the vertical through a base vertex / the centroid
    bipyramid apex=E apex2=F base=… over=A|center height=h [depth=d]
                                                     two pyramids on one base (an octahedron): F at depth d
                                                     (default h) below the foot; 2n faces, no base face
    prism   base=… top=A1,B1,C1 height=h             right prism, top[i] above base[i]
    cuboid  base=rect|square(…) top=… height=h
    cube    base=square(…) top=…                     height = side
    cylinder base=circle(O; r=…) top=O1 height=h [rim=A(0),B(90)] [rim2=A1(0)]           (2026-12, ``build_round``)
    cone     base=circle(O; r=…) apex=P height=h|slant=l [rim=…]
    frustum  base=circle(O; r=…) top=circle(O1; r=…) height=h|slant=l [rim=…] [rim2=…]
                                                     solids of revolution about the z axis: no faces; the points
                                                     on the rims are given by their angle in degrees

Faces are counter-clockwise seen from outside: bottom ``[v0, vn-1, …, v1]``, pyramid sides
``[apex, vi, vi+1]``, prism top ``[t0, t1, …]`` and sides ``[vi, vi+1, ti+1, ti]``.
"""

from __future__ import annotations

from typing import Callable

import sympy as sp

from contracts import Call, SolidSpec

from .errors import KernelError
from .geom import Vec, canon, canon_vec, vec
from .reader_zh import POINT

Scalar = Callable[[str], sp.Expr]
BASES = {"square": 4, "rect": 4, "rtri": 3, "regtri": 3}
CENTER = ("center", "centre", "centroid")


def _positive(name: str, v: sp.Expr, line: int) -> sp.Expr:
    if v.is_positive is False or v.is_real is False:
        raise KernelError(f"{name} must be positive, got {v}", line)
    return v


def _triangle(ab: sp.Expr, ac: sp.Expr, bc: sp.Expr) -> list[Vec]:
    """A at the origin, B on +x, C in y > 0, from the three side lengths."""
    x = canon((ab**2 + ac**2 - bc**2) / (2 * ab))
    y = canon(sp.sqrt(ac**2 - x**2))
    return [vec(0, 0, 0), vec(ab, 0, 0), vec(x, y, 0)]


def build_base(base: Call, scalar: Scalar, line: int) -> tuple[list[str], list[Vec]]:
    if not isinstance(base, Call) or base.fn not in BASES:
        raise KernelError(f"base must be one of {', '.join(BASES)}(…)", line)
    names = list(base.args)
    if len(names) != BASES[base.fn] or not all(isinstance(n, str) and POINT.fullmatch(n) for n in names):
        raise KernelError(f"{base.fn}() needs {BASES[base.fn]} point names", line)
    if len(set(names)) != len(names):
        raise KernelError(f"{base.fn}(): repeated point name", line)
    kw = dict(base.kw)

    def take(key: str) -> sp.Expr:
        if key not in kw:
            raise KernelError(f"{base.fn}() needs {key}=…", line)
        return _positive(key, scalar(kw.pop(key)), line)

    def sides() -> dict[frozenset, sp.Expr]:
        out = {}
        for k in list(kw):
            pts = POINT.findall(k)
            if "".join(pts) != k or len(pts) != 2 or not set(pts) <= set(names) or pts[0] == pts[1]:
                raise KernelError(f"{base.fn}(): unknown key '{k}'", line)
            out[frozenset(pts)] = _positive(k, scalar(kw.pop(k)), line)
        return out

    if base.fn == "square":
        s = take("side")
        pts = [vec(0, 0, 0), vec(s, 0, 0), vec(s, s, 0), vec(0, s, 0)]
    elif base.fn == "regtri":
        s = take("side")
        pts = [vec(0, 0, 0), vec(s, 0, 0), vec(s / 2, s * sp.sqrt(3) / 2, 0)]
    elif base.fn == "rect":
        a, b, c, d = names
        given = sides()
        w = given.get(frozenset((a, b)), given.get(frozenset((c, d))))
        h = given.get(frozenset((a, d)), given.get(frozenset((b, c))))
        if w is None or h is None:
            raise KernelError(f"rect() needs two adjacent sides, e.g. {a}{b}=…, {a}{d}=…", line)
        pts = [vec(0, 0, 0), vec(w, 0, 0), vec(w, h, 0), vec(0, h, 0)]
    else:  # rtri
        r = kw.pop("right", None)
        if r not in names:
            raise KernelError("rtri() needs right=<the right-angle vertex>", line)
        given = sides()
        p, q = (n for n in names if n != r)
        leg1, leg2, hyp = given.get(frozenset((r, p))), given.get(frozenset((r, q))), given.get(frozenset((p, q)))
        if leg1 is not None and leg2 is not None:
            hyp = sp.sqrt(leg1**2 + leg2**2)
        elif hyp is not None and (leg1 is not None or leg2 is not None):
            known = leg1 if leg1 is not None else leg2
            other = sp.sqrt(hyp**2 - known**2)
            if (hyp - known).is_positive is False:
                raise KernelError("rtri(): the hypotenuse must be longer than the leg", line)
            leg1, leg2 = (known, other) if leg1 is not None else (other, known)
        else:
            raise KernelError("rtri() needs two side lengths", line)
        length = {frozenset((r, p)): leg1, frozenset((r, q)): leg2, frozenset((p, q)): hyp}
        a, b, c = names
        pts = _triangle(length[frozenset((a, b))], length[frozenset((a, c))], length[frozenset((b, c))])
    if kw:
        raise KernelError(f"{base.fn}(): unknown key '{next(iter(kw))}'", line)
    return names, [canon_vec(p) for p in pts]


def build_solid(spec: SolidSpec, scalar: Scalar) -> tuple[dict[str, Vec], list[list[str]]]:
    """Returns (points in declaration order, faces with outward orientation)."""
    line, args = spec.line, dict(spec.args)
    if "base" not in args:
        raise KernelError(f"solid {spec.template} needs base=…", line)
    names, base = build_base(args.pop("base"), scalar, line)
    n = len(names)
    pts = dict(zip(names, base))
    faces = [[names[0]] + names[:0:-1]]

    def height() -> sp.Expr:
        h = args.pop("height", None)
        if not isinstance(h, str):
            raise KernelError(f"solid {spec.template} needs height=…", line)
        return _positive("height", scalar(h), line)

    def new_point(name) -> str:
        if not (isinstance(name, str) and POINT.fullmatch(name)):
            raise KernelError(f"'{name}' is not a point name", line)
        if name in pts:
            raise KernelError(f"point {name} is defined twice", line)
        return name

    if spec.template in ("pyramid", "bipyramid"):
        apex = new_point(args.pop("apex", None))
        over = args.pop("over", None)
        if isinstance(over, str) and over in CENTER:
            foot = canon_vec(sum(base, sp.zeros(3, 1)) / n)
        elif isinstance(over, str) and over in pts:
            foot = pts[over]
        else:
            raise KernelError("pyramid needs over=<base vertex> or over=center", line)
        h = height()
        pts[apex] = canon_vec(foot + vec(0, 0, h))
        faces += [[apex, names[i], names[(i + 1) % n]] for i in range(n)]
        if spec.template == "bipyramid":
            low = new_point(args.pop("apex2", None))
            d = args.pop("depth", None)
            depth = _positive("depth", scalar(d), line) if isinstance(d, str) else h
            pts[low] = canon_vec(foot - vec(0, 0, depth))
            faces = faces[1:]  # the shared base is inside the solid
            faces += [[low, names[(i + 1) % n], names[i]] for i in range(n)]
    else:
        kind = spec.args["base"].fn
        if spec.template == "cube" and kind != "square":
            raise KernelError("cube needs base=square(…)", line)
        if spec.template == "cuboid" and kind not in ("rect", "square"):
            raise KernelError("cuboid needs base=rect(…) or square(…)", line)
        top = args.pop("top", None)
        if not isinstance(top, list) or len(top) != n:
            raise KernelError(f"solid {spec.template} needs top=<{n} point names>", line)
        if spec.template == "cube":
            h = canon(base[1][0])
            if "height" in args and sp.simplify(height() - h) != 0:
                raise KernelError("cube: height must equal the side", line)
        else:
            h = height()
        for b, t in zip(names, top):
            pts[new_point(t)] = canon_vec(pts[b] + vec(0, 0, h))
        faces.append(list(top))
        faces += [[names[i], names[(i + 1) % n], top[(i + 1) % n], top[i]] for i in range(n)]
    if args:
        raise KernelError(f"solid {spec.template}: unknown argument '{next(iter(args))}'", line)
    return pts, faces


# ---------------------------------------------------------------- solids of revolution (2026-12)

ROUND = ("cylinder", "cone", "frustum")


class Round:
    """The exact data of a cylinder / cone / frustum: the axis is the z axis, the base circle (centre ``bottom``,
    radius ``r``) lies in z = 0 and the top circle (centre ``top``, radius ``r2``) in z = h; a cone has its apex at
    ``top`` and ``r2`` = 0. ``rims`` maps each point the solid line puts on a rim to (rim, angle): rim 0 is the base
    circle, 1 the top circle; the angle is exact, in radians, counter-clockwise seen from above from +x."""

    def __init__(self, kind: str, bottom: str, top: str, r: sp.Expr, r2: sp.Expr, h: sp.Expr):
        self.kind, self.bottom, self.top, self.r, self.r2, self.h = kind, bottom, top, r, r2, h
        self.rims: dict[str, tuple[int, sp.Expr]] = {}

    @property
    def slant(self) -> sp.Expr:
        return canon(sp.sqrt(self.h**2 + (self.r - self.r2) ** 2))

    def lateral(self) -> sp.Expr:
        return canon(sp.pi * (self.r + self.r2) * self.slant)

    def area(self) -> sp.Expr:
        return canon(self.lateral() + sp.pi * self.r**2 + sp.pi * self.r2**2)

    def volume(self) -> sp.Expr:
        return canon(sp.pi * self.h * (self.r**2 + self.r * self.r2 + self.r2**2) / 3)

    @property
    def names(self) -> list[str]:
        return [self.bottom, self.top, *self.rims]


def build_round(spec: SolidSpec, scalar: Scalar) -> tuple[dict[str, Vec], Round]:
    """``cylinder base=circle(O; r=…) top=O1 height=h [rim=A(0),B(90)] [rim2=A1(0)]``,
    ``cone base=circle(O; r=…) apex=P height=h|slant=l [rim=…]``,
    ``frustum base=circle(O; r=…) top=circle(O1; r=…) height=h|slant=l [rim=…] [rim2=…]``.
    Returns (points in declaration order: centres / apex first, then the rim points) and the ``Round``."""
    line, args, kind = spec.line, dict(spec.args), spec.template
    pts: dict[str, Vec] = {}

    def new_point(name) -> str:
        if not (isinstance(name, str) and POINT.fullmatch(name) and "'" not in name):
            raise KernelError(f"'{name}' is not a point name", line)
        if name in pts:
            raise KernelError(f"point {name} is defined twice", line)
        return name

    def circle(c, key: str) -> tuple[str, sp.Expr]:
        if not isinstance(c, Call) or c.fn != "circle" or len(c.args) != 1 or set(c.kw) != {"r"}:
            raise KernelError(f"solid {kind} needs {key}=circle(<centre>; r=<radius>)", line)
        return new_point(c.args[0]), _positive("r", scalar(c.kw["r"]), line)

    bottom, r = circle(args.pop("base", None), "base")
    pts[bottom] = vec(0, 0, 0)
    if kind == "cylinder":
        top, r2 = new_point(args.pop("top", None)), r
    elif kind == "cone":
        top, r2 = new_point(args.pop("apex", None)), sp.Integer(0)
    else:
        top, r2 = circle(args.pop("top", None), "top")
        if sp.simplify(r2 - r) == 0:
            raise KernelError("frustum: the two radii are equal (that is a cylinder)", line)
    h_text, l_text = args.pop("height", None), args.pop("slant", None)
    if kind == "cylinder" and l_text is not None:
        raise KernelError("cylinder: give height=…, its generatrix is the height", line)
    if (h_text is None) == (l_text is None) or not isinstance(h_text or l_text, str):
        raise KernelError(f"solid {kind} needs height=… or slant=… (one of them)", line)
    if h_text is not None:
        h = _positive("height", scalar(h_text), line)
    else:
        l = _positive("slant", scalar(l_text), line)
        h2 = canon(l**2 - (r - r2) ** 2)
        if h2.is_positive is False or h2 == 0:
            raise KernelError(f"{kind}: the slant height must be longer than {'r' if kind == 'cone' else '|r - r2|'}", line)
        h = canon(sp.sqrt(h2))
    pts[top] = vec(0, 0, h)
    body = Round(kind, bottom, top, r, r2, h)
    for key, rim in (("rim", 0), ("rim2", 1)):
        items = args.pop(key, None)
        if items is None:
            continue
        if rim == 1 and kind == "cone":
            raise KernelError("cone: there is no top circle (rim2), the apex is apex=…", line)
        for it in items if isinstance(items, list) else [items]:
            if not isinstance(it, Call) or len(it.args) != 1 or it.kw or not isinstance(it.args[0], str):
                raise KernelError(f"{key}= lists points with their angle in degrees, e.g. {key}=A(0),B(180)", line)
            name = new_point(it.fn)
            deg = scalar(it.args[0])
            if deg.free_symbols:
                raise KernelError(f"{key}: the angle of {name} must be a number of degrees", line)
            theta = canon(deg * sp.pi / 180)
            rr, z = (r, 0) if rim == 0 else (r2, h)
            pts[name] = canon_vec(vec(rr * sp.cos(theta), rr * sp.sin(theta), z))
            body.rims[name] = (rim, theta)
    if args:
        raise KernelError(f"solid {kind}: unknown argument '{next(iter(args))}'", line)
    return pts, body
