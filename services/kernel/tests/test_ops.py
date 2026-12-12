"""Templates, constructors, measures, three-valued relations, checks, parameters, diagnostics."""

from __future__ import annotations

import pytest
import sympy as sp

from kernel import Kernel, KernelError, evaluate

S = sp.sympify


def same(got: str, want) -> bool:
    return sp.simplify(S(got) - S(want)) == 0


def outward_and_planar(r) -> None:
    """Every face is planar and counter-clockwise seen from outside (checked on the drawn instance)."""
    P = {k: sp.Matrix(v) for k, v in r.fig.pts.items()}
    solid = sorted({p for f in r.fig.faces for p in f})
    centre = sum((P[p] for p in solid), sp.zeros(3, 1)) / len(solid)
    for f in r.fig.faces:
        n = (P[f[1]] - P[f[0]]).cross(P[f[2]] - P[f[0]])
        assert n.dot(P[f[0]] - centre) > 0, f
        assert all(abs(n.dot(P[p] - P[f[0]])) < 1e-9 for p in f), f


# ---------------------------------------------------------------- templates


def test_square_pyramid_over_vertex(scene):
    r = evaluate(scene("solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2"))
    assert r.pts_exact == {"A": ("0", "0", "0"), "B": ("2", "0", "0"), "C": ("2", "2", "0"),
                           "D": ("0", "2", "0"), "P": ("0", "0", "2")}
    assert r.fig.faces == [["A", "D", "C", "B"], ["P", "A", "B"], ["P", "B", "C"], ["P", "C", "D"], ["P", "D", "A"]]
    assert r.fig.convex and r.fig.kind == "solid3d"
    outward_and_planar(r)


def test_bipyramid_is_an_octahedron_with_eight_outward_faces(scene):
    r = evaluate(scene("solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=1"))
    assert r.pts_exact["E"] == ("1", "1", "1") and r.pts_exact["F"] == ("1", "1", "-1")
    assert len(r.fig.faces) == 8 and ["A", "D", "C", "B"] not in r.fig.faces  # the shared base is inside
    assert r.fig.convex
    outward_and_planar(r)
    deep = evaluate(scene("solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=1 depth=2"))
    assert deep.pts_exact["F"] == ("1", "1", "-2")
    outward_and_planar(deep)


def test_regular_pyramid_over_center(scene):
    r = evaluate(scene("""
        solid pyramid apex=P base=regtri(A,B,C; side=2) over=center height=1
        ask pa = len(P,A)
        ask pb = len(P,B)
        ask v = volume(body)
        prove c1 = eq(PA, PC)
    """))
    assert r.pts_exact["C"] == ("1", "sqrt(3)", "0")
    assert r.pts_exact["P"] == ("1", "sqrt(3)/3", "1")
    assert r.facts["pa"].exact == r.facts["pb"].exact == "sqrt(21)/3"
    assert same(r.facts["v"].exact, "sqrt(3)/3") and r.facts["v"].kind == "volume"
    assert r.proofs["c1"].status == "proved"
    outward_and_planar(r)


def test_rect_base_accepts_either_side_name(scene):
    r1 = evaluate(scene("solid pyramid apex=P base=rect(A,B,C,D; AB=2, AD=1) over=center height=3"))
    r2 = evaluate(scene("solid pyramid apex=P base=rect(A,B,C,D; CD=2, BC=1) over=center height=3"))
    assert r1.pts_exact == r2.pts_exact
    assert r1.pts_exact["C"] == ("2", "1", "0") and r1.pts_exact["P"] == ("1", "1/2", "3")


@pytest.mark.parametrize("base, c", [
    ("rtri(A,B,C; right=A, AB=2, AC=2)", ("0", "2", "0")),
    ("rtri(A,B,C; right=B, AB=3, BC=4)", ("3", "4", "0")),
    ("rtri(A,B,C; right=C, AC=3, AB=5)", ("9/5", "12/5", "0")),  # leg + hypotenuse
])
def test_right_triangle_bases(scene, base, c):
    r = evaluate(scene(f"""
        solid prism base={base} top=A1,B1,C1 height=2
        prove right = perp(AB, AC)
    """))
    assert r.pts_exact["A"] == ("0", "0", "0") and r.pts_exact["B"][1:] == ("0", "0")
    assert r.pts_exact["C"] == c
    assert r.fig.faces == [["A", "C", "B"], ["A1", "B1", "C1"], ["A", "B", "B1", "A1"], ["B", "C", "C1", "B1"],
                           ["C", "A", "A1", "C1"]]
    assert r.proofs["right"].status == ("proved" if "right=A" in base else "refuted")
    outward_and_planar(r)


def test_cuboid_and_cube(scene):
    r = evaluate(scene("""
        solid cuboid base=rect(A,B,C,D; AB=2, AD=1) top=A1,B1,C1,D1 height=3
        ask d = len(A,C1)
        ask v = volume(body)
        ask s = area(face(A,B,B1,A1))
    """))
    assert r.pts_exact["C1"] == ("2", "1", "3")
    assert (r.facts["d"].exact, r.facts["v"].exact, r.facts["s"].exact) == ("sqrt(14)", "6", "6")
    assert r.facts["s"].kind == "area"
    assert len(r.fig.faces) == 6
    outward_and_planar(r)
    r = evaluate(scene("solid cube base=square(A,B,C,D; side=3) top=A1,B1,C1,D1"))
    assert r.pts_exact["C1"] == ("3", "3", "3")
    outward_and_planar(r)


@pytest.mark.parametrize("solid, needle", [
    ("solid pyramid apex=P base=circle(A,B,C; r=2) over=A height=2", "base must be"),
    ("solid pyramid apex=P base=square(A,B,C,D; side=2) height=2", "over="),
    ("solid pyramid apex=P base=square(A,B,C,D; side=2) over=Q height=2", "over="),
    ("solid pyramid apex=P base=square(A,B,C,D; side=2) over=A", "height"),
    ("solid pyramid apex=A base=square(A,B,C,D; side=2) over=A height=2", "defined twice"),
    ("solid pyramid apex=P base=square(A,B,C; side=2) over=A height=2", "4 point names"),
    ("solid pyramid apex=P base=square(A,B,C,D; side=0) over=A height=2", "positive"),
    ("solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=-1", "positive"),
    ("solid pyramid apex=P base=square(A,B,C,D; side=k) over=A height=2", "unknown name 'k'"),
    ("solid pyramid apex=P base=square(A,B,C,D; edge=2) over=A height=2", "side="),
    ("solid prism base=rtri(A,B,C; right=A, AB=2) top=A1,B1,C1 height=2", "two side lengths"),
    ("solid prism base=rtri(A,B,C; right=A, AB=2, AC=2) top=A1,B1 height=2", "top="),
    ("solid cube base=rect(A,B,C,D; AB=2, AD=1) top=A1,B1,C1,D1", "square"),
    ("solid prism base=regtri(A,B,C; side=2) top=A1,B1,C1 height=2 twist=3", "unknown argument"),
])
def test_template_errors_carry_the_line(scene, solid, needle):
    with pytest.raises(KernelError) as e:
        evaluate(scene("param a > 0\n" + solid))
    assert e.value.line == 2 and needle in e.value.msg, e.value


# ---------------------------------------------------------------- constructors

CUBE = "solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1"


def test_constructors(scene):
    r = evaluate(scene(f"""
        {CUBE}
        let M = mid(A,B)
        let O = meet(AC, BD)
        let H = foot(A, plane(A1,B,D))
        let F = foot(A, BD)
        let T = divide(A,C1, 1/3)
        let X = meet(AC1, plane(A1,B,D))
        let N = mid(A1, mid(B,C))
        seg AC1 A1M
    """))
    e = r.pts_exact
    assert e["M"] == ("1", "0", "0")
    assert e["O"] == ("1", "1", "0") == e["F"]
    assert e["H"] == ("2/3", "2/3", "2/3") == e["T"] == e["X"]
    assert e["N"] == ("1", "1/2", "1")
    assert r.fig.pts["H"] == (0.666667, 0.666667, 0.666667)
    assert r.fig.segs == {"AC1": ("A", "C1"), "A1M": ("A1", "M")}
    assert list(r.fig.pts)[-7:] == ["M", "O", "H", "F", "T", "X", "N"]  # declaration order


@pytest.mark.parametrize("stmt, needle", [
    ("let O = meet(AB, CD)", "parallel"),
    ("let O = meet(AB, C1D1)", "parallel"),
    ("let O = meet(AB, CC1)", "skew"),
    ("let O = meet(AB, plane(A1,B1,C1))", "parallel to the plane"),
    ("let E = foot(A, PQ)", "unknown point P"),
    ("let E = foot(A, AA)", "two different points"),
    ("let E = foot(A, plane(A,B,B1,C1))", "not coplanar"),
    ("let E = foot(C1, plane(A,B,M0))", "unknown point M0"),
    ("let E = centroid(A,B,C)", "unknown constructor"),
    ("let A = mid(B,C)", "defined twice"),
    ("let e = mid(B,C)", "not a point name"),
    ("let E = mid(B)", "wrong arguments"),
    ("let E = divide(A,B, 1/k)", "unknown name 'k'"),
    ("ask x = len(A,Z)", "unknown point Z"),
    ("ask x = dihedral(A, BC, B)", "lies on the edge"),
    ("ask x = ang(A,A,B)", "coincide"),
    ("ask x = cos(y)", "not a known angle"),
    ("ask x = perimeter(A,B,C)", "unknown measure"),
    ("ask pi = len(A,B)", "bad name"),
    ("prove c = tangent(AB, CD)", "unknown relation"),
    ("prove c = perp(AB)", "unknown relation"),
    ("check zz == 2", "no ask named zz"),
])
def test_statement_errors_carry_the_line(scene, stmt, needle):
    with pytest.raises(KernelError) as e:
        evaluate(scene(f"{CUBE}\n\n{stmt}"))
    assert e.value.line == 3 and needle in e.value.msg, e.value
    assert str(e.value).startswith("line 3: ")


def test_duplicate_names_and_bad_segs(scene):
    with pytest.raises(KernelError, match="defined twice"):
        evaluate(scene(f"{CUBE}\nask x = len(A,B)\nprove x = perp(AB, AD)"))
    with pytest.raises(KernelError, match="unknown point Q"):
        evaluate(scene(f"{CUBE}\nseg AQ"))
    with pytest.raises(KernelError, match="not an angle"):
        evaluate(scene(f"{CUBE}\nask d = len(A,B)\nask c = cos(d)"))


# ---------------------------------------------------------------- measures


def test_measures_on_a_cube(scene):
    r = evaluate(scene(f"""
        {CUBE}
        ask l1 = len(A,C1)
        ask l2 = len(AC1)
        ask a1 = ang(A,B,C)
        ask a2 = line_plane(AC1, plane(A,B,C,D))
        ask a3 = line_line(A1B, AC)
        ask a4 = line_line(A1B, B1C)
        ask a5 = dihedral(A1, BD, A)
        ask t5 = tan(a5)
        ask c2 = cos(a2)
        ask d1 = dist(A, plane(A1,B,D))
        ask d2 = dist(A1, BD)
        ask d3 = dist(A1B, B1C)
        ask d4 = dist(A, C)
        ask s1 = area(face(A1,B,D))
        ask s2 = area(A,B,C,D)
        ask v1 = volume(body)
        ask v2 = volume(A1,A,B,D)
    """))
    f = r.facts
    want = {"l1": "2*sqrt(3)", "l2": "2*sqrt(3)", "a1": "pi/2", "a2": "asin(sqrt(3)/3)", "a3": "pi/3", "a4": "pi/3",
            "a5": "acos(sqrt(3)/3)", "t5": "sqrt(2)", "c2": "sqrt(6)/3", "d1": "2*sqrt(3)/3", "d2": "sqrt(6)",
            "d3": "2*sqrt(3)/3", "d4": "2*sqrt(2)", "s1": "2*sqrt(3)", "s2": "4", "v1": "8", "v2": "4/3"}
    assert {k: v.exact for k, v in f.items()} == want
    kinds = {"l": "length", "a": "angle", "t": "scalar", "c": "scalar", "d": "length", "s": "area", "v": "volume"}
    assert all(v.kind == kinds[k[0]] for k, v in f.items())
    assert f["a1"].deg.spoken == "九十度" and f["a3"].deg.exact == "60"
    assert all((v.deg is None) == (v.kind != "angle") for v in f.values())
    assert all(abs(v.float - float(S(v.exact))) < 1e-9 for v in f.values())


def test_dihedral_is_obtuse_when_it_is(scene):
    """Half-plane method: B-PC-D of p01 is 120°, not the 60° a normal-vector formula may give."""
    r = evaluate(scene("""
        solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2
        ask obtuse = dihedral(B, PC, D)
        ask same   = dihedral(B, P, C, D)
        ask acute  = dihedral(P, BC, A)
        ask right  = dihedral(P, AB, D)
        ask flat   = dihedral(B, AC, D)
    """))
    f = r.facts
    assert f["obtuse"].exact == f["same"].exact == "2*pi/3"
    assert f["acute"].exact == "pi/4" and f["acute"].deg.spoken == "四十五度"
    assert f["right"].exact == "pi/2"
    assert f["flat"].exact == "pi" and f["flat"].deg.exact == "180"
    r = evaluate(scene("""
        solid cuboid base=rect(A,B,C,D; AB=2, AD=1) top=A1,B1,C1,D1 height=3
        ask w = dihedral(A1, BD, C)
        ask cw = cos(w)
    """))
    assert r.facts["w"].exact == "acos(-2/7)" and r.facts["w"].float > 1.5708
    assert r.facts["cw"].exact == "-2/7" and r.facts["cw"].spoken == "负七分之二"


def test_tan_of_a_right_angle_is_an_error(scene):
    with pytest.raises(KernelError, match="undefined"):
        evaluate(scene(f"{CUBE}\nask a = ang(A,B,C)\nask t = tan(a)"))


# ---------------------------------------------------------------- relations (three-valued)


def test_prove_proved_and_refuted(scene):
    r = evaluate(scene(f"""
        {CUBE}
        prove t1 = perp(AC1, plane(A1,B,D))
        prove t2 = perp(AC1, BD)
        prove t3 = perp(plane(A,C,C1), plane(B,D,D1))
        prove t4 = parallel(A1B, D1C)
        prove t5 = parallel(AB, plane(A1,B1,C1))
        prove t6 = parallel(plane(A1,B,D), plane(C,B1,D1))
        prove t7 = coplanar(A,C,C1,A1)
        prove t8 = eq(A1B, 2*sqrt(2))
        prove t9 = eq(ang(A1,B,D), pi/3)
        prove t10 = collinear(A, mid(A,C1), C1)
        prove f1 = perp(AB, AC)
        prove f2 = perp(AC, plane(A1,B,D))
        prove f3 = parallel(AB, AB1)
        prove f4 = parallel(AB, BA)
        prove f5 = parallel(AB, plane(A,B,C))
        prove f6 = parallel(plane(A,B,C), plane(B,C,D))
        prove f7 = coplanar(A,B,C,C1)
        prove f8 = eq(AB, AC)
        prove f9 = perp(plane(A1,B,D), plane(A,B,C))
    """))
    st = {k: p.status for k, p in r.proofs.items()}
    assert all(v == "proved" for k, v in st.items() if k.startswith("t")), st
    assert all(v == "refuted" for k, v in st.items() if k.startswith("f")), st
    assert r.proofs["t1"].spoken == "AC1 垂直于平面 A1BD"
    assert r.proofs["t8"].spoken == "A1B 等于二倍根号二" and r.proofs["t8"].board == r"$A_1B=2 \sqrt{2}$"
    assert r.proofs["t9"].spoken == "角 A1BD 等于三分之派"
    assert r.proofs["f1"].spoken == "AB 垂直于 AC"  # the claim is still readable when refuted


def test_holds_vocabulary(scene, call):
    k = Kernel()
    sc = scene(f"{CUBE}\nlet O = meet(AC, BD)\nask d = len(A,C1)")
    assert k.holds(sc, call("perp(AC, BD)")) is True
    assert k.holds(sc, call("rt(A,O,B)")) is True
    assert k.holds(sc, call("rt(A,B,C1)")) is True
    assert k.holds(sc, call("rt(A,C,C1)")) is True
    assert k.holds(sc, call("rt(B,A,C)")) is False
    assert k.holds(sc, call("par(AB, C1D1)")) is True
    assert k.holds(sc, call("parallel(AB, CC1)")) is False
    assert k.holds(sc, call("equal(AC, BD)")) is True
    assert k.holds(sc, call("eq(d, 2*sqrt(3))")) is True
    assert k.holds(sc, call("eq(len(A,O), sqrt(2))")) is True
    assert k.holds(sc, {"fn": "coplanar", "args": ["AC", "A1C1"], "kw": {}}) is True
    with pytest.raises(KernelError, match="unknown relation"):
        k.holds(sc, call("tangent(AB, CD)"))
    with pytest.raises(KernelError, match="unknown point"):
        k.holds(sc, call("perp(AB, XY)"))


# ---------------------------------------------------------------- checks


def test_check_compares_with_the_claimed_value(scene):
    r = evaluate(scene(f"""
        {CUBE}
        ask d = len(A,C1)
        ask th = line_plane(AC1, plane(A,B,C))
        ask s = sin(th)
        check d == sqrt(12)
        check s == 1/2
        check th == asin(1/sqrt(3))
    """))
    assert r.checks["d"].ok and r.checks["d"].expected == "2*sqrt(3)" == r.checks["d"].got
    assert r.checks["th"].ok
    c = r.checks["s"]
    assert not c.ok and c.expected == "1/2" and c.got == "sqrt(3)/3"
    assert r.facts["s"].exact == "sqrt(3)/3"  # the kernel value wins
    assert any("check s" in w and "kernel value kept" in w for w in r.warnings)


def test_check_accepts_degrees(scene):
    r = evaluate(scene("""
        solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2
        ask phi = dihedral(B, PC, D)
        check phi == 120°
    """))
    assert r.checks["phi"].ok and r.checks["phi"].expected == "2*pi/3"


# ---------------------------------------------------------------- parameters stay exact


PARAM_CUBE = """
    solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1
    param a > 0
    let O = meet(AC, BD)
    let H = foot(A, plane(A1,B,D))
    seg AC1
    ask d   = len(A,C1)
    ask th  = line_plane(AC1, plane(A,B,C,D))
    ask s   = sin(th)
    ask v   = volume(body)
    ask h   = dist(A, plane(A1,B,D))
    ask ar  = area(face(A1,B,D))
    ask phi = dihedral(A1, BD, A)
    prove c1 = perp(AC1, plane(A1,B,D))
    prove c2 = eq(A1B, sqrt(2)*a)
    prove c3 = eq(d, 2*a)
    prove c4 = eq(d, 2*sqrt(3))
    check d == sqrt(3)*a
    check v == a^3
"""


def test_parametric_cube_stays_exact(scene):
    r = evaluate(scene(PARAM_CUBE))
    assert r.params == {"a": 2.0}
    assert r.pts_exact["C1"] == ("a", "a", "a")
    assert r.pts_exact["O"] == ("a/2", "a/2", "0") and r.pts_exact["H"] == ("a/3", "a/3", "a/3")
    assert r.fig.pts["C1"] == (2.0, 2.0, 2.0)  # numeric instance for drawing
    f = r.facts
    assert f["d"].exact == "sqrt(3)*a" and f["d"].latex == r"\sqrt{3} a" and f["d"].spoken == "根号三 a"
    assert abs(f["d"].float - 2 * 3**0.5) < 1e-9  # at the instance a = 2
    assert f["th"].exact == "asin(sqrt(3)/3)" and f["s"].exact == "sqrt(3)/3"  # a cancels
    assert f["v"].exact == "a**3" and f["v"].spoken == "a 的立方"
    assert f["h"].exact == "sqrt(3)*a/3" and f["ar"].exact == "sqrt(3)*a**2/2"
    assert f["phi"].exact == "acos(sqrt(3)/3)"
    assert [r.proofs[k].status for k in ("c1", "c2", "c3", "c4")] == ["proved", "proved", "refuted", "refuted"]
    assert r.checks["d"].ok and r.checks["v"].ok and r.checks["v"].expected == "a**3"
    assert not r.warnings


def test_parametric_height_and_angle(scene):
    r = evaluate(scene("""
        solid pyramid apex=P base=rect(A,B,C,D; AB=2, AD=1) over=A height=h
        param h > 0
        ask x  = dihedral(P, BC, A)
        ask pc = len(P,C)
        ask t  = tan(x)
        prove c1 = perp(PA, plane(A,B,C))
        prove c2 = perp(PB, BC)
        prove c3 = perp(PC, BD)
    """))
    assert r.facts["pc"].exact == "sqrt(h**2 + 5)" and r.facts["pc"].float == 3.0
    assert same(r.facts["t"].exact, "h/2")
    x = r.facts["x"]
    assert "h" in x.exact and abs(x.deg.float - 45.0) < 1e-6 and "h" in x.deg.exact
    assert "circ" not in x.deg.latex  # no degree numeral for a symbolic angle
    assert [r.proofs[k].status for k in ("c1", "c2", "c3")] == ["proved", "proved", "refuted"]


def test_param_conditions(scene):
    r = evaluate(scene("""
        solid cuboid base=rect(A,B,C,D; AB=a, AD=b) top=A1,B1,C1,D1 height=c
        param a > 1
        param b > 0, < 2
        param c
        ask d = len(A,C1)
        prove p = eq(AB, AD)
    """))
    assert r.params == {"a": 3.0, "b": 1.0, "c": 2.0}
    assert same(r.facts["d"].exact, "sqrt(a**2 + b**2 + c**2)")
    assert r.proofs["p"].status == "refuted"  # not true for general a, b
    with pytest.raises(KernelError, match="cannot read the condition"):
        evaluate(scene("solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1\nparam a positive"))
    with pytest.raises(KernelError, match="declared twice"):
        evaluate(scene("solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1\nparam a > 0\nparam a > 0"))


def test_results_are_cached_and_isolated(scene):
    k = Kernel()
    sc = scene(PARAM_CUBE)
    r1 = k.evaluate(sc)
    r1.facts["d"].exact = "tampered"
    r2 = k.evaluate(sc)
    assert r2.facts["d"].exact == "sqrt(3)*a"
    assert k.solved(sc) is k.solved(sc)
