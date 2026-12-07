"""``Kernel`` sends plot2d / chem scenes to ``kernel.func`` / ``kernel.chem`` and leaves solids
alone (docs/V02-ARCH.md §4)."""

from __future__ import annotations

import pytest

from contracts import Call, ChemScene, KernelPort, KernelResult, PlotScene
from kernel import Kernel, chem, evaluate, func, holds


@pytest.mark.parametrize("pid, module, cls", [("p03", func, PlotScene), ("p04", chem, ChemScene)])
def test_routes_by_kind(pid, module, cls, golden, monkeypatch):
    seen = []
    want = KernelResult.model_validate(golden(f"{pid}.kernel.json"))
    monkeypatch.setattr(module, "evaluate", lambda scene, op_timeout_s=2.0: seen.append(("evaluate", scene, op_timeout_s)) or want)
    monkeypatch.setattr(module, "holds", lambda scene, rel, op_timeout_s=2.0: seen.append(("holds", scene, rel)) or True)
    raw = golden(f"{pid}.scene.json")
    k = Kernel(op_timeout_s=1.5)
    assert isinstance(k, KernelPort)
    assert k.evaluate(raw) == want  # a dict is validated into the scene class of its kind
    assert k.evaluate(cls.model_validate(raw)) == want
    assert evaluate(raw) == want  # module-level shortcut
    rel = Call(fn="eq", args=["a", "b"])
    assert k.holds(raw, rel.model_dump()) is True and holds(raw, rel) is True
    assert [type(s[1]) for s in seen] == [cls] * 5 and seen[0][2] == 1.5
    assert seen[3][2] == rel


def test_solids_do_not_load_the_other_kernels(golden):
    result = Kernel().evaluate(golden("p01.scene.json"))
    assert result.fig.kind == "solid3d" and result.facts["phi"].exact == "2*pi/3"
