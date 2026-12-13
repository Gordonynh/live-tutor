"""plane2d ``net`` (2026-12, 展开图): a chain of faces of a solid laid out flat from the solid's exact lengths
(``kernel.plane.unfold``). The compiler fills ``names`` and ``coords``; these scenes write them by hand."""

from __future__ import annotations

import pytest

from contracts import PlaneScene
from kernel import plane
from kernel.errors import KernelError

OCTA = {"E": ["0", "0", "h"], "B": ["1", "-1", "0"], "C": ["1", "1", "0"], "D": ["-1", "1", "0"]}
CUBE = {"A": ["0", "0", "0"], "B": ["2", "0", "0"], "C": ["2", "2", "0"], "D": ["0", "2", "0"],
        "A1": ["0", "0", "2"], "B1": ["2", "0", "2"], "C1": ["2", "2", "2"], "D1": ["0", "2", "2"]}


def scene(net: dict, items=(), asks=(), checks=()) -> PlaneScene:
    return PlaneScene.model_validate({
        "name": "N", "kind": "plane2d", "pts": [], "lets": [], "proves": [],
        "items": [{"expr": None, "right": False, **i} for i in items],
        "asks": list(asks), "checks": list(checks), "net": {"solid": "F", "line": 2, **net}})


def octa(h: str = "sqrt(2)", **kw) -> PlaneScene:
    return scene({"faces": [["E", "B", "C"], ["E", "C", "D"]], "names": [["E", "B", "C"], ["E", "C", "D'"]],
                  "given": {"h": h}, "coords": OCTA},
                 items=[{"name": "BD'", "kind": "seg", "pts": ["B", "D'"], "line": 3}],
                 asks=[{"name": "bed", "expr": {"fn": "ang", "args": ["B", "E", "D'"], "kw": {}}, "line": 4},
                       {"name": "bd", "expr": {"fn": "len", "args": ["B", "D'"], "kw": {}}, "line": 5}], **kw)


def test_octahedron_unfolds_into_a_rhombus_of_two_equilateral_triangles():
    r = plane.evaluate(octa())
    assert r.facts["bed"].exact == "2*pi/3" and r.facts["bed"].deg.latex == "120^\\circ"
    assert r.facts["bd"].exact == "2*sqrt(3)"
    # the shared edge EC upright, E (higher in the solid) on top, face EBC on the left, D' on the right
    assert r.pts_exact == {"C": ("0", "0"), "E": ("0", "2"), "B": ("-sqrt(3)", "1"), "D'": ("sqrt(3)", "1")}
    assert list(r.fig.items) == ["EBC", "ECD'", "BD'"] and r.fig.items["ECD'"].kind == "poly"
    assert r.fig.pts["D'"].tex == "D'" and r.fig.pts["D'"].side in ("e", "ne", "se")


def test_the_height_changes_the_net():
    r = plane.evaluate(octa("1"))  # flatter pyramids: lateral edge sqrt(3), cos of the apex angle 1/3
    assert r.facts["bd"].exact == "4*sqrt(6)/3"
    assert r.facts["bed"].float > 2.0944  # more than 120 degrees


def test_a_param_without_a_value_is_an_error():
    with pytest.raises(KernelError, match="还含参数"):
        plane.evaluate(scene({"faces": [["E", "B", "C"], ["E", "C", "D"]], "names": [["E", "B", "C"], ["E", "C", "D'"]],
                              "given": {}, "coords": OCTA}))


def test_cube_lateral_strip_comes_back_round_as_a_rectangle():
    faces = [["A", "B", "B1", "A1"], ["B", "C", "C1", "B1"], ["C", "D", "D1", "C1"], ["D", "A", "A1", "D1"]]
    names = [["A", "B", "B1", "A1"], ["B", "C'", "C1'", "B1"], ["C'", "D'", "D1'", "C1'"], ["D'", "A'", "A1'", "D1'"]]
    r = plane.evaluate(scene({"faces": faces, "names": names, "coords": CUBE},
                             asks=[{"name": "d", "expr": {"fn": "len", "args": ["A", "A1'"], "kw": {}}, "line": 3},
                                   {"name": "w", "expr": {"fn": "len", "args": ["A", "A'"], "kw": {}}, "line": 4}]))
    assert r.facts["w"].exact == "8"  # four sides of 2 in a row
    assert r.facts["d"].exact == "2*sqrt(17)"  # the classic: once round the lateral surface from A up to A1
    ys = {k: v[1] for k, v in r.pts_exact.items()}
    assert {ys[k] for k in ("A", "B", "C'", "D'", "A'")} == {"0"} and {ys[k] for k in ("A1", "B1", "C1'", "D1'", "A1'")} == {"2"}


def test_horizontal_hinge_lies_flat_with_the_lower_face_below():
    # top face A1B1C1D1 unfolded onto the front face ABB1A1 about A1B1 (both ends at the same height)
    faces = [["A", "B", "B1", "A1"], ["A1", "B1", "C1", "D1"]]
    names = [["A", "B", "B1", "A1"], ["A1", "B1", "C1'", "D1'"]]
    r = plane.evaluate(scene({"faces": faces, "names": names, "coords": CUBE},
                             asks=[{"name": "d", "expr": {"fn": "len", "args": ["A", "C1'"], "kw": {}}, "line": 3}]))
    y = {k: p.y for k, p in r.fig.pts.items()}
    assert y["A"] < y["A1"] < y["D1'"]  # front face below the hinge, the top face above it
    assert r.facts["d"].exact == "2*sqrt(5)"


def test_names_must_match_along_the_hinge():
    with pytest.raises(KernelError, match="不一致"):
        plane.evaluate(scene({"faces": [["E", "B", "C"], ["E", "C", "D"]], "names": [["E", "B", "C"], ["E", "X", "D'"]],
                              "given": {"h": "sqrt(2)"}, "coords": OCTA}))
