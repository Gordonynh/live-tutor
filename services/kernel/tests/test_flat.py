"""plane2d ``flat`` (v1.1, docs/V11-ARCH.md §3.4, WP11-2): points of a solid laid flat in their true shape by an exact
isometry (``kernel.plane.lay_flat``). The compiler fills ``coords`` (and folds ``given``); these scenes write them by
hand. The 50 random sections of pyramids and triangular prisms check every edge length against the solid's, exactly."""

from __future__ import annotations

import math
import os
import random
import statistics
import time

import pytest
import sympy as sp

from contracts import PlaneScene
from kernel import plane
from kernel.errors import KernelError

# p01: square pyramid, base side 2, PA ⊥ base, PA = 2; E the foot of B on PC, O the centre of the base
P01 = {"A": ("0", "0", "0"), "B": ("2", "0", "0"), "C": ("2", "2", "0"), "D": ("0", "2", "0"), "P": ("0", "0", "2"),
       "O": ("1", "1", "0"), "E": ("4/3", "4/3", "2/3")}
OCTA = {"E": ("0", "0", "h"), "B": ("1", "-1", "0"), "C": ("1", "1", "0"), "D": ("-1", "1", "0"), "F": ("0", "0", "-h")}


def call(fn: str, *args: str) -> dict:
    return {"fn": fn, "args": list(args), "kw": {}}


def scene(poly, extra=(), coords=P01, given=None, items=(), asks=(), proves=()) -> PlaneScene:
    pts = [*poly, *extra]
    return PlaneScene.model_validate({
        "name": "Y", "kind": "plane2d", "pts": [], "lets": [], "checks": [],
        "items": [{"expr": None, "right": False, **i} for i in items],
        "asks": list(asks), "proves": list(proves),
        "flat": {"solid": "F", "poly": list(poly), "extra": list(extra), "given": given or {},
                 "coords": {p: coords[p] for p in pts if p in coords}, "line": 2}})


def p01_bde(**kw) -> PlaneScene:
    return scene(["B", "D", "E"], ["O"],
                 items=[{"name": "EO", "kind": "seg", "pts": ["E", "O"], "line": 3},
                        {"name": "t", "kind": "angle", "pts": ["B", "E", "D"], "line": 4}],
                 asks=[{"name": "zbe", "expr": call("len", "B", "E"), "line": 5},
                       {"name": "zang", "expr": call("ang", "B", "E", "D"), "line": 6},
                       {"name": "zde", "expr": call("len", "D", "E"), "line": 7}],
                 proves=[{"name": "zc2", "expr": call("perp", "EO", "BD"), "line": 8}], **kw)


def clear() -> None:
    plane._cache.clear()


# ------------------------------------------------------------------ p01 BDE


def test_p01_section_bde_keeps_lengths_and_the_angle():
    clear()
    r = plane.evaluate(p01_bde())
    # the solid: BE = DE = 2√6/3, ∠BED = the dihedral angle B-PC-D = 2π/3
    assert r.facts["zbe"].exact == "2*sqrt(6)/3" and r.facts["zde"].exact == "2*sqrt(6)/3"
    assert r.facts["zang"].exact == "2*pi/3" and r.facts["zang"].deg.exact == "120"
    assert r.proofs["zc2"].status == "proved"
    # poly[0] at the origin, poly[1] on the positive x axis, poly[2] in the upper half plane; O on BD
    assert r.pts_exact == {"B": ("0", "0"), "D": ("2*sqrt(2)", "0"), "E": ("sqrt(2)", "sqrt(6)/3"), "O": ("sqrt(2)", "0")}
    assert list(r.fig.items) == ["BDE", "EO", "t"] and r.fig.items["BDE"].kind == "poly"
    assert r.fig.items["BDE"].pts == ["B", "D", "E"]


def test_the_vertex_order_picks_the_frame():
    clear()
    r = plane.evaluate(scene(["E", "B", "D"]))
    e, b, d = (tuple(sp.sympify(c) for c in r.pts_exact[p]) for p in "EBD")
    assert e == (0, 0) and b[1] == 0 and b[0] > 0 and d[1] > 0
    assert sp.simplify(sp.sqrt(b[0] ** 2) - sp.Rational(2, 3) * sp.sqrt(6)) == 0


def test_a_first_vertex_on_the_line_of_the_first_two_is_skipped_for_the_side():
    """``poly[2]`` on the line ``poly[0] poly[1]`` (a quadrilateral B O D E with O on BD): the first vertex off that
    line goes up."""
    clear()
    r = plane.evaluate(scene(["B", "O", "D", "E"]))
    assert r.pts_exact["O"] == ("sqrt(2)", "0") and r.pts_exact["D"] == ("2*sqrt(2)", "0")
    assert r.pts_exact["E"] == ("sqrt(2)", "sqrt(6)/3")


def test_a_lateral_face_and_a_diagonal_section():
    clear()
    r = plane.evaluate(scene(["P", "B", "C"], asks=[{"name": "zpc", "expr": call("len", "P", "C"), "line": 3},
                                                    {"name": "zr", "expr": call("ang", "P", "B", "C"), "line": 4}]))
    assert r.facts["zpc"].exact == "2*sqrt(3)" and r.facts["zr"].exact == "pi/2"  # BC ⊥ face PAB
    r = plane.evaluate(scene(["P", "A", "C"], ["O"], asks=[{"name": "zpo", "expr": call("len", "P", "O"), "line": 3}]))
    assert r.facts["zpo"].exact == "sqrt(6)"


def test_params_need_values():
    clear()
    r = plane.evaluate(scene(["E", "B", "F", "D"], coords=OCTA, given={"h": "sqrt(2)"},
                             asks=[{"name": "zeb", "expr": call("len", "E", "B"), "line": 3},
                                   {"name": "zef", "expr": call("len", "E", "F"), "line": 4}]))
    assert r.facts["zeb"].exact == "2" and r.facts["zef"].exact == "2*sqrt(2)"  # the axial section is a square
    with pytest.raises(KernelError, match="还含参数") as e:
        plane.evaluate(scene(["E", "B", "F", "D"], coords=OCTA))
    assert e.value.line == 2


@pytest.mark.parametrize("poly, extra, msg", [
    (["B", "O", "D"], [], "一条直线上"),
    (["B", "D", "E"], ["P"], "点 P 不在平面 BDE 上"),
    (["B", "D", "E", "P"], [], "点 P 不在平面 BDE 上"),
    (["B", "D", "X"], [], "没有点 X 的坐标"),
])
def test_bad_flat_lines_are_kernel_errors(poly, extra, msg):
    clear()
    with pytest.raises(KernelError, match=msg) as e:
        plane.evaluate(scene(poly, extra))
    assert e.value.line == 2


def test_a_crossed_polygon_is_reported():
    clear()
    with pytest.raises(KernelError, match="自相交"):
        plane.evaluate(scene(["A", "C", "B", "D"]))  # the base square, vertices out of order


def test_holds_on_a_flat_scene():
    clear()
    sc = p01_bde()
    assert plane.holds(sc, call("rt", "B", "O", "E")) is True
    assert plane.holds(sc, call("eq", call("len", "B", "E"), call("len", "D", "E"))) is True


def test_scenes_without_flat_are_unchanged():
    """``flat`` absent is not written into the scene JSON (the cache key of every older plane scene)."""
    sc = PlaneScene.model_validate({"name": "P", "kind": "plane2d", "pts": [
        {"name": "A", "at": ["0", "0"], "line": 2}, {"name": "B", "at": ["4", "0"], "line": 3}],
        "lets": [], "items": [], "asks": [], "proves": [], "checks": []})
    assert "flat" not in sc.model_dump_json()
    clear()
    assert plane.evaluate(sc).pts_exact == {"A": ("0", "0"), "B": ("4", "0")}


# ------------------------------------------------------------------ 50 random sections


def _vec(*xs) -> sp.Matrix:
    return sp.Matrix([sp.sympify(x) for x in xs])


def _pyramid(rnd: random.Random):
    """A quadrilateral pyramid: a convex base (a perturbed square or a rectangle) at z = 0, an apex above."""
    s = rnd.choice([2, 3, 4])
    q = [(0, 0), (s, 0), (s, s), (0, s)]
    if rnd.random() < 0.5:  # a rectangle / trapezium-ish base, still convex
        q = [(0, 0), (s + 1, 0), (s + 1 - rnd.choice([0, 1]), s), (rnd.choice([0, 1]), s)]
    h = rnd.choice([sp.Integer(2), sp.Integer(3), sp.sqrt(2), sp.sqrt(3), sp.Rational(5, 2)])
    apex = _vec(sp.Rational(rnd.randint(0, 2 * s), 2), sp.Rational(rnd.randint(0, 2 * s), 2), h)
    base = [_vec(x, y, 0) for x, y in q]
    pts = {"A": base[0], "B": base[1], "C": base[2], "D": base[3], "P": apex}
    edges = [("A", "B"), ("B", "C"), ("C", "D"), ("D", "A"), ("P", "A"), ("P", "B"), ("P", "C"), ("P", "D")]
    return pts, edges


def _prism(rnd: random.Random):
    """A triangular prism, right or oblique."""
    tri = rnd.choice([[(0, 0), (2, 0), (0, 2)], [(0, 0), (3, 0), (1, 2)], [(0, 0), (2, 0), (1, 1)]])
    shift = _vec(rnd.choice([0, 0, sp.Rational(1, 2), 1]), rnd.choice([0, 0, 1]),
                 rnd.choice([sp.Integer(2), sp.Integer(3), sp.sqrt(3)]))
    base = [_vec(x, y, 0) for x, y in tri]
    pts = {"A": base[0], "B": base[1], "C": base[2], "A1": base[0] + shift, "B1": base[1] + shift, "C1": base[2] + shift}
    edges = [("A", "B"), ("B", "C"), ("C", "A"), ("A1", "B1"), ("B1", "C1"), ("C1", "A1"),
             ("A", "A1"), ("B", "B1"), ("C", "C1")]
    return pts, edges


def _section(rnd: random.Random):
    """A plane through three points on three different edges (at random rational positions) and the convex polygon
    it cuts out of the solid, its vertices in order round the polygon. None when degenerate."""
    pts, edges = (_pyramid if rnd.random() < 0.5 else _prism)(rnd)
    picks = rnd.sample(edges, 3)
    on = [pts[a] + sp.Rational(rnd.randint(1, 4), 5) * (pts[b] - pts[a]) for a, b in picks]
    n = (on[1] - on[0]).cross(on[2] - on[0]).applyfunc(sp.simplify)
    if all(c == 0 for c in n):
        return None
    cut: list[sp.Matrix] = []
    for a, b in edges:
        sa, sb = (sp.simplify(n.dot(pts[v] - on[0])) for v in (a, b))
        fa, fb = float(sa), float(sb)
        if sa == 0:
            hit = pts[a]
        elif sb == 0:
            hit = pts[b]
        elif (fa < 0) != (fb < 0):
            hit = (pts[a] + sa / (sa - sb) * (pts[b] - pts[a])).applyfunc(sp.radsimp)
        else:
            continue
        if not any(all(sp.simplify(x - y) == 0 for x, y in zip(hit, p)) for p in cut):
            cut.append(hit)
    if len(cut) < 3:
        return None
    num = [[float(c) for c in p] for p in cut]
    cx = [sum(p[i] for p in num) / len(num) for i in range(3)]
    nf = [float(c) for c in n]
    e1 = [num[0][i] - cx[i] for i in range(3)]
    e2 = [nf[1] * e1[2] - nf[2] * e1[1], nf[2] * e1[0] - nf[0] * e1[2], nf[0] * e1[1] - nf[1] * e1[0]]
    def angle(p):
        d = [p[i] - cx[i] for i in range(3)]
        return math.atan2(sum(d[i] * e2[i] for i in range(3)), sum(d[i] * e1[i] for i in range(3)))

    order = sorted(range(len(cut)), key=lambda k: angle(num[k]))
    return [cut[k] for k in order]


def _sections(count: int, seed: int = 20261215) -> list[list[sp.Matrix]]:
    rnd = random.Random(seed)
    out = []
    while len(out) < count:
        poly = _section(rnd)
        if poly is not None:
            out.append(poly)
    return out


def test_fifty_random_sections_keep_every_edge_length_exactly():
    sections = _sections(50)
    sizes = {len(p) for p in sections}
    assert {3, 4} <= sizes  # triangles and quadrilaterals at least (pentagons when the plane cuts five edges)
    for k, poly in enumerate(sections):
        names = [f"S{i + 1}" for i in range(len(poly))]
        coords = {nm: tuple(str(c) for c in p) for nm, p in zip(names, poly)}
        pairs = list(zip(names, names[1:] + names[:1])) + ([(names[0], names[2])] if len(names) > 3 else [])
        asks = [{"name": f"z{i}", "expr": call("len", a, b), "line": 3 + i} for i, (a, b) in enumerate(pairs)]
        clear()
        r = plane.evaluate(scene(names, coords=coords, asks=asks))
        for i, (a, b) in enumerate(pairs):
            want = sp.sqrt((poly[names.index(a)] - poly[names.index(b)]).dot(poly[names.index(a)] - poly[names.index(b)]))
            got = sp.sympify(r.facts[f"z{i}"].exact)
            assert sp.simplify(got - want) == 0, (k, coords, a, b, got, want)
        assert r.pts_exact[names[0]] == ("0", "0") and r.pts_exact[names[1]][1] == "0"


# ------------------------------------------------------------------ time


def test_cold_solve_median_is_within_60_ms():
    """§10.2 WP11-2: the p01 section BDE O with a segment, an angle, three asks and a prove, solved cold (module cache
    cleared) seven times; the median stays within 60 ms (measured 2026-12-15: 5.5 ms, see docs/handoff/V11-2.md).

    The ceiling is on CPU time (``time.process_time``: the solve is single-threaded SymPy, so on an idle machine it
    equals the wall time) so a busy machine running the whole suite does not fail it (V09-FIX2). ``LT_PERF=1``
    (``scripts/test-perf.sh``) also holds the wall-clock median to 60 ms."""
    plane.evaluate(p01_bde())  # SymPy warm-up, as in V11-ARCH §4.6
    cpu, wall = [], []
    for _ in range(7):
        clear()
        c0, t0 = time.process_time(), time.perf_counter()
        plane.evaluate(p01_bde())
        cpu.append((time.process_time() - c0) * 1000)
        wall.append((time.perf_counter() - t0) * 1000)
    assert statistics.median(cpu) <= 60, cpu
    if os.environ.get("LT_PERF") == "1":
        assert statistics.median(wall) <= 60, wall
