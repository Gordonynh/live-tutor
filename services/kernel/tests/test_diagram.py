"""diagram kernel (docs/V05-ARCH.md §2.3.3): one coordinate system for the whole drawing, scaled into
496 × 240 (scale rounded down to 0.01, coordinates to 0.1), y up; degenerate inputs, negative
coordinates, extreme aspect ratios; label sides chosen among 8 directions, deterministically."""

from __future__ import annotations

import pytest

from kernel import Kernel, KernelError
from kernel import diagram as dg


def item(name, kind, pts, label=None, r=None, deg=None, right=False) -> dict:
    return {"name": name, "kind": kind, "pts": pts, "r": r, "deg": deg, "right": right, "label": label}


def diagram(items=(), pts=()) -> dict:
    ln = iter(range(1, 99))
    return {"name": "S", "kind": "diagram",
            "pts": [{"name": n, "at": list(at), "line": next(ln)} for n, at in pts],
            "items": [{**it, "line": next(ln)} for it in items]}


CART = diagram(
    [item("car", "box", [[0, 0], [4, 2]], "小车"), item("f", "arrow", [[4, 1], [7, 1]], "$F$"),
     item("ground", "line", [[-1, 0], [9, 0]]), item("w1", "oval", [[0.5, -0.4], [1.3, 0.4]]),
     item("label1", "label", [[4, -0.6]], "光滑水平面")])


@pytest.fixture(scope="module")
def k():
    return Kernel()


def all_pts(fig):
    return list(fig.pts.values()) + [q for it in fig.items.values() for q in it.pts]


def test_whole_drawing_shares_one_scale(k):
    fig = k.evaluate(CART).fig
    # bounding box x: -1 .. 9 (W = 10), y: -0.6 .. 2 (H = 2.6): scale = min(49.6, 92.3) = 49.6
    assert (fig.scale, fig.w, fig.h) == (49.6, 496.0, 129.0)
    car, arrow, ground = fig.items["car"], fig.items["f"], fig.items["ground"]
    assert car.pts == [(49.6, 29.8), (248.0, 129.0)]
    assert arrow.pts[0] == (248.0, 79.4)  # the arrow starts on the box's right side: shared coordinates
    assert ground.pts == [(0.0, 29.8), (496.0, 29.8)]
    assert all(0 <= x <= fig.w and 0 <= y <= fig.h for x, y in all_pts(fig))
    assert list(fig.items) == ["car", "f", "ground", "w1", "label1"]  # declaration order


def test_labels_get_an_anchor_and_a_side(k):
    fig = k.evaluate(CART).fig
    car, arrow, lab = fig.items["car"], fig.items["f"], fig.items["label1"]
    assert car.side == "c" and car.at == (148.8, 79.4) and car.label[0].model_dump(exclude_none=True) == {"t": "text", "s": "小车"}
    assert arrow.side not in ("c", None) and arrow.label[0].t == "math" and arrow.label[0].s == "F"
    assert lab.side == "c"  # the declared anchor is 0.6 below the ground: nothing in the way
    assert lab.at == lab.pts[0]
    assert fig.items["ground"].label is None and fig.items["ground"].side is None


def test_label_on_a_line_moves_off_it(k):
    fig = k.evaluate(diagram([item("g", "line", [[0, 0], [10, 0]]), item("t", "label", [[5, 0]], "水平面")])).fig
    assert fig.items["t"].side not in ("c", "e", "w")


def test_deterministic(k):
    a = Kernel().evaluate(CART).fig.model_dump_json()
    b = Kernel().evaluate(CART).fig.model_dump_json()
    assert a == b


def test_negative_coordinates_and_extreme_aspect(k):
    fig = k.evaluate(diagram([item("l", "line", [[-1000, -3], [1000, -3]], "长")])).fig
    assert fig.w == 496.0 and fig.h == 0.0 and fig.scale == 0.248
    fig = k.evaluate(diagram([item("l", "line", [[0, -5000], [0.01, 5000]])])).fig
    assert fig.h <= 240 and fig.w <= 496 and fig.scale == 0.024
    fig = k.evaluate(diagram([item("b", "box", [[-3, -2], [-1, -1]])])).fig
    assert fig.items["b"].pts == [(0.0, 0.0), (fig.w, fig.h)] and (fig.w, fig.h) == (480.0, 240.0)


def test_degenerate_point_set(k):
    fig = k.evaluate(diagram([item("t", "label", [[3, 3]], "只有一个点")])).fig
    assert (fig.scale, fig.w, fig.h) == (1.0, 0.0, 0.0) and fig.items["t"].pts == [(0.0, 0.0)]
    assert fig.items["t"].side == "c"


def test_named_points_poly_angle_arc(k):
    sc = diagram([item("tri", "poly", ["A", "B", "C"]), item("th", "angle", ["B", "A", "C"], "$\\theta$", right=True),
                  item("a", "arc", ["A"], r=1, deg=[0, 90])],
                 pts=[("A", (0, 0)), ("B", (4, 0)), ("C", (0, 3))])
    fig = k.evaluate(sc).fig
    assert fig.pts["A"] == (0.0, 0.0) and fig.items["th"].right and fig.items["th"].pts[1] == fig.pts["A"]
    arc = fig.items["a"].pts
    assert arc[0] == (80.0, 0.0) and arc[-1] == (0.0, 80.0) and len(arc) >= 10  # 10° steps, scale 80
    assert fig.items["th"].side == "ne"  # the bisector of a right angle at the origin opening up-right


def test_scale_quantisation():
    assert dg.quantise_scale(49.6) == 49.6 and dg.quantise_scale(92.307) == 92.3
    assert dg.quantise_scale(0.2489) == 0.248 and dg.quantise_scale(0.00496) == 0.00496 and dg.quantise_scale(float("inf")) == 1.0 and dg.quantise_scale(0) == 1.0


@pytest.mark.parametrize("sc, words", [
    (diagram([item("a", "angle", ["A", "A", "B"])], pts=[("A", (0, 0)), ("B", (1, 0))]), "退化"),
    (diagram([item("a", "arc", [[0, 0]], r=0, deg=[0, 90])]), "半径"),
    (diagram([item("p", "poly", ["Z", [0, 0], [1, 1]])]), "没有用 pt 声明"),
    (diagram([item("b", "box", [[0, 0], [1, 1]]), item("b", "line", [[0, 0], [1, 1]])]), "两次"),
])
def test_errors(k, sc, words):
    with pytest.raises(KernelError, match=words):
        k.evaluate(sc)


def test_holds_is_refused(k, call):
    with pytest.raises(KernelError, match="示意图"):
        k.holds(CART, call("eq(1, 1)"))


def test_parser_output_evaluates(k):
    bs = pytest.importorskip("boardscript")
    s = bs.parse('fig S diagram\n  pt A (0, 1.5)\n  box car (0,0) (4,2) "小车"\n  arrow f (4,1) (7,1) "$F$"\n'
                 '  line ground (-1,0) (9,0)\n  arc a A 1 0 90\n  label "光滑水平面" at (4,-0.6)\n')
    fig = k.evaluate(s.scenes[0]).fig
    assert fig.kind == "diagram" and set(fig.items) == {"car", "f", "ground", "a", "label1"}
    assert fig.w <= 496 and fig.h <= 240
