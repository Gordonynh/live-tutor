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
