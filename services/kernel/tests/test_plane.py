"""plane2d kernel (v0.8, WP8-C; docs/V05-ARCH.md §2.3, §9.4; handoff docs/handoff/V08-0.md §5, V08-C.md).

Scenes come from the real script parser (``boardscript.parse``; body lines start at line 3), except where a test needs
input the parser would already refuse. Covers: the constructors (foot, intersections, section points, circles,
tangent points), the clear error for parallel lines, ``holds`` three-valued with the compiler's mark forms, the asks
and their readings, the figure contract (520 × 360, quantised scale, the handoff example), label sides that keep off
every drawn line, marching squares, determinism, and the route through ``engine.Kernel`` and the compiler."""

from __future__ import annotations

import json
import math

import pytest
import sympy as sp

from contracts import Call, PlaneFig, PlaneScene

from kernel import plane
from kernel import plane_read as pr
from kernel.diagram import label_size
from kernel.engine import Kernel
from kernel.errors import KernelError

bs = pytest.importorskip("boardscript")


def scene(body: str) -> PlaneScene:
    body = "".join(f"  {ln.strip()}\n" for ln in body.strip().splitlines())
    return bs.parse(f"lesson x t\nfig P plane2d\n{body}stanza b1 t\n> 好。\n").figs[0].scene


def ev(body: str):
    return plane.evaluate(scene(body))


def exact(body: str) -> dict[str, tuple[str, str]]:
    return ev(body).pts_exact


def err(body: str) -> KernelError:
    with pytest.raises(KernelError) as e:
        ev(body)
    return e.value


def call(text: str) -> Call:
    """``perp(HC, HB)`` / ``eq(len(A,B), len(C,D))`` -> Call (the shapes the compiler sends)."""
    fn, _, rest = text.partition("(")
    inner = rest[:-1]
    args, depth, cur = [], 0, ""
    for ch in inner:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    args.append(cur.strip())
    return Call(fn=fn, args=[call(a) if "(" in a else a for a in args if a])


TRI = """
pt A (0, 0)
pt B (4, 0)
pt C (1, 3)
tri ABC
"""


# ------------------------------------------------------------------ constructors


def test_mid_foot_divide_and_line_intersection():
    got = exact(TRI + """
        let H = foot(C, AB)
        let K = foot(A, BC)
        let M = mid(B, C)
        let N = mid(AC)
        let D = divide(A, B; t=1/4)
        let E = divide(B, C, 2/3)
        let O = meet(AK, CH)
    """)
    assert got["H"] == ("1", "0") and got["K"] == ("2", "2")
    assert got["M"] == ("5/2", "3/2") and got["N"] == ("1/2", "3/2")
    assert got["D"] == ("1", "0") and got["E"] == ("2", "2")
    assert got["O"] == ("1", "1")  # the orthocentre: on both altitudes


def test_exact_radicals_are_kept():
    got = exact("pt A (0, 0)\npt B (4, 0)\npt C (1, 2*sqrt(2))\nlet H = foot(A, BC)")
    assert got["H"] == ("32/17", "24*sqrt(2)/17")


def test_parallel_lines_do_not_meet_clear_error():
    e = err("pt A (0, 0)\npt B (2, 0)\npt C (0, 1)\npt D (3, 1)\nlet X = meet(AB, CD)")
    assert e.line == 7 and "平行" in e.msg and "AB" in e.msg and "CD" in e.msg
    assert str(e).startswith("line 7:")
    e = err("pt A (0, 0)\npt B (2, 0)\npt C (5, 0)\nlet X = meet(AB, BC)")
    assert e.line == 6 and "同一条直线" in e.msg
    e = err("pt A (0, 0)\npt B (2, 0)\npt C (0, 1)\npt D (3, 1)\nlet X = meet(AB, CD; pick=1)")
    assert "只有一个交点" in e.msg


def test_degenerate_inputs():
    assert "重合" in err("pt A (1, 1)\npt B (1, 1)\nlet M = foot(A, AB)").msg
    assert "还没有定义" in err("pt A (0, 0)\nlet M = mid(A, B)").msg
    assert err("pt A (0, 0)\npt B (1, 0)\nseg AC").line == 5


def test_fix8_flat_and_self_crossing_polygons_are_refused():
    assert "一条直线上" in err("pt A (0,0)\npt B (1,1)\npt C (2,2)\ntri ABC").msg
    assert "一条直线上" in err("pt A (0,0)\npt B (2,0)\nlet M = mid(A,B)\ntri ABM").msg
    assert "一条直线上" in err("pt A (0,0)\npt B (1,0)\npt C (2,0)\npt D (3,0)\npoly ABCD").msg
    bow = err("pt A (0,0)\npt B (2,2)\npt C (2,0)\npt D (0,2)\npoly ABCD")
    assert "自相交" in bow.msg and bow.line == 7
    assert "自相交" in err("pt A (0,0)\npt B (2,2)\npt C (2,0)\npt D (0,2)\nask s = area(A,B,C,D)").msg
    # a proper quadrilateral (even with a straight angle at a vertex) is fine, and so is its area
    r = ev("pt A (0,0)\npt B (1,0)\npt C (2,0)\npt D (1,1)\npoly ABCD\nask s = area(A,B,C,D)")
    assert r.facts["s"].exact == "1"
    assert ev("pt A (0,0)\npt B (2,0)\npt C (2,2)\npt D (0,2)\npoly ABCD").fig is not None


# ------------------------------------------------------------------ circles


def test_three_kinds_of_circle():
    r = ev("""
        pt O (1, 2)
        pt A (4, 6)
        pt P (0, 0)
        pt Q (6, 0)
        pt R (0, 8)
        circ c1 = circle(O, A)
        circ c2 = circle(O; r=sqrt(2))
        circ c3 = circle(P, Q, R)
        ask r1 = radius(c1)
        ask r2 = radius(c2)
        ask r3 = radius(c3)
        ask s = area(c2)
        prove o = on(A, c1)
    """)
    assert [r.facts[k].exact for k in ("r1", "r2", "r3", "s")] == ["5", "sqrt(2)", "5", "2*pi"]
    assert r.facts["r3"].kind == "length" and r.facts["s"].kind == "area"
    st = plane.solved(scene("pt P (0, 0)\npt Q (6, 0)\npt R (0, 8)\ncirc c3 = circle(P, Q, R)"))
    assert list(st.circles["c3"].centre[:2]) == [3, 4] and st.circles["c3"].centre_name is None
    assert r.fig.items["c1"].pts == ["O"] and r.fig.items["c3"].pts == []
    assert r.proofs["o"].status == "proved" and r.proofs["o"].board == "点 $A$ 在圆 $c_1$ 上"


def test_circle_errors():
    assert "共线" in err("pt A (0, 0)\npt B (1, 1)\npt C (2, 2)\ncirc c = circle(A, B, C)").msg
    assert "大于 0" in err("pt O (0, 0)\ncirc c = circle(O; r=1-1)").msg
    assert "重合" in err("pt O (0, 0)\npt A (0, 0)\ncirc c = circle(O, A)").msg


UNIT = """
pt O (0, 0)
pt U (1, 0)
pt P (2, 0)
pt Q (1, 1)
pt S (-1, -1)
circ c = circle(O, U)
"""


def test_line_circle_intersections_and_selection():
    got = exact(UNIT + """
        let X1 = meet(c, QS; pick=1)
        let X2 = meet(QS, c; pick=2)
        let X3 = meet(c, QS; near=Q)
        let X4 = meet(c, QS; other=X1)
        let X5 = meet(c, OP; other=U)
    """)
    h = "sqrt(2)/2"
    assert got["X1"] == (f"-{h}", f"-{h}") and got["X2"] == (h, h)
    assert got["X3"] == (h, h) and got["X4"] == (h, h) and got["X5"] == ("-1", "0")


def test_tangent_line_gives_one_point_and_a_miss_is_an_error():
    got = exact(UNIT + "pt T1 (-3, 1)\npt T2 (3, 1)\nlet X = meet(c, T1T2)")
    assert got["X"] == ("0", "1")
    e = err(UNIT + "pt T1 (-3, 1)\npt T2 (3, 1)\nlet X = meet(c, T1T2; pick=2)")
    assert "只有一个" in e.msg
    e = err(UNIT + "pt T1 (-3, 2)\npt T2 (3, 2)\nlet X = meet(c, T1T2)")
    assert e.line == 11 and "没有交点" in e.msg


def test_two_points_need_a_selector():
    e = err(UNIT + "let X = meet(c, QS)")
    assert "pick=1|2" in e.msg and "other=P" in e.msg and "near=Q" in e.msg
    assert "不在这些交点里" in err(UNIT + "let X = meet(c, QS; other=P)").msg
    assert "只能写一个" in err(UNIT + "let X = meet(c, QS; pick=1, near=Q)").msg
    assert "一样近" in err(UNIT + "pt Z (1, -1)\nlet X = meet(c, QS; near=Z)").msg


def test_circle_circle_intersections():
    got = exact("""
        pt O (0, 0)
        pt P (2, 0)
        pt Q (4, 0)
        circ c1 = circle(O; r=2)
        circ c2 = circle(P; r=2)
        circ c3 = circle(Q; r=2)
        let X = meet(c1, c2; pick=2)
        let Y = meet(c2, c1; pick=1)
        let Z = meet(c1, c3)
    """)
    assert got["X"] == ("1", "sqrt(3)") and got["Y"] == ("1", "-sqrt(3)")
    assert got["Z"] == ("2", "0")  # externally tangent: one point, no selector needed
    assert "同心" in err("pt O (0, 0)\ncirc c1 = circle(O; r=1)\ncirc c2 = circle(O; r=2)\nlet X = meet(c1, c2)").msg
    assert "没有交点" in err("pt O (0, 0)\npt P (9, 0)\ncirc c1 = circle(O; r=1)\ncirc c2 = circle(P; r=2)\n"
                         "let X = meet(c1, c2; pick=1)").msg


def test_tangent_points():
    got = exact(UNIT + """
        let T = touch(c, P; pick=1)
        let T2 = touch(c, P; other=T)
        let T3 = touch(c, U)
    """)
    assert got["T"] == ("1/2", "-sqrt(3)/2") and got["T2"] == ("1/2", "sqrt(3)/2")
    assert got["T3"] == ("1", "0")  # P on the circle: the tangent point is P itself
    e = err(UNIT + "pt I (0, 1/2)\nlet T = touch(c, I; pick=1)")
    assert e.line == 10 and "圆内" in e.msg
    r = ev(UNIT + "let T = touch(c, P; pick=1)\nprove t = tangent(PT, c)\nprove q = perp(OT, PT)")
    assert r.proofs["t"].status == "proved" and r.proofs["q"].status == "proved"
    assert r.proofs["t"].spoken == "直线 PT 与圆 c 相切"


def test_line_meets_a_polynomial_curve():
    r = ev("""
        axes
        pt O (0, 0)
        pt A (2, 1)
        curve k = implicit(x^2/4 + y^2 - 1)
        let X = meet(k, OA; pick=2)
        let Y = meet(OA, k; pick=1)
        prove o = on(X, k)
    """)
    assert r.pts_exact["X"] == ("sqrt(2)", "sqrt(2)/2") and r.pts_exact["Y"] == ("-sqrt(2)", "-sqrt(2)/2")
    assert r.proofs["o"].status == "proved" and r.proofs["o"].spoken == "点 X 在曲线 k 上"


# ------------------------------------------------------------------ angles, asks, checks


def test_right_angle_is_proved_or_refused_with_its_line():
    r = ev(TRI + "let H = foot(C, AB)\nseg CH\nangle th C H B right")
    assert r.fig.items["th"].right is True and r.fig.items["th"].pts == ["C", "H", "B"]
    e = err(TRI + "angle th C A B right")
    assert e.line == 7 and "不是直角" in e.msg
    assert "退化" in err(TRI + "let D = mid(A, A)\nangle th D A B").msg


def test_asks_kinds_values_and_readings():
    r = ev(TRI + """
        let H = foot(C, AB)
        angle th C H B
        angle al C A B
        ask h = len(CH)
        ask b = len(A, C)
        ask a1 = ang(C, A, B)
        ask a2 = ang(th)
        ask d = dist(C, AB)
        ask d2 = dist(AB, C)
        ask s = area(ABC)
        ask s2 = area(A, B, C)
        ask k = slope(AC)
        ask xh = xof(H)
        ask yc = yof(C)
        ask co = cos(al)
        ask si = sin(a1)
        ask ta = tan(al)
        ask v = val(h*s/2 + AB)
    """)
    f = r.facts
    want = {"h": ("3", "length"), "b": ("sqrt(10)", "length"), "a1": ("acos(sqrt(10)/10)", "angle"), "a2": ("pi/2", "angle"),
            "d": ("3", "length"), "d2": ("3", "length"), "s": ("6", "area"), "s2": ("6", "area"), "k": ("3", "scalar"),
            "xh": ("1", "scalar"), "yc": ("3", "scalar"), "co": ("sqrt(10)/10", "scalar"),
            "si": ("3*sqrt(10)/10", "scalar"), "ta": ("3", "scalar"), "v": ("13", "scalar")}
    for name, (value, kind) in want.items():
        assert (f[name].kind, sp.simplify(sp.sympify(f[name].exact) - sp.sympify(value))) == (kind, 0), name
    assert f["a2"].deg.latex == "90^\\circ" and f["a2"].deg.spoken == "九十度"
    assert f["a1"].deg.latex.startswith("\\approx 71.6")
    assert f["b"].spoken == "根号十" and f["co"].spoken == "十分之根号十" and f["h"].float == 3.0
    assert f["h"].expr == "len(CH)" and f["b"].expr == "len(A,C)"


def test_ask_errors():
    assert "竖直" in err(TRI + "let H = foot(C, AB)\nask k = slope(CH)").msg
    assert "相交" in err(TRI + "ask d = dist(AB, AC)").msg
    assert err(TRI + "ask s = radius(AB)").line == 7


def test_parallel_line_distance_and_checks():
    r = ev("pt A (0, 0)\npt B (2, 0)\npt C (0, 3)\npt D (5, 3)\nask d = dist(AB, CD)\ncheck d == 3")
    assert r.facts["d"].exact == "3" and r.checks["d"].ok and not r.warnings
    r = ev("pt A (0, 0)\npt B (2, 0)\nask d = len(AB)\ncheck d == 3")
    assert r.checks["d"].ok is False and "kernel value kept" in r.warnings[0]


def test_names():
    sc = scene("pt A (0, 0)\npt B (1, 0)").model_dump()
    sc["lets"] = [{"name": "A", "expr": {"fn": "mid", "args": ["A", "B"], "kw": {}}, "line": 5}]
    with pytest.raises(KernelError, match="已经定义过"):
        plane.evaluate(PlaneScene.model_validate(sc))
    sc["lets"] = [{"name": "pi", "expr": {"fn": "mid", "args": ["A", "B"], "kw": {}}, "line": 5}]
    with pytest.raises(KernelError, match="不是点名"):
        plane.evaluate(PlaneScene.model_validate(sc))
    # a free point may use an earlier ask, in source order
    r = ev("pt A (0, 0)\npt B (3, 4)\nask d = len(AB)\npt C (d, 0)")
    assert r.pts_exact["C"] == ("5", "0")
    assert "unknown name" in err("pt A (0, 0)\npt C (d, 0)\npt B (3, 4)\nask d = len(AB)").msg


# ------------------------------------------------------------------ holds


HOLD = TRI + """
    let H = foot(C, AB)
    let M = mid(A, C)
    let N = mid(B, C)
    pt E (5, 3)
    circ w = circle(A, B, C)
    circ u = circle(H; r=3)
    seg CH MN
"""


@pytest.mark.parametrize("rel, verdict", [
    ("perp(HC, HB)", True),  # the compiler's form of mark P.rt(C,H,B)
    ("perp(CH, AC)", False),
    ("parallel(MN, AB)", True),  # mark P.par(MN,AB)
    ("parallel(AB, AB)", False),  # one line is not parallel to itself
    ("parallel(CE, AB)", True),
    ("eq(len(A,M), len(M,C))", True),  # mark P.eq(AM,MC)
    ("eq(len(A,B), len(B,C))", False),
    ("eq(MN, 2)", True),
    ("eq(CH, 3)", True),
    ("rt(C,H,B)", True),
    ("ang(C,H,B)", True),
    ("collinear(A, H, B)", True),
    ("collinear(AB, C)", False),
    ("concyclic(A, B, C, E)", False),
    ("on(H, AB)", True),
    ("on(C, w)", True),
    ("on(M, w)", False),
    ("on(w, B)", True),
    ("tangent(AB, u)", False),
    ("tangent(CE, u)", True),  # y = 3 touches the circle about H(1, 0) with r = 3
    ("tangent(u, CE)", True),
])
def test_holds(rel, verdict):
    sc = scene(HOLD)
    assert plane.holds(sc, call(rel)) is verdict
    assert Kernel().holds(sc, call(rel)) is verdict  # the route through engine


def test_holds_concyclic_and_circle_tangency():
    sc = scene("""
        pt A (1, 0)
        pt B (0, 1)
        pt C (-1, 0)
        pt D (0, -1)
        pt O (0, 0)
        pt P (3, 0)
        circ c1 = circle(O; r=1)
        circ c2 = circle(P; r=2)
        circ c3 = circle(P; r=1)
        circ c4 = circle(A; r=2)
    """)
    assert plane.holds(sc, call("concyclic(A, B, C, D)")) is True
    assert plane.holds(sc, call("concyclic(A, B, C, O)")) is False
    assert plane.holds(sc, call("concyclic(A, O, C, P)")) is False  # collinear points
    assert plane.holds(sc, call("tangent(c1, c2)")) is True  # externally
    assert plane.holds(sc, call("tangent(c1, c3)")) is False
    assert plane.holds(sc, call("tangent(c1, c4)")) is True  # internally: |OA| = 2 - 1
    with pytest.raises(KernelError):
        plane.holds(sc, call("perp(A, B)"))
    with pytest.raises(KernelError):
        plane.holds(sc, call("between(A, B, C)"))


def test_proof_readings():
    r = ev(HOLD + """
        prove q1 = perp(CH, AB)
        prove q2 = parallel(MN, AB)
        prove q3 = eq(MN, 2)
        prove q4 = collinear(A, H, B)
        prove q5 = concyclic(A, B, C, E)
        prove q6 = tangent(CE, u)
        prove q7 = on(H, AB)
    """)
    p = r.proofs
    assert (p["q1"].spoken, p["q1"].board) == ("CH 垂直于 AB", "$CH\\perp AB$")
    assert (p["q2"].spoken, p["q2"].board) == ("MN 平行于 AB", "$MN\\parallel AB$")
    assert (p["q3"].spoken, p["q3"].board) == ("MN 等于二", "$MN=2$")
    assert p["q4"].spoken == "A、H、B 三点共线"
    assert (p["q5"].spoken, p["q5"].board, p["q5"].status) == ("A、B、C、E 四点共圆", "$A$，$B$，$C$，$E$ 四点共圆", "refuted")
    assert (p["q6"].spoken, p["q6"].board) == ("直线 CE 与圆 u 相切", "直线 $CE$ 与圆 $u$ 相切")
    assert (p["q7"].spoken, p["q7"].board) == ("点 H 在直线 AB 上", "点 $H$ 在直线 $AB$ 上")
    assert all(x.status == "proved" for k, x in p.items() if k != "q5")


def test_reader_helpers():
    assert pr.name_tex("A1") == "A_1" and pr.name_tex("c12") == "c_{12}" and pr.name_tex("th") == "\\mathrm{th}"
    assert pr.equation_tex(pr.X**2 / 4 + pr.Y**2 - 1) == "\\frac{x^{2}}{4} + y^{2} = 1"
    assert pr.equation_tex(pr.Y - pr.X**2) == "y = x^{2}"
    assert pr.equation_tex(pr.X**2 - pr.Y**2) == "x^{2} - y^{2} = 0"


# ------------------------------------------------------------------ the figure


HANDOFF = {"kind": "plane2d", "w": 450.9, "h": 360.0, "scale": 90.9,
           "window": {"x0": -0.48, "x1": 4.48, "y0": -0.48, "y1": 3.48}, "axes": False, "xticks": [], "yticks": [],
           "pts": {"A": {"x": 43.6, "y": 43.6, "tex": "A", "side": "sw", "xtex": "0", "ytex": "0"},
                   "B": {"x": 407.2, "y": 43.6, "tex": "B", "side": "se", "xtex": "4", "ytex": "0"},
                   "C": {"x": 134.5, "y": 316.3, "tex": "C", "side": "n", "xtex": "1", "ytex": "3"}},
           "items": {"ABC": {"kind": "poly", "pts": ["A", "B", "C"], "path": [], "r": None, "right": False,
                             "label": None, "at": None, "side": None}}}


def test_the_handoff_example_exactly():
    r = ev(TRI)
    assert r.fig.model_dump(mode="json") == PlaneFig.model_validate(HANDOFF).model_dump(mode="json")
    assert r.pts_exact == {"A": ("0", "0"), "B": ("4", "0"), "C": ("1", "3")} and r.params == {}


def test_box_and_scale_contract():
    for body in (TRI, UNIT, "pt A (0, 0)", "pt A (0, 0)\npt B (100, 1)", "pt A (0, 0)\npt B (0.01, 0.02)",
                 "axes\npt A (3, 4)\ncirc c = circle(A; r=5)"):
        f = ev(body).fig
        assert 0 < f.w <= 520 and 0 < f.h <= 360 and (f.w == 520 or f.h == 360 or f.w > 519 or f.h > 359)
        assert f.scale == plane.quantise_scale(f.scale)
        for p in f.pts.values():
            assert -0.05 <= p.x <= f.w + 0.05 and -0.05 <= p.y <= f.h + 0.05
            assert round(p.x * 10) == pytest.approx(p.x * 10) and round(p.y * 10) == pytest.approx(p.y * 10)
    f = ev("axes\npt A (3, 4)\ncirc c = circle(A; r=5)").fig
    assert f.window.x0 < -2 and f.window.x1 > 8 and f.window.y0 < -1 and f.window.y1 > 9  # the whole circle


def test_circle_path_line_clip_and_ticks():
    r = ev("axes\npt O (0, 0)\npt A (2, 0)\npt B (0, 1)\ncirc c = circle(O, A)\nline AB")
    f = r.fig
    c = f.items["c"]
    assert c.r == round(2 * f.scale, 1) and c.path[0][0] == c.path[0][-1] and len(c.path[0]) >= 25
    o = f.pts["O"]
    for x, y in c.path[0]:
        assert math.hypot(x - o.x, y - o.y) == pytest.approx(c.r, abs=0.2)
    (sx, sy), (ex, ey) = f.items["AB"].path[0]
    assert {round(sx, 1), round(ex, 1)} == {0.0, f.w} or {round(sy, 1), round(ey, 1)} & {0.0, f.h}
    assert [t.v for t in f.xticks] == [-2.0, -1.0, 1.0, 2.0] and [t.tex for t in f.yticks] == ["-2", "-1", "1", "2"]
    assert ev(TRI).fig.xticks == []
    assert plane.nice_step(4.96) == 1 and plane.nice_step(2.4) == 0.5 and plane.nice_step(30) == 5 and plane.nice_step(0.3) == 0.05


def _drawn(f: PlaneFig) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Every line the renderer draws, rebuilt from the figure alone (seg, polygon edges, line, circle, curve paths)."""
    xy = {k: (p.x, p.y) for k, p in f.pts.items()}
    out = []
    for it in f.items.values():
        if it.kind == "seg":
            out.append((xy[it.pts[0]], xy[it.pts[1]]))
        elif it.kind == "poly":
            ring = it.pts + it.pts[:1]
            out += [(xy[a], xy[b]) for a, b in zip(ring, ring[1:])]
        elif it.kind in ("line", "circ", "curve"):
            for line in it.path:
                out += list(zip(line, line[1:]))
    return out


def _label_ink(f: PlaneFig) -> dict[str, float]:
    import numpy as np

    segs = np.array([(a[0], a[1], b[0], b[1]) for a, b in _drawn(f)], dtype=float).reshape(-1, 4)
    return {k: plane.ink(plane._box((p.x, p.y), p.side, label_size(f"${p.tex}$")), segs) for k, p in f.pts.items()}


LABELS = """
pt A (0, 0)
pt B (6, 0)
pt C (2, 4)
tri ABC
let H = foot(C, AB)
let M = mid(B, C)
let G = meet(AM, CH)
seg CH AM
circ w = circle(A, B, C)
angle th C H B right
"""


def test_labels_keep_off_every_line_snapshot():
    f = ev(LABELS).fig
    assert {k: p.side for k, p in f.pts.items()} == {"A": "sw", "B": "e", "C": "n", "H": "sw", "M": "ne", "G": "nw"}
    assert _label_ink(f) == {k: 0.0 for k in f.pts}
    assert all(p.side != "c" for p in f.pts.values())
    w = f.items["w"]
    assert w.label[0].s == "w" and w.side in plane.SIDES and w.at is not None


@pytest.mark.parametrize("body", [TRI + "let H = foot(C, AB)\nseg CH", HOLD, UNIT + "let T = touch(c, P; pick=1)\nseg PT OT",
                                  "axes\npt O (0, 0)\npt A (1, 1)\ncurve k = implicit(y - x^2)\nseg OA"])
def test_labels_keep_off_lines_in_other_figures(body):
    f = ev(body).fig
    ink = _label_ink(f)
    assert all(v == 0.0 for v in ink.values()), ink


def test_ellipse_by_marching_squares():
    r = ev("axes\npt O (0, 0)\ncurve k = implicit(x^2/4 + y^2 - 1)")
    f = r.fig
    k = f.items["k"]
    assert len(k.path) == 1 and k.path[0][0] == k.path[0][-1]  # one closed loop
    w = f.window
    assert w.x0 < -2 and w.x1 > 2 and w.y0 < -1 and w.y1 > 1  # the whole ellipse is in the window
    for x, y in k.path[0]:
        mx, my = w.x0 + x / f.scale, w.y0 + y / f.scale
        assert abs(mx * mx / 4 + my * my - 1) < 0.03
    assert k.label[0].s == "\\frac{x^{2}}{4} + y^{2} = 1" and k.side in plane.SIDES


def test_hyperbola_and_parabola_windows_hold_their_vertices():
    f = ev("axes\npt O (0, 0)\ncurve k = implicit(x^2 - y^2 - 1)").fig
    assert len(f.items["k"].path) == 2  # two branches
    assert f.window.x0 < -1 and f.window.x1 > 1
    f = ev("axes\npt F (0, 5)\npt P (6, 6)\ncurve k = implicit(y - x^2/4 - 2)").fig
    assert f.window.y0 < 2 and f.items["k"].label[0].s == "y = \\frac{x^{2}}{4} + 2"


def test_curve_without_points_and_poles():
    assert "没有这条曲线的点" in err("pt O (0, 0)\ncurve k = implicit(x^2 + y^2 + 1)").msg
    assert "没有 x 也没有 y" in err("pt O (0, 0)\ncurve k = implicit(2)").msg
    f = ev("axes\npt A (1, 1)\npt B (-1, -1)\ncurve k = implicit(y - 1/x)").fig
    ox = -f.window.x0 * f.scale
    for line in f.items["k"].path:  # no piece jumps across the pole at x = 0
        for (x1, _), (x2, _) in zip(line, line[1:]):
            assert (x1 - ox) * (x2 - ox) >= -1e-9


def test_contour_marching_squares_unit():
    loops = plane.contour(lambda x, y: x * x + y * y - 1, (-2, 2, -2, 2), 200)
    assert len(loops) == 1 and loops[0][1] is True
    assert all(abs(math.hypot(x, y) - 1) < 1e-3 for x, y in loops[0][0])
    lines = plane.contour(lambda x, y: x - 0.5 + 0 * y, (-1, 1, -1, 1), 200)
    assert len(lines) == 1 and lines[0][1] is False and all(abs(x - 0.5) < 1e-9 for x, _ in lines[0][0])
    assert plane.contour(lambda x, y: x * x + y * y + 1, (-1, 1, -1, 1)) == []


def test_determinism_cache_and_timing():
    sc = scene(LABELS)
    plane._cache.clear()
    a = plane.evaluate(sc)
    b = plane.evaluate(PlaneScene.model_validate(json.loads(sc.model_dump_json())))
    assert a.model_dump(exclude={"elapsed_ms"}) == b.model_dump(exclude={"elapsed_ms"})
    plane._cache.clear()
    c = plane.evaluate(sc, op_timeout_s=None)
    assert c.fig == a.fig and c.pts_exact == a.pts_exact
    assert a.elapsed_ms < 2000


def test_engine_routes_dicts_and_models():
    sc = scene(TRI)
    k = Kernel()
    assert k.evaluate(sc).fig.kind == "plane2d"
    assert k.evaluate(json.loads(sc.model_dump_json())).pts_exact["C"] == ("1", "3")


TRI_LESSON = """lesson t10 三角形的高
fig P plane2d
  pt A (0, 0)
  pt B (4, 0)
  pt C (1, 3)
  tri ABC
  let H = foot(C, AB)
  seg CH
  angle th C H B right
  ask h = len(CH)
stanza b1 高
> 看三角形@1，高@2是{=P.h}。@3
@1 show P.ABC P.A P.B P.C
@2 show P.CH P.H P.th
@3 mark P.rt(C,H,B)
qa _fallback
> 我们接着讲。
"""


def test_compiles_with_the_real_kernel():
    lesson = bs.compile(TRI_LESSON, Kernel(), problem_text="三角形 ABC 中 AB=4，高为 3")
    fig = lesson.figs["P"]
    assert isinstance(fig, PlaneFig) and fig.pts["H"].x == pytest.approx(fig.pts["A"].x + fig.scale)
    marks = [o for o in lesson.stanzas[0].utts[0].ops if o.k == "fig.mark"]
    assert [(m.rel, m.pts) for m in marks] == [("right", ["C", "H", "B"])]
    bad = TRI_LESSON.replace("@3 mark P.rt(C,H,B)", "@3 mark P.par(AB,CH)")
    with pytest.raises(bs.ScriptError) as e:
        bs.compile(bad, Kernel(), problem_text="三角形 ABC 中 AB=4，高为 3")
    assert any(d.rule == 3 for d in e.value.diags)
