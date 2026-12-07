"""The numeric side of ``kernel.func``: window, ticks and curve sampling (``kernel/func_plot.py``).
None of these numbers is normative one by one (docs/V02-ARCH.md §4.1, §6); the properties are:
key points are samples bit for bit, arcs cut at piece boundaries join up, branches end on the
window border, sampling is denser where the curve bends, a discontinuity is never bridged."""

from __future__ import annotations

import math

import pytest

from kernel import Kernel
from kernel import func_plot as fp

WIN = {"x0": -2.6, "x1": 2.6, "y0": -1.6, "y1": 3.6}


def fn(name: str, body: str, *more: dict, span: tuple | None = None, lets: tuple = (), asks: tuple = ()) -> dict:
    """A small plot2d scene: one func, its derivative g, optional span / asks / points."""
    line = iter(range(3, 99))
    call = lambda f, *a: {"fn": f, "args": list(a), "kw": {}}  # noqa: E731
    return {
        "name": "G", "kind": "plot2d",
        "funcs": [{"name": name, "var": "x", "expr": body, "line": 1},
                  {"name": "g", "var": "x", "expr": call("deriv", name), "line": 2}],
        "span": None if span is None else {"lo": span[0], "hi": span[1], "closed": [True, True], "line": next(line)},
        "asks": [{"name": n, "expr": call(*c), "line": next(line)} for n, c in asks],
        "lets": [{"name": n, "expr": call("at", name, x), "line": next(line)} for n, x in lets],
        "proves": [], "checks": [],
    }


def flat(paths) -> list:
    return [p for path in paths for p in path]


def check_paths(paths, win, f=None, tol=2e-3) -> None:
    for path in paths:
        assert len(path) >= 2 and all(a[0] < b[0] for a, b in zip(path, path[1:]))
        assert all(win["x0"] <= x <= win["x1"] and win["y0"] <= y <= win["y1"] for x, y in path)
        assert max(b[0] - a[0] for a, b in zip(path, path[1:])) <= (win["x1"] - win["x0"]) / 40
        if f is not None:
            assert all(abs(f(x) - y) < tol for x, y in path)


# ---------------------------------------------------------------- p03


def test_p03_branches_end_on_the_border(golden):
    fig = Kernel().evaluate(golden("p03.scene.json")).fig
    w = fig.window.model_dump()
    (f_path,) = fig.curves["f"].paths
    assert (f_path[0][1], f_path[-1][1]) == (w["y0"], w["y1"])  # comes in through the bottom, leaves through the top
    left, right = fig.curves["g"].paths  # the parabola dips below the window between its two branches
    assert (left[0][1], left[-1][1], right[0][1], right[-1][1]) == (w["y1"], w["y0"], w["y0"], w["y1"])
    assert left[-1][0] < 0 < right[0][0]
    check_paths(fig.curves["f"].paths, w, lambda x: x**3 - 3 * x + 1)
    check_paths(fig.curves["g"].paths, w, lambda x: 3 * x * x - 3)
    assert sum(len(p) for c in fig.curves.values() for p in c.paths) < 400  # a few kilobytes of JSON, not more


def test_p03_arcs_cut_at_piece_boundaries_join_up(golden):
    """What the runtime does for ``arc(f,i)``: keep the samples with x inside the piece."""
    fig = Kernel().evaluate(golden("p03.scene.json")).fig
    (path,) = fig.curves["f"].paths
    arcs = []
    for piece in fig.pieces["f"]:
        lo = fig.window.x0 if piece.x0 is None else piece.x0
        hi = fig.window.x1 if piece.x1 is None else piece.x1
        arcs.append([p for p in path if lo <= p[0] <= hi])
    assert all(len(a) >= 2 for a in arcs)
    assert arcs[0][-1] == arcs[1][0] == (-1.0, 3.0) and arcs[1][-1] == arcs[2][0] == (1.0, -1.0)
    assert arcs[0] + arcs[1][1:] + arcs[2][1:] == path


# ---------------------------------------------------------------- key points


def test_irrational_key_points_are_samples_bit_for_bit():
    r = Kernel().evaluate(fn("f", "x**3-6*x", span=("-2", "5/2"), asks=(("x1", ("root", "g", "1")), ("x2", ("root", "g", "2"))),
                             lets=(("A", "x1"), ("B", "x2"), ("C", "1/3"))))
    fig = r.fig
    samples = flat(fig.curves["f"].paths)
    root2 = math.sqrt(2)
    assert (fig.pts["A"].x, fig.pts["B"].x) == (-root2, root2) and fig.pieces["f"][1].x1 == root2
    for p in fig.pts.values():  # not rounded to four decimals: equal to pts / pieces / span as floats
        assert (p.x, p.y) in samples
    assert (fig.span.x0, 4.0) in samples and (fig.span.x1, 2.5**3 - 15) in samples
    assert (1 / 3, 1 / 27 - 2) in samples
    others = [p for p in samples if p[0] not in {-root2, root2, 1 / 3}]
    assert all(round(x, 4) == x and round(y, 4) == y for x, y in others)
    check_paths(fig.curves["f"].paths, fig.window.model_dump(), lambda x: x**3 - 6 * x)
    path = fig.curves["f"].paths[0]
    mid = [p for p in path if -root2 <= p[0] <= root2]  # arc(f,2) starts and ends exactly on A and B
    assert mid[0] == (-root2, fig.pts["A"].y) and mid[-1] == (root2, fig.pts["B"].y)


def test_a_key_replaces_the_grid_sample_next_to_it():
    line = lambda x: 0.5 * x  # noqa: E731
    plain = fp.sample_curve(line, WIN, {})
    assert len(plain) == 1 and len(plain[0]) == fp.GRID + 1  # a straight line needs no refinement
    x = plain[0][10][0] + 1e-6  # closer to a grid sample than the four decimals can tell apart
    keyed = fp.sample_curve(line, WIN, {x: line(x), 1.23456789: line(1.23456789), 99.0: 49.5})
    xs = [p[0] for p in keyed[0]]
    assert x in xs and plain[0][10][0] not in xs and 1.23456789 in xs and 99.0 not in xs
    assert len(xs) == fp.GRID + 2 and xs == sorted(set(xs))


# ---------------------------------------------------------------- adaptive sampling


def test_sampling_is_denser_where_the_curve_bends():
    bend = lambda x: 3.0 * math.exp(-40 * x * x)  # noqa: E731  (a narrow bump at 0, flat elsewhere)
    (path,) = fp.sample_curve(bend, WIN, {})
    near = [p for p in path if abs(p[0]) < 0.4]
    far = [p for p in path if abs(p[0]) > 1.0]
    assert len(near) / 0.8 > 1.8 * len(far) / 3.2  # samples per unit of x
    assert len(far) == sum(1 for i in range(fp.GRID + 1) if abs(-2.6 + 5.2 * i / fp.GRID) > 1.0)  # the flat part: grid only
    assert len(path) < 4 * (fp.GRID + 1)
    for a, b in zip(path, path[1:]):  # the polyline stays close to the curve between samples
        m = (a[0] + b[0]) / 2
        assert abs(bend(m) - (a[1] + b[1]) / 2) < 3 * fp.BEND * (WIN["y1"] - WIN["y0"])
    check_paths([path], WIN, bend, tol=1e-4)


def test_a_narrow_dip_into_the_window_is_not_missed():
    spike = lambda x: 10.0 - 12.0 * math.exp(-((x - 0.3331) ** 2) / 2e-4)  # noqa: E731  (above the window, but for one dip)
    paths = fp.sample_curve(spike, WIN, {0.3331: spike(0.3331)})
    assert len(paths) == 1 and min(y for _, y in paths[0]) == pytest.approx(-1.6)
    assert paths[0][0][1] == WIN["y1"]  # in through the top, down past the key point, out through the bottom
    assert (0.3331, -2.0) not in paths[0]  # the key itself is below the window


# ---------------------------------------------------------------- discontinuities and domain ends


def test_a_pole_gives_two_branches_that_leave_through_the_border():
    fig = Kernel().evaluate(fn("f", "1/x")).fig
    w = fig.window.model_dump()
    left, right = fig.curves["f"].paths
    assert left[-1][0] < 0 < right[0][0] and (left[-1][1], right[0][1]) == (w["y0"], w["y1"])
    check_paths([left, right], w, lambda x: 1 / x, tol=0.02)  # steep near the pole: x has four decimals
    assert [p.tex for p in fig.pieces["f"]] == [r"(-\infty,0)", r"(0,+\infty)"]


def test_tangent_branches_without_a_listed_domain():
    r = Kernel().evaluate(fn("f", "tan(x)"))
    paths = r.fig.curves["f"].paths
    assert len(paths) == 3 and "f" not in r.fig.pieces  # sampled numerically; no pieces, with a warning
    for path in paths:
        assert all(b[1] > a[1] for a, b in zip(path, path[1:]))  # each branch rises, none jumps back down
    assert any("no monotonic pieces for f" in w for w in r.warnings)


def test_the_end_of_the_domain_is_a_sample():
    fig = Kernel().evaluate(fn("f", "sqrt(x-1)", lets=(("A", "5"),))).fig
    (path,) = fig.curves["f"].paths
    assert path[0] == (1.0, 0.0) and path[-1][0] == fig.window.x1  # starts where the root starts
    fig = Kernel().evaluate(fn("f", "ln(x)", lets=(("A", "e"),))).fig
    (path,) = fig.curves["f"].paths
    assert path[0][1] == fig.window.y0 and path[0][0] > 0  # falls out through the bottom before x = 0
    assert (math.e, 1.0) in path


def test_a_jump_is_not_bridged():
    step = lambda x: -1.0 if x < 0.1234 else 1.0  # noqa: E731
    low, high = fp.sample_curve(step, WIN, {})
    assert {y for _, y in low} == {-1.0} and {y for _, y in high} == {1.0}
    assert low[-1][0] < 0.1234 <= high[0][0] and high[0][0] - low[-1][0] < (WIN["x1"] - WIN["x0"]) / 500
    steep = lambda x: 40.0 * x  # noqa: E731  (a steep line is one path, not a jump)
    (path,) = fp.sample_curve(steep, WIN, {})
    assert (path[0][1], path[-1][1]) == (WIN["y0"], WIN["y1"])
    hole = lambda x: None if 0 <= x <= 1 else x  # noqa: E731  (undefined in between: two paths, ends inside the window)
    a, b = fp.sample_curve(hole, WIN, {})
    assert a[-1][0] <= 0 and a[-1][1] == pytest.approx(0, abs=1e-3) and b[0] == pytest.approx((1, 1), abs=1e-3)


# ---------------------------------------------------------------- window and ticks


def test_guided_window_keeps_points_and_span_in_view():
    fig = Kernel().evaluate(fn("f", "x**3-6*x", span=("-2", "3"), lets=(("A", "-2"), ("B", "3"), ("C", "sqrt(2)")))).fig
    w = fig.window
    xs = [p.x for p in fig.pts.values()] + [fig.span.x0, fig.span.x1]
    ys = [p.y for p in fig.pts.values()] + [0.0]
    for lo, hi, vals in ((w.x0, w.x1, xs), (w.y0, w.y1, ys)):
        size = max(vals) - min(vals)
        assert lo <= min(vals) - 0.08 * size and hi >= max(vals) + 0.08 * size and hi - lo <= 2.2 * size
    assert {t.tex for t in fig.xticks} == {"-2", "-1", "1", "2", "3"} and all(t.v != 0 for t in fig.yticks)
    assert all(float(t.tex) == t.v and w.y0 <= t.v <= w.y1 for t in fig.yticks)
    step = fig.yticks[1].v - fig.yticks[0].v
    assert step in (2.0, 5.0) and len(fig.yticks) <= 13  # more than 12 units tall: every second integer at most


def test_unguided_window_looks_at_the_curve():
    fig = Kernel().evaluate(fn("f", "x**2+1")).fig  # one stationary point, no points, no span
    w = fig.window
    assert w.x0 < -2 and w.x1 > 2 and w.y0 < 0 and w.y1 > 5
    (path,) = fig.curves["f"].paths
    assert path[-1][0] - path[0][0] > 0.6 * (w.x1 - w.x0)  # most of the width shows the parabola
    flat_fig = Kernel().evaluate(fn("f", "5")).fig
    assert flat_fig.window.y0 < 0 and flat_fig.window.y1 > 5 and len(flat_fig.curves["f"].paths[0]) == fp.GRID + 1


@pytest.mark.parametrize("a, b, want", [
    (-2.6, 2.6, [-2, -1, 1, 2]), (-0.4, 0.4, []), (0.0, 3.0, [1, 2, 3]), (-13.0, 13.0, [-10, -5, 5, 10]),
    (-12.0, 12.0, [-12, -10, -8, -6, -4, -2, 2, 4, 6, 8, 10, 12]),
    (-1.0, 60.0, [10, 20, 30, 40, 50, 60]),
])
def test_integer_ticks(a, b, want):
    ticks = fp.int_ticks(a, b)
    assert [t["v"] for t in ticks] == [float(v) for v in want] and [t["tex"] for t in ticks] == [str(v) for v in want]
    assert len(fp.int_ticks(-5000.0, 5000.0)) <= 13 and len(fp.int_ticks(0.0, 1e6)) <= 13
