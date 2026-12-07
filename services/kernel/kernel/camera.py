"""Default camera: score candidate views by how well points and segments stay apart after the
orthographic projection, and take the clearest one near a textbook three-quarter view.

Projection (docs/handoff/WP0.md §4; the client draws with the same formula). World is right-handed,
z up; yaw ψ and pitch θ in degrees:

    x' = x·cosψ − y·sinψ          y' = x·sinψ + y·cosψ
    screen_x = x'                 screen_y (up) = y'·sinθ + z·cosθ

``clearance`` of a view = the smallest of
  * the distance between two distinct points, and
  * the distance from a point to a segment it does not lie on in 3D (so a point that lands on an
    unrelated edge, or two edges that overlap, score ~0),
divided by the diagonal of the projected bounding box.

Score of a view = min(clearance, GOOD_ENOUGH) + a bonus for constructed points (feet, midpoints…)
that sit on a face turned towards the viewer − a small penalty for straying from PREFERRED. So among
clear views the one closest to the textbook view wins, and a view never wins by clearance alone
once it is clear enough.
"""

from __future__ import annotations

import math
from itertools import combinations
from typing import Mapping, Sequence

import numpy as np

YAWS = tuple(range(-78, 79, 2))
PITCHES = (12, 15, 18, 21, 24, 28)
PREFERRED = (-24.0, 18.0)  # textbook oblique view
GOOD_ENOUGH = 0.09  # clearance beyond this no longer matters
VISIBLE_BONUS = 0.02  # all constructed surface points on front faces
AWAY_PENALTY = 0.01  # per unit of normalised distance from PREFERRED
_EPS3 = 1e-9

Vec3 = Sequence[float]


def project(p: Vec3, yaw: float, pitch: float) -> tuple[float, float]:
    """(screen_x, screen_y up) of a world point."""
    a, t = math.radians(yaw), math.radians(pitch)
    x1 = p[0] * math.cos(a) - p[1] * math.sin(a)
    y1 = p[0] * math.sin(a) + p[1] * math.cos(a)
    return x1, y1 * math.sin(t) + p[2] * math.cos(t)


def toward_viewer(v: Vec3, yaw: float, pitch: float) -> float:
    """Depth component of a vector (larger = nearer the viewer). A face whose outward normal has a
    positive value is a front face."""
    a, t = math.radians(yaw), math.radians(pitch)
    y1 = v[0] * math.sin(a) + v[1] * math.cos(a)
    return -y1 * math.cos(t) + v[2] * math.sin(t)


def edges_of(faces: Sequence[Sequence[str]]) -> list[tuple[str, str]]:
    seen: dict[frozenset, tuple[str, str]] = {}
    for f in faces:
        for i, a in enumerate(f):
            b = f[(i + 1) % len(f)]
            seen.setdefault(frozenset((a, b)), (a, b))
    return list(seen.values())


def _dist_point_seg(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    d = b - a
    dd = float(d @ d)
    t = 0.0 if dd < 1e-18 else min(1.0, max(0.0, float((p - a) @ d) / dd))
    return float(np.linalg.norm(p - (a + t * d)))


class _Layout:
    """Pairs to test, fixed per figure (computed once in 3D)."""

    def __init__(self, pts: Mapping[str, Vec3], faces: Sequence[Sequence[str]], segs: Mapping[str, Sequence[str]]):
        self.names = list(pts)
        self.p3 = {k: np.asarray(v, dtype=float) for k, v in pts.items()}
        segs = edges_of(faces) + [tuple(s) for s in segs.values()]
        # outward normals, and for each constructed point the faces it lies on
        self.normals = [np.cross(self.p3[f[1]] - self.p3[f[0]], self.p3[f[2]] - self.p3[f[0]]) for f in faces]
        vertices = {p for f in faces for p in f}
        self.on_faces = {p: on for p in self.names if p not in vertices
                         if (on := [i for i, f in enumerate(faces) if self._on_face(self.p3[p], f, self.normals[i])])}
        idx = {k: i for i, k in enumerate(self.names)}
        self.xyz = np.array([self.p3[k] for k in self.names]).reshape(-1, 3)
        pairs = [(idx[a], idx[b]) for a, b in combinations(self.names, 2)
                 if np.linalg.norm(self.p3[a] - self.p3[b]) > _EPS3]
        trips = [(idx[p], idx[a], idx[b]) for p in self.names for a, b in segs
                 if p not in (a, b) and _dist_point_seg(self.p3[p], self.p3[a], self.p3[b]) > _EPS3]
        self.pairs = np.array(pairs, dtype=int).reshape(-1, 2)
        self.trips = np.array(trips, dtype=int).reshape(-1, 3)

    def clearance(self, yaw: float, pitch: float) -> float:
        a, t = math.radians(yaw), math.radians(pitch)
        m = np.array([[math.cos(a), -math.sin(a), 0.0],
                      [math.sin(a) * math.sin(t), math.cos(a) * math.sin(t), math.cos(t)]])
        xy = self.xyz @ m.T
        diag = float(np.linalg.norm(xy.max(axis=0) - xy.min(axis=0))) or 1.0
        best = diag
        if len(self.pairs):
            best = min(best, float(np.linalg.norm(xy[self.pairs[:, 0]] - xy[self.pairs[:, 1]], axis=1).min()))
        if len(self.trips):
            p, s0, s1 = (xy[self.trips[:, k]] for k in range(3))
            d = s1 - s0
            dd = np.maximum((d * d).sum(axis=1), 1e-18)
            u = np.clip(((p - s0) * d).sum(axis=1) / dd, 0.0, 1.0)
            best = min(best, float(np.linalg.norm(p - (s0 + u[:, None] * d), axis=1).min()))
        return best / diag

    def _on_face(self, p: np.ndarray, face: Sequence[str], n: np.ndarray) -> bool:
        vs = [self.p3[v] for v in face]
        if abs(float(n @ (p - vs[0]))) > 1e-7 * (float(np.linalg.norm(n)) or 1.0):
            return False
        return all(float(np.cross(b - a, p - a) @ n) > -1e-9 for a, b in zip(vs, vs[1:] + vs[:1]))

    def visible(self, yaw: float, pitch: float) -> float:
        """Share of constructed surface points lying on at least one front face."""
        if not self.on_faces:
            return 0.0
        front = [toward_viewer(n, yaw, pitch) > 1e-9 for n in self.normals]
        return sum(any(front[i] for i in on) for on in self.on_faces.values()) / len(self.on_faces)


def clearance(pts: Mapping[str, Vec3], faces: Sequence[Sequence[str]], segs: Mapping[str, Sequence[str]],
              yaw: float, pitch: float) -> float:
    """Normalised clearance of one view (0 = something overlaps)."""
    return _Layout(pts, faces, segs).clearance(yaw, pitch)


def choose_camera(pts: Mapping[str, Vec3], faces: Sequence[Sequence[str]],
                  segs: Mapping[str, Sequence[str]]) -> dict[str, float]:
    """Pick ``{"yaw", "pitch"}`` among the candidates."""
    layout = _Layout(pts, faces, segs)
    best, best_score = PREFERRED, -math.inf
    for pitch in PITCHES:
        for yaw in YAWS:
            c = layout.clearance(yaw, pitch)
            away = abs(yaw - PREFERRED[0]) / 90 + abs(pitch - PREFERRED[1]) / 30
            score = min(c, GOOD_ENOUGH) + VISIBLE_BONUS * layout.visible(yaw, pitch) - AWAY_PENALTY * away
            if score > best_score:
                best, best_score = (float(yaw), float(pitch)), score
    return {"yaw": best[0], "pitch": best[1]}
