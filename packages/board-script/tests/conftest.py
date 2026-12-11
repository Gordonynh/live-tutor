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


# ---------------------------------------------------------------- v0.5: a fake kernel with vet (WP5-D)

import ast  # noqa: E402
import operator  # noqa: E402
import re  # noqa: E402
from fractions import Fraction  # noqa: E402

from contracts import (  # noqa: E402
    CalcFig, CheckResult, Claim, DiagramFig, DiagramItem, Fact, FactForm, LineFig, LinePoint, LineSeg, PlotCurve,
    PlotFig, PlotWindow, VetBasis, VetPort, VetVerdict,
)


def fact(name: str, exact: str, kind: str = "scalar", latex: str | None = None, spoken: str | None = None,
         **extra) -> Fact:
    """A calc fact for tests: ``fact("a10", "29", spoken="二十九")``."""
    try:
        value = float(Fraction(exact))
    except (ValueError, ZeroDivisionError):
        value = None
    return Fact(name=name, kind=kind, expr=name, exact=exact, latex=latex if latex is not None else exact,
                spoken=spoken if spoken is not None else exact, float=value if kind == "scalar" else None, deg=None,
                **extra)


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_REL_SPLIT = re.compile(r"\\le(?![a-z])|\\ge(?![a-z])|\\ne(?![a-z])|<|>|=")


def _frac(tex: str) -> Fraction | None:
    """Value of a LaTeX expression made of numbers only (+ - \\times \\cdot / \\frac ^ and brackets)."""
    s = tex.replace("\\times", "*").replace("\\cdot", "*").replace("\\left", "").replace("\\right", "")
    while "\\frac" in s:
        new = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"((\1)/(\2))", s)
        if new == s:
            return None
        s = new
    s = s.replace("{", "(").replace("}", ")").replace("^", "**").replace(" ", "")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        return None

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Fraction(str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            return _BIN[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            base, exp = ev(node.left), ev(node.right)
            if exp.denominator != 1:
                raise ValueError
            return base ** int(exp)
        raise ValueError

    try:
        return ev(tree)
    except (ValueError, ZeroDivisionError, TypeError):
        return None


class FakeVetKernel:
    """A ``KernelPort`` + ``VetPort`` for the general tier. ``evaluate``: calc → the facts in ``facts[name]``
    (checks compared with them), line1d / diagram / plot2d → a small figure of the right shape. ``vet``: a
    claim whose text (parts joined by ``|``) is in ``verdicts`` gets that verdict; otherwise a relation over
    plain numbers (after replacing the names in ``values``) is computed exactly: ok / bad with sides; anything
    else is open (unbound). func claims are ok when the claim text is in ``same``, else open (plot); set
    claims are ok with a ref, open (unbound) without."""

    def __init__(self, facts: dict[str, dict[str, Fact]] | None = None, verdicts: dict | None = None,
                 values: dict[str, str] | None = None, dual: dict[str, str] | None = None, same=(),
                 vet_error: Exception | None = None):
        self.facts = facts or {}
        self.verdicts = verdicts or {}
        self.values = values or {}
        self.dual = dual or {}
        self.same = set(same)
        self.vet_error = vet_error
        self.scenes = []
        self.calls: list[tuple[VetBasis, list[Claim], int]] = []

    def evaluate(self, scene):
        self.scenes.append(scene)
        name, kind = scene.name, scene.kind
        facts = dict(self.facts.get(name, {}))
        checks = {}
        if kind == "calc":
            fig = CalcFig(kind="calc", dual=self.dual.get(name))
            for chk in scene.checks:
                got = facts.get(chk.name)
                ok = got is not None and _frac(chk.expr) == _frac(got.exact)
                checks[chk.name] = CheckResult(name=chk.name, expected=chk.expr, got=got.exact if got else "?", ok=ok)
        elif kind == "line1d":
            fig = LineFig(kind="line1d", window=(-5.0, 5.0), ticks=[],
                          sets={s.name: [LineSeg(lo=-1.0, hi=4.0, lo_open=True, hi_open=True, lo_tex="-1", hi_tex="4")]
                                for s in scene.sets},
                          pts={p.name: LinePoint(x=0.0, tex="0") for p in scene.pts})
        elif kind == "diagram":
            fig = DiagramFig(kind="diagram", w=100.0, h=50.0, scale=1.0, pts={p.name: (0.0, 0.0) for p in scene.pts},
                             items={i.name: DiagramItem(kind=i.kind, pts=[(0.0, 0.0)], right=i.right, label=None,
                                                        at=None, side=None) for i in scene.items})
        elif kind == "plot2d":
            fig = PlotFig(kind="plot2d", window=PlotWindow(x0=-3, x1=3, y0=-3, y1=3), xticks=[], yticks=[],
                          curves={f.name: PlotCurve(tex=f"{f.name}(x)", paths=[[(-1.0, 0.0), (1.0, 0.0)]])
                                  for f in scene.funcs},
                          pts={}, pieces={f.name: [] for f in scene.funcs}, span=None, tables={})
        else:
            raise NotImplementedError(kind)
        return KernelResult(name=name, fig=fig, pts_exact={}, params={}, facts=facts, proofs={}, checks=checks,
                            warnings=[], elapsed_ms=0.0)

    def holds(self, scene, rel):
        return None

    def vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]:
        self.calls.append((basis, list(claims), budget_ms))
        if self.vet_error is not None:
            raise self.vet_error
        return [self.judge(c) for c in claims]

    def judge(self, c: Claim) -> VetVerdict:
        key = "|".join(c.parts)
        if key in self.verdicts:
            return VetVerdict(claim=c.id, **self.verdicts[key])
        if c.kind == "func":
            return VetVerdict(claim=c.id, state="ok") if key in self.same else \
                VetVerdict(claim=c.id, state="open", why="plot")
        if c.kind == "set":
            return VetVerdict(claim=c.id, state="ok") if c.ref else VetVerdict(claim=c.id, state="open", why="unbound")
        if len(c.parts) > 1:  # 或 / 且: judged part by part (bad wins, then open)
            got = [self.judge(c.model_copy(update={"parts": [p]})) for p in c.parts]
            worst = next((v for v in got if v.state == "bad"), None) or next((v for v in got if v.state == "open"), got[0])
            return worst.model_copy(update={"sides": [s for v in got for s in v.sides]})
        text = c.parts[0]
        for name in sorted(self.values, key=len, reverse=True):
            text = text.replace(name, f"({self.values[name]})")
        rels = _REL_SPLIT.findall(text)
        sides = [_frac(s) for s in _REL_SPLIT.split(text)]
        shown = [str(v) for v in sides if v is not None]
        if any(v is None for v in sides):
            return VetVerdict(claim=c.id, state="open", why="unbound", sides=shown)
        for rel, a, b in zip(rels, sides, sides[1:]):
            ok = {"=": a == b, "<": a < b, ">": a > b, "\\le": a <= b, "\\ge": a >= b, "\\ne": a != b}[rel]
            if not ok:
                return VetVerdict(claim=c.id, state="bad", counter=f"左边等于 {a}，右边等于 {b}", sides=shown)
        return VetVerdict(claim=c.id, state="ok", sides=shown)


assert isinstance(FakeVetKernel(), VetPort) and isinstance(FakeVetKernel(), KernelPort)
_ = FactForm  # re-exported for tests that build degree forms


@pytest.fixture
def vet_kernel():
    return FakeVetKernel


# Test modules are imported with --import-mode=importlib, so they cannot `import conftest`; the v0.5 test
# modules import the helpers above under this name instead.
import sys  # noqa: E402

sys.modules.setdefault("boardscript_testkit", sys.modules[__name__])
