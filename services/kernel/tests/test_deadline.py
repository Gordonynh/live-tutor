"""Kernel deadline (v1.1 WP11-3, docs/V11-ARCH.md §4.7, §10.2): ``guard.deadline(seconds)`` bounds every operator
run under it, a passed deadline refuses at once (the fast-mode retry too), ``deadline_hit()`` says it cut something,
it is per thread / task, and outside a deadline results are exactly as before. A solve cut by the deadline is not
kept in the kernel's own caches: the next solve without a deadline gives the full result."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from contracts import Scene
from kernel import Kernel, KernelError, KernelTimeout
from kernel import engine, geom, guard, plane
from kernel.guard import call_with_timeout, deadline, deadline_hit

bs = pytest.importorskip("boardscript")

PARAM = """
    solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1
    param a > 0
    ask d = len(A,C1)
"""

PYRAMID = """
    solid pyramid apex=P base=rect(A,B,C,D; AB=2, AD=1) over=A height=h
    param h > 0
    ask x = dihedral(P, BC, A)
    prove c1 = eq(tan(x), h/2)
    prove c2 = eq(tan(x), h)
    check x == atan(h/2)
"""


def spin(*_a, **_k):
    while True:
        pass


def busy(seconds: float) -> None:
    """Pure-Python work for ``seconds`` (an injected abort lands in it, like in SymPy)."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def plane_scene():
    body = "".join(f"  {ln}\n" for ln in ("pt A (0, 0)", "pt B (4, 0)", "pt C (1, 3)", "tri ABC",
                                          "let M = mid(B, C)", "ask m = len(A, M)"))
    return bs.parse(f"lesson x t\nfig P plane2d\n{body}stanza b1 t\n> 好。\n").figs[0].scene


def same(a, b) -> None:
    """Two results are the same apart from the time they took."""
    assert a.model_dump(exclude={"elapsed_ms"}) == b.model_dump(exclude={"elapsed_ms"})


# ---------------------------------------------------------------- the guard itself


def test_slow_op_stops_at_the_deadline():
    """Acceptance: with a 0.2 s deadline a deliberately slow op raises KernelTimeout within 0.3 s, although its own
    limit is 2 s."""
    t0 = time.perf_counter()
    with deadline(0.2) as dl:
        with pytest.raises(KernelTimeout) as e:
            call_with_timeout(spin, 2.0, "ask x")
        assert deadline_hit()
    took = time.perf_counter() - t0
    assert took <= 0.3, took
    assert dl.hit and not deadline_hit()  # readable after the block; nothing is set outside it
    assert "ask x" in str(e.value) and e.value.seconds == 0.2


def test_passed_deadline_refuses_at_once_without_running():
    ran = []
    with deadline(0.0):
        for limit in (2.0, None, 0):
            with pytest.raises(KernelTimeout):
                call_with_timeout(lambda: ran.append(1), limit)
        assert deadline_hit()
    assert ran == []


def test_after_a_cut_every_later_call_is_refused():
    with deadline(0.1):
        with pytest.raises(KernelTimeout):
            call_with_timeout(spin, 2.0)
        t0 = time.perf_counter()
        with pytest.raises(KernelTimeout):
            call_with_timeout(lambda: 42, 2.0)
        assert time.perf_counter() - t0 < 0.01


def test_ops_that_finish_in_time_are_untouched():
    with deadline(5.0):
        assert call_with_timeout(lambda: 41 + 1, 1.0) == 42
        assert call_with_timeout(lambda: 42, None) == 42
        with pytest.raises(ZeroDivisionError):
            call_with_timeout(lambda: 1 / 0, 1.0)
        assert not deadline_hit()


def test_the_op_limit_still_binds_when_it_is_shorter():
    """A far deadline changes nothing: the operator's own timeout fires and the deadline is not marked."""
    with deadline(30.0):
        t0 = time.perf_counter()
        with pytest.raises(KernelTimeout) as e:
            call_with_timeout(spin, 0.1, "op")
        assert time.perf_counter() - t0 < 1.0
        assert e.value.seconds == 0.1 and not deadline_hit()


def test_no_limit_op_is_still_bounded_by_the_deadline():
    t0 = time.perf_counter()
    with deadline(0.15):
        with pytest.raises(KernelTimeout):
            call_with_timeout(spin, None)
    assert time.perf_counter() - t0 <= 0.3


def test_the_cut_worker_thread_dies():
    before = threading.active_count()
    with deadline(0.1):
        with pytest.raises(KernelTimeout):
            call_with_timeout(spin, 2.0)
    time.sleep(0.05)
    assert threading.active_count() == before


def test_nested_calls_in_the_worker_see_the_deadline():
    """The worker runs in the caller's context: an operator inside an operator sees the deadline, and a cut deep
    inside marks it even when the code around swallows the timeout (as ``func_plot`` does)."""
    with deadline(1.0) as dl:
        assert call_with_timeout(lambda: guard._current.get(), 2.0) is dl

        def outer():
            with deadline(0.1):  # nested inside the worker: its parent is ``dl``
                try:
                    call_with_timeout(spin, 2.0, "inner")
                except KernelTimeout:
                    return "swallowed"
            return "done"

        t0 = time.perf_counter()
        assert call_with_timeout(outer, 2.0, "outer") == "swallowed"
        assert time.perf_counter() - t0 < 0.5
        assert dl.hit and deadline_hit()


def test_nested_deadline_never_extends_and_marks_the_outer():
    with deadline(0.2) as outer:
        with deadline(10.0) as inner:
            assert inner.end == outer.end
            t0 = time.perf_counter()
            with pytest.raises(KernelTimeout):
                call_with_timeout(spin, 2.0)
            assert time.perf_counter() - t0 <= 0.3
        assert inner.hit and outer.hit and deadline_hit()


def test_deadline_is_per_thread():
    out: dict[str, object] = {}
    started = threading.Event()

    def other():
        started.wait(2)
        out["v"] = call_with_timeout(lambda: (busy(0.3), 7)[1], 2.0)  # longer than the deadline in the main thread
        out["hit"] = deadline_hit()

    t = threading.Thread(target=other)
    t.start()
    with deadline(0.05):
        started.set()
        with pytest.raises(KernelTimeout):
            call_with_timeout(spin, 2.0)
    t.join(3)
    assert out == {"v": 7, "hit": False}


def test_deadline_is_per_asyncio_task():
    async def cut():
        with deadline(0.05):
            await asyncio.sleep(0)
            try:
                await asyncio.to_thread(call_with_timeout, spin, 2.0)
            except KernelTimeout:
                return deadline_hit()
        return None

    async def free():
        await asyncio.sleep(0)
        v = await asyncio.to_thread(call_with_timeout, lambda: (busy(0.2), 9)[1], 2.0)
        return v, deadline_hit()

    async def both():
        return await asyncio.gather(cut(), free())

    assert asyncio.run(both()) == [True, (9, False)]


def test_outside_a_deadline_nothing_changed():
    assert guard._current.get() is None
    assert call_with_timeout(lambda: 42, None) == 42 and not deadline_hit()
    t0 = time.perf_counter()
    with pytest.raises(KernelTimeout) as e:
        call_with_timeout(spin, 0.1, "ask x")
    assert time.perf_counter() - t0 < 1.0 and e.value.seconds == 0.1


# ---------------------------------------------------------------- through the kernels


def test_solid_cut_is_an_error_and_the_fast_retry_is_refused(scene, monkeypatch):
    calls = []

    def slow(self, expr):
        calls.append(geom.is_fast())
        spin()

    monkeypatch.setattr(engine.Solved, "construct", slow)
    t0 = time.perf_counter()
    with deadline(0.2):
        with pytest.raises(KernelTimeout) as e:
            Kernel(op_timeout_s=2.0).evaluate(scene(PARAM + "\nlet M = mid(A,B)"))
    assert time.perf_counter() - t0 <= 0.3
    assert e.value.line == 5 and isinstance(e.value, KernelError)
    assert calls == [False]  # the exact attempt only: fast mode never started


def test_solid_cut_is_not_cached_and_a_later_solve_is_full(scene, monkeypatch):
    """The first solve under a 0.2 s deadline is cut; the same Kernel without a deadline then solves the scene fully
    (exact, no fast-mode warnings), identical to a fresh kernel's result."""
    sc = scene(PYRAMID)
    want = Kernel().evaluate(sc)
    assert not want.warnings
    real = geom.zero3

    def slow_zero3(e, samples=()):
        busy(0.3)
        return real(e, samples)

    k = Kernel(op_timeout_s=2.0)
    monkeypatch.setattr(geom, "zero3", slow_zero3)
    with deadline(0.2):
        with pytest.raises(KernelTimeout):
            k.evaluate(sc)
    assert k._cache == {}
    monkeypatch.setattr(geom, "zero3", real)
    same(k.evaluate(sc), want)


def test_plane_cut_is_not_cached_and_a_later_solve_is_full(monkeypatch):
    sc = plane_scene()
    plane._cache.clear()
    want = plane.evaluate(sc)
    plane._cache.clear()
    real = plane.figure

    def slow_figure(*a, **k):
        busy(0.4)
        return real(*a, **k)

    monkeypatch.setattr(plane, "figure", slow_figure)
    t0 = time.perf_counter()
    with deadline(0.2):
        with pytest.raises(KernelTimeout):
            Kernel().evaluate(sc)
        assert deadline_hit()
    assert time.perf_counter() - t0 <= 0.3
    assert plane._cache == {}
    monkeypatch.setattr(plane, "figure", real)
    same(Kernel().evaluate(sc), want)


def test_results_under_a_far_deadline_are_identical(scene, golden, monkeypatch):
    """A deadline that never fires changes nothing: golden scenes, a plane scene, and even the per-operator fast-mode
    fallback (its own 0.2 s limit binds, not the deadline) give the same result as without one."""
    scenes = [Scene.model_validate(golden(f"{p}.scene.json")) for p in ("p01", "p02")]
    plain = [Kernel().evaluate(s) for s in scenes]
    plane._cache.clear()
    pl = plane.evaluate(plane_scene())
    plane._cache.clear()
    with deadline(60.0):
        for s, want in zip(scenes, plain):
            same(Kernel().evaluate(s), want)
        same(Kernel().evaluate(plane_scene()), pl)
        assert not deadline_hit()

    real = geom.zero3

    def slow_zero3(e, samples=()):
        if not geom.is_fast():
            spin()
        return real(e, samples)

    monkeypatch.setattr(geom, "zero3", slow_zero3)
    sc = scene(PYRAMID)
    before = Kernel(op_timeout_s=0.2).evaluate(sc)
    with deadline(60.0):
        during = Kernel(op_timeout_s=0.2).evaluate(sc)
        assert not deadline_hit()
    same(during, before)
    assert before.proofs["c1"].status == "unknown" and before.warnings
