"""Shared fixtures: the golden files and a stub ``KernelPort`` that replays a golden kernel
result (so these tests do not depend on the kernel package, WP1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts import AnchorIndex, Call, KernelPort, KernelResult, Scene

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "golden"
SCRIPTS = ROOT / "fixtures" / "scripts"
MATERIAL = {"p01": "d1", "p02": "d2", "p03": "d3", "p04": "d4", "p05": "d5", "p06": "d6"}


class StubKernel:
    """Returns a fixed ``KernelResult``; ``holds`` is checked numerically on its coordinates."""

    def __init__(self, result: KernelResult):
        self.result = result
        self.scenes: list[Scene] = []
        self.asked: list[Call] = []

    def evaluate(self, scene: Scene) -> KernelResult:
        self.scenes.append(scene)
        return self.result

    def _vec(self, a: str, b: str) -> tuple[float, ...]:
        pts = self.result.fig.pts
        return tuple(q - p for p, q in zip(pts[a], pts[b]))

    def _seg(self, name: str) -> tuple[float, ...]:
        a, b = [name[i:j] for i, j in _point_slices(name)]
        return self._vec(a, b)

    def holds(self, scene: Scene, rel: Call) -> bool | None:
        self.asked.append(rel)
        dot = lambda u, v: sum(x * y for x, y in zip(u, v))  # noqa: E731
        cross = lambda u, v: (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])  # noqa: E731
        zero = lambda x: abs(x) < 1e-5  # noqa: E731
        if rel.fn == "perp":
            return zero(dot(self._seg(rel.args[0]), self._seg(rel.args[1])))
        if rel.fn == "parallel":
            return all(zero(x) for x in cross(self._seg(rel.args[0]), self._seg(rel.args[1])))
        if rel.fn == "eq":
            (a, b), (c, d) = (side.args for side in rel.args)
            u, v = self._vec(a, b), self._vec(c, d)
            return zero(dot(u, u) - dot(v, v))
        if rel.fn == "coplanar":
            o, a, b, *rest = rel.args
            n = cross(self._vec(o, a), self._vec(o, b))
            return all(zero(dot(n, self._vec(o, p))) for p in rest)
        return None


def _point_slices(name: str) -> list[tuple[int, int]]:
    starts = [i for i, ch in enumerate(name) if ch.isupper()] + [len(name)]
    return list(zip(starts, starts[1:]))


def load_json(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


@pytest.fixture(params=["p01", "p02"])
def pid(request) -> str:
    return request.param


@pytest.fixture
def source():
    return lambda pid="p01": (SCRIPTS / f"{pid}.bs").read_text(encoding="utf-8")


@pytest.fixture
def kernel():
    def make(pid: str = "p01", patch=None) -> StubKernel:
        data = load_json(f"{pid}.kernel.json")
        if patch:
            patch(data)
        stub = StubKernel(KernelResult.model_validate(data))
        assert isinstance(stub, KernelPort)
        return stub
    return make


@pytest.fixture
def anchors():
    return lambda pid="p01": AnchorIndex.model_validate(load_json(f"{MATERIAL[pid]}.index.json"))


@pytest.fixture
def golden():
    return load_json


def swap(src: str, old: str, new: str) -> tuple[str, int]:
    """Replace the one line containing ``old``; returns the new source and that line's number."""
    lines = src.splitlines()
    hits = [i for i, ln in enumerate(lines) if old in ln]
    assert len(hits) == 1, f"{old!r} must be on exactly one line, found {len(hits)}"
    lines[hits[0]] = lines[hits[0]].replace(old, new)
    return "\n".join(lines) + "\n", hits[0] + 1


@pytest.fixture
def mutate():
    return swap
