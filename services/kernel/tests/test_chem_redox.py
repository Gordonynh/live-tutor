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
from kernel.chem_formula import parse, state_range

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


# Reactions of SIMPLE in which the atoms that change are spread over several terms, so that one
# of the three bridges has no single end and is not drawn (worked out by hand from the balanced
# equation, not read off the kernel):
SPLIT = {
    "NH3 + O2 -> NO + H2O": {"bridge(O)"},  # 10 O: 4 end up in NO, 6 in H2O
    "H2S + O2 -> SO2 + H2O": {"bridge(O)"},  # 6 O: 4 in SO2, 2 in H2O
    "CH4 + O2 -> CO2 + H2O": {"bridge(O)"},  # 4 O: 2 in CO2, 2 in H2O
    "C2H5OH + O2 -> CO2 + H2O": {"bridge(O)"},  # 6 O from O2 among the 7 of 2CO2 + 3H2O
    "SO2 + KMnO4 + H2O -> K2SO4 + MnSO4 + H2SO4": {"bridge(S)"},  # 5 S(+6): 1 + 2 + 2 over three sulfates
    "Al + NaOH + H2O -> NaAlO2 + H2 ^": {"bridge(H)", "wire"},  # 6 H(+1): 2 from NaOH, 4 from H2O
}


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

    # the three bridges: ids, style, ends on the right element, labels that multiply out to the total.
    # A bridge whose atoms are spread over several terms (SPLIT) is not in the figure at all.
    by_id = {b.id: b for b in fig.bridges}
    absent = SPLIT.get(text, set())
    assert list(by_id) == [b for b in (f"bridge({red})", f"bridge({oxi})", "wire") if b not in absent]
    assert sorted(w.split(":")[0] for w in r.warnings if "not drawn" in w) == sorted(absent)
    gain, loss, wire = by_id.get(f"bridge({red})"), by_id.get(f"bridge({oxi})"), by_id.get("wire")
    part = lambda at: fig.terms[at[0]].parts[at[1]]  # noqa: E731
    side = lambda at: fig.terms[at[0]].side  # noqa: E731
    num = lambda p: sp.Rational(p.ox.replace("\\dfrac{", "").replace("}{", "/").replace("}", ""))  # noqa: E731
    per_gain, per_loss = sp.Rational(f["g"].exact), sp.Rational(f["l"].exact)
    for bridge, el, per, above, word in ((gain, red, per_gain, True, "得到 "), (loss, oxi, per_loss, False, "失去 ")):
        if bridge is None:
            continue
        assert (bridge.style, bridge.above) == ("double", above)
        assert (part(bridge.src).el, part(bridge.dst).el, side(bridge.src), side(bridge.dst)) == (el, el, "l", "r")
        assert [x.t for x in bridge.label] == ["text", "math"] and bridge.label[0].s == word
        n = electrons / per
        assert n == int(n) and bridge.label[1].s == cr.electrons_tex(int(n), per)
        # the oxidation state really drops along the upper bridge and rises along the lower one
        change = num(part(bridge.dst)) - num(part(bridge.src))
        assert change == (-per if above else per)
    if wire is not None:
        assert (wire.style, wire.above, wire.label[0].s) == ("single", True, f"{electrons}e^-")
        assert (part(wire.src).el, part(wire.dst).el, side(wire.src), side(wire.dst)) == (oxi, red, "l", "l")
        if gain is not None and loss is not None:
            assert (wire.src, wire.dst) == (loss.src, gain.src)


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
    # the label never shows a fraction of an electron: 3 Fe x 8/3 is written as the total
    assert [x.s for x in r.fig.bridges[1].label] == ["失去 ", "8e^-"]
    assert [x.s for x in r.fig.bridges[0].label] == ["得到 ", r"4\times 2e^-"]


def test_bridge_ends_when_several_terms_hold_the_state():
    """The water made from H2O2 is told from the sulfate that only passes through; when the atoms
    really end up in several products there is no bridge for that element and a warning says so."""
    r = Kernel().evaluate(scene("Cu + H2O2 + H2SO4 -> CuSO4 + H2O"))
    gain = r.fig.bridges[0]
    assert (gain.id, r.fig.terms[gain.dst[0]].id, r.warnings) == ("bridge(O)", "H2O", [])
    r = Kernel().evaluate(scene("S2O8^2- + Mn^2+ + H2O -> MnO4^- + SO4^2- + H^+"))
    assert r.fig.terms[r.fig.bridges[0].dst[0]].id == "SO4_2m" and r.warnings == []
    r = Kernel().evaluate(scene("NH3 + O2 -> NO + H2O"))
    assert [b.id for b in r.fig.bridges] == ["bridge(N)", "wire"]  # no bridge(O): its far end would be NO *and* H2O
    assert r.warnings == ["bridge(O): not drawn, the O atoms that change are spread over several products in oxidation "
                          "state -2 (NO, H2O) and a bridge has one end on each side"]


def test_agent_is_unknown_when_two_reactants_hold_the_state():
    """Al + NaOH + H2O: hydrogen is +1 in both NaOH and H2O, and all of it is reduced; the kernel
    does not guess which of the two is "the" oxidant."""
    proves = [("a", "oxidant", ("H2O",)), ("b", "oxidant", ("NaOH",)), ("c", "reductant", ("Al",)), ("d", "oxidant", ("Al",)),
              ("e", "reductant", ("H2",))]
    s = scene("Al + NaOH + H2O -> NaAlO2 + H2 ^", proves=proves)
    r = Kernel().evaluate(s)
    assert {k: v.status for k, v in r.proofs.items()} == {"a": "unknown", "b": "unknown", "c": "proved", "d": "refuted", "e": "refuted"}
    assert Kernel().holds(s, {"fn": "oxidant", "args": ["H2O"], "kw": {}}) is None
    assert [b.id for b in r.fig.bridges] == ["bridge(Al)"]  # neither bridge(H) nor the single-line bridge can start at one term
    assert r.warnings == ["bridge(H): not drawn, the H atoms that change are spread over several reactants in oxidation "
                          "state +1 (NaOH, H2O) and a bridge has one end on each side",
                          "wire: not drawn, the H atoms that change are spread over several reactants (NaOH, H2O)"]


def test_per_species_gain_and_loss():
    asks = [("a", "gain", ("N", "HNO3")), ("b", "gain", ("N", "NO")), ("c", "loss", ("Cu", "Cu")), ("d", "loss", ("Cu", "Cu(NO3)2")),
            ("m", "lcm", ("a", "c")), ("n", "atoms", ("N", "Cu(NO3)2")), ("k", "atoms", ("N", "CuNO32")), ("t", "val", ("m/c",))]
    f = Kernel().evaluate(scene("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", asks)).facts
    assert [f[k].exact for k in "abcdmnkt"] == ["3", "3", "2", "2", "6", "6", "6", "3"]
    with pytest.raises(KernelError, match="N does not change its oxidation state in Cu\\(NO3\\)2") as e:
        Kernel().evaluate(scene("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", [("x", "gain", ("N", "Cu(NO3)2"))]))
    assert e.value.line == 3


# ================================================================ regressions: independent v0.2 review
# Every expected value below was worked out by hand (the derivation is in the comment next to it),
# not read off the kernel.

# ---------------------------------------------------------------- 8: a bridge with no single end is not drawn


def bridges(text: str):
    r = Kernel().evaluate(scene(text))
    return r, {b.id: (r.fig.terms[b.src[0]].id, r.fig.terms[b.dst[0]].id, "".join(x.s for x in b.label)) for b in r.fig.bridges}


def test_ammonia_oxidation_has_no_oxygen_bridge():
    """4NH3 + 5O2 = 4NO + 6H2O. N: -3 -> +2, 4 atoms x 5 = 20 e⁻, NH3 -> NO. O: 0 -> -2, 10 atoms,
    of which 4 end up in NO and 6 in H2O: no single product, so no bridge(O). The single-line
    bridge only touches reactants (N of NH3 -> O of O2) and stays."""
    r, b = bridges("NH3 + O2 -> NO + H2O")
    assert b == {"bridge(N)": ("NH3", "NO", r"失去 4\times 5e^-"), "wire": ("NH3", "O2", "20e^-")}
    assert len(r.warnings) == 1 and r.warnings[0].startswith("bridge(O): not drawn") and "(NO, H2O)" in r.warnings[0]


def test_aluminium_in_lye_has_no_hydrogen_bridge_and_no_wire():
    """2Al + 2NaOH + 2H2O = 2NaAlO2 + 3H2. The 6 H that are reduced come from NaOH (2) and H2O (4):
    bridge(H) and the single-line bridge would have to start at both. Al: 0 -> +3, 2 x 3 = 6 e⁻."""
    r, b = bridges("Al + NaOH + H2O -> NaAlO2 + H2 ^")
    assert b == {"bridge(Al)": ("Al", "NaAlO2", r"失去 2\times 3e^-")}
    assert [w.split(":")[0] for w in r.warnings] == ["bridge(H)", "wire"]
    # facts are still there: only the drawing is refused
    r = Kernel().evaluate(scene("Al + NaOH + H2O -> NaAlO2 + H2 ^", [("ne", "transfer", ()), ("g", "gain", ("H",))]))
    assert (r.facts["ne"].exact, r.facts["g"].exact) == ("6", "1")


def test_spectators_do_not_block_a_bridge():
    """Cu + H2O2 + H2SO4 = CuSO4 + 2H2O: the 2 O of H2O2 (-1) become the 2 O of water (-2); the 4 O
    of the sulfate only pass through. All three bridges have definite ends."""
    r, b = bridges("Cu + H2O2 + H2SO4 -> CuSO4 + H2O")
    assert b == {"bridge(O)": ("H2O2", "H2O", r"得到 2\times e^-"), "bridge(Cu)": ("Cu", "CuSO4", "失去 2e^-"),
                 "wire": ("Cu", "H2O2", "2e^-")}
    assert r.warnings == []


def test_p04_keeps_its_three_bridges():
    r, b = bridges("KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O")
    assert b == {"bridge(Mn)": ("KMnO4", "MnCl2", r"得到 2\times 5e^-"), "bridge(Cl)": ("HCl", "Cl2", r"失去 10\times e^-"),
                 "wire": ("HCl", "KMnO4", "10e^-")}
    assert r.warnings == []


# ---------------------------------------------------------------- 9: oxidation states are range-checked


@pytest.mark.parametrize("formula, want", [
    ("SiH4", {"Si": "+4", "H": "-1"}),  # hydrogen is the more electronegative partner (school convention)
    ("Si2H6", {"Si": "+3", "H": "-1"}),
    ("SiHCl3", {"Si": "+4", "H": "-1", "Cl": "-1"}),  # 4 - 1 - 3 = 0
    ("H2SiO3", {"H": "+1", "Si": "+4", "O": "-2"}),  # next to oxygen hydrogen is +1 as always
    ("CrO5", {"Cr": "+6", "O": r"-\dfrac{6}{5}"}),  # CrO(O2)2: one oxo O (-2) and four peroxo O (-1): -6 over 5 atoms
    ("CrO(O2)2", {"Cr": "+6", "O": r"-\dfrac{6}{5}"}),
    ("H2SO5", {"H": "+1", "S": "+6", "O": r"-\dfrac{8}{5}"}),  # 2 + 6 = 8 over 5 O: three oxide, two peroxo
    ("KHSO5", {"K": "+1", "H": "+1", "S": "+6", "O": r"-\dfrac{8}{5}"}),
    ("HSO5^-", {"H": "+1", "S": "+6", "O": r"-\dfrac{8}{5}"}),
    ("K2S2O8", {"K": "+1", "S": "+6", "O": r"-\dfrac{7}{4}"}),  # unchanged
    ("XeO4", {"Xe": "+8", "O": "-2"}), ("OsO4", {"Os": "+8", "O": "-2"}), ("Mn2O7", {"Mn": "+7", "O": "-2"}),  # real maxima pass
    ("OF2", {"O": "+2", "F": "-1"}), ("KO2", {"K": "+1", "O": r"-\dfrac{1}{2}"}), ("Mg2Si", {"Mg": "+2", "Si": "-4"}),
])
def test_conventions_and_peroxo_compounds(formula, want):
    assert chem.oxidation_tex(formula) == want


@pytest.mark.parametrize("formula, el, got", [
    ("ZnO2", "Zn", "+4"),  # zinc peroxide read as an oxide; zinc stops at +2
    ("Na2CO4", "C", "+6"),  # percarbonate; carbon stops at +4
    ("HNO4", "N", "+7"),  # peroxynitric acid; nitrogen stops at +5
    ("H3PO5", "P", "+7"),  # peroxophosphoric acid; phosphorus stops at +5
    ("H2CrO6", "Cr", "+10"),  # chromium stops at +6
    ("NaClO5", "Cl", "+9"),  # chlorine stops at +7
])
def test_impossible_states_are_refused(formula, el, got):
    with pytest.raises(KernelError, match=rf"the rules give {el} \{got}, outside its possible range") as e:
        chem.oxidation_tex(formula)
    assert "peroxo" in e.value.msg
    with pytest.raises(KernelError, match="outside its possible range") as e:  # and so is a reaction that contains it
        Kernel().evaluate(scene(f"{formula} + H2O -> {formula} + H2"))
    assert e.value.line == 2


def test_state_ranges():
    """Group maxima and minima of the elements school chemistry meets."""
    want = {"H": (-1, 1), "O": (-2, 2), "F": (-1, 0), "Na": (0, 1), "Mg": (0, 2), "Al": (-5, 3), "C": (-4, 4), "Si": (-4, 4),
            "N": (-3, 5), "P": (-3, 5), "S": (-2, 6), "Cl": (-1, 7), "I": (-1, 7), "Cr": (0, 6), "Mn": (0, 7), "Fe": (0, 8),
            "Cu": (0, 3), "Zn": (0, 2), "Ag": (0, 3), "Pb": (-4, 4), "Xe": (0, 8), "Ar": (0, 0)}
    assert {el: state_range(el) for el in want} == want


# ---------------------------------------------------------------- 10: no fraction of an electron on a bridge


def test_label_forms():
    assert cr.electrons_tex(2, 5) == r"2\times 5e^-" and cr.electrons_tex(10, 1) == r"10\times e^-" and cr.electrons_tex(1, 2) == "2e^-"
    assert cr.electrons_tex(3, sp.Rational(8, 3)) == "8e^-" and cr.electrons_tex(4, sp.Rational(1, 2)) == "2e^-"
    assert cr.electrons_tex(40, sp.Rational(1, 4)) == "10e^-"


@pytest.mark.parametrize("text, gain, loss, wire", [
    # Fe3O4 + 4CO = 3Fe + 4CO2: 3 Fe from +8/3 to 0 take 8 e⁻ in all; 4 C from +2 to +4 give 4 x 2
    ("Fe3O4 + CO -> Fe + CO2", "得到 8e^-", r"失去 4\times 2e^-", "8e^-"),
    # I2 + 2Na2S2O3 = Na2S4O6 + 2NaI: 2 I from 0 to -1 take 2 x 1; 4 S from +2 to +5/2 give 2 e⁻ in all
    ("I2 + Na2S2O3 -> Na2S4O6 + NaI", r"得到 2\times e^-", "失去 2e^-", "2e^-"),
    # 5S2O8²⁻ + 2Mn²⁺ + 8H2O = 2MnO4⁻ + 10SO4²⁻ + 16H⁺: 40 O from -7/4 to -2 take 10 e⁻; 2 Mn from +2 to +7 give 2 x 5
    ("S2O8^2- + Mn^2+ + H2O -> MnO4^- + SO4^2- + H^+", "得到 10e^-", r"失去 2\times 5e^-", "10e^-"),
    # 3Fe + 2O2 = Fe3O4: 4 O from 0 to -2 take 4 x 2; 3 Fe from 0 to +8/3 give 8 e⁻ in all
    ("Fe + O2 -> Fe3O4", r"得到 4\times 2e^-", "失去 8e^-", "8e^-"),
])
def test_fractional_counts_are_written_as_totals(text, gain, loss, wire):
    r = Kernel().evaluate(scene(text))
    labels = ["".join(x.s for x in b.label) for b in r.fig.bridges]
    assert labels == [gain, loss, wire]
    assert not any("dfrac" in s for s in labels)


# ---------------------------------------------------------------- 11: two balancings left by atoms and charge


@pytest.mark.parametrize("text, coefs, electrons, red, oxi", [
    # 2KMnO4 + 5H2S + 3H2SO4 = K2SO4 + 2MnSO4 + 5S + 8H2O
    #   K 2 | Mn 2 | S 5+3 = 1+2+5 | H 10+6 = 16 | O 8+12 = 4+8+8; Mn +7 -> +2: 2 x 5 = 10; S -2 -> 0: 5 x 2 = 10
    ("KMnO4 + H2S + H2SO4 -> K2SO4 + MnSO4 + S v + H2O", [2, 5, 3, 1, 2, 5, 8], 10, "Mn", "S"),
    # 2KMnO4 + 5H2O2 + 3H2SO4 = K2SO4 + 2MnSO4 + 5O2 + 8H2O
    #   S 3 = 1+2 | H 10+6 = 16 | O 8+10+12 = 4+8+10+8; Mn: 10; O -1 -> 0: 10 x 1 = 10
    ("KMnO4 + H2O2 + H2SO4 -> K2SO4 + MnSO4 + O2 ^ + H2O", [2, 5, 3, 1, 2, 5, 8], 10, "Mn", "O"),
    # K2Cr2O7 + 3H2O2 + 4H2SO4 = K2SO4 + Cr2(SO4)3 + 3O2 + 7H2O
    #   S 4 = 1+3 | H 6+8 = 14 | O 7+6+16 = 4+12+6+7; Cr +6 -> +3: 2 x 3 = 6; O: 6 x 1 = 6
    ("K2Cr2O7 + H2O2 + H2SO4 -> K2SO4 + Cr2(SO4)3 + O2 ^ + H2O", [1, 3, 4, 1, 1, 3, 7], 6, "Cr", "O"),
    # 2MnO4⁻ + 5H2O2 + 6H⁺ = 2Mn²⁺ + 5O2 + 8H2O: charge -2+6 = +4 | H 10+6 = 16 | O 8+10 = 10+8
    ("MnO4^- + H2O2 + H^+ -> Mn^2+ + O2 ^ + H2O", [2, 5, 6, 2, 5, 8], 10, "Mn", "O"),
    # 5Na2O2 + 2KMnO4 + 8H2SO4 = 5Na2SO4 + K2SO4 + 2MnSO4 + 5O2 + 8H2O
    #   Na 10 | S 8 = 5+1+2 | H 16 | O 10+8+32 = 20+4+8+10+8
    ("Na2O2 + KMnO4 + H2SO4 -> Na2SO4 + K2SO4 + MnSO4 + O2 ^ + H2O", [5, 2, 8, 5, 1, 2, 5, 8], 10, "Mn", "O"),
])
def test_electron_bookkeeping_settles_the_balancing(text, coefs, electrons, red, oxi):
    assert chem.balance(text) == coefs and chem.electrons(text) == electrons
    asks = [("ne", "transfer", ()), ("full", "equation", ())]
    proves = [("p1", "reduced", (red,)), ("p2", "oxidized", (oxi,)), ("p3", "conserved", ()), ("p4", "balanced", ())]
    r = Kernel().evaluate(scene(text, asks, proves, [("ne", str(electrons))]))
    assert [t.coef for t in r.fig.terms] == coefs and r.facts["ne"].exact == str(electrons) and r.checks["ne"].ok
    assert [p.status for p in r.proofs.values()] == ["proved"] * 4 and chem.is_balanced(r.facts["full"].exact)
    assert [b.id for b in r.fig.bridges] == [f"bridge({red})", f"bridge({oxi})", "wire"]
    # the assumption that picked this balancing is on record
    assert len(r.warnings) == 1 and r.warnings[0].startswith("atoms and charge alone allow 2 independent balancings")


def test_what_the_bookkeeping_assumed():
    r = Kernel().evaluate(scene("KMnO4 + H2S + H2SO4 -> K2SO4 + MnSO4 + S v + H2O"))
    assert "S in state +6 does not change" in r.warnings[0]  # the sulfate is a spectator; H2S alone is oxidised
    gain, loss, wire = r.fig.bridges
    ends = lambda b: (r.fig.terms[b.src[0]].id, r.fig.terms[b.dst[0]].id)  # noqa: E731
    assert (ends(gain), ends(loss), ends(wire)) == (("KMnO4", "MnSO4"), ("H2S", "S"), ("H2S", "KMnO4"))
    assert ["".join(x.s for x in b.label) for b in r.fig.bridges] == [r"得到 2\times 5e^-", r"失去 5\times 2e^-", "10e^-"]


@pytest.mark.parametrize("text, coefs, electrons", [
    # H2S + H2SO4(浓) = S + SO2 + 2H2O: states move towards each other and do not cross, -2 -> 0 and +6 -> +4
    ("H2S + H2SO4(浓) -> S v + SO2 ^ + H2O", [1, 1, 1, 1, 2], 2),
    # Na2S2O3 + H2SO4 = Na2SO4 + S + SO2 + H2O: the sulfate stays; one S of the thiosulfate (+2) goes to 0, one to +4
    ("Na2S2O3 + H2SO4 -> Na2SO4 + S v + SO2 ^ + H2O", [1, 1, 1, 1, 1, 1], 2),
])
def test_module_functions_balance_what_evaluate_refuses_for_its_type(text, coefs, electrons):
    assert chem.balance(text) == coefs and chem.electrons(text) == electrons
    with pytest.raises(KernelError, match="not supported") as e:
        Kernel().evaluate(scene(text))
    assert e.value.line == 2


@pytest.mark.parametrize("text", [
    "KMnO4 + HCl -> KCl + MnCl2 + Cl2 ^ + ClO2 + H2O",  # Cl2 : ClO2 is free
    "Cu + HNO3 -> Cu(NO3)2 + NO ^ + NO2 ^ + H2O",  # NO : NO2 is free
    "Cl2 + KOH -> KCl + KClO + KClO3 + H2O",  # KClO : KClO3 is free
])
def test_a_free_ratio_is_still_refused(text):
    with pytest.raises(KernelError, match="2 independent balancings.*does not single one out") as e:
        Kernel().evaluate(scene(text))
    assert e.value.line == 2


def test_one_dimensional_equations_take_no_extra_rows():
    """The bookkeeping rows are only consulted when atoms and charge leave a choice: in p04 the
    chloride is on both sides and most of it is *not* a spectator."""
    r = Kernel().evaluate(scene("KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O"))
    assert [t.coef for t in r.fig.terms] == [2, 16, 2, 2, 5, 8] and r.warnings == []
