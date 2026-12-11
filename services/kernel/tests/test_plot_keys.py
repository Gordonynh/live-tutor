"""General-tier plot2d key points (docs/V05-ARCH.md §2.4.2, revision 5): real zeros and stationary points
of every func, the window widened (at most 4× its size) so they are visible, curves resampled through
them; what still does not fit is reported (covered False → the compiler marks the figure open / plot).
The exact tier never calls this, so ``evaluate`` itself is unchanged."""

from __future__ import annotations

import pytest
import sympy as sp

from kernel import Kernel
from kernel import func_plot as fp
from kernel.func_expr import X


def plot(body: str, span=None, deriv=False) -> dict:
    funcs = [{"name": "f", "var": "x", "expr": body, "line": 1}]
    if deriv:
        funcs.append({"name": "g", "var": "x", "expr": {"fn": "deriv", "args": ["f"], "kw": {}}, "line": 2})
    return {"name": "G", "kind": "plot2d", "funcs": funcs, "span": span, "lets": [], "asks": [], "proves": [], "checks": []}


@pytest.fixture(scope="module")
def k():
    return Kernel()


def inside(win, pts):
    return all(win.x0 <= x <= win.x1 and win.y0 <= y <= win.y1 for x, y in pts)


def test_key_points_exact():
    kp = fp.key_points(X**2 - 100)
    assert kp.zeros == [-10, 10] and kp.stationary == [0] and kp.done
    kp = fp.key_points(sp.log(X))
    assert kp.zeros == [1] and kp.stationary == []
    kp = fp.key_points(X**3 - 3 * X + 1)  # three real zeros without radicals: positions still listed
    assert len(kp.zeros) == 3 and kp.stationary == [-1, 1] and kp.done


def test_infinitely_many_are_not_required():
    kp = fp.key_points(sp.sin(X))
    assert not kp.done and kp.zeros == [] and kp.gaps


def test_window_widened_to_show_zeros(k):
    sc = plot("x**2-100")
    before = k.evaluate(sc).fig
    assert not inside(before.window, [(-10, 0), (10, 0)])
    c = k.cover_keys(sc)
    assert c.covered and c.widened and c.keys["f"] == [(-10.0, 0.0), (0.0, -100.0), (10.0, 0.0)]
    win = c.result.fig.window
    assert inside(win, c.keys["f"]) and win.x1 - win.x0 <= 4 * (before.window.x1 - before.window.x0) + 1e-9
    samples = {tuple(p) for path in c.result.fig.curves["f"].paths for p in path}
    assert {(-10.0, 0.0), (10.0, 0.0), (0.0, -100.0)} <= samples  # key points are samples exactly
    assert any(t.v == 10 for t in c.result.fig.xticks)
    assert "widened" in " ".join(c.result.warnings)


def test_already_covered_is_untouched(k):
    sc = plot("x**3-3*x", deriv=True)
    plain = k.evaluate(sc)
    c = k.cover_keys(sc)
    if not c.widened:
        assert c.result.model_dump_json(exclude={"elapsed_ms"}) == plain.model_dump_json(exclude={"elapsed_ms"})
    assert c.covered and inside(c.result.fig.window, c.keys["f"])


def test_too_far_is_open_and_capped(k):
    sc = plot("x**2-10000")
    before = k.evaluate(sc).fig.window
    c = k.cover_keys(sc)
    assert not c.covered and c.widened
    w = c.result.fig.window
    assert w.x1 - w.x0 <= 4 * (before.x1 - before.x0) + 0.02
    assert any("outside" in m for m in c.warnings)


def test_evaluate_is_unchanged_by_cover(k):
    sc = plot("x**2-100")
    a = k.evaluate(sc).model_dump_json(exclude={"elapsed_ms"})
    k.cover_keys(sc)
    assert k.evaluate(sc).model_dump_json(exclude={"elapsed_ms"}) == a


def test_cover_function():
    win = {"x0": -3.0, "x1": 3.0, "y0": -1.0, "y1": 1.0}
    assert fp.cover(win, [(0.0, 0.0)]) == (win, True)
    new, ok = fp.cover(win, [(5.0, 0.0)])
    assert ok and new["x0"] == -3.0 and new["x1"] > 5.0
    new, ok = fp.cover(win, [(100.0, 0.0)])
    assert not ok and round(new["x1"] - new["x0"], 2) == 24.0 and new["x0"] == -3.0  # grows towards the point
