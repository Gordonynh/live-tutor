"""Acceptance of builder ``kernel-chem`` (docs/handoff/V02-DESIGN.md §4.2): ``kernel.chem`` on the
p04 scene against fixtures/golden/p04.kernel.json. Add your own tests in ``test_chem_*.py``."""

from __future__ import annotations

import time

import pytest

from contracts import Call, ChemScene, KernelResult
from kernel import Kernel, KernelError, chem


def squash(d: dict) -> dict:
    return {k: {**v, "expr": v["expr"].replace(" ", "")} for k, v in d.items()}


def test_matches_golden(golden):
    """Everything is normative for chem: the figure is a pure function of the reaction."""
    want = golden("p04.kernel.json")
    got = Kernel().evaluate(ChemScene.model_validate(golden("p04.scene.json")))
    out = KernelResult.model_validate(got.model_dump(mode="json")).model_dump(mode="json")
    assert set(out) == set(want)
    for key in ("name", "fig", "pts_exact", "params", "checks", "warnings"):
        assert out[key] == want[key], key
    assert squash(out["facts"]) == squash(want["facts"])
    assert squash(out["proofs"]) == squash(want["proofs"])


def rxn(text: str, asks: str = "") -> dict:
    """A small scene from ``lhs -> rhs`` (species separated by ' + ') and ``name=fn(args)`` asks."""
    def species(tok: str) -> dict:
        state = {"^": "gas", "v": "ppt"}.get(tok[-1]) if tok.endswith((" ^", " v")) else None
        return {"formula": tok.split()[0], "tag": None, "state": state}
    lhs, rhs = text.split(" -> ")
    decls = []
    for i, item in enumerate(filter(None, asks.split(";"))):
        name, call = item.strip().split("=")
        fn, args = call.rstrip(")").split("(")
        decls.append({"name": name, "expr": {"fn": fn, "args": [a.strip() for a in args.split(",") if a.strip()], "kw": {}}, "line": 3 + i})
    return {"name": "R", "kind": "chem", "asks": decls, "proves": [], "checks": [],
            "rxn": {"lhs": [species(t) for t in lhs.split(" + ")], "rhs": [species(t) for t in rhs.split(" + ")], "arrow": "->", "line": 2}}


@pytest.mark.parametrize("text, coefs", [
    ("H2 + O2 -> H2O", [2, 1, 2]),
    ("MnO2 + HCl -> MnCl2 + Cl2 ^ + H2O", [1, 4, 1, 1, 2]),
    ("Cu + HNO3 -> Cu(NO3)2 + NO ^ + H2O", [3, 8, 3, 2, 4]),
    ("Fe + CuSO4 -> FeSO4 + Cu", [1, 1, 1, 1]),
    ("Al + H2SO4 -> Al2(SO4)3 + H2 ^", [2, 3, 1, 3]),
    ("MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O", [1, 5, 8, 1, 5, 4]),  # charge is conserved too
])
def test_balances_by_null_space(text, coefs):
    fig = Kernel().evaluate(rxn(text)).fig
    assert [t.coef for t in fig.terms] == coefs


@pytest.mark.parametrize("formula, want", [
    ("KMnO4", {"K": "+1", "Mn": "+7", "O": "-2"}), ("MnCl2", {"Mn": "+2", "Cl": "-1"}), ("Cl2", {"Cl": "0"}),
    ("H2O2", {"H": "+1", "O": "-1"}), ("H2SO4", {"H": "+1", "S": "+6", "O": "-2"}), ("HNO3", {"H": "+1", "N": "+5", "O": "-2"}),
    ("NaH", {"Na": "+1", "H": "-1"}), ("Fe2O3", {"Fe": "+3", "O": "-2"}), ("K2Cr2O7", {"K": "+1", "Cr": "+6", "O": "-2"}),
    ("NH3", {"N": "-3", "H": "+1"}), ("Cu(NO3)2", {"Cu": "+2", "N": "+5", "O": "-2"}), ("FeSO4", {"Fe": "+2", "S": "+6", "O": "-2"}),
    ("MnO4^-", {"Mn": "+7", "O": "-2"}), ("Fe^3+", {"Fe": "+3"}), ("Fe3O4", {"Fe": r"+\dfrac{8}{3}", "O": "-2"}),
])
def test_oxidation_states(formula, want):
    """``chem.oxidation_tex(formula)``: element -> LaTeX of its oxidation state, by the rule table of
    docs/V02-ARCH.md §4.2 (the helper is part of the module's interface, V02-DESIGN §4.2)."""
    assert chem.oxidation_tex(formula) == want


def test_electron_bookkeeping_and_readings():
    r = Kernel().evaluate(rxn("MnO2 + HCl -> MnCl2 + Cl2 ^ + H2O",
                              "ne=transfer();g=gain(Mn);l=loss(Cl);c=coef(HCl);o=ox(Mn, MnO2);n=atoms(Cl, right)"))
    f = r.facts
    assert [f[k].exact for k in ("ne", "g", "l", "c", "o", "n")] == ["2", "2", "1", "4", "4", "4"]
    assert (f["o"].latex, f["o"].spoken, f["o"].kind) == ("+4", "正四价", "oxstate")
    assert (f["MnO2"].spoken, f["HCl"].spoken, f["Cl2"].spoken, f["Mn"].spoken) == ("二氧化锰", "氯化氢", "氯气", "锰")
    bridges = {b.id: b for b in r.fig.bridges}
    assert [x.s for x in bridges["bridge(Mn)"].label] == ["得到 ", "2e^-"]
    assert [x.s for x in bridges["bridge(Cl)"].label] == ["失去 ", r"2\times e^-"]
    assert [x.s for x in bridges["wire"].label] == ["2e^-"]


def test_holds(golden):
    scene = golden("p04.scene.json")
    k = Kernel()
    rel = lambda fn, *args: Call(fn=fn, args=list(args))  # noqa: E731
    assert k.holds(scene, rel("reduced", "Mn")) is True and k.holds(scene, rel("oxidized", "Mn")) is False
    assert k.holds(scene, rel("oxidized", "Cl")) is True and k.holds(scene, rel("reduced", "K")) is False
    assert k.holds(scene, rel("oxidant", "KMnO4")) is True and k.holds(scene, rel("oxidant", "HCl")) is False
    assert k.holds(scene, rel("reductant", "HCl")) is True and k.holds(scene, rel("reductant", "KCl")) is False
    assert k.holds(scene, rel("conserved")) is True and k.holds(scene, rel("balanced")) is True
    assert k.holds(scene, rel("eq", "ne", "m")) is True and k.holds(scene, rel("eq", "nHCl", "clox")) is False


@pytest.mark.parametrize("patch, line", [
    (lambda s: s["rxn"]["lhs"][0].update(formula="KMnO4x"), 8),  # not a formula
    (lambda s: s["rxn"]["rhs"].pop(), 8),  # H and O cannot be balanced without water
    (lambda s: s["rxn"]["rhs"].append({"formula": "ClO2", "tag": None, "state": None}), 8),  # two independent balancings
    (lambda s: s["asks"][0]["expr"].update(args=["Na", "KMnO4"]), 9),  # ox(Na, KMnO4): no sodium in it
    (lambda s: s["asks"][6]["expr"].update(args=["K"]), 15),  # gain(K): potassium does not change
    (lambda s: s["asks"][10]["expr"].update(args=["NaCl"]), 19),  # coef of a species that is not there
    (lambda s: s["proves"][0]["expr"].update(fn="perp"), None),  # a solid3d relation: the line of the first prove
])
def test_bad_input_carries_the_line(patch, line, golden):
    scene = golden("p04.scene.json")
    line = line or scene["proves"][0]["line"]  # the asks above it grow with the lesson; the rxn and first asks do not move
    patch(scene)
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(scene)
    assert e.value.line == line


def test_under_one_second(golden):
    scene = golden("p04.scene.json")
    Kernel().evaluate(scene)
    t = time.perf_counter()
    Kernel().evaluate(scene)
    assert time.perf_counter() - t < 1.0
