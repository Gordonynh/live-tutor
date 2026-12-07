"""Per-operator time limit and the numeric fallback (MVP-ARCH §8: 每算子超时，退到数值随机实例验证)."""

from __future__ import annotations

import threading
import time

import pytest
import sympy

from kernel import Kernel, KernelError, KernelTimeout
from kernel import engine, geom
from kernel.guard import call_with_timeout

PARAM = """
    solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1
    param a > 0
    ask d = len(A,C1)
"""


def spin(*_a, **_k):
    while True:
        pass


def test_fast_calls_pass_through():
    assert call_with_timeout(lambda: 41 + 1, 1.0) == 42
    assert call_with_timeout(lambda: 42, None) == 42
    with pytest.raises(ZeroDivisionError):
        call_with_timeout(lambda: 1 / 0, 1.0)


def test_runaway_op_is_cut_off_and_its_thread_dies():
    before = threading.active_count()
    t0 = time.perf_counter()
    with pytest.raises(KernelTimeout) as e:
        call_with_timeout(spin, 0.1, "ask x")
    assert time.perf_counter() - t0 < 1.0
    assert e.value.seconds == 0.1 and "ask x" in str(e.value)
    time.sleep(0.05)
    assert threading.active_count() == before  # the worker was really stopped, not abandoned


def test_works_from_a_non_main_thread():
    out = {}

    def worker():
        try:
            call_with_timeout(spin, 0.1)
        except KernelTimeout as e:
            out["e"] = e

    t = threading.Thread(target=worker)
    t.start()
    t.join(2)
    assert isinstance(out.get("e"), KernelTimeout)


def test_recursion_blowup_is_a_kernel_error(scene, monkeypatch):
    def boom(*_a, **_k):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(engine.Solved, "construct", boom)
    with pytest.raises(KernelError, match="too deep") as e:
        Kernel().evaluate(scene(PARAM + "\nlet M = mid(A,B)"))
    assert e.value.line == 5


PYRAMID = """
    solid pyramid apex=P base=rect(A,B,C,D; AB=2, AD=1) over=A height=h
    param h > 0
    ask x = dihedral(P, BC, A)
"""


def test_prove_falls_back_to_numeric_refutation(scene, call, monkeypatch):
    """When exact simplification hangs: a false claim is still refuted on numeric instances, a true
    one can no longer be proved and comes back unknown (floats never prove anything)."""
    k = Kernel(op_timeout_s=0.2)
    sc = scene(PYRAMID)
    k.evaluate(sc)
    assert k.holds(sc, call("eq(tan(x), h/2)")) is True  # provable while SymPy cooperates
    monkeypatch.setattr(sympy, "simplify", spin)
    t0 = time.perf_counter()
    assert k.holds(sc, call("eq(tan(x), h/2)")) is None  # true, but unprovable now -> unknown
    assert k.holds(sc, call("eq(tan(x), h)")) is False  # false at the sampled h -> refuted
    assert k.holds(sc, call("perp(PA, plane(A,B,C))")) is True  # polynomial identity: no simplify needed
    assert time.perf_counter() - t0 < 3.0


def test_unknown_status_and_warning_in_result(scene, monkeypatch):
    real = geom.zero3

    def slow_zero3(e, samples=()):
        if not geom.is_fast():
            spin()
        return real(e, samples)

    monkeypatch.setattr(geom, "zero3", slow_zero3)
    r = Kernel(op_timeout_s=0.2).evaluate(scene(PYRAMID + """
        prove c1 = eq(tan(x), h/2)
        prove c2 = eq(tan(x), h)
        check x == atan(h/2)
    """))
    assert r.proofs["c1"].status == "unknown"
    assert r.proofs["c2"].status == "refuted"
    assert r.checks["x"].ok
    assert any(w.startswith("prove c1: exact computation timed out") for w in r.warnings)
    assert any("check x" in w and "numerically" in w for w in r.warnings)


def test_two_forms_of_one_angle_are_equal(scene):
    r = Kernel().evaluate(scene(PYRAMID + """
        check x == atan(h/2)
        prove c1 = eq(x, asin(h/sqrt(h^2+4)))
        prove c2 = eq(x, atan(h))
    """))
    assert r.checks["x"].ok and not r.warnings
    assert (r.proofs["c1"].status, r.proofs["c2"].status) == ("proved", "refuted")


def test_ask_falls_back_to_unsimplified_value(scene, monkeypatch):
    monkeypatch.setattr(sympy, "simplify", spin)
    r = Kernel(op_timeout_s=0.2).evaluate(scene("""
        solid pyramid apex=P base=rect(A,B,C,D; AB=2, AD=1) over=A height=h
        param h > 0
        ask x = dihedral(P, BC, A)
    """))
    assert abs(r.facts["x"].deg.float - 45.0) < 1e-6  # still the right number at h = 2
    assert any(w.startswith("ask x: exact computation timed out") for w in r.warnings)


def test_double_timeout_is_an_error_with_the_line(scene, monkeypatch):
    monkeypatch.setattr(engine.Solved, "construct", spin)
    t0 = time.perf_counter()
    with pytest.raises(KernelTimeout) as e:
        Kernel(op_timeout_s=0.1).evaluate(scene(PARAM + "\nlet M = mid(A,B)"))
    assert e.value.line == 5 and isinstance(e.value, KernelError)
    assert "let M" in str(e.value) and str(e.value).startswith("line 5: ")
    assert time.perf_counter() - t0 < 2.5


def test_no_limit_when_disabled(scene):
    r = Kernel(op_timeout_s=None).evaluate(scene(PARAM))
    assert r.facts["d"].exact == "sqrt(3)*a"
