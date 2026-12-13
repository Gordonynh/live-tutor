"""Unfolded nets of a solid (2026-12, 展开图): the chain of faces behind ``net F EBC ECD`` (a ``plane2d`` statement)
and the solid3d entity ``F.net(EBC,ECD)`` (the faces flattening in the 3D view).

Pure combinatorics on the solid's face list; no coordinates. The kernel lays the net out (``kernel/plane.py``
``unfold``) and the page animates the 3D unfolding (``board-runtime/src/net3d.ts``); both follow the same chain and the
same names, which are defined here:

* a chain is two or more faces of the solid, each sharing an edge with the face before it (two vertices that are
  neighbours on both faces), no face twice;
* the first face keeps its vertex names; every later face turns about the edge it shares with the face before it, so
  the vertices it brings are moved copies and get a prime (``D'``), or one more prime when that name is taken already
  (a strip that comes back round to its first vertex: ``A'``, then ``A''``). The two ends of the shared edge keep the
  names they have in the face before.

``board-runtime/src/net3d.ts`` (``netNames``) repeats the naming rule; ``net.test.ts`` and ``tests/test_net.py`` pin
both to the same examples.
"""

from __future__ import annotations

import math
from typing import Sequence


def _cycle(face: Sequence[str]) -> set[frozenset[str]]:
    return {frozenset((a, b)) for a, b in zip(face, list(face[1:]) + [face[0]])}


def chain(solid_faces: Sequence[Sequence[str]], runs: Sequence[Sequence[str]]) -> tuple[list[list[str]], str | None]:
    """The faces ``runs`` names, in the solid's own cyclic vertex order starting at the vertex written first, or an
    error message (Chinese, for the script author). ``solid_faces``: the kernel's ``Fig.faces``."""
    out: list[list[str]] = []
    if len(runs) < 2:
        return [], "展开图至少要两个面"
    for run in runs:
        word = "".join(run)
        face = next((list(f) for f in solid_faces if len(f) == len(run) and set(f) == set(run)), None)
        if face is None:
            faces = "、".join("".join(f) for f in solid_faces)
            return [], f"{word} 不是这个立体的面（立体的面：{faces}）"
        k = face.index(run[0])
        face = face[k:] + face[:k]
        if any(set(face) == set(f) for f in out):
            return [], f"面 {word} 写了两次"
        if out:
            shared = _cycle(out[-1]) & _cycle(face)
            if not shared:
                return [], f"面 {''.join(out[-1])} 和 {word} 没有公共棱，展开图里相邻的两个面要共一条棱"
        out.append(face)
    return out, None


def hinge(prev: Sequence[str], face: Sequence[str]) -> tuple[str, str]:
    """The edge two neighbouring faces of a chain share, its ends in the order they come in ``face``."""
    edge = next(iter(_cycle(prev) & _cycle(face)))
    a, b = [v for v in face if v in edge]
    return a, b


def names(faces: Sequence[Sequence[str]]) -> list[list[str]]:
    """The 2D names of every face of a chain (see the module doc): ``[[E,B,C],[E,C,D]]`` -> ``[[E,B,C],[E,C,D']]``."""
    out = [list(faces[0])]
    taken = set(faces[0])
    for k in range(1, len(faces)):
        prev, face = faces[k - 1], faces[k]
        before = dict(zip(prev, out[k - 1]))
        ends = hinge(prev, face)
        row = []
        for v in face:
            if v in ends:
                row.append(before[v])
                continue
            name = v + "'"
            while name in taken:
                name += "'"
            taken.add(name)
            row.append(name)
        out.append(row)
    return out


def points(faces: Sequence[Sequence[str]]) -> list[str]:
    """Every 2D name of the chain once, in the order the faces bring them."""
    return list(dict.fromkeys(p for row in names(faces) for p in row))


# ---------------------------------------------------------------- lateral nets of round solids (2026-12)
#
# ``net F side PA [laps=2]``: the lateral surface of a cylinder / cone / frustum cut open along one generatrix and
# laid flat (``kernel/plane.py`` ``unfold_round`` places it exactly). Naming, shared by the compiler (rule 1, the
# names a later statement may use) and the 3D unfolding on the page (``board-runtime/src/round3d.ts``):
#
# * every named point of the solid on the lateral surface is in the net: the points on the rims, the apex, and
#   points built on the surface (``let M = mid(P, A)``); centres and inner points are not;
# * the copy on lap k (k = 0 … laps-1) carries k primes; a point on the cut is on both edges of the net, so it also
#   has the copy at the far end (laps primes): A, A' for one lap; A, A', A'' for two; the apex of a cone is once;
# * the outline: cylinder ``[A, A', A1', A1]`` (a rectangle), cone ``[P, A, A']`` (a sector, the piece A → A' an
#   arc), frustum ``[A, A', A1', A1]`` (an annular sector, the pieces A → A' and A1' → A1 arcs).

_TOL = 1e-6


def _geo(body, pts):
    """(base centre, top centre or apex, h) of a ``contracts.RoundBody`` from the figure's numeric points."""
    o, t = pts[body.bottom], pts[body.top]
    return o, t, t[2] - o[2]


def on_side(body, pts, name: str) -> tuple[float, float] | None:
    """(angle about the axis in radians, height share 0..1) of a point on the lateral surface, else None.
    The apex of a cone is (0, 1)."""
    o, _, h = _geo(body, pts)
    p = pts[name]
    t = (p[2] - o[2]) / h
    size = max(body.r, body.r2, h, 1.0)
    if t < -_TOL or t > 1 + _TOL:
        return None
    rho = math.hypot(p[0] - o[0], p[1] - o[1])
    if abs(rho - (body.r + (body.r2 - body.r) * t)) > _TOL * size:
        return None
    if rho < _TOL * size:
        return (0.0, 1.0) if body.kind == "cone" and name == body.top else None
    return math.atan2(p[1] - o[1], p[0] - o[0]), min(1.0, max(0.0, t))


def side_cut(body, pts, run: Sequence[str]) -> tuple[list[str] | None, str | None]:
    """The cut of ``net F side PA`` in the kernel's order (cone ``[apex, base rim point]``, cylinder / frustum
    ``[base rim point, top rim point]``), or an error message (Chinese)."""
    what = {"cylinder": "圆柱", "cone": "圆锥", "frustum": "圆台"}[body.kind]
    word = "".join(run)
    if len(run) != 2 or any(p not in pts for p in run):
        missing = [p for p in run if p not in pts]
        return None, f"立体图里没有点 {'、'.join(missing)}" if missing else f"{word} 不是一条母线"
    where = {p: on_side(body, pts, p) for p in run}
    if body.kind == "cone":
        if body.top not in run:
            return None, f"{word} 不是{what}的母线：圆锥的母线从顶点 {body.top} 连到底面圆周上的点（如 {body.top}A）"
        rim = next(p for p in run if p != body.top)
        if where[rim] is None or abs(where[rim][1]) > _TOL:
            return None, f"{rim} 不在底面圆周上，{word} 不是母线"
        return [body.top, rim], None
    low = [p for p in run if where[p] is not None and abs(where[p][1]) <= _TOL]
    high = [p for p in run if where[p] is not None and abs(where[p][1] - 1) <= _TOL]
    if len(low) != 1 or len(high) != 1:
        return None, f"{word} 不是{what}的母线：母线连接底面圆周上的点和上底面圆周上同一方向的点（如 AA1）"
    d = (where[low[0]][0] - where[high[0]][0]) % (2 * math.pi)
    if min(d, 2 * math.pi - d) > 1e-6:
        return None, f"{low[0]} 和 {high[0]} 不在同一条母线上（角度不同），{word} 不是母线"
    return [low[0], high[0]], None


def side_names(body, pts, cut: Sequence[str], laps: int = 1) -> list[str]:
    """Every 2D name of the lateral net in a fixed order (apex first, then lap by lap round the axis, base before top)."""
    base = cut[1] if body.kind == "cone" else cut[0]
    t0 = on_side(body, pts, base)[0]
    rows: list[tuple[float, float, int, str]] = []
    for name in pts:
        w = on_side(body, pts, name)
        if w is None:
            continue
        if body.kind == "cone" and name == body.top:
            rows.append((-1.0, 0.0, 0, name))
            continue
        d = (w[0] - t0) % (2 * math.pi)
        on_cut = d < 1e-6 or 2 * math.pi - d < 1e-6
        d = 0.0 if on_cut else d
        for k in range(laps + (1 if on_cut else 0)):
            rows.append((d + 2 * math.pi * k, w[1], k, name + "'" * k))
    return [r[3] for r in sorted(rows)]


def side_outline(kind: str, cut: Sequence[str], laps: int = 1) -> tuple[list[str], list[int]]:
    """The corners of the lateral net in order and the indices of its arc pieces (``kernel/plane.py`` agrees)."""
    a, b = cut
    end = "'" * laps
    if kind == "cylinder":
        return [a, a + end, b + end, b], []
    if kind == "cone":
        return [a, b, b + end], [1]
    return [a, a + end, b + end, b], [0, 2]
