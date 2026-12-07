"""MVP-ARCH §7 WP1 acceptance: the two demo problems against fixtures/golden."""

from __future__ import annotations

import time

import pytest
import sympy as sp

from contracts import KernelPort, KernelResult, Scene
from kernel import Kernel, evaluate, holds
from kernel.camera import clearance

NORMATIVE = ("pts_exact", "params", "facts", "proofs", "checks", "warnings")


def squash(d: dict) -> dict:
    """``Fact.expr`` / ``Proof.expr`` spacing is not normative."""
    return {k: {**v, "expr": v["expr"].replace(" ", "")} for k, v in d.items()}


@pytest.mark.parametrize("pid", ["p01", "p02"])
def test_matches_golden(pid, golden):
    want = golden(f"{pid}.kernel.json")
    got = Kernel().evaluate(Scene.model_validate(golden(f"{pid}.scene.json")))
    KernelResult.model_validate(got.model_dump(mode="json"))  # same JSON shape, round-trips
    out = got.model_dump(mode="json")
    assert set(out) == set(want)
    for key in NORMATIVE:
        assert out[key] == want[key], key  # exact strings, readings, floats, statuses
    for key in ("kind", "convex", "pts", "faces", "segs"):
        assert out["fig"][key] == want["fig"][key], key
    assert squash(out["facts"]) == squash(want["facts"])
    assert squash(out["proofs"]) == squash(want["proofs"])
    # camera is not normative, but the chosen view must be at least as clear as a cluttered one
    f = got.fig
    assert clearance(f.pts, f.faces, f.segs, f.camera.yaw, f.camera.pitch) > 0.05


def test_p01_acceptance(golden):
    r = evaluate(golden("p01.scene.json"))
    f = r.facts
    assert sp.sympify(f["phi"].exact) == 2 * sp.pi / 3
    assert f["phi"].deg.exact == "120" and f["phi"].deg.spoken == "一百二十度"
    assert sp.sympify(f["cosphi"].exact) == sp.Rational(-1, 2)
    assert f["cosphi"].spoken == "负二分之一"
    assert sp.sympify(f["be"].exact) == 2 * sp.sqrt(6) / 3
    assert f["be"].spoken == "三分之二倍根号六"
    assert r.pts_exact["E"] == ("4/3", "4/3", "2/3")
    assert r.fig.pts["E"] == (1.333333, 1.333333, 0.666667)
    assert {k: p.status for k, p in r.proofs.items()} == {f"c{i}": "proved" for i in range(1, 5)}
    assert r.checks["phi"].ok and not r.warnings


def test_p02_acceptance(golden):
    r = evaluate(golden("p02.scene.json"))
    assert sp.sympify(r.facts["sintheta"].exact) == sp.sqrt(6) / 3
    assert r.facts["sintheta"].spoken == "三分之根号六"
    assert r.facts["theta"].spoken == "反正弦三分之根号六"
    assert r.facts["theta"].deg.latex == r"\approx 54.7^\circ"
    assert all(p.status == "proved" for p in r.proofs.values())
    assert r.proofs["c3"].board == r"$AM\perp$ 平面 $BCC_1B_1$"
    assert r.checks["sintheta"].ok


@pytest.mark.parametrize("pid", ["p01", "p02"])
def test_under_one_second(pid, golden):
    scene = golden(f"{pid}.scene.json")
    t0 = time.perf_counter()
    r = Kernel().evaluate(scene)  # fresh kernel: nothing cached
    wall = time.perf_counter() - t0
    assert wall < 1.0, wall
    assert 0 < r.elapsed_ms < 1000


def test_kernel_is_a_kernel_port(golden, call):
    k = Kernel()
    assert isinstance(k, KernelPort)
    sc = Scene.model_validate(golden("p01.scene.json"))
    assert k.holds(sc, call("perp(DE, PC)")) is True
    assert k.holds(sc, call("rt(B,O,C)")) is True  # mark F.rt(B,O,C)
    assert k.holds(sc, call("rt(B,E,P)")) is True
    assert k.holds(sc, call("perp(PB, PC)")) is False
    assert k.holds(sc, call("eq(BE, DE)")) is True
    assert k.holds(sc, call("ang(B,E,D)")) is True
    assert holds(golden("p02.scene.json"), call("eq(AB,AC)")) is True  # mark F.eq(AB,AC)
    assert holds(golden("p02.scene.json"), call("par(AA1,BB1)")) is True
    assert holds(golden("p02.scene.json"), call("rt(A,M,B)")) is True
