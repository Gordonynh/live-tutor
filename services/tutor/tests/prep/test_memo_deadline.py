"""``MemoKernel`` under a kernel deadline (v1.1 WP11-3, docs/V11-ARCH.md §4.7, §10.2): a result computed while the
deadline cut something short is never kept (scene or verdict); the next solve without a deadline gives the full result
and is kept; a deadline that never fires changes nothing (same results, same hits and misses)."""

from __future__ import annotations

import json
import time

import pytest

from contracts import Claim, KernelResult, Scene, VetBasis, VetVerdict
from tutor.prep.config import repo_root
from tutor.prep.toolchain import MemoKernel, load_toolchain

kernel = pytest.importorskip("kernel")
from kernel import Kernel, KernelTimeout, geom  # noqa: E402
from kernel.guard import call_with_timeout, deadline, deadline_hit  # noqa: E402

ROOT = repo_root()
GOLDEN = ROOT / "fixtures" / "golden"


def p01() -> Scene:
    return Scene.model_validate(json.loads((GOLDEN / "p01.scene.json").read_text(encoding="utf-8")))


def spin(*_a, **_k):
    while True:
        pass


def busy(seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def same(a: KernelResult, b: KernelResult) -> None:
    assert a.model_dump(exclude={"elapsed_ms"}) == b.model_dump(exclude={"elapsed_ms"})


def test_cut_solve_is_not_kept_and_the_next_one_is_full(monkeypatch):
    """Acceptance: the solve under a 0.2 s deadline stops in ≤ 0.3 s and leaves nothing in the memo (nor in the
    kernel's own cache); the same memo without a deadline then gives the full result and keeps it."""
    sc = p01()
    want = Kernel().evaluate(sc)
    assert not want.warnings
    memo = MemoKernel(Kernel())
    real = geom.zero3

    def slow_zero3(e, samples=()):
        busy(0.3)
        return real(e, samples)

    monkeypatch.setattr(geom, "zero3", slow_zero3)
    t0 = time.perf_counter()
    with deadline(0.2):
        with pytest.raises(KernelTimeout):
            memo.evaluate(sc)
        assert deadline_hit()
    assert time.perf_counter() - t0 <= 0.3
    assert not memo._cache and not memo.inner._cache  # type: ignore[attr-defined]
    monkeypatch.setattr(geom, "zero3", real)

    full = memo.evaluate(sc)
    same(full, want)
    assert (memo.hits, memo.misses, memo.cut) == (0, 1, 0) and len(memo._cache) == 1
    same(memo.evaluate(sc), want)
    assert memo.hits == 1


class _Degrading:
    """An inner kernel that swallows a timeout and still returns a (degraded) result, as some kernel kinds do for a
    side computation (``func`` pieces, ``func_plot`` key points)."""

    def __init__(self, full: KernelResult):
        self.full, self.calls = full, 0

    def evaluate(self, scene) -> KernelResult:
        self.calls += 1
        try:
            call_with_timeout(lambda: busy(0.3), 2.0, "side")
        except KernelTimeout:
            return self.full.model_copy(update={"warnings": ["side: timed out"]})
        return self.full.model_copy(deep=True)

    def holds(self, scene, rel):
        return None


def test_degraded_result_under_a_cut_is_returned_but_not_kept():
    full = Kernel().evaluate(p01())
    inner = _Degrading(full)
    memo = MemoKernel(inner)
    with deadline(0.1):
        got = memo.evaluate(p01())
    assert got.warnings == ["side: timed out"]
    assert not memo._cache and memo.cut == 1 and memo.misses == 1
    again = memo.evaluate(p01())  # no deadline: solved again, in full, and kept
    assert inner.calls == 2 and not again.warnings
    assert memo.evaluate(p01()).warnings == [] and inner.calls == 2 and memo.hits == 1


def test_a_deadline_that_does_not_fire_changes_nothing():
    sc = p01()
    plain = MemoKernel(Kernel())
    want = plain.evaluate(sc)
    plain.evaluate(sc)
    memo = MemoKernel(Kernel())
    with deadline(60.0):
        same(memo.evaluate(sc), want)
        same(memo.evaluate(sc), want)
        assert not deadline_hit()
    assert (memo.hits, memo.misses, memo.cut) == (plain.hits, plain.misses, 0) == (1, 1, 0)


def test_a_cut_earlier_in_the_block_also_keeps_a_solve_out():
    """Once the deadline has cut something, nothing more is solved under it: the kernel refuses at once."""
    memo = MemoKernel(Kernel())
    with deadline(0.05):
        with pytest.raises(KernelTimeout):
            call_with_timeout(spin, 2.0)
        t0 = time.perf_counter()
        with pytest.raises(KernelTimeout):
            memo.evaluate(p01())
        assert time.perf_counter() - t0 < 0.05
    assert not memo._cache


class _VetUnderDeadline:
    def __init__(self):
        self.asked: list[list[str]] = []

    def evaluate(self, scene):
        raise AssertionError

    def holds(self, scene, rel):
        return None

    def vet(self, basis, claims, budget_ms):
        self.asked.append([c.id for c in claims])
        try:  # the vet layer swallows its timeouts; the claims it did judge come back "ok"
            call_with_timeout(spin, 2.0, "vet claim")
        except KernelTimeout:
            pass
        return [VetVerdict(claim=c.id, state="ok", sides=[c.parts[0]]) for c in claims]


def test_verdicts_under_a_cut_are_not_kept():
    inner = _VetUnderDeadline()
    memo = MemoKernel(inner)
    basis = VetBasis(problem="p", numbers=[], scenes=[], facts={})
    claims = [Claim(id="c1", line=3, kind="rel", parts=["1+1=2"])]
    with deadline(0.05):
        assert [v.state for v in memo.vet(basis, claims, 1000)] == ["ok"]
    assert not memo._verdicts
    with deadline(0.05):
        memo.vet(basis, claims, 1000)
    assert inner.asked == [["c1"], ["c1"]]


def test_whole_lesson_compile_is_identical_under_a_far_deadline():
    """The real toolchain (``load_toolchain(memo=True)``) compiles p01 to the same lesson and kernel results with and
    without a deadline that never fires."""
    src = (ROOT / "fixtures" / "scripts" / "p01.bs").read_text(encoding="utf-8")
    a = load_toolchain(memo=True, lint=False).compile(src, {}, strict=False)
    t = load_toolchain(memo=True, lint=False)
    with deadline(60.0):
        b = t.compile(src, {}, strict=False)
        assert not deadline_hit()
    assert a.lesson.model_dump_json() == b.lesson.model_dump_json()
    assert a.kernel.keys() == b.kernel.keys()
    for k in a.kernel:
        same(a.kernel[k], b.kernel[k])
