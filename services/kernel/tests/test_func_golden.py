"""Acceptance of builder ``kernel-func`` (docs/handoff/V02-DESIGN.md §4.1): ``kernel.func`` on the
p03 scene against fixtures/golden/p03.kernel.json. Add your own tests in ``test_func_*.py``."""

from __future__ import annotations

import time

import pytest

from contracts import Call, KernelResult, PlotScene
from kernel import Kernel, KernelError, func

NORMATIVE = ("name", "pts_exact", "params", "facts", "proofs", "checks", "warnings")


def squash(d: dict) -> dict:
    """``Fact.expr`` / ``Proof.expr`` spacing is not normative."""
    return {k: {**v, "expr": v["expr"].replace(" ", "")} for k, v in d.items()}


def test_matches_golden(golden):
    want = golden("p03.kernel.json")
    got = Kernel().evaluate(PlotScene.model_validate(golden("p03.scene.json")))
    out = KernelResult.model_validate(got.model_dump(mode="json")).model_dump(mode="json")
    for key in NORMATIVE:
        if key in ("facts", "proofs"):  # exact strings, LaTeX, readings, floats, statuses
            assert squash(out[key]) == squash(want[key]), key
        else:
            assert out[key] == want[key], key
    fig, ref = out["fig"], want["fig"]
    for key in ("kind", "pts", "pieces", "span", "tables"):  # exact: values, tex, table cells
        assert fig[key] == ref[key], key
    assert {k: v["tex"] for k, v in fig["curves"].items()} == {k: v["tex"] for k, v in ref["curves"].items()}


def test_window_ticks_and_samples_are_sane(golden):
    """Not normative number by number (docs/V02-ARCH.md §4.1), but held to these properties."""
    fig = Kernel().evaluate(golden("p03.scene.json")).fig
    w = fig.window
    xs = [p.x for p in fig.pts.values()] + [fig.span.x0, fig.span.x1]
    ys = [p.y for p in fig.pts.values()] + [0.0]
    for lo, hi, vals in ((w.x0, w.x1, xs), (w.y0, w.y1, ys)):
        margin = 0.08 * (max(vals) - min(vals))
        assert lo <= min(vals) - margin and hi >= max(vals) + margin
        assert hi - lo <= 2.2 * (max(vals) - min(vals))  # and not a tiny graph in a huge window
    assert all(w.x0 <= t.v <= w.x1 for t in fig.xticks) and all(w.y0 <= t.v <= w.y1 for t in fig.yticks)
    assert {t.tex for t in fig.xticks} >= {"-2", "-1", "1", "2"} and {t.tex for t in fig.yticks} >= {"-1", "3"}
    f = lambda x: x**3 - 3 * x + 1  # noqa: E731
    g = lambda x: 3 * x * x - 3  # noqa: E731
    for name, fn in (("f", f), ("g", g)):
        paths = fig.curves[name].paths
        assert paths
        for path in paths:
            assert len(path) >= 2 and all(a[0] < b[0] for a, b in zip(path, path[1:]))
            assert all(w.x0 <= x <= w.x1 and w.y0 - 1e-9 <= y <= w.y1 + 1e-9 for x, y in path)
            assert all(abs(fn(x) - y) < 2e-3 for x, y in path)
            assert max(b[0] - a[0] for a, b in zip(path, path[1:])) <= (w.x1 - w.x0) / 40  # smooth enough to draw
    samples = [q for path in fig.curves["f"].paths for q in path]
    for x, y in [(p.x, p.y) for p in fig.pts.values()]:  # named points, piece boundaries, span ends are samples
        assert any(abs(sx - x) < 1e-9 and abs(sy - y) < 1e-9 for sx, sy in samples)


def test_holds(golden):
    scene = golden("p03.scene.json")
    k = Kernel()
    rel = lambda fn, *args: Call(fn=fn, args=list(args))  # noqa: E731
    assert k.holds(scene, rel("pos", "g", "i1")) is True and k.holds(scene, rel("neg", "g", "i1")) is False
    assert k.holds(scene, rel("neg", "g", "i2")) is True and k.holds(scene, rel("pos", "g", "span")) is False
    assert k.holds(scene, rel("rising", "f", "i3")) is True and k.holds(scene, rel("falling", "f", "i2")) is True
    assert k.holds(scene, rel("rising", "f", "span")) is False
    assert k.holds(scene, rel("localmax", "f", "A")) is True and k.holds(scene, rel("localmin", "f", "A")) is False
    assert k.holds(scene, rel("localmin", "f", "B")) is True and k.holds(scene, rel("localmax", "f", "C")) is False
    assert k.holds(scene, rel("eq", "ya", "fmax")) is True and k.holds(scene, rel("eq", "ya", "fmin")) is False


@pytest.mark.parametrize("patch, line", [
    (lambda s: s["funcs"][0].update(expr="x**3-3*y+1"), 8),  # unknown name in the function body
    (lambda s: s["funcs"][0].update(expr="__import__('os')"), 8),  # nothing is ever evaluated
    (lambda s: s["asks"][4]["expr"].update(args=["g", "3"]), 15),  # root(g, 3): g has two real zeros
    (lambda s: s["lets"][0]["expr"].update(args=["h", "x1"]), 21),  # at(h, x1): no function h
    (lambda s: s["asks"][-1]["expr"].update(args=["f", "i1"]), 37),  # argmin on an unbounded open interval
    (lambda s: s["proves"][0]["expr"].update(fn="perp"), 38),  # a solid3d relation
])
def test_bad_input_carries_the_line(patch, line, golden):
    scene = golden("p03.scene.json")
    patch(scene)
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(scene)
    assert e.value.line == line


def test_failed_check_keeps_the_kernel_value(golden):
    scene = golden("p03.scene.json")
    scene["checks"][0]["expr"] = "4"
    r = Kernel().evaluate(scene)
    assert (r.checks["fmax"].ok, r.checks["fmax"].got, r.checks["fmax"].expected) == (False, "3", "4") and r.warnings


def test_under_one_second(golden):
    scene = golden("p03.scene.json")
    Kernel().evaluate(scene)  # imports and caches aside
    t = time.perf_counter()
    Kernel().evaluate(scene)
    assert time.perf_counter() - t < 1.0
