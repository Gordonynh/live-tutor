"""``Kernel`` sends pedigree / mol3d scenes to ``kernel.bio`` / ``kernel.mol`` (docs/V03-ARCH.md §4)."""

from __future__ import annotations

import pytest

from contracts import Call, KernelPort, KernelResult, MolScene, PedScene
from kernel import Kernel, bio, evaluate, holds, mol


@pytest.mark.parametrize("pid, module, cls", [("p05", bio, PedScene), ("p06", mol, MolScene)])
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


def test_the_older_kinds_do_not_load_the_new_kernels(golden):
    assert Kernel().evaluate(golden("p01.scene.json")).fig.kind == "solid3d"
    assert Kernel().evaluate(golden("p04.scene.json")).fig.kind == "chem"
