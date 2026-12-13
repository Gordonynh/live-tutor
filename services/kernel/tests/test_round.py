"""Solids of revolution (2026-12): ``solid cylinder|cone|frustum`` in a solid3d scene (rims, measures, the segments a
lesson may show) and their lateral nets in a plane2d scene (``NetDecl.cut``, laid out by ``plane.unfold_round``).

Classic answers: a cylinder r = 1, h = pi, from A on the base to B on the top circle half a turn away: sqrt(pi^2 + pi^2);
a cone r = 1, l = 3: the sector angle is 120 degrees and once round from A back to A is 3*sqrt(3)."""

from __future__ import annotations

import pytest

from kernel import KernelError
from kernel.engine import Kernel


def C(fn, *args, **kw):
    return {"fn": fn, "args": list(args), "kw": kw}


def solid(template, args, asks=(), lets=(), params=()):
    return {"name": "F", "kind": "solid3d", "solid": {"template": template, "args": args, "line": 2},
            "params": [{"name": p, "cond": "> 0", "line": 1} for p in params],
            "lets": [{"name": n, "expr": e, "line": 3} for n, e in lets],
            "segs": [], "asks": [{"name": n, "expr": e, "line": 4 + i} for i, (n, e) in enumerate(asks)],
            "proves": [], "checks": []}


def net(cut, axis, names, coords, asks=(), lets=(), items=(), laps=None, given=None):
    d = {"solid": "F", "faces": [], "cut": cut, "axis": axis, "names": [names], "coords": coords, "line": 2}
    if laps:
        d["laps"] = laps
    if given:
        d["given"] = given
    return {"name": "N", "kind": "plane2d", "pts": [], "net": d,
            "lets": [{"name": n, "expr": e, "line": 3} for n, e in lets],
            "items": [{"name": n, "kind": "seg", "pts": p, "expr": None, "right": False, "line": 4} for n, p in items],
            "asks": [{"name": n, "expr": e, "line": 5 + i} for i, (n, e) in enumerate(asks)], "proves": [], "checks": []}


@pytest.fixture(scope="module")
def k():
    return Kernel()


CYL = solid("cylinder", {"base": C("circle", "O", r="1"), "top": "O1", "height": "pi", "rim": [C("A", "0")],
                         "rim2": [C("A1", "0"), C("B", "180")]},
            asks=[("v", C("volume", "body")), ("lat", C("lateral", "body")), ("s", C("area", "body")),
                  ("l", C("slant", "body")), ("arc1", C("arc", "A1", "B")), ("ab", C("len", "A", "B"))])
CONE = solid("cone", {"base": C("circle", "O", r="1"), "apex": "P", "slant": "3", "rim": [C("A", "0"), C("B", "120")]},
             asks=[("v", C("volume", "body")), ("lat", C("lateral", "body")), ("s", C("area", "body")),
                   ("arc1", C("arc", "A", "B")), ("pa", C("len", "P", "A"))])


def test_cylinder_points_measures_and_segments(k):
    r = k.evaluate(CYL)
    assert r.pts_exact["B"] == ("-1", "0", "pi") and r.pts_exact["O1"] == ("0", "0", "pi")
    facts = {n: f.exact for n, f in r.facts.items()}
    assert facts == {"v": "pi**2", "lat": "2*pi**2", "s": "2*pi*(1 + pi)", "l": "pi", "arc1": "pi",
                     "ab": "sqrt(4 + pi**2)"}
    fig = r.fig
    assert fig.faces == [] and fig.round.kind == "cylinder" and fig.round.r == fig.round.r2 == 1.0
    assert fig.round.pts == ["O", "O1", "A", "A1", "B"]
    assert {"OO1", "AA1", "OA", "O1A1", "O1B"} == set(fig.segs)  # axis, generatrix at A, radii


def test_cone_from_slant_height(k):
    r = k.evaluate(CONE)
    assert r.pts_exact["P"] == ("0", "0", "2*sqrt(2)") and r.pts_exact["B"] == ("-1/2", "sqrt(3)/2", "0")
    facts = {n: f.exact for n, f in r.facts.items()}
    assert facts == {"v": "2*sqrt(2)*pi/3", "lat": "3*pi", "s": "4*pi", "arc1": "2*pi/3", "pa": "3"}
    assert {"OP", "PA", "PB", "OA", "OB"} == set(r.fig.segs) and r.fig.round.r2 == 0.0


def test_frustum_measures(k):
    r = k.evaluate(solid("frustum", {"base": C("circle", "O", r="2"), "top": C("circle", "O1", r="1"), "slant": "2",
                                     "rim": [C("A", "0")], "rim2": [C("A1", "0")]},
                         asks=[("h", C("len", "O", "O1")), ("lat", C("lateral", "body")), ("v", C("volume", "body")),
                               ("l", C("slant", "body"))]))
    assert {n: f.exact for n, f in r.facts.items()} == {"h": "sqrt(3)", "lat": "6*pi", "v": "7*sqrt(3)*pi/3", "l": "2"}
    assert "AA1" in r.fig.segs


def test_params_and_points_built_on_the_surface(k):
    r = k.evaluate(solid("cone", {"base": C("circle", "O", r="a"), "apex": "P", "height": "2*a", "rim": [C("A", "90")]},
                         asks=[("lat", C("lateral", "body"))], lets=[("M", C("mid", "P", "A"))], params=["a"]))
    assert r.facts["lat"].exact == "sqrt(5)*pi*a**2" and r.pts_exact["M"] == ("0", "a/2", "a")


@pytest.mark.parametrize("template, args, msg", [
    ("cylinder", {"base": C("circle", "O", r="1"), "top": "O1"}, "height=… or slant=…"),
    ("cylinder", {"base": C("circle", "O", r="1"), "top": "O1", "slant": "2"}, "give height"),
    ("cone", {"base": C("circle", "O", r="2"), "apex": "P", "slant": "1"}, "slant height must be longer"),
    ("cone", {"base": C("circle", "O", r="1"), "apex": "P", "height": "1", "rim2": [C("B", "0")]}, "no top circle"),
    ("frustum", {"base": C("circle", "O", r="1"), "top": C("circle", "O1", r="1"), "height": "1"}, "that is a cylinder"),
    ("cone", {"base": C("square", "A", "B", "C", "D", side="1"), "apex": "P", "height": "1"}, "base=circle"),
    ("cone", {"base": C("circle", "O", r="1"), "apex": "P", "height": "1", "rim": [C("O", "0")]}, "defined twice"),
    ("cone", {"base": C("circle", "O", r="1"), "apex": "P", "height": "1", "over": "center"}, "unknown argument"),
])
def test_round_errors(k, template, args, msg):
    with pytest.raises(KernelError) as e:
        k.evaluate(solid(template, args))
    assert msg in str(e.value)


def test_arc_and_lateral_need_a_round_solid(k):
    with pytest.raises(KernelError):
        k.evaluate(solid("cone", {"base": C("circle", "O", r="1"), "apex": "P", "height": "1", "rim": [C("A", "0")]},
                         asks=[("x", C("arc", "A", "P"))]))
    cube = solid("cube", {"base": C("square", "A", "B", "C", "D", side="2"), "top": ["A1", "B1", "C1", "D1"]},
                 asks=[("s", C("area", "body"))])
    assert k.evaluate(cube).facts["s"].exact == "24"  # area(body) of a polyhedron: its whole surface
    with pytest.raises(KernelError):
        k.evaluate({**cube, "asks": [{"name": "x", "expr": C("lateral", "body"), "line": 4}]})


# ------------------------------------------------------------------ lateral nets (plane2d)

CYL_XYZ = {"O": ["0", "0", "0"], "O1": ["0", "0", "pi"], "A": ["1", "0", "0"], "A1": ["1", "0", "pi"],
           "B": ["-1", "0", "pi"]}
CONE_XYZ = {"O": ["0", "0", "0"], "P": ["0", "0", "2*sqrt(2)"], "A": ["1", "0", "0"], "B": ["-1/2", "sqrt(3)/2", "0"],
            "M": ["1/2", "0", "sqrt(2)"]}


def test_cylinder_half_turn(k):
    r = k.evaluate(net(["A", "A1"], ["O", "O1", "cylinder"], ["A", "A1", "B", "A'", "A1'"], CYL_XYZ,
                       asks=[("ab", C("len", "A", "B")), ("s", C("area", "AA'A1'A1"))], items=[("AB", ["A", "B"])]))
    assert r.facts["ab"].exact == "sqrt(2)*pi"  # sqrt(pi^2 + pi^2)
    assert r.facts["s"].exact == "2*pi**2"
    assert r.pts_exact == {"A": ("0", "0"), "A1": ("0", "pi"), "B": ("pi", "pi"), "A'": ("2*pi", "0"),
                           "A1'": ("2*pi", "pi")}
    assert r.fig.items["AA'A1'A1"].kind == "poly"


def test_cone_once_round_is_three_root_three(k):
    r = k.evaluate(net(["P", "A"], ["O", "P", "cone"], ["P", "A", "M", "B", "A'", "M'"], CONE_XYZ,
                       asks=[("apa", C("ang", "A", "P", "A'")), ("aa", C("len", "A", "A'")), ("am", C("len", "A", "M'")),
                             ("s", C("area", "PAA'"))]))
    f = {n: x.exact for n, x in r.facts.items()}
    assert f["apa"] == "2*pi/3" and r.facts["apa"].deg.exact == "120"
    assert f["aa"] == "3*sqrt(3)" and f["am"] == "3*sqrt(7)/2" and f["s"] == "3*pi"
    assert r.pts_exact["P"] == ("0", "0") and r.pts_exact["A"] == ("-3*sqrt(3)/2", "-3/2")
    item = r.fig.items["PAA'"]
    assert item.kind == "sector" and item.arcs == [1] and item.path[0][0] == item.path[0][-1]
    assert r.fig.pts["A"].x < r.fig.pts["A'"].x  # going round counter-clockwise is going right


def test_angles_that_atan2_cannot_simplify(k):
    import sympy as sp

    t = sp.pi * 100 / 180
    xyz = {**CONE_XYZ, "B": [str(sp.cos(t)), str(sp.sin(t)), "0"]}
    r = k.evaluate(net(["P", "A"], ["O", "P", "cone"], ["P", "A", "B", "A'"], xyz, asks=[("pb", C("ang", "A", "P", "B"))]))
    # 100 degrees of the base are 100/3 degrees of the sector, and the position stays exact (no atan2 left)
    assert r.pts_exact["B"] == ("-3*cos(19*pi/54)", "-3*sin(19*pi/54)")
    assert r.facts["pb"].float == pytest.approx(float(sp.pi * 100 / 3 / 180))


def test_cylinder_wound_twice(k):
    names = ["A", "A1", "B", "A'", "A1'", "B'", "A''", "A1''"]
    r = k.evaluate(net(["A", "A1"], ["O", "O1", "cylinder"], names, CYL_XYZ, laps=2, asks=[("w", C("len", "A", "A1''"))]))
    assert r.facts["w"].exact == "sqrt(17)*pi" and r.pts_exact["B'"] == ("3*pi", "pi")


def test_frustum_annular_sector(k):
    xyz = {"O": ["0", "0", "0"], "O1": ["0", "0", "sqrt(3)"], "A": ["2", "0", "0"], "A1": ["1", "0", "sqrt(3)"]}
    r = k.evaluate(net(["A", "A1"], ["O", "O1", "frustum"], ["A", "A1", "A'", "A1'"], xyz,
                       asks=[("s", C("area", "AA'A1'A1")), ("aa", C("len", "A", "A'"))]))
    assert r.facts["s"].exact == "6*pi" and r.facts["aa"].exact == "8"  # a half annulus, radii 4 and 2
    assert r.fig.items["AA'A1'A1"].arcs == [0, 2]


def test_net_with_a_param_value(k):
    xyz = {"O": ["0", "0", "0"], "O1": ["0", "0", "h"], "A": ["1", "0", "0"], "A1": ["1", "0", "h"]}
    r = k.evaluate(net(["A", "A1"], ["O", "O1", "cylinder"], ["A", "A1", "A'", "A1'"], xyz, given={"h": "2"},
                       asks=[("d", C("len", "A", "A1'"))]))
    assert r.facts["d"].exact == "2*sqrt(1 + pi**2)"


@pytest.mark.parametrize("names, msg", [
    (["P", "A", "A'", "O"], "不在圆锥的侧面上"),
    (["P", "A", "A''"], "撇太多"),
    (["P", "A"], "没有算出来"),
    (["P", "P'", "A", "A'"], "只有一个"),
])
def test_net_errors(k, names, msg):
    with pytest.raises(KernelError) as e:
        k.evaluate(net(["P", "A"], ["O", "P", "cone"], names, CONE_XYZ))
    assert msg in str(e.value)
