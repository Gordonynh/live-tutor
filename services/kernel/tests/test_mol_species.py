"""``kernel.mol`` beyond the acceptance of test_mol_golden.py: a table of molecules and ions of the
school syllabus whose expected values were written by hand (not produced by the kernel), the
exact template geometry, what the kernel refuses, and the edges of the statement semantics."""

from __future__ import annotations

import json

import pytest
import sympy as sp

from contracts import Call, KernelResult
from kernel import Kernel, KernelError, mol
from kernel import mol_data as md
from kernel.chem_names import SPECIES_ZH


def scene(formulas: str, asks: str = "", proves: str = "", checks: str = "") -> dict:
    """``mol`` lines from 2 on (the ``fig`` line is 1), then asks, proves (``name=fn(args)``) and
    checks (``name==expr``), one per line, separated by ``;``."""
    out = {"name": "M", "kind": "mol3d", "mols": [], "asks": [], "proves": [], "checks": []}
    no = 1
    for f in formulas.split():
        no += 1
        out["mols"].append({"formula": f, "line": no})
    for key, items in (("asks", asks), ("proves", proves)):
        for item in filter(None, (s.strip() for s in items.split(";"))):
            no += 1
            name, call = item.split("=")
            fn, args = call.strip().rstrip(")").split("(")
            out[key].append({"name": name.strip(), "expr": {"fn": fn, "args": [a.strip() for a in args.split(",") if a.strip()], "kw": {}}, "line": no})
    for item in filter(None, (s.strip() for s in checks.split(";"))):
        no += 1
        name, expr = item.split("==")
        out["checks"].append({"name": name.strip(), "expr": expr.strip(), "line": no})
    return out


# formula, id, centre, a, x, b, lone pairs, pairs, hybridisation, shape, VSEPR model, polar (None: an ion), bond order drawn.
# Written by hand from the textbook treatment of each species; the kernel must reproduce it.
SPECIES = [
    # ---- molecules
    ("CH4", "CH4", "C", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("NH3", "NH3", "N", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("H2O", "H2O", "O", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("CO2", "CO2", "C", 4, 2, 2, 0, 2, "sp", "直线形", "linear", False, 2),
    ("CS2", "CS2", "C", 4, 2, 2, 0, 2, "sp", "直线形", "linear", False, 2),
    ("BeCl2", "BeCl2", "Be", 2, 2, 1, 0, 2, "sp", "直线形", "linear", False, 1),
    ("BF3", "BF3", "B", 3, 3, 1, 0, 3, "sp2", "平面三角形", "trigonal", False, 1),
    ("BCl3", "BCl3", "B", 3, 3, 1, 0, 3, "sp2", "平面三角形", "trigonal", False, 1),
    ("AlCl3", "AlCl3", "Al", 3, 3, 1, 0, 3, "sp2", "平面三角形", "trigonal", False, 1),
    ("SO2", "SO2", "S", 6, 2, 2, 1, 3, "sp2", "V 形", "trigonal", True, 2),
    ("SO3", "SO3", "S", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", False, 2),
    ("SeO3", "SeO3", "Se", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", False, 2),
    ("CCl4", "CCl4", "C", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("CF4", "CF4", "C", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("SiH4", "SiH4", "Si", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("SiF4", "SiF4", "Si", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("SiCl4", "SiCl4", "Si", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", False, 1),
    ("PH3", "PH3", "P", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("PCl3", "PCl3", "P", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("NF3", "NF3", "N", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("NCl3", "NCl3", "N", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("AsH3", "AsH3", "As", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", True, 1),
    ("H2S", "H2S", "S", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("H2Se", "H2Se", "Se", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("OF2", "OF2", "O", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("Cl2O", "Cl2O", "O", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("SCl2", "SCl2", "S", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", True, 1),
    ("XeO3", "XeO3", "Xe", 8, 3, 2, 1, 4, "sp3", "三角锥形", "tetra", True, 2),
    ("XeO4", "XeO4", "Xe", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", False, 2),
    ("PCl5", "PCl5", "P", 5, 5, 1, 0, 5, "sp3d", "三角双锥形", "bipyramid", False, 1),
    ("PF5", "PF5", "P", 5, 5, 1, 0, 5, "sp3d", "三角双锥形", "bipyramid", False, 1),
    ("SF6", "SF6", "S", 6, 6, 1, 0, 6, "sp3d2", "正八面体形", "octa", False, 1),
    # ---- cations
    ("NH4^+", "NH4_p", "N", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("PH4^+", "PH4_p", "P", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("PCl4^+", "PCl4_p", "P", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("H3O^+", "H3O_p", "O", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("H2F^+", "H2F_p", "F", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", None, 1),
    ("NO2^+", "NO2_p", "N", 4, 2, 2, 0, 2, "sp", "直线形", "linear", None, 1),
    ("CH3^+", "CH3_p", "C", 3, 3, 1, 0, 3, "sp2", "平面三角形", "trigonal", None, 1),
    # ---- anions
    ("CH3^-", "CH3_m", "C", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("NH2^-", "NH2_m", "N", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", None, 1),
    ("BH4^-", "BH4_m", "B", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("BF4^-", "BF4_m", "B", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("NO2^-", "NO2_m", "N", 6, 2, 2, 1, 3, "sp2", "V 形", "trigonal", None, 1),
    ("NO3^-", "NO3_m", "N", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", None, 1),
    ("CO3^2-", "CO3_2m", "C", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", None, 1),
    ("BO3^3-", "BO3_3m", "B", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", None, 1),
    ("SiO3^2-", "SiO3_2m", "Si", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", None, 1),
    ("SO3^2-", "SO3_2m", "S", 8, 3, 2, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("ClO3^-", "ClO3_m", "Cl", 8, 3, 2, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("BrO3^-", "BrO3_m", "Br", 8, 3, 2, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("IO3^-", "IO3_m", "I", 8, 3, 2, 1, 4, "sp3", "三角锥形", "tetra", None, 1),
    ("ClO2^-", "ClO2_m", "Cl", 8, 2, 2, 2, 4, "sp3", "V 形", "tetra", None, 1),
    ("SO4^2-", "SO4_2m", "S", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("PO4^3-", "PO4_3m", "P", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("ClO4^-", "ClO4_m", "Cl", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("SiO4^4-", "SiO4_4m", "Si", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("SeO4^2-", "SeO4_2m", "Se", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("AsO4^3-", "AsO4_3m", "As", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", None, 1),
    ("PCl6^-", "PCl6_m", "P", 6, 6, 1, 0, 6, "sp3d2", "正八面体形", "octa", None, 1),
    ("SiF6^2-", "SiF6_2m", "Si", 6, 6, 1, 0, 6, "sp3d2", "正八面体形", "octa", None, 1),
    ("AlF6^3-", "AlF6_3m", "Al", 6, 6, 1, 0, 6, "sp3d2", "正八面体形", "octa", None, 1),
]
HYBRID_FORM = {"sp": ("sp", "s p"), "sp2": ("sp^{2}", "s p 二"), "sp3": ("sp^{3}", "s p 三"), "sp3d": ("sp^{3}d", "s p 三 d"),
               "sp3d2": ("sp^{3}d^{2}", "s p 三 d 二")}
IDEAL = {2: ("180", "180^\\circ", "一百八十度"), 3: ("120", "120^\\circ", "一百二十度"),
         4: ("180*acos(-1/3)/pi", "109^\\circ28'", "一百零九度二十八分"), 6: ("90", "90^\\circ", "九十度")}
NEIGHBOUR_COS = {2: -1, 3: -0.5, 4: -1 / 3, 5: 0, 6: 0}


def test_the_table_is_large_enough_and_has_no_repeats():
    assert len(SPECIES) >= 30 and len({row[0] for row in SPECIES}) == len(SPECIES)
    assert sum(row[11] is not None for row in SPECIES) >= 30  # neutral molecules alone


@pytest.mark.parametrize("formula, sid, centre, a, x, b, lone, pairs, hybrid, shape, model, polar, order", SPECIES, ids=[r[0] for r in SPECIES])
def test_species(formula, sid, centre, a, x, b, lone, pairs, hybrid, shape, model, polar, order):
    shape_id = next(k for k, zh in md.SHAPE_ZH.items() if zh == shape)
    proves = f"s=shape({sid}, {shape_id}); v=model({sid}, {model})" + (f"; p=polar({sid}); q=nonpolar({sid})" if polar is not None else "")
    r = Kernel().evaluate(scene(formula, f"a=valence({sid}); x=sigma({sid}); b=need({sid}); e=lone({sid}); n=pairs({sid}); h=hybrid({sid})", proves))
    f = r.facts
    assert [int(f[k].exact) for k in "axben"] == [a, x, b, lone, pairs]
    assert all(f[k].kind == "count" and f[k].float == float(f[k].exact) and f[k].source is None for k in "axben")
    assert (f["h"].exact, f["h"].latex, f["h"].spoken, f["h"].float, f["h"].kind) == (hybrid, *HYBRID_FORM[hybrid], None, "hybrid")
    assert (r.proofs["s"].status, r.proofs["v"].status) == ("proved", "proved")
    assert r.proofs["s"].spoken.endswith("是" + shape) or r.proofs["s"].spoken.endswith("是 " + shape)
    if polar is None:
        assert not r.proofs["s"].spoken.endswith("分子是" + shape) and "分子" not in r.proofs["s"].board
    else:
        assert (r.proofs["p"].status, r.proofs["q"].status) == (("proved", "refuted") if polar else ("refuted", "proved"))
        assert "分子是" in r.proofs["s"].spoken and "分子是" in r.proofs["s"].board
    assert (f[sid].kind, f[sid].exact, f[sid].latex, f[centre].kind) == ("species", formula, "\\ce{" + formula + "}", "element")
    (m,) = r.fig.mols
    assert (m.id, m.tex, m.shape, m.atoms[0].el, len(m.atoms), len(m.lobes)) == (sid, "\\ce{" + formula + "}", shape, centre, x + 1, lone)
    assert [(bd.a, bd.b, bd.order) for bd in m.bonds] == [(0, i, order) for i in range(1, x + 1)]
    assert len({at.el for at in m.atoms[1:]}) == 1 and len(m.cage.pts) == pairs
    assert sum(p * q for p, q in zip(m.atoms[1].pos, m.atoms[2].pos)) == pytest.approx(NEIGHBOUR_COS[pairs], abs=1e-5)
    if lone == 0 and pairs != 5:  # the bond angle is the ideal one, derived
        t = Kernel().evaluate(scene(formula, f"t=angle({sid}); i=ideal({sid})")).facts
        assert (t["t"].exact, t["t"].latex, t["t"].spoken) == IDEAL[pairs] == (t["i"].exact, t["i"].latex, t["i"].spoken)
        assert t["t"].source is None and t["t"].kind == "bondangle" and t["t"].deg is None
    elif formula not in md.BOND_ANGLES:  # no number is made up
        with pytest.raises(KernelError):
            Kernel().evaluate(scene(formula, f"t=angle({sid})"))


@pytest.mark.parametrize("key", sorted(md.TEMPLATES))
def test_templates_are_exact(key):
    pairs, lone = key
    dirs = [sp.Matrix(v) for v in md.TEMPLATES[key]]
    assert len(dirs) == pairs
    assert all(sp.simplify(v.dot(v) - 1) == 0 for v in dirs)
    cos = {sp.nsimplify(sp.simplify(dirs[i].dot(dirs[j]))) for i in range(pairs) for j in range(i)}
    assert cos == {2: {-1}, 3: {sp.Rational(-1, 2)}, 4: {sp.Rational(-1, 3)}, 5: {0, sp.Rational(-1, 2), -1}, 6: {0, -1}}[pairs]
    total = sum(dirs[: pairs - lone], sp.zeros(3, 1))
    assert all(sp.simplify(t) == 0 for t in total) == (lone == 0) == mol.geometry(*key).balanced
    g = mol.geometry(*key)
    assert len(g.edges) == {2: 1, 3: 3, 4: 6, 5: 9, 6: 12}[pairs] and all(i < j for i, j in g.edges)
    if pairs != 5:
        assert list(g.edges) == sorted(g.edges)
    assert all(str(t) != "-0.0" and round(t, 6) == t for v in g.vecs for t in v)
    if lone:  # lone pairs point up, the bonds hang below
        assert all(v[2] > 0 for v in g.vecs[pairs - lone:]) and all(v[2] < 0 for v in g.vecs[: pairs - lone])


def test_ideal_angles_are_exact():
    assert sp.simplify(sp.cos(md.IDEAL_ANGLE[4] * sp.pi / 180) + sp.Rational(1, 3)) == 0
    assert abs(float(md.IDEAL_ANGLE[4]) - (109 + 28 / 60)) < 1 / 120  # 109 degrees 28 minutes to the nearest minute
    assert 5 not in md.IDEAL_ANGLE


def test_angle_and_hybrid_forms():
    form = lambda v: (lambda d: (d["latex"], d["spoken"], d["float"]))(mol.angle_form(sp.nsimplify(v)))  # noqa: E731
    assert form("107") == ("107^\\circ", "一百零七度", 107.0)
    assert form("209/2") == ("104.5^\\circ", "一百零四点五度", 104.5)
    assert form("187/2") == ("93.5^\\circ", "九十三点五度", 93.5)
    assert form("1171/10") == ("117^\\circ6'", "一百一十七度六分", 117.1)
    assert mol.angle_form(md.IDEAL_ANGLE[4])["float"] == 109.471220634
    assert [mol.hybrid_form(h)["latex"] for h in md.HYBRID.values()] == ["sp", "sp^{2}", "sp^{3}", "sp^{3}d", "sp^{3}d^{2}"]


def test_the_reviewed_table_has_sources():
    for formula, rows in md.BOND_ANGLES.items():
        m = mol.count_pairs(formula)
        assert m.lone > 0, formula  # without lone pairs the angle is derived, not looked up
        for which, (value, source) in rows.items():
            assert which in ("textbook", "measured") and source.strip() and 90 < sp.Rational(value) < md.IDEAL_ANGLE[m.pairs]
    r = Kernel().evaluate(scene("NH3 H2O", "p=angle(NH3); q=angle(H2O); w=angle(H2O, measured)"))
    assert [(r.facts[k].exact, r.facts[k].source) for k in "pqw"] == [
        ("107", md.BOND_ANGLES["NH3"]["textbook"][1]), ("105", md.BOND_ANGLES["H2O"]["textbook"][1]), ("209/2", "气态水分子的实验测定值")]


@pytest.mark.parametrize("formula", [
    "HCN", "HCHO", "CH2O", "C2H4", "C2H2", "CH3Cl", "COCl2",  # more than one kind of atom round the carbon, or two centres
    "O3", "I3^-", "N3^-", "P4",  # one element
    "HCl", "CO", "CN^-", "OH^-", "ClO^-",  # two atoms
    "H2O2", "N2H4", "N2O4", "S2Cl2", "C6H6",  # no single centre
    "NO2", "NO", "ClO2",  # an odd number of electrons
    "XeF4", "XeF2", "SF4", "ClF3", "IF5", "ICl4^-",  # five or six pairs with lone pairs
    "SiO2", "AlF3",  # not molecules
    "N2O",  # the skeleton is N-N-O, not N-O-N
    "HF2^-",  # hydrogen in the middle
    "MgCl2", "Na2O", "FeCl3", "CuCl2",  # no main-group count for the metal
    "Ca(OH)2", "CuSO4*5H2O", "(NH4)2S",  # brackets and hydrates
    "CH5", "CO4", "NH4", "SO4", "H3O",  # impossible counts (the charge is missing)
    "Ch4", "ch4", "CH4^", "C H4", "",
    # FIX3 §6: the counting rule alone gives these a shape
    "NF5", "NCl5", "OF6", "CF6^2-", "BF6^3-",  # more than four pairs on a second-period centre
    "PH5", "SH6", "AsH5",  # more than four hydrogens
    "AlO2^-",  # [Al(OH)4]^- in solution, not a linear ion
    "OS2", "OSe2", "SeS2", "NS2^+",  # the wrong atom in the middle
    "FCl2^+", "ClH2^+", "XeH4",  # centres that do not take these atoms
])
def test_refuses_what_is_not_axn(formula):
    with pytest.raises(KernelError) as e:
        Kernel().evaluate({"name": "M", "kind": "mol3d", "mols": [{"formula": formula, "line": 7}], "asks": [], "proves": [], "checks": []})
    assert e.value.line == 7, str(e.value)


def test_refusals_say_why():
    def why(formula: str) -> str:
        with pytest.raises(KernelError) as e:
            mol.count_pairs(formula)
        assert e.value.line is None  # the caller adds it
        return e.value.msg

    assert "not supported" in why("HCN") and "AXn" in why("HCN")
    assert "network solid" in why("SiO2")
    assert "whole number of lone pairs" in why("NO2")
    assert "no shape template for 6 electron pairs with 2 lone pairs" in why("XeF4")
    assert "valence electron count for Mg" in why("MgCl2")
    assert "N around one O" in why("N2O")


@pytest.mark.parametrize("formulas, asks, proves, checks, line", [
    ("NH4^+", "", "p=polar(NH4_p)", "", 3),  # polarity is said of molecules
    ("SO4^2-", "", "p=nonpolar(SO4_2m)", "", 3),
    ("NH3", "", "v=model(NH3, pyramid)", "", 3),  # a pyramid is not an arrangement of pairs
    ("NH3", "", "v=model(NH3, bent)", "", 3),
    ("NH3", "", "v=model(NH3, 四面体)", "", 3),
    ("NH3", "n=pairs(NH3); t=angle(NH3)", "o=lt(n, t)", "", 5),  # a count against an angle
    ("NH3", "h=hybrid(NH3); n=pairs(NH3)", "o=eq(h, n)", "", 5),  # a hybridisation is not a number
    ("NH3", "n=pairs(NH3)", "o=lt(n, 5)", "", 4),  # only ask names
    ("NH3", "n=pairs(NH3)", "o=lt(n)", "", 4),
    ("NH3", "n=pairs(NH3); n=lone(NH3)", "", "", 4),  # a name twice
    ("NH3", "n=pairs(NH3)", "n=polar(NH3)", "", 4),
    ("NH3", "N1=pairs(NH3)", "", "", 3),  # ask names start with a lower-case letter
    ("NH3", "pi=pairs(NH3)", "", "", 3),
    ("NH3", "measured=pairs(NH3)", "", "", 3),
    ("NH3", "t=angle(NH3, textbook)", "", "", 3),  # the only second argument is measured
    ("NH3", "t=angle(NH3, measured, extra)", "", "", 3),
    ("NH3", "t=angle()", "", "", 3),
    ("NH3", "t=dipole(NH3)", "", "", 3),  # not a measure
    ("NH3", "", "p=planar(NH3)", "", 3),  # not a relation
    ("NH3", "h=hybrid(NH3)", "", "h==3", 4),  # nothing numeric to check
    ("NH3", "n=pairs(NH3)", "", "m==4", 4),
    ("NH3", "n=pairs(NH3)", "", "n==__import__", 4),  # the right side goes through the whitelist grammar
    ("CH4 NH3 H2O", "t=angle(CH4, measured)", "", "", 5),  # no measured value in the table
    ("PCl5", "t=ideal(PCl5)", "", "", 3),
    ("OF2 F2O", "", "", "", 3),  # the same molecule written the other way round
    ("H2S", "t=angle(H2S)", "", "", 3),  # lone pairs and no reviewed value
])
def test_bad_statements_carry_the_line(formulas, asks, proves, checks, line):
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(scene(formulas, asks, proves, checks))
    assert e.value.line == line, str(e.value)


def test_statements_run_in_source_order():
    ok = {"name": "M", "kind": "mol3d", "mols": [{"formula": "CH4", "line": 2}, {"formula": "NH3", "line": 4}],
          "asks": [{"name": "n", "expr": {"fn": "pairs", "args": ["CH4"], "kw": {}}, "line": 3},
                   {"name": "k", "expr": {"fn": "pairs", "args": ["NH3"], "kw": {}}, "line": 5}],
          "proves": [{"name": "o", "expr": {"fn": "eq", "args": ["n", "k"], "kw": {}}, "line": 6}], "checks": []}
    assert Kernel().evaluate(ok).proofs["o"].status == "proved"
    early = json.loads(json.dumps(ok))
    early["asks"][1]["line"] = 3  # asks about NH3 before its mol line
    early["asks"][0]["line"] = 5
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(early)
    assert e.value.line == 3
    early = json.loads(json.dumps(ok))
    early["proves"][0]["line"] = 4  # compares k before it is asked
    early["mols"][1]["line"] = 3
    early["asks"][0]["line"] = 3
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(early)
    assert e.value.line == 4
    with pytest.raises(KernelError) as e:
        Kernel().evaluate({**ok, "mols": []})
    assert "at least one mol" in str(e.value)


def test_checks_keep_the_kernel_value():
    r = Kernel().evaluate(scene("NH3 CH4", "n=pairs(NH3); t=angle(NH3); i=ideal(NH3); u=angle(CH4)", "",
                                "n==4; t==108; i==180*acos(-1/3)/pi; u==i; n==2+2"))
    assert r.checks["n"].ok and r.checks["i"].ok and r.checks["u"].ok
    assert (r.checks["t"].ok, r.checks["t"].expected, r.checks["t"].got) == (False, "108", "107")
    assert r.facts["t"].exact == "107"
    assert r.warnings == ["check t: script claims 108, kernel computed 107; kernel value kept"]


def test_names_and_warnings():
    r = Kernel().evaluate(scene("BF3 PCl4^+ SiF6^2-", proves="s=shape(BF3, trigonal); t=shape(PCl4_p, tetra); u=shape(SiF6_2m, octa); n=nonpolar(BF3)"))
    assert (r.proofs["s"].spoken, r.proofs["s"].board) == ("三氟化硼分子是平面三角形", "$\\ce{BF3}$ 分子是平面三角形")
    assert (r.proofs["u"].spoken, r.proofs["u"].board) == ("六氟硅酸根离子是正八面体形", "$\\ce{SiF6^2-}$ 是正八面体形")
    assert r.proofs["n"].spoken == "三氟化硼分子是非极性分子"
    assert r.facts["PCl4_p"].spoken == "PCl4^+" and r.proofs["t"].board == "$\\ce{PCl4^+}$ 是正四面体形"  # read as the formula
    assert r.warnings == ["mol PCl4^+: no Chinese name in the dictionary, it is read as its formula"]
    assert [r.facts[k].spoken for k in ("B", "F", "P", "Cl", "Si")] == ["硼", "氟", "磷", "氯", "硅"]
    assert list(r.facts)[-5:] == ["B", "F", "P", "Cl", "Si"]  # centre then outer atom, molecule by molecule


def test_the_extra_names_are_usable_and_do_not_shadow_the_dictionary():
    assert not set(md.MOL_ZH) & set(SPECIES_ZH)
    for formula, name in md.MOL_ZH.items():
        m = mol.count_pairs(formula)  # every extra name belongs to a molecule the kernel solves
        assert m.named and m.name == name and name.endswith("离子") == m.ion, formula
    assert all(mol.count_pairs(f).named for f, *_ in SPECIES if f not in ("PH4^+", "PCl4^+", "H2F^+", "PCl6^-"))


def test_output_is_plain_and_repeatable():
    raw = scene("CH4 NH3 H2O CO2 SO2 PCl5 SF6", "t=angle(CH4)", "s=shape(SO2, bent)")
    a = Kernel(cache_size=0).evaluate(raw)
    dumped = json.dumps(a.model_dump(mode="json"), ensure_ascii=False)
    assert "-0.0," not in dumped and "-0.0]" not in dumped
    assert KernelResult.model_validate(json.loads(dumped)).fig == a.fig
    a.fig.mols[0].atoms[1].pos = (9.0, 9.0, 9.0)  # a caller's copy: the cache is not touched
    a.facts.pop("t")
    b = Kernel(cache_size=0).evaluate(raw)
    assert b.fig.mols[0].atoms[1].pos == (0.0, 0.0, 1.0) and "t" in b.facts
    assert (a.fig.camera.yaw, a.fig.camera.pitch) == (-20.0, 18.0)
    assert a.fig.mols[5].cage.edges == [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3), (1, 4), (2, 4), (3, 4)]
    assert [(at.el, at.r) for at in a.fig.mols[4].atoms] == [("S", 0.38), ("O", 0.32), ("O", 0.32)]


def test_holds_edges(golden):
    raw = golden("p06.scene.json")
    k = Kernel()
    call = lambda fn, *args: Call(fn=fn, args=list(args))  # noqa: E731
    assert k.holds(raw, call("nonpolar", "CH4")) is True and k.holds(raw, call("shape", "CO2", "bent")) is False
    assert k.holds(raw, call("eq", "t1", "t1")) is True and k.holds(raw, call("lt", "t3m", "t3")) is True
    for bad in (call("shape", "SO2", "bent"), call("shape", "NH3", "cube"), call("lt", "t1", "zz"), call("sigma", "NH3"), call("eq", "h1", "h4")):
        with pytest.raises(KernelError):
            k.holds(raw, bad)


@pytest.mark.parametrize("formula, centre, pairs, lone", [
    # the real neighbours of what FIX3 §6 refuses are still solved
    ("PCl5", "P", 5, 0), ("PF5", "P", 5, 0), ("SF6", "S", 6, 0), ("SiF6^2-", "Si", 6, 0), ("AlF6^3-", "Al", 6, 0),
    ("NF3", "N", 4, 1), ("NCl3", "N", 4, 1), ("OF2", "O", 4, 2), ("Cl2O", "O", 4, 2), ("PH3", "P", 4, 1), ("PH4^+", "P", 4, 0),
    ("CS2", "C", 2, 0), ("SO2", "S", 3, 1), ("SeO3", "Se", 3, 0), ("H2F^+", "F", 4, 2), ("AlCl3", "Al", 3, 0), ("AlH4^-", "Al", 4, 0),
])
def test_the_limits_keep_the_real_species(formula, centre, pairs, lone):
    from kernel.mol import count_pairs

    m = count_pairs(formula)
    assert (m.centre, m.pairs, m.lone) == (centre, pairs, lone)


@pytest.mark.parametrize("formula", ["PCl5", "PF5", "SF6", "SiF6^2-"])
def test_five_and_six_coordinate_models_are_posed_for_the_default_camera(formula):
    """FIX3 §9: at the default camera no ligand sits right behind the centre or right in front of it."""
    import math

    r = Kernel().evaluate({"name": "M", "kind": "mol3d", "mols": [{"formula": formula, "line": 2}], "asks": [], "proves": [], "checks": []})
    mol = r.fig.mols[0]
    yaw, pitch = math.radians(md.CAMERA_YAW), math.radians(md.CAMERA_PITCH)
    view = (-math.sin(yaw) * math.cos(pitch), -math.cos(yaw) * math.cos(pitch), math.sin(pitch))  # from the scene to the viewer
    for atom in mol.atoms[1:]:
        along = sum(a * b for a, b in zip(atom.pos, view))
        off = math.sqrt(max(0.0, 1 - along * along))  # distance from the centre on the screen, in bond lengths
        assert off > 0.4, (formula, atom.pos, off)
    assert all(abs(math.hypot(*a.pos) - 1) < 1e-6 for a in mol.atoms[1:])
