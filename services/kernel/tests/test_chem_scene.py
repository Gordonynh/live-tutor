"""``kernel.chem`` on whole scenes: measures, relations, checks, readings, facts for species and
elements, bad input with its line, the time limit, and the text helpers (docs/V02-ARCH.md §2.2,
§4.2). The p04 golden comparison is in ``test_chem_golden.py``, the equation set in
``test_chem_redox.py``."""

from __future__ import annotations

import time

import pytest

from contracts import Call, ChemScene, KernelResult
from kernel import Kernel, KernelError, KernelTimeout, chem



def scene(text: str, asks=(), proves=(), checks=()) -> dict:
    """A chem scene from an equation text and (name, fn, args) statements. The ``rxn`` is on
    line 2, asks from line 3, proves from line 40, checks from line 60 (same helper as in
    ``test_chem_redox.py``; test modules here do not import each other)."""
    left, right, arrow = chem.read_equation(text)

    def decls(items, base):
        return [{"name": n, "expr": {"fn": fn, "args": list(args), "kw": {}}, "line": base + i} for i, (n, fn, args) in enumerate(items)]

    return {"name": "R", "kind": "chem", "asks": decls(asks, 3), "proves": decls(proves, 40),
            "checks": [{"name": n, "expr": e, "line": 60 + i} for i, (n, e) in enumerate(checks)],
            "rxn": {"lhs": [d.model_dump() for _, d in left], "rhs": [d.model_dump() for _, d in right], "arrow": arrow, "line": 2}}


# ---------------------------------------------------------------- measures and readings


def test_equation_readings():
    f = Kernel().evaluate(scene("Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O", [("full", "equation", ())])).facts["full"]
    assert f.exact == "3Cu + 8HNO3 = 3Cu(NO3)2 + 2NO + 4H2O"
    assert f.latex == r"\ce{3Cu + 8HNO3 = 3Cu(NO3)2 + 2NO ^ + 4H2O}"
    assert f.spoken == "三个铜和八个稀硝酸反应，生成三个硝酸铜、两个一氧化氮和四个水"
    assert (f.kind, f.float, f.expr) == ("equation", None, "equation()")
    f = Kernel().evaluate(scene("KClO3 -> KCl + O2 ^", [("full", "equation", ())])).facts["full"]
    assert f.spoken == "两个氯酸钾反应，生成两个氯化钾和三个氧气"  # one reactant: no 和
    f = Kernel().evaluate(scene("Ba(OH)2 + H2SO4 -> BaSO4 v + H2O", [("full", "equation", ())])).facts["full"]
    assert f.latex == r"\ce{Ba(OH)2 + H2SO4 = BaSO4 v + 2H2O}" and f.spoken == "氢氧化钡和硫酸反应，生成硫酸钡和两个水"
    f = Kernel().evaluate(scene("MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O", [("full", "equation", ())])).facts["full"]
    assert f.exact == "MnO4^- + 5Fe^2+ + 8H^+ = Mn^2+ + 5Fe^3+ + 4H2O"
    assert f.latex == r"\ce{MnO4^- + 5Fe^2+ + 8H^+ = Mn^2+ + 5Fe^3+ + 4H2O}"
    assert f.spoken == "高锰酸根离子、五个亚铁离子和八个氢离子反应，生成锰离子、五个铁离子和四个水"


def test_species_and_element_facts():
    r = Kernel().evaluate(scene("MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O"))
    assert list(r.facts) == ["MnO4_m", "Fe_2p", "H_p", "Mn_2p", "Fe_3p", "H2O", "Mn", "O", "Fe", "H"]
    f = r.facts["MnO4_m"]
    assert (f.kind, f.exact, f.latex, f.spoken, f.float, f.expr) == ("species", "MnO4^-", r"\ce{MnO4^-}", "高锰酸根离子", None, "MnO4^-")
    f = r.facts["Fe"]
    assert (f.kind, f.exact, f.latex, f.spoken) == ("element", "Fe", r"\ce{Fe}", "铁")
    assert [t.id for t in r.fig.terms] == ["MnO4_m", "Fe_2p", "H_p", "Mn_2p", "Fe_3p", "H2O"]
    assert [(p.s, p.el, p.ox) for p in r.fig.terms[0].parts] == [("Mn", "Mn", "+7"), ("O4", "O", "-2"), ("^-", None, None)]


def test_a_bare_atom_is_one_fact():
    """``Fe`` is both a species id and an element symbol; the species fact stands (same reading)."""
    r = Kernel().evaluate(scene("Fe + CuSO4 -> FeSO4 + Cu"))
    assert list(r.facts) == ["Fe", "CuSO4", "FeSO4", "Cu", "S", "O"]
    assert (r.facts["Fe"].kind, r.facts["Fe"].spoken, r.facts["Cu"].kind, r.facts["Cu"].spoken) == ("species", "铁", "species", "铜")


def test_parts_with_groups_and_hydrates():
    fig = Kernel().evaluate(scene("CuSO4·5H2O -> CuSO4 + H2O")).fig
    assert [(t.id, t.coef) for t in fig.terms] == [("CuSO4_5H2O", 1), ("CuSO4", 1), ("H2O", 5)]
    assert [(p.s, p.el, p.ox) for p in fig.terms[0].parts] == [
        ("Cu", "Cu", "+2"), ("S", "S", "+6"), ("O4", "O", "-2"), ("*5", None, None), ("H2", "H", "+1"), ("O", "O", "-2")]
    assert fig.bridges == []
    fig = Kernel().evaluate(scene("Al + H2SO4 -> Al2(SO4)3 + H2 ^")).fig
    assert [(p.s, p.el, p.ox) for p in fig.terms[2].parts] == [
        ("Al2", "Al", "+3"), ("(", None, None), ("S", "S", "+6"), ("O4", "O", "-2"), (")3", None, None)]
    assert (fig.terms[3].state, fig.terms[1].tag, fig.arrow) == ("gas", None, "->")


def test_tags_and_states_are_passed_through():
    r = Kernel().evaluate(scene("Zn + H2SO4(稀) = ZnSO4 + H2 ^", [("full", "equation", ())]))
    assert (r.fig.arrow, r.fig.terms[1].tag, r.facts["H2SO4"].spoken, r.facts["H2SO4"].latex) == ("=", "稀", "稀硫酸", r"\ce{H2SO4}")
    assert r.facts["full"].spoken == "锌和稀硫酸反应，生成硫酸锌和氢气"
    r = Kernel().evaluate(scene("N2 + H2 <=> NH3"))
    assert r.fig.arrow == "<=>" and [t.coef for t in r.fig.terms] == [1, 3, 2]


def test_values_feed_val_lcm_and_eq():
    asks = [("ne", "transfer", ()), ("h", "val", ("ne/4",)), ("m", "val", ("0-ne",)), ("l", "lcm", ("ne", "3")),
            ("o", "ox", ("Cu", "CuSO4")), ("d", "val", ("o-ne",))]
    proves = [("e1", "eq", ("ne", "2")), ("e2", "eq", ("h", "1/2")), ("e3", "eq", ("l", "ne")), ("ox", "oxidant", ("CuSO4",)),
              ("rd", "reductant", ("Fe",)), ("no", "reductant", ("Cu",))]
    r = Kernel().evaluate(scene("Fe + CuSO4 -> FeSO4 + Cu", asks, proves))
    f, p = r.facts, r.proofs
    assert [(f[k].kind, f[k].exact, f[k].latex, f[k].spoken) for k in ("ne", "h", "m", "l", "d")] == [
        ("count", "2", "2", "二"), ("scalar", "1/2", r"\dfrac{1}{2}", "二分之一"), ("scalar", "-2", "-2", "负二"),
        ("count", "6", "6", "六"), ("count", "0", "0", "零")]
    assert (p["e1"].status, p["e1"].spoken, p["e1"].board) == ("proved", "二等于二", "$2=2$")
    assert (p["e2"].status, p["e2"].board) == ("proved", r"$\dfrac{1}{2}=\dfrac{1}{2}$")
    assert (p["e3"].status, p["e3"].spoken) == ("refuted", "六等于二")
    assert (p["ox"].status, p["ox"].spoken, p["ox"].board) == ("proved", "硫酸铜是氧化剂", r"$\ce{CuSO4}$ 是氧化剂")
    assert (p["rd"].status, p["rd"].spoken, p["no"].status) == ("proved", "铁是还原剂", "refuted")


def test_check_mismatch_keeps_the_kernel_value():
    r = Kernel().evaluate(scene("Fe + CuSO4 -> FeSO4 + Cu", [("ne", "transfer", ()), ("c", "coef", ("Fe",))], checks=[("ne", "3"), ("c", "ne/2")]))
    assert r.checks["ne"].model_dump() == {"name": "ne", "expected": "3", "got": "2", "ok": False}
    assert r.checks["c"].ok and r.facts["ne"].exact == "2"
    assert r.warnings == ["check ne: script claims 3, kernel computed 2; kernel value kept"]


def test_reaction_without_redox():
    """Acid + base: balanced and drawn, no bridges; the electron measures say why they fail."""
    proves = [("p", "conserved", ()), ("q", "reduced", ("Na",)), ("b", "balanced", ()), ("o", "oxidant", ("HCl",))]
    r = Kernel().evaluate(scene("NaOH + HCl -> NaCl + H2O", [("c", "coef", ("NaOH",)), ("n", "atoms", ("H", "left"))], proves))
    assert r.fig.bridges == [] and [t.coef for t in r.fig.terms] == [1, 1, 1, 1] and r.facts["n"].exact == "2"
    assert {k: v.status for k, v in r.proofs.items()} == {"p": "proved", "q": "refuted", "b": "proved", "o": "refuted"}
    for ask, message in ((("n", "transfer", ()), "no electrons are transferred"), (("g", "gain", ("Na",)), "Na is not reduced"),
                         (("g", "loss", ("Cl",)), "Cl is not oxidised")):
        with pytest.raises(KernelError, match=message) as e:
            Kernel().evaluate(scene("NaOH + HCl -> NaCl + H2O", [ask]))
        assert e.value.line == 3
    assert chem.electrons("NaOH + HCl -> NaCl + H2O") == 0


def test_unlisted_species_is_read_as_its_formula_with_a_warning():
    r = Kernel().evaluate(scene("La2O3 + HCl -> LaCl3 + H2O", [("full", "equation", ())]))
    assert r.warnings == ["species La2O3: no Chinese name in the dictionary, it is read as the formula",
                          "species LaCl3: no Chinese name in the dictionary, it is read as the formula"]
    assert (r.facts["La2O3"].spoken, r.facts["La"].spoken) == ("La2O3", "镧")
    assert r.facts["full"].spoken == "La2O3和六个氯化氢反应，生成两个LaCl3和三个水"


# ---------------------------------------------------------------- bad input

SKELETON = "MnO2 + HCl(浓) -> MnCl2 + Cl2 ^ + H2O"


@pytest.mark.parametrize("asks, line, message", [
    ([("o", "ox", ("Na", "HCl"))], 3, "HCl contains no Na"),
    ([("o", "ox", ("Mn",))], 3, "wrong arguments: ox\\(Mn\\)"),
    ([("o", "ox", ("Mn", "KMnO4"))], 3, "there is no species KMnO4"),
    ([("a", "coef", ("HCl",)), ("o", "atoms", ("Mn", "HCl"))], 4, "HCl contains no Mn"),
    ([("o", "atoms", ("Na", "left"))], 3, "element Na does not occur"),
    ([("o", "atoms", ("Mn", "middle"))], 3, "there is no species middle"),
    ([("o", "gain", ("Cl",))], 3, "Cl is not reduced"),
    ([("o", "loss", ("Mn",))], 3, "Mn is not oxidised"),
    ([("o", "gain", ("Mn", "HCl"))], 3, "Mn does not change its oxidation state in HCl"),
    ([("o", "transfer", ("Mn",))], 3, "wrong arguments"),
    ([("o", "equation", ("x",))], 3, "wrong arguments"),
    ([("o", "dihedral", ("A", "B"))], 3, "unknown measure dihedral"),
    ([("o", "root", ("f", "1"))], 3, "unknown measure root"),
    ([("a", "coef", ("HCl",)), ("a", "coef", ("MnO2",))], 4, "name a is defined twice"),
    ([("X", "coef", ("HCl",))], 3, "bad name 'X'"),
    ([("left", "coef", ("HCl",))], 3, "bad name 'left'"),
    ([("pi", "coef", ("HCl",))], 3, "bad name 'pi'"),
    ([("v", "val", ("1/0",))], 3, "division by zero"),
    ([("v", "val", ("zz+1",))], 3, "unknown name 'zz'"),
    ([("v", "val", ("__import__('os')",))], 3, "cannot parse expression"),
    ([("v", "lcm", ("2", "3/2"))], 3, "lcm needs positive whole numbers"),
    ([("v", "lcm", ("2",))], 3, "wrong arguments"),
    ([("a", "coef", ("HCl",)), ("b", "coef", ("MnO2",)), ("v", "lcm", ("a", "nope"))], 5, "unknown name 'nope'"),
])
def test_bad_ask_carries_its_line(asks, line, message):
    with pytest.raises(KernelError, match=message) as e:
        Kernel().evaluate(scene(SKELETON, asks))
    assert e.value.line == line and str(e.value).startswith(f"line {line}: ")


@pytest.mark.parametrize("proves, line, message", [
    ([("p", "perp", ("AB", "CD"))], 40, "unknown relation perp"),
    ([("p", "rising", ("f", "i1"))], 40, "unknown relation rising"),
    ([("p", "reduced", ("Na",))], 40, "element Na does not occur"),
    ([("p", "reduced", ())], 40, "wrong arguments"),
    ([("p", "balanced", ()), ("q", "oxidant", ("KMnO4",))], 41, "there is no species KMnO4"),
    ([("p", "eq", ("1",))], 40, "wrong arguments"),
    ([("p", "eq", ("1", "nope"))], 40, "unknown name 'nope'"),
    ([("p", "balanced", ()), ("p", "conserved", ())], 41, "name p is defined twice"),
])
def test_bad_prove_carries_its_line(proves, line, message):
    with pytest.raises(KernelError, match=message) as e:
        Kernel().evaluate(scene(SKELETON, proves=proves))
    assert e.value.line == line


def test_bad_check_carries_its_line():
    with pytest.raises(KernelError, match="no numeric ask named nope") as e:
        Kernel().evaluate(scene(SKELETON, checks=[("nope", "1")]))
    assert e.value.line == 60
    with pytest.raises(KernelError, match="no numeric ask named full") as e:  # an equation is not a number
        Kernel().evaluate(scene(SKELETON, [("full", "equation", ())], checks=[("full", "1")]))
    assert e.value.line == 60
    with pytest.raises(KernelError, match="unknown name 'x'") as e:
        Kernel().evaluate(scene(SKELETON, [("ne", "transfer", ())], checks=[("ne", "x+1")]))
    assert e.value.line == 60


@pytest.mark.parametrize("text, message", [
    ("NaCl + H2O -> NaOH", "cannot be balanced: no set of coefficients"),
    ("H2 + O2 -> H2O + Cl2", "cannot be balanced with positive coefficients"),
    ("H2O -> H2 + O2 + Na", "cannot be balanced with positive coefficients"),
    ("Fe^2+ + Cl2 -> Fe^3+ + Cl2", "appears twice"),
    ("H2 + O2 -> H2O + O2", "species O2 appears twice"),
    # two reduction / oxidation products in a free ratio: electron bookkeeping cannot pick one either
    ("KMnO4 + HCl -> KCl + MnCl2 + Cl2 ^ + ClO2 + H2O", "2 independent balancings"),
    ("Cu + HNO3 -> Cu(NO3)2 + NO ^ + NO2 ^ + H2O", "2 independent balancings"),
    ("Cl2 + KOH -> KCl + KClO + KClO3 + H2O", "2 independent balancings"),
    # balanced by electron bookkeeping (1:1:1:1:1:1), then refused for what it is
    ("Na2S2O3 + H2SO4 -> Na2SO4 + S v + SO2 ^ + H2O", "disproportionation of S"),
    ("Fe^3+ + Cu -> Fe^2+ + Cu", "appears twice"),
    ("Na^+ + Cl^- -> NaCl + H^+", "cannot be balanced"),  # the charge row counts
    ("Kx + O2 -> K2O", "cannot read formula 'Kx'"),
    ("CuFeO2 + O2 -> CuO + Fe2O3", "cannot assign oxidation states in CuFeO2"),
])
def test_bad_reactions_are_reported_at_the_rxn_line(text, message):
    with pytest.raises(KernelError, match=message) as e:
        Kernel().evaluate(scene(text))
    assert e.value.line == 2


def test_same_id_for_two_spellings_is_a_duplicate():
    with pytest.raises(KernelError, match="appears twice") as e:
        Kernel().evaluate(scene("Ca(OH)2 + CO2 -> CaCO3 + CaOH2 + H2O"))
    assert e.value.line == 2


def test_empty_side():
    s = scene("H2 + O2 -> H2O")
    s["rxn"]["rhs"] = []
    with pytest.raises(KernelError, match="at least one species on each side") as e:
        Kernel().evaluate(s)
    assert e.value.line == 2


# ---------------------------------------------------------------- holds, time limit, purity


def test_holds_vocabulary_and_errors():
    s = scene(SKELETON, [("ne", "transfer", ()), ("c", "coef", ("HCl",))])
    k = Kernel()
    assert k.holds(s, Call(fn="eq", args=["ne", "c/2"])) is True and k.holds(s, Call(fn="eq", args=["ne", "c"])) is False
    assert k.holds(s, Call(fn="oxidant", args=["MnO2"])) is True and k.holds(s, Call(fn="reductant", args=["MnO2"])) is False
    assert k.holds(s, Call(fn="oxidant", args=["MnCl2"])) is False  # a product is never the agent
    assert chem.holds(ChemScene.model_validate(s), Call(fn="balanced", args=[])) is True
    assert chem.holds(s, {"fn": "conserved", "args": [], "kw": {}}) is True  # dict forms are accepted too
    for rel, message in ((Call(fn="perp", args=["AB", "CD"]), "unknown relation perp"), (Call(fn="reduced", args=["Na"]), "does not occur"),
                         (Call(fn="eq", args=["ne"]), "wrong arguments"), (Call(fn="rt", args=["A", "B", "C"]), "unknown relation rt")):
        with pytest.raises(KernelError, match=message) as e:
            k.holds(s, rel)
        assert e.value.line is None


def test_result_is_a_fresh_valid_copy():
    s = scene(SKELETON, [("ne", "transfer", ())])
    a = Kernel().evaluate(s)
    a.facts["ne"].exact = "tampered"
    a.fig.terms[0].coef = 99
    b = Kernel().evaluate(s)
    assert b.facts["ne"].exact == "2" and b.fig.terms[0].coef == 1
    assert KernelResult.model_validate(b.model_dump(mode="json")) == b
    assert b.elapsed_ms >= 0 and b.pts_exact == {} and b.params == {}


def test_statement_time_limit(monkeypatch):
    real = chem._reaction

    def slow(*args, **kw):
        time.sleep(0.3)
        return real(*args, **kw)

    monkeypatch.setattr(chem, "_reaction", slow)
    s = scene("Mg + O2 -> MgO")  # not solved (and so not cached) anywhere else in the suite
    with pytest.raises(KernelTimeout) as e:
        Kernel(op_timeout_s=0.05).evaluate(s)
    assert e.value.line == 2 and "timed out" in str(e.value)
    assert [t.coef for t in Kernel(op_timeout_s=None).evaluate(s).fig.terms] == [2, 1, 2]  # no limit: just slow


def test_fast_enough():
    s = scene("K2Cr2O7 + FeSO4 + H2SO4 -> Cr2(SO4)3 + Fe2(SO4)3 + K2SO4 + H2O", [("ne", "transfer", ()), ("full", "equation", ())])
    s["name"] = "T"  # a scene of its own, so the first call is not a cache hit
    t = time.perf_counter()
    Kernel().evaluate(s)
    assert time.perf_counter() - t < 1.0


# ---------------------------------------------------------------- text helpers


def test_read_equation():
    left, right, arrow = chem.read_equation("2KMnO4 + 16HCl(浓) = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O")
    assert arrow == "=" and [(k, d.formula, d.tag, d.state) for k, d in left] == [(2, "KMnO4", None, None), (16, "HCl", "浓", None)]
    assert [(k, d.formula, d.state) for k, d in right] == [(2, "KCl", None), (2, "MnCl2", None), (5, "Cl2", "gas"), (8, "H2O", None)]
    left, right, arrow = chem.read_equation("Fe^3+ + OH^- -> Fe(OH)3 v")
    assert arrow == "->" and [d.formula for _, d in left] == ["Fe^3+", "OH^-"]  # the + of a charge is not a separator
    assert [(d.formula, d.state) for _, d in right] == [("Fe(OH)3", "ppt")]
    left, _, arrow = chem.read_equation("N2 + 3H2 <=> 2NH3")
    assert arrow == "<=>" and [k for k, _ in left] == [1, 3]
    left, _, _ = chem.read_equation("NaCl(aq) + AgNO3(aq) -> AgCl(s) v + NaNO3(aq)")
    assert [(d.formula, d.tag) for _, d in left] == [("NaCl", "aq"), ("AgNO3", "aq")]
    for bad in ("H2 + O2", "H2 + -> H2O", "H2+O2->H2O", "-> H2O", "H2 + O2 ->"):
        with pytest.raises(KernelError, match="cannot read"):
            chem.read_equation(bad)


@pytest.mark.parametrize("text, ok", [
    ("2KMnO4 + 16HCl(浓) = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O", True),
    ("KMnO4 + HCl -> KCl + MnCl2 + Cl2 ^ + H2O", False),
    ("4H2 + 2O2 = 4H2O", True),  # not the smallest coefficients, still balanced
    ("2H2 + O2 = 2H2O", True),
    ("H2 + O2 = H2O", False),
    ("MnO4^- + 5Fe^2+ + 8H^+ = Mn^2+ + 5Fe^3+ + 4H2O", True),
    ("Fe^2+ + Cl2 = Fe^3+ + 2Cl^-", False),  # atoms balance, charge does not
    ("Cu + 2Fe^3+ = Cu^2+ + 2Fe^2+", True),
    ("Cu + Fe^3+ = Cu^2+ + Fe^2+", False),
    ("CuSO4·5H2O = CuSO4 + 5H2O", True),
    ("2Al + 3H2SO4 = Al2(SO4)3 + 3H2 ^", True),
    ("3Cu + 8HNO3(稀) = 3Cu(NO3)2 + 2NO ^ + 4H2O", True),
    ("3Cu + 8HNO3(稀) = 3Cu(NO3)2 + 2NO ^ + 3H2O", False),
])
def test_is_balanced(text, ok):
    assert chem.is_balanced(text) is ok
