"""``kernel.chem_formula``: the formula parser (groups, brackets, hydrates, charges) and the
oxidation-state rule table of docs/V02-ARCH.md §4.2, and the name dictionary ``chem_names``."""

from __future__ import annotations

import pytest
import sympy as sp

from kernel import KernelError, chem
from kernel import chem_reader as cr
from kernel.chem_formula import oxidation, parse, states
from kernel.chem_names import ELEMENT_ZH, SOLUTION_ZH, SPECIES_ZH

# ---------------------------------------------------------------- parser


@pytest.mark.parametrize("text, fid, atoms, charge, parts", [
    ("KMnO4", "KMnO4", {"K": 1, "Mn": 1, "O": 4}, 0, [("K", "K"), ("Mn", "Mn"), ("O4", "O")]),
    ("Ca(OH)2", "CaOH2", {"Ca": 1, "O": 2, "H": 2}, 0, [("Ca", "Ca"), ("(", None), ("O", "O"), ("H", "H"), (")2", None)]),
    ("Al2(SO4)3", "Al2SO43", {"Al": 2, "S": 3, "O": 12}, 0,
     [("Al2", "Al"), ("(", None), ("S", "S"), ("O4", "O"), (")3", None)]),
    ("K3[Fe(CN)6]", "K3FeCN6", {"K": 3, "Fe": 1, "C": 6, "N": 6}, 0,
     [("K3", "K"), ("[", None), ("Fe", "Fe"), ("(", None), ("C", "C"), ("N", "N"), (")6", None), ("]", None)]),
    ("MnO4^-", "MnO4_m", {"Mn": 1, "O": 4}, -1, [("Mn", "Mn"), ("O4", "O"), ("^-", None)]),
    ("Fe^3+", "Fe_3p", {"Fe": 1}, 3, [("Fe", "Fe"), ("^3+", None)]),
    ("SO4^2-", "SO4_2m", {"S": 1, "O": 4}, -2, [("S", "S"), ("O4", "O"), ("^2-", None)]),
    ("[Cu(NH3)4]^2+", "CuNH34_2p", {"Cu": 1, "N": 4, "H": 12}, 2,
     [("[", None), ("Cu", "Cu"), ("(", None), ("N", "N"), ("H3", "H"), (")4", None), ("]", None), ("^2+", None)]),
    ("(NH4)2Fe(SO4)2", "NH42FeSO42", {"N": 2, "H": 8, "Fe": 1, "S": 2, "O": 8}, 0,
     [("(", None), ("N", "N"), ("H4", "H"), (")2", None), ("Fe", "Fe"), ("(", None), ("S", "S"), ("O4", "O"), (")2", None)]),
    ("CuSO4*5H2O", "CuSO4_5H2O", {"Cu": 1, "S": 1, "O": 9, "H": 10}, 0,
     [("Cu", "Cu"), ("S", "S"), ("O4", "O"), ("*5", None), ("H2", "H"), ("O", "O")]),
    ("NH3*H2O", "NH3_H2O", {"N": 1, "H": 5, "O": 1}, 0, [("N", "N"), ("H3", "H"), ("*", None), ("H2", "H"), ("O", "O")]),
])
def test_parse(text, fid, atoms, charge, parts):
    f = parse(text)
    assert (f.id, f.atoms, f.charge, list(f.parts)) == (fid, atoms, charge, parts)
    assert [f.parts[s.part] for s in f.sites] == [p for p in parts if p[1]]  # every site points at its part


def test_hydrate_dot_spellings_and_multipliers():
    a, b, c = parse("KAl(SO4)2·12H2O"), parse("KAl(SO4)2.12H2O"), parse("KAl(SO4)2*12H2O")
    assert a.ce == b.ce == c.ce == "KAl(SO4)2*12H2O" and a.id == b.id == c.id == "KAlSO42_12H2O"
    assert a.atoms == {"K": 1, "Al": 1, "S": 2, "O": 20, "H": 24}
    assert [s.seg for s in a.sites] == [0, 0, 0, 0, 1, 1]
    assert a.text == "KAl(SO4)2·12H2O"  # the text as written is kept


@pytest.mark.parametrize("text", [
    "", " ", "KMnO4x", "kMnO4", "H2O)", "(H2O", "Ca(OH]2", "()2", "Ca()2", "H02", "H2O0", "H2O^", "Fe^+3", "Fe^3", "Xx2",
    "H 2O", "CuSO4*", "*5H2O", "CuSO4**5H2O", "Fe^3+^2-", "Ca(OH)0", "H2O ", "2H2O", "H2-O", "Cu(OH*H2O)2", "A" * 61, "H1000",
])
def test_bad_formulas(text):
    with pytest.raises(KernelError, match="cannot read formula"):
        parse(text)


def test_unknown_element_is_named():
    with pytest.raises(KernelError, match="'Xx' is not an element"):
        parse("NaXx")


# ---------------------------------------------------------------- oxidation states

OX = [
    # rule 1: one element
    ("Cl2", {"Cl": "0"}), ("O3", {"O": "0"}), ("Fe", {"Fe": "0"}), ("P4", {"P": "0"}), ("Fe^2+", {"Fe": "+2"}),
    ("S^2-", {"S": "-2"}), ("O2^2-", {"O": "-1"}), ("I3^-", {"I": r"-\dfrac{1}{3}"}),
    # rule 2: fixed values, hydrides, peroxides
    ("NaCl", {"Na": "+1", "Cl": "-1"}), ("MgO", {"Mg": "+2", "O": "-2"}), ("Al2O3", {"Al": "+3", "O": "-2"}),
    ("HF", {"H": "+1", "F": "-1"}), ("OF2", {"O": "+2", "F": "-1"}), ("CaH2", {"Ca": "+2", "H": "-1"}),
    ("LiAlH4", {"Li": "+1", "Al": "+3", "H": "-1"}), ("NaBH4", {"Na": "+1", "B": "+3", "H": "-1"}),
    ("Na2O2", {"Na": "+1", "O": "-1"}), ("BaO2", {"Ba": "+2", "O": "-1"}), ("CaO2", {"Ca": "+2", "O": "-1"}),
    ("Na2O", {"Na": "+1", "O": "-2"}), ("NaOH", {"Na": "+1", "O": "-2", "H": "+1"}), ("H2O", {"H": "+1", "O": "-2"}),
    ("Ca(OH)2", {"Ca": "+2", "O": "-2", "H": "+1"}), ("OH^-", {"O": "-2", "H": "+1"}), ("H3O^+", {"H": "+1", "O": "-2"}),
    ("HO2^-", {"H": "+1", "O": "-1"}), ("KO2", {"K": "+1", "O": r"-\dfrac{1}{2}"}),
    # rule 3: no oxygen, halogens -1 and sulfur -2
    ("FeCl3", {"Fe": "+3", "Cl": "-1"}), ("FeCl2", {"Fe": "+2", "Cl": "-1"}), ("CuCl", {"Cu": "+1", "Cl": "-1"}),
    ("PCl5", {"P": "+5", "Cl": "-1"}), ("FeBr2", {"Fe": "+2", "Br": "-1"}), ("AgI", {"Ag": "+1", "I": "-1"}),
    ("Cu2S", {"Cu": "+1", "S": "-2"}), ("FeS", {"Fe": "+2", "S": "-2"}), ("CS2", {"C": "+4", "S": "-2"}),
    ("ICl", {"I": "+1", "Cl": "-1"}), ("S2Cl2", {"S": "+1", "Cl": "-1"}), ("NH4Cl", {"N": "-3", "H": "+1", "Cl": "-1"}),
    # rule 4: atom groups
    ("Fe2(SO4)3", {"Fe": "+3", "S": "+6", "O": "-2"}), ("Al2(SO4)3", {"Al": "+3", "S": "+6", "O": "-2"}),
    ("CuSO4", {"Cu": "+2", "S": "+6", "O": "-2"}), ("AgNO3", {"Ag": "+1", "N": "+5", "O": "-2"}),
    ("Fe(NO3)3", {"Fe": "+3", "N": "+5", "O": "-2"}), ("FeCO3", {"Fe": "+2", "C": "+4", "O": "-2"}),
    ("Cu2(OH)2CO3", {"Cu": "+2", "O": "-2", "H": "+1", "C": "+4"}), ("(NH4)2SO4", {"N": "-3", "H": "+1", "S": "+6", "O": "-2"}),
    ("(NH4)2Fe(SO4)2", {"N": "-3", "H": "+1", "Fe": "+2", "S": "+6", "O": "-2"}),
    ("NH4HCO3", {"N": "-3", "H": "+1", "C": "+4", "O": "-2"}), ("(NH4)2Cr2O7", {"N": "-3", "H": "+1", "Cr": "+6", "O": "-2"}),
    ("FePO4", {"Fe": "+3", "P": "+5", "O": "-2"}), ("LiFePO4", {"Li": "+1", "Fe": "+2", "P": "+5", "O": "-2"}),
    ("AgClO3", {"Ag": "+1", "Cl": "+5", "O": "-2"}), ("Ag2CrO4", {"Ag": "+1", "Cr": "+6", "O": "-2"}),
    ("Fe(CrO2)2", {"Fe": "+2", "Cr": "+3", "O": "-2"}), ("Cu(IO3)2", {"Cu": "+2", "I": "+5", "O": "-2"}),
    ("KSCN", {"K": "+1", "S": "-2", "C": "+4", "N": "-3"}), ("Fe(SCN)3", {"Fe": "+3", "S": "-2", "C": "+4", "N": "-3"}),
    ("K3[Fe(CN)6]", {"K": "+1", "Fe": "+3", "C": "+2", "N": "-3"}), ("K4[Fe(CN)6]", {"K": "+1", "Fe": "+2", "C": "+2", "N": "-3"}),
    ("[Ag(NH3)2]^+", {"Ag": "+1", "N": "-3", "H": "+1"}), ("[Cu(NH3)4]SO4", {"Cu": "+2", "N": "-3", "H": "+1", "S": "+6", "O": "-2"}),
    ("CO(NH2)2", {"C": "+4", "O": "-2", "N": "-3", "H": "+1"}), ("Pb(CH3COO)2", {"Pb": "+2", "C": "0", "H": "+1", "O": "-2"}),
    ("K2S2O8", {"K": "+1", "S": "+6", "O": r"-\dfrac{7}{4}"}), ("S2O8^2-", {"S": "+6", "O": r"-\dfrac{7}{4}"}),
    # rule 5: the one element left
    ("K2MnO4", {"K": "+1", "Mn": "+6", "O": "-2"}), ("MnO2", {"Mn": "+4", "O": "-2"}), ("Cr2O7^2-", {"Cr": "+6", "O": "-2"}),
    ("K2FeO4", {"K": "+1", "Fe": "+6", "O": "-2"}), ("HClO", {"H": "+1", "Cl": "+1", "O": "-2"}),
    ("KClO3", {"K": "+1", "Cl": "+5", "O": "-2"}), ("HClO4", {"H": "+1", "Cl": "+7", "O": "-2"}), ("ClO2", {"Cl": "+4", "O": "-2"}),
    ("Ca(ClO)2", {"Ca": "+2", "Cl": "+1", "O": "-2"}), ("Na2SO3", {"Na": "+1", "S": "+4", "O": "-2"}),
    ("Na2S2O3", {"Na": "+1", "S": "+2", "O": "-2"}), ("S4O6^2-", {"S": r"+\dfrac{5}{2}", "O": "-2"}),
    ("NO", {"N": "+2", "O": "-2"}), ("NO2", {"N": "+4", "O": "-2"}), ("N2O", {"N": "+1", "O": "-2"}), ("N2H4", {"N": "-2", "H": "+1"}),
    ("NH4^+", {"N": "-3", "H": "+1"}), ("NaNO2", {"Na": "+1", "N": "+3", "O": "-2"}), ("CO", {"C": "+2", "O": "-2"}),
    ("H2C2O4", {"H": "+1", "C": "+3", "O": "-2"}), ("CH4", {"C": "-4", "H": "+1"}), ("C2H5OH", {"C": "-2", "H": "+1", "O": "-2"}),
    ("CH3COOH", {"C": "0", "H": "+1", "O": "-2"}), ("CH3CH2OH", {"C": "-2", "H": "+1", "O": "-2"}),
    ("Pb3O4", {"Pb": r"+\dfrac{8}{3}", "O": "-2"}), ("PbO2", {"Pb": "+4", "O": "-2"}), ("Cu2O", {"Cu": "+1", "O": "-2"}),
    ("KIO3", {"K": "+1", "I": "+5", "O": "-2"}), ("CaC2", {"Ca": "+2", "C": "-1"}), ("Mg3N2", {"Mg": "+2", "N": "-3"}),
    ("NaN3", {"Na": "+1", "N": r"-\dfrac{1}{3}"}), ("H3PO4", {"H": "+1", "P": "+5", "O": "-2"}), ("SiO2", {"Si": "+4", "O": "-2"}),
    ("LiCoO2", {"Li": "+1", "Co": "+3", "O": "-2"}), ("V2O5", {"V": "+5", "O": "-2"}),
    # school conventions the rules cannot reach
    ("FeS2", {"Fe": "+2", "S": "-1"}), ("CuFeS2", {"Cu": "+2", "Fe": "+2", "S": "-2"}), ("Si3N4", {"Si": "+4", "N": "-3"}),
    ("SiC", {"Si": "+4", "C": "-4"}), ("FeCr2O4", {"Fe": "+2", "Cr": "+3", "O": "-2"}),
]


@pytest.mark.parametrize("formula, want", OX, ids=[f for f, _ in OX])
def test_oxidation_states(formula, want):
    assert chem.oxidation_tex(formula) == want
    f = parse(formula)
    assert sum(v * s.n for s, v in zip(f.sites, oxidation(f))) == f.charge  # the states add up to the charge
    assert all(isinstance(v, sp.Rational) for v in oxidation(f))  # exact


def test_two_states_of_one_element():
    """NH4NO3 holds nitrogen twice; the atom groups tell the two sites apart."""
    f = parse("NH4NO3")
    assert states(f, "N") == [-3, 5] and [str(v) for v in oxidation(f)] == ["-3", "1", "5", "-2"]
    assert chem.oxidation_tex("NH4NO3") == {"N": r"-3,\ +5", "H": "+1", "O": "-2"}
    assert chem.oxidation_tex("NH4NO2")["N"] == r"-3,\ +3"


def test_hydrate_segments_are_solved_separately():
    assert chem.oxidation_tex("CuSO4·5H2O") == {"Cu": "+2", "S": "+6", "O": "-2", "H": "+1"}
    assert chem.oxidation_tex("Na2S2O3*5H2O")["S"] == "+2"
    assert chem.oxidation_tex("Na2O2*8H2O")["O"] == r"-1,\ -2"  # the peroxide is not averaged with the water
    assert chem.oxidation_tex("KAl(SO4)2*12H2O") == {"K": "+1", "Al": "+3", "S": "+6", "O": "-2", "H": "+1"}


@pytest.mark.parametrize("formula, message", [
    ("CuFeO2", "Cu and Fe are both undetermined"),  # no rule separates two transition metals
    ("NaF2", "do not add up"),
    ("Na2^+", None),  # reads, but: checked below
])
def test_oxidation_states_that_cannot_be_assigned(formula, message):
    if message is None:
        assert chem.oxidation_tex(formula) == {"Na": r"+\dfrac{1}{2}"}  # rule 1 is purely arithmetic
        return
    with pytest.raises(KernelError, match=message):
        chem.oxidation_tex(formula)


def test_ox_readings():
    assert cr.ox_form(7) == {"exact": "7", "latex": "+7", "spoken": "正七价", "float": 7.0}
    assert cr.ox_form(-1) == {"exact": "-1", "latex": "-1", "spoken": "负一价", "float": -1.0}
    assert cr.ox_form(0) == {"exact": "0", "latex": "0", "spoken": "零价", "float": 0.0}
    f = cr.ox_form(sp.Rational(8, 3))
    assert (f["exact"], f["latex"], f["spoken"]) == ("8/3", r"+\dfrac{8}{3}", "正三分之八价")
    assert cr.ox_form(sp.Rational(-1, 2))["spoken"] == "负二分之一价"


# ---------------------------------------------------------------- names


def test_dictionary_size_and_health():
    """At least 150 substances; every key is in the spelling the parser normalises to and gets
    oxidation states (so a typo in the table cannot hide)."""
    assert len(SPECIES_ZH) >= 150
    assert len({k for k in SPECIES_ZH if "^" not in k}) >= 150  # not counting ions
    for key, name in SPECIES_ZH.items():
        f = parse(key)
        assert f.ce == key, key
        assert chem.oxidation_tex(key), key
        assert name and all("一" <= ch <= "鿿" for ch in name), key
    assert all(parse(k).ce == k for k in SOLUTION_ZH)
    assert len(ELEMENT_ZH) == 92 and len(set(ELEMENT_ZH.values())) == 92


def test_names_required_by_the_spec():
    want = {"KMnO4": "高锰酸钾", "HCl": "氯化氢", "KCl": "氯化钾", "MnCl2": "氯化锰", "Cl2": "氯气", "H2O": "水", "MnO2": "二氧化锰",
            "H2SO4": "硫酸", "HNO3": "硝酸", "CuSO4": "硫酸铜", "FeSO4": "硫酸亚铁", "Cu(NO3)2": "硝酸铜", "NO": "一氧化氮",
            "Al2(SO4)3": "硫酸铝", "H2": "氢气", "O2": "氧气"}
    assert {k: SPECIES_ZH[k] for k in want} == want
    symbols = "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Mn Fe Cu Zn Ag Br I Ba Cr".split()
    assert "".join(ELEMENT_ZH[s] for s in symbols) == "氢氦锂铍硼碳氮氧氟氖钠镁铝硅磷硫氯氩钾钙锰铁铜锌银溴碘钡铬"


@pytest.mark.parametrize("formula, tag, name, known", [
    ("HCl", None, "氯化氢", True), ("HCl", "浓", "浓盐酸", True), ("HCl", "稀", "稀盐酸", True), ("HCl", "aq", "盐酸", True),
    ("H2SO4", "稀", "稀硫酸", True), ("H2SO4", "浓", "浓硫酸", True), ("HNO3", "稀", "稀硝酸", True),
    ("NH3·H2O", "浓", "浓氨水", True), ("NH3.H2O", None, "一水合氨", True), ("NaOH", "aq", "氢氧化钠溶液", True),
    ("KMnO4", "aq", "高锰酸钾", True),  # no solution name of its own: the tag is not read
    ("NaCl", "s", "氯化钠", True), ("Fe", None, "铁", True), ("C", None, "碳", True), ("Fe^3+", None, "铁离子", True),
    ("Fe^2+", None, "亚铁离子", True), ("MnO4^-", None, "高锰酸根离子", True), ("CuSO4·5H2O", None, "五水合硫酸铜", True),
    ("La2O3", None, "La2O3", False), ("La^3+", None, "La^3+", False),
])
def test_species_names(formula, tag, name, known):
    assert cr.species_name(parse(formula), tag) == (name, known)
