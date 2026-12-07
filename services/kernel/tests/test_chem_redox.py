"""Redox equations of school chemistry through ``kernel.chem``: coefficients from the null space,
electrons transferred, the reduced and the oxidised element, and the three bridges.

The expected coefficients and electron counts below were written from the textbook equations, not
taken from the kernel. ``SIMPLE`` are the reactions v0.2 solves completely (one reduced and one
oxidised element, each with a single change); ``OTHER`` are balanced and counted by the module
functions but refused by ``evaluate`` (docs/V02-ARCH.md §4.2)."""

from __future__ import annotations

from math import gcd

import pytest
import sympy as sp

from kernel import Kernel, KernelError, chem
from kernel import chem_reader as cr
from kernel.chem_formula import parse

# (skeleton, coefficients, electrons, reduced element, oxidised element)
SIMPLE = [
    ("KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O", [2, 16, 2, 2, 5, 8], 10, "Mn", "Cl"),
    ("MnO2 + HCl(浓) -> MnCl2 + Cl2 ^ + H2O", [1, 4, 1, 1, 2], 2, "Mn", "Cl"),
    ("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", [3, 8, 3, 2, 4], 6, "N", "Cu"),
    ("Cu + HNO3(浓) -> Cu(NO3)2 + NO2 ^ + H2O", [1, 4, 1, 2, 2], 2, "N", "Cu"),
    ("Cu + H2SO4(浓) -> CuSO4 + SO2 ^ + H2O", [1, 2, 1, 1, 2], 2, "S", "Cu"),
    ("C + H2SO4(浓) -> CO2 ^ + SO2 ^ + H2O", [1, 2, 1, 2, 2], 4, "S", "C"),
    ("C + HNO3(浓) -> CO2 ^ + NO2 ^ + H2O", [1, 4, 1, 4, 2], 4, "N", "C"),
    ("Fe + CuSO4 -> FeSO4 + Cu", [1, 1, 1, 1], 2, "Cu", "Fe"),
    ("Al + H2SO4 -> Al2(SO4)3 + H2 ^", [2, 3, 1, 3], 6, "H", "Al"),
    ("Zn + HCl -> ZnCl2 + H2 ^", [1, 2, 1, 1], 2, "H", "Zn"),
    ("Na + H2O -> NaOH + H2 ^", [2, 2, 2, 1], 2, "H", "Na"),
    ("Fe2O3 + CO -> Fe + CO2", [1, 3, 2, 3], 6, "Fe", "C"),
    ("Fe3O4 + CO -> Fe + CO2", [1, 4, 3, 4], 8, "Fe", "C"),
    ("Al + Fe2O3 -> Al2O3 + Fe", [2, 1, 1, 2], 6, "Fe", "Al"),
    ("H2 + O2 -> H2O", [2, 1, 2], 4, "O", "H"),
    ("Fe + O2 -> Fe3O4", [3, 2, 1], 8, "O", "Fe"),
    ("Fe + H2O -> Fe3O4 + H2", [3, 4, 1, 4], 8, "H", "Fe"),
    ("NH3 + O2 -> NO + H2O", [4, 5, 4, 6], 20, "O", "N"),
    ("SO2 + O2 -> SO3", [2, 1, 2], 4, "O", "S"),
    ("FeCl3 + Cu -> FeCl2 + CuCl2", [2, 1, 2, 1], 2, "Fe", "Cu"),
    ("FeCl2 + Cl2 -> FeCl3", [2, 1, 2], 2, "Cl", "Fe"),
    ("FeCl3 + KI -> FeCl2 + I2 + KCl", [2, 2, 2, 1, 2], 2, "Fe", "I"),
    ("Cl2 + KI -> KCl + I2", [1, 2, 2, 1], 2, "Cl", "I"),
    ("Cl2 + SO2 + H2O -> H2SO4 + HCl", [1, 1, 2, 1, 2], 2, "Cl", "S"),
    ("K2Cr2O7 + FeSO4 + H2SO4 -> Cr2(SO4)3 + Fe2(SO4)3 + K2SO4 + H2O", [1, 6, 7, 1, 3, 1, 7], 6, "Cr", "Fe"),
    ("KMnO4 + FeSO4 + H2SO4 -> K2SO4 + MnSO4 + Fe2(SO4)3 + H2O", [2, 10, 8, 1, 2, 5, 8], 10, "Mn", "Fe"),
    ("K2Cr2O7 + HCl(浓) -> KCl + CrCl3 + Cl2 ^ + H2O", [1, 14, 2, 2, 3, 7], 6, "Cr", "Cl"),
    ("KClO3 -> KCl + O2 ^", [2, 2, 3], 12, "Cl", "O"),
    ("MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O", [1, 5, 8, 1, 5, 4], 5, "Mn", "Fe"),
    ("Cr2O7^2- + Fe^2+ + H^+ -> Cr^3+ + Fe^3+ + H2O", [1, 6, 14, 2, 6, 7], 6, "Cr", "Fe"),
    ("MnO4^- + SO3^2- + H^+ -> Mn^2+ + SO4^2- + H2O", [2, 5, 6, 2, 5, 3], 10, "Mn", "S"),
    ("Cu + Fe^3+ -> Cu^2+ + Fe^2+", [1, 2, 1, 2], 2, "Fe", "Cu"),
    ("Fe^2+ + Cl2 -> Fe^3+ + Cl^-", [2, 1, 2, 2], 2, "Cl", "Fe"),
    ("MnO2 + H^+ + Cl^- -> Mn^2+ + Cl2 ^ + H2O", [1, 4, 2, 1, 1, 2], 2, "Mn", "Cl"),
    ("H2O2 + Fe^2+ + H^+ -> Fe^3+ + H2O", [1, 2, 2, 2, 2], 2, "O", "Fe"),
    ("Cu + NO3^- + H^+ -> Cu^2+ + NO ^ + H2O", [3, 2, 8, 3, 2, 4], 6, "N", "Cu"),
    ("Al + NaOH + H2O -> NaAlO2 + H2 ^", [2, 2, 2, 2, 3], 6, "H", "Al"),
    ("SiO2 + C -> Si + CO ^", [1, 2, 1, 2], 4, "Si", "C"),
    ("SiO2 + C + N2 -> Si3N4 + CO", [3, 6, 2, 1, 6], 12, "N", "C"),
    ("NH3 + Cl2 -> NH4Cl + N2", [8, 3, 6, 1], 6, "Cl", "N"),
    ("NH3 + CuO -> Cu + N2 + H2O", [2, 3, 3, 1, 3], 6, "Cu", "N"),
    ("H2S + O2 -> SO2 + H2O", [2, 3, 2, 2], 12, "O", "S"),
    ("Mg + CO2 -> MgO + C", [2, 1, 2, 1], 4, "C", "Mg"),
    ("Fe + HNO3(稀) -> Fe(NO3)3 + NO ^ + H2O", [1, 4, 1, 1, 2], 3, "N", "Fe"),
    ("Fe3O4 + HNO3(稀) -> Fe(NO3)3 + NO ^ + H2O", [3, 28, 9, 1, 14], 3, "N", "Fe"),
    ("FeO + HNO3(稀) -> Fe(NO3)3 + NO ^ + H2O", [3, 10, 3, 1, 5], 3, "N", "Fe"),
    ("H2O2 + KI + H2SO4 -> I2 + K2SO4 + H2O", [1, 2, 1, 1, 1, 2], 2, "O", "I"),
    ("SO2 + KMnO4 + H2O -> K2SO4 + MnSO4 + H2SO4", [5, 2, 2, 1, 2, 2], 10, "Mn", "S"),
    ("H2C2O4 + KMnO4 + H2SO4 -> CO2 ^ + MnSO4 + K2SO4 + H2O", [5, 2, 3, 10, 2, 1, 8], 10, "Mn", "C"),
    ("Zn + HNO3 -> Zn(NO3)2 + NH4NO3 + H2O", [4, 10, 4, 1, 3], 8, "N", "Zn"),
    ("CuO + H2 -> Cu + H2O", [1, 1, 1, 1], 2, "Cu", "H"),
    ("NO + O2 -> NO2", [2, 1, 2], 4, "O", "N"),
    ("NO2 + O2 + H2O -> HNO3", [4, 1, 2, 4], 4, "O", "N"),
    ("PbO2 + HCl(浓) -> PbCl2 + Cl2 ^ + H2O", [1, 4, 1, 1, 2], 2, "Pb", "Cl"),
    ("Na2SO3 + O2 -> Na2SO4", [2, 1, 2], 4, "O", "S"),
    ("Fe(OH)2 + O2 + H2O -> Fe(OH)3", [4, 1, 2, 4], 4, "O", "Fe"),
    ("Cu + AgNO3 -> Cu(NO3)2 + Ag", [1, 2, 1, 2], 2, "Ag", "Cu"),
    ("Br2 + SO2 + H2O -> HBr + H2SO4", [1, 1, 2, 2, 1], 2, "Br", "S"),
    ("S2O8^2- + Mn^2+ + H2O -> MnO4^- + SO4^2- + H^+", [5, 2, 8, 2, 10, 16], 10, "O", "Mn"),
    ("Fe(OH)3 + NaClO + NaOH -> Na2FeO4 + NaCl + H2O", [2, 3, 4, 2, 3, 5], 6, "Cl", "Fe"),
    ("I2 + Na2S2O3 -> Na2S4O6 + NaI", [1, 2, 1, 2], 2, "I", "S"),
    ("SO2 + Fe^3+ + H2O -> SO4^2- + Fe^2+ + H^+", [1, 2, 2, 1, 2, 4], 2, "Fe", "S"),
    ("H2S + FeCl3 -> FeCl2 + S v + HCl", [1, 2, 2, 1, 2], 2, "Fe", "S"),
    ("CH4 + O2 -> CO2 + H2O", [1, 2, 1, 2], 8, "O", "C"),
    ("C2H5OH + O2 -> CO2 + H2O", [1, 3, 2, 3], 12, "O", "C"),
    ("Cu + H2O2 + H2SO4 -> CuSO4 + H2O", [1, 1, 1, 1, 2], 2, "O", "Cu"),
]

# (skeleton, coefficients, electrons, what the refusal names)
OTHER = [
    ("Cl2 + NaOH -> NaCl + NaClO + H2O", [1, 2, 1, 1, 1], 1, "disproportionation of Cl"),
    ("Cl2 + H2O -> HCl + HClO", [1, 1, 1, 1], 1, "disproportionation of Cl"),
    ("NO2 + H2O -> HNO3 + NO", [3, 1, 2, 1], 2, "disproportionation of N"),
    ("Na2O2 + H2O -> NaOH + O2 ^", [2, 2, 4, 1], 2, "disproportionation of O"),
    ("Na2O2 + CO2 -> Na2CO3 + O2", [2, 2, 2, 1], 2, "disproportionation of O"),
    ("H2O2 -> H2O + O2 ^", [2, 2, 1], 2, "disproportionation of O"),
    ("S + KOH -> K2S + K2SO3 + H2O", [3, 6, 2, 1, 3], 4, "disproportionation of S"),
    ("H2S + SO2 -> S v + H2O", [2, 1, 3, 2], 4, "comproportionation of S"),
    ("KClO3 + HCl(浓) -> KCl + Cl2 ^ + H2O", [1, 6, 1, 3, 3], 5, "comproportionation of Cl"),
    ("ClO^- + Cl^- + H^+ -> Cl2 ^ + H2O", [1, 1, 2, 1, 1], 1, "comproportionation of Cl"),
    ("IO3^- + I^- + H^+ -> I2 + H2O", [1, 5, 6, 3, 3], 5, "comproportionation of I"),
    ("KI + KIO3 + H2SO4 -> I2 + K2SO4 + H2O", [5, 1, 3, 3, 3, 3], 5, "comproportionation of I"),
    ("Ca(ClO)2 + HCl(浓) -> CaCl2 + Cl2 ^ + H2O", [1, 4, 1, 2, 2], 2, "comproportionation of Cl"),
    ("NaH + H2O -> NaOH + H2 ^", [1, 1, 1, 1], 1, "comproportionation of H"),
    ("NH4NO3 -> N2O + H2O", [1, 1, 2], 4, "comproportionation of N"),
    ("Fe + FeCl3 -> FeCl2", [1, 2, 3], 2, "comproportionation of Fe"),
    ("KMnO4 -> K2MnO4 + MnO2 + O2 ^", [2, 1, 1, 1], 4, "more than one change of oxidation state of Mn"),
    ("FeS2 + O2 -> Fe2O3 + SO2", [4, 11, 2, 8], 44, r"more than one element is oxidised \(Fe, S\)"),
    ("Cu2S + HNO3 -> Cu(NO3)2 + H2SO4 + NO ^ + H2O", [3, 22, 6, 3, 10, 8], 30, r"more than one element is oxidised \(Cu, S\)"),
]


def scene(text: str, asks=(), proves=(), checks=()) -> dict:
    """A chem scene from an equation text and (name, fn, args) statements. The ``rxn`` is on
    line 2, asks from line 3, proves from line 40, checks from line 60."""
    left, right, arrow = chem.read_equation(text)

    def decls(items, base):
        return [{"name": n, "expr": {"fn": fn, "args": list(args), "kw": {}}, "line": base + i} for i, (n, fn, args) in enumerate(items)]

    return {"name": "R", "kind": "chem", "asks": decls(asks, 3), "proves": decls(proves, 40),
            "checks": [{"name": n, "expr": e, "line": 60 + i} for i, (n, e) in enumerate(checks)],
            "rxn": {"lhs": [d.model_dump() for _, d in left], "rhs": [d.model_dump() for _, d in right], "arrow": arrow, "line": 2}}


def test_enough_equations():
    assert len(SIMPLE) >= 30 and len(SIMPLE) + len(OTHER) >= 80
    assert len({t for t, *_ in SIMPLE + OTHER}) == len(SIMPLE) + len(OTHER)


@pytest.mark.parametrize("text, coefs, electrons", [(t, c, e) for t, c, e, *_ in SIMPLE + OTHER], ids=[t for t, *_ in SIMPLE + OTHER])
def test_balance_and_count_electrons(text, coefs, electrons):
    """Module functions, any reaction type."""
    got = chem.balance(text)
    assert got == coefs
    assert all(k > 0 for k in got) and gcd(*got) == 1 if len(got) > 1 else True
    assert chem.electrons(text) == electrons
    left, right, _ = chem.read_equation(text)
    with_coefs = " + ".join(f"{k}{d.formula}" for k, (_, d) in zip(got, left)) + " = " + \
        " + ".join(f"{k}{d.formula}" for k, (_, d) in zip(got[len(left):], right))
    assert chem.is_balanced(with_coefs)
    assert chem.is_balanced(text) is (set(got) == {1})  # the bare skeleton balances only if every coefficient is 1


@pytest.mark.parametrize("text, coefs, electrons, red, oxi", SIMPLE, ids=[t for t, *_ in SIMPLE])
def test_full_evaluation(text, coefs, electrons, red, oxi):
    asks = [("ne", "transfer", ()), ("g", "gain", (red,)), ("l", "loss", (oxi,)), ("full", "equation", ())]
    proves = [("p1", "reduced", (red,)), ("p2", "oxidized", (oxi,)), ("p3", "conserved", ()), ("p4", "balanced", ()),
              ("p5", "reduced", (oxi,)), ("p6", "oxidized", (red,))]
    r = Kernel().evaluate(scene(text, asks, proves, [("ne", str(electrons))]))
    fig, f = r.fig, r.facts
    assert [t.coef for t in fig.terms] == coefs
    assert f["ne"].exact == str(electrons) and f["ne"].kind == "count" and r.checks["ne"].ok
    assert [r.proofs[k].status for k in ("p1", "p2", "p3", "p4", "p5", "p6")] == ["proved"] * 4 + ["refuted"] * 2
    assert chem.is_balanced(f["full"].exact)
    assert f["full"].latex.startswith("\\ce{") and " = " in f["full"].latex and "->" not in f["full"].latex

    # atoms and charge recounted from the figure alone
    count: dict[str, int] = {}
    for t in fig.terms:
        formula = next(d.formula for _, d in sum(chem.read_equation(text)[:2], []) if parse(d.formula).id == t.id)
        for el, n in parse(formula).atoms.items():
            count[el] = count.get(el, 0) + (1 if t.side == "l" else -1) * t.coef * n
    assert not any(count.values())

    # the three bridges: ids, style, ends on the right element, labels that multiply out to the total
    by_id = {b.id: b for b in fig.bridges}
    assert list(by_id) == [f"bridge({red})", f"bridge({oxi})", "wire"]
    gain, loss, wire = by_id[f"bridge({red})"], by_id[f"bridge({oxi})"], by_id["wire"]
    assert (gain.style, gain.above, loss.style, loss.above, wire.style, wire.above) == ("double", True, "double", False, "single", True)
    part = lambda at: fig.terms[at[0]].parts[at[1]]  # noqa: E731
    side = lambda at: fig.terms[at[0]].side  # noqa: E731
    assert (part(gain.src).el, part(gain.dst).el, side(gain.src), side(gain.dst)) == (red, red, "l", "r")
    assert (part(loss.src).el, part(loss.dst).el, side(loss.src), side(loss.dst)) == (oxi, oxi, "l", "r")
    assert (wire.src, wire.dst) == (loss.src, gain.src)
    assert [x.t for x in gain.label] == ["text", "math"] and gain.label[0].s == "得到 " and loss.label[0].s == "失去 "
    assert wire.label[0].s == f"{electrons}e^-"
    per_gain, per_loss = sp.Rational(f["g"].exact), sp.Rational(f["l"].exact)
    for bridge, per in ((gain, per_gain), (loss, per_loss)):
        n = electrons / per
        assert n == int(n) and bridge.label[1].s == cr.electrons_tex(int(n), per)
    # the oxidation state really drops along the upper bridge and rises along the lower one
    num = lambda p: sp.Rational(p.ox.replace("\\dfrac{", "").replace("}{", "/").replace("}", ""))  # noqa: E731
    assert num(part(gain.dst)) < num(part(gain.src)) and num(part(loss.dst)) > num(part(loss.src))
    assert num(part(gain.src)) - num(part(gain.dst)) == per_gain and num(part(loss.dst)) - num(part(loss.src)) == per_loss


@pytest.mark.parametrize("text, message", [(t, m) for t, _, _, m in OTHER], ids=[t for t, *_ in OTHER])
def test_unsupported_redox_is_refused_at_the_rxn_line(text, message):
    with pytest.raises(KernelError, match=message) as e:
        Kernel().evaluate(scene(text))
    assert e.value.line == 2 and "not supported" in e.value.msg


def test_fraction_states_in_labels():
    r = Kernel().evaluate(scene("Fe + O2 -> Fe3O4", [("l", "loss", ("Fe",)), ("u", "loss", ("Fe", "Fe3O4")), ("o", "ox", ("Fe", "Fe3O4"))]))
    f = r.facts
    assert (f["l"].kind, f["l"].exact, f["l"].latex, f["l"].spoken) == ("scalar", "8/3", r"\dfrac{8}{3}", "三分之八")
    assert (f["u"].kind, f["u"].exact) == ("count", "8")  # per formula unit of Fe3O4
    assert (f["o"].latex, f["o"].spoken) == (r"+\dfrac{8}{3}", "正三分之八价")
    assert [x.s for x in r.fig.bridges[1].label] == ["失去 ", r"3\times \dfrac{8}{3}e^-"]


def test_bridge_ends_when_several_terms_hold_the_state():
    """The water made from H2O2 is told from the sulfate that only passes through; when the atoms
    really end up in several products the first one is used and a warning says so."""
    r = Kernel().evaluate(scene("Cu + H2O2 + H2SO4 -> CuSO4 + H2O"))
    gain = r.fig.bridges[0]
    assert (gain.id, r.fig.terms[gain.dst[0]].id, r.warnings) == ("bridge(O)", "H2O", [])
    r = Kernel().evaluate(scene("S2O8^2- + Mn^2+ + H2O -> MnO4^- + SO4^2- + H^+"))
    assert r.fig.terms[r.fig.bridges[0].dst[0]].id == "SO4_2m" and r.warnings == []
    r = Kernel().evaluate(scene("NH3 + O2 -> NO + H2O"))
    assert r.fig.terms[r.fig.bridges[0].dst[0]].id == "NO"
    assert r.warnings == ["bridge(O): several products hold O in oxidation state -2 (NO, H2O); the bridge is drawn at the first one"]


def test_agent_is_unknown_when_two_reactants_hold_the_state():
    """Al + NaOH + H2O: hydrogen is +1 in both NaOH and H2O, and all of it is reduced; the kernel
    does not guess which of the two is "the" oxidant."""
    proves = [("a", "oxidant", ("H2O",)), ("b", "oxidant", ("NaOH",)), ("c", "reductant", ("Al",)), ("d", "oxidant", ("Al",)),
              ("e", "reductant", ("H2",))]
    s = scene("Al + NaOH + H2O -> NaAlO2 + H2 ^", proves=proves)
    r = Kernel().evaluate(s)
    assert {k: v.status for k, v in r.proofs.items()} == {"a": "unknown", "b": "unknown", "c": "proved", "d": "refuted", "e": "refuted"}
    assert Kernel().holds(s, {"fn": "oxidant", "args": ["H2O"], "kw": {}}) is None
    assert r.warnings == ["bridge(H): several reactants hold H in oxidation state +1 (NaOH, H2O); the bridge is drawn at the first one"]


def test_per_species_gain_and_loss():
    asks = [("a", "gain", ("N", "HNO3")), ("b", "gain", ("N", "NO")), ("c", "loss", ("Cu", "Cu")), ("d", "loss", ("Cu", "Cu(NO3)2")),
            ("m", "lcm", ("a", "c")), ("n", "atoms", ("N", "Cu(NO3)2")), ("k", "atoms", ("N", "CuNO32")), ("t", "val", ("m/c",))]
    f = Kernel().evaluate(scene("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", asks)).facts
    assert [f[k].exact for k in "abcdmnkt"] == ["3", "3", "2", "2", "6", "6", "6", "3"]
    with pytest.raises(KernelError, match="N does not change its oxidation state in Cu\\(NO3\\)2") as e:
        Kernel().evaluate(scene("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", [("x", "gain", ("N", "Cu(NO3)2"))]))
    assert e.value.line == 3
