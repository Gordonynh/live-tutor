"""Acceptance of builder ``kernel-mol`` (docs/handoff/V03-DESIGN.md §4.2): ``kernel.mol`` on the
p06 scene against fixtures/golden/p06.kernel.json, and on other AXn molecules and ions of the
school syllabus.
Add your own tests in ``test_mol_*.py``."""

from __future__ import annotations

import math
import time

import pytest

from contracts import Call, KernelResult, MolScene
from kernel import Kernel, KernelError, mol

TEXTBOOK = "人教版《化学 选择性必修2 物质结构与性质》第二章"


def squash(d: dict) -> dict:
    return {k: {**v, "expr": v["expr"].replace(" ", "")} for k, v in d.items()}


def scene(formulas: str, asks: str = "", proves: str = "") -> dict:
    """``mol`` lines from 2 on (the ``fig`` line is 1), then ``name=fn(args)`` asks and proves."""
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
    return out


def test_matches_golden(golden):
    """Everything is normative for mol3d: the figure is a pure function of the formulas."""
    want = golden("p06.kernel.json")
    got = Kernel().evaluate(MolScene.model_validate(golden("p06.scene.json")))
    out = KernelResult.model_validate(got.model_dump(mode="json")).model_dump(mode="json")
    assert set(out) == set(want)
    for key in ("name", "pts_exact", "params", "checks", "warnings"):
        assert out[key] == want[key], key
    assert squash(out["facts"]) == squash(want["facts"])
    assert squash(out["proofs"]) == squash(want["proofs"])
    assert out["fig"]["camera"] == want["fig"]["camera"]
    for a, b in zip(out["fig"]["mols"], want["fig"]["mols"], strict=True):
        for key in ("id", "tex", "bonds", "angle", "shape"):
            assert a[key] == b[key], (b["id"], key)
        assert a["cage"]["edges"] == b["cage"]["edges"]
        assert [(x["el"], x["r"]) for x in a["atoms"]] == [(x["el"], x["r"]) for x in b["atoms"]]
        vectors = lambda m: [x["pos"] for x in m["atoms"]] + [x["dir"] for x in m["lobes"]] + m["cage"]["pts"]  # noqa: E731
        assert [x["at"] for x in a["lobes"]] == [x["at"] for x in b["lobes"]]
        for p, q in zip(vectors(a), vectors(b), strict=True):
            assert p == pytest.approx(q, abs=1e-6)


@pytest.mark.parametrize("formula, sid, valence, sigma, need, lone, pairs, hybrid, shape, model, order", [
    ("BF3", "BF3", 3, 3, 1, 0, 3, "sp2", "平面三角形", "trigonal", 1),
    ("SO2", "SO2", 6, 2, 2, 1, 3, "sp2", "V 形", "trigonal", 2),
    ("SO3", "SO3", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", 2),
    ("NH4^+", "NH4_p", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", 1),
    ("H3O^+", "H3O_p", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", 1),
    ("CCl4", "CCl4", 4, 4, 1, 0, 4, "sp3", "正四面体形", "tetra", 1),
    ("H2S", "H2S", 6, 2, 1, 2, 4, "sp3", "V 形", "tetra", 1),
    ("PH3", "PH3", 5, 3, 1, 1, 4, "sp3", "三角锥形", "tetra", 1),
    ("CS2", "CS2", 4, 2, 2, 0, 2, "sp", "直线形", "linear", 2),
    ("BeCl2", "BeCl2", 2, 2, 1, 0, 2, "sp", "直线形", "linear", 1),
    ("SO4^2-", "SO4_2m", 8, 4, 2, 0, 4, "sp3", "正四面体形", "tetra", 1),
    ("CO3^2-", "CO3_2m", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", 1),
    ("NO3^-", "NO3_m", 6, 3, 2, 0, 3, "sp2", "平面三角形", "trigonal", 1),
    ("PCl5", "PCl5", 5, 5, 1, 0, 5, "sp3d", "三角双锥形", "bipyramid", 1),
    ("SF6", "SF6", 6, 6, 1, 0, 6, "sp3d2", "正八面体形", "octa", 1),
])
def test_counts_electron_pairs(formula, sid, valence, sigma, need, lone, pairs, hybrid, shape, model, order):
    """孤电子对数 = (a − x·b) / 2 with a adjusted by the charge; the shape by (pairs, lone pairs)."""
    r = Kernel().evaluate(scene(formula, f"a=valence({sid}); x=sigma({sid}); b=need({sid}); e=lone({sid}); n=pairs({sid}); h=hybrid({sid})",
                                f"v=model({sid}, {model})"))
    assert [int(r.facts[k].exact) for k in "axben"] == [valence, sigma, need, lone, pairs]
    assert r.facts["h"].exact == hybrid and r.facts["h"].kind == "hybrid" and r.proofs["v"].status == "proved"
    (m,) = r.fig.mols
    assert (m.id, m.shape, len(m.atoms), len(m.lobes)) == (sid, shape, sigma + 1, lone)
    assert [(b.a, b.b, b.order) for b in m.bonds] == [(0, i, order) for i in range(1, sigma + 1)]
    assert len(m.cage.pts) == pairs and len(m.cage.edges) == {2: 1, 3: 3, 4: 6, 5: 9, 6: 12}[pairs]
    for v in [a.pos for a in m.atoms[1:]] + [lp.dir for lp in m.lobes]:  # unit vectors from the centre
        assert math.hypot(*v) == pytest.approx(1, abs=1e-5)
    assert m.atoms[0].pos == (0.0, 0.0, 0.0) and (m.angle.a, m.angle.v, m.angle.b) == (1, 0, 2)
    cos = sum(p * q for p, q in zip(m.atoms[1].pos, m.atoms[2].pos))  # the arc is between neighbours of the ideal arrangement
    assert cos == pytest.approx({2: -1, 3: -0.5, 4: -1 / 3, 5: 0, 6: 0}[pairs], abs=1e-5)


def test_angles_are_derived_when_ideal_and_looked_up_otherwise():
    r = Kernel().evaluate(scene("CH4 NH3 H2O CO2 BF3", "t1=angle(CH4); t2=angle(NH3); t3=angle(H2O); t4=angle(CO2); t5=angle(BF3); "
                                                        "m=angle(H2O, measured); i=ideal(NH3); j=ideal(H2O)",
                                "o1=lt(t2, t1); o2=lt(t3, t2); o3=lt(t1, t2); e=eq(i, t1); o4=lt(m, t3)"))
    f = r.facts
    assert [(f[k].exact, f[k].latex, f[k].spoken) for k in ("t1", "t2", "t3", "t4", "t5", "m")] == [
        ("180*acos(-1/3)/pi", "109^\\circ28'", "一百零九度二十八分"), ("107", "107^\\circ", "一百零七度"), ("105", "105^\\circ", "一百零五度"),
        ("180", "180^\\circ", "一百八十度"), ("120", "120^\\circ", "一百二十度"), ("209/2", "104.5^\\circ", "一百零四点五度")]
    assert all(f[k].kind == "bondangle" and f[k].deg is None for k in ("t1", "t2", "m", "i"))
    assert f["t1"].float == pytest.approx(109.4712206, abs=1e-6) and f["m"].float == 104.5
    assert [f[k].source for k in ("t1", "t4", "t5", "i", "j")] == [None] * 5  # derived from the geometry
    assert [f[k].source for k in ("t2", "t3", "m")] == [TEXTBOOK, TEXTBOOK, "气态水分子的实验测定值"]  # looked up
    assert f["i"].exact == f["j"].exact == f["t1"].exact
    assert [r.proofs[k].status for k in ("o1", "o2", "o3", "e", "o4")] == ["proved", "proved", "refuted", "proved", "proved"]
    assert (r.proofs["o1"].spoken, r.proofs["o1"].board) == ("一百零七度小于一百零九度二十八分", "$107^\\circ<109^\\circ28'$")
    dumped = r.model_dump(mode="json")["facts"]
    assert "source" not in dumped["t1"] and dumped["t2"]["source"] == TEXTBOOK  # absent, not null, for computed values


def test_polarity_and_shape_claims():
    r = Kernel().evaluate(scene("CO2 CH4 BF3 H2O NH3 SO2 H2S CCl4", proves="a=nonpolar(CO2); b=nonpolar(CH4); c=nonpolar(BF3); d=polar(H2O); "
                                "e=polar(NH3); f=polar(SO2); g=polar(H2S); h=nonpolar(CCl4); i=polar(CO2); j=nonpolar(H2O); "
                                "k=shape(SO2, bent); l=shape(SO2, linear); m=shape(BF3, trigonal); n=model(SO2, trigonal)"))
    assert [r.proofs[k].status for k in "abcdefgh"] == ["proved"] * 8
    assert [r.proofs[k].status for k in "ijklmn"] == ["refuted", "refuted", "proved", "refuted", "proved", "proved"]
    assert (r.proofs["k"].spoken, r.proofs["k"].board) == ("二氧化硫分子是 V 形", "$\\ce{SO2}$ 分子是 V 形")
    assert r.proofs["l"].spoken == "二氧化硫分子是直线形"  # the claim as made, refuted
    assert r.proofs["n"].spoken == "二氧化硫分子的 VSEPR 模型是平面三角形"
    ion = Kernel().evaluate(scene("NH4^+", proves="s=shape(NH4_p, tetra)"))
    assert (ion.proofs["s"].spoken, ion.proofs["s"].board) == ("铵根离子是正四面体形", "$\\ce{NH4^+}$ 是正四面体形")
    assert (ion.facts["NH4_p"].kind, ion.facts["NH4_p"].latex, ion.facts["N"].spoken) == ("species", "\\ce{NH4^+}", "氮")


@pytest.mark.parametrize("formulas, asks, proves, line", [
    ("HCN", "", "", 2),  # two different atoms round the carbon
    ("O3", "", "", 2),  # one element only
    ("HCl", "", "", 2),  # no central atom to speak of
    ("NO2", "", "", 2),  # an odd number of electrons
    ("XeF4", "", "", 2),  # six pairs with two lone pairs: no template in v0.3
    ("CH4 CH4", "", "", 3),  # the same molecule twice
    ("Ch4", "", "", 2),  # not a formula
    ("CH4", "n=pairs(NH3)", "", 3),  # a molecule the figure does not have
    ("SO2", "t=angle(SO2)", "", 3),  # lone pairs and no reviewed value: no number is made up
    ("NH3", "t=angle(NH3, measured)", "", 3),  # nor a measured one
    ("PCl5", "t=angle(PCl5)", "", 3),  # two different angles in a bipyramid
    ("NH3", "", "s=shape(NH3, cube)", 3),  # not a shape
    ("NH3", "t=angle(NH3)", "o=lt(t, u)", 4),  # compares a fact that does not exist
])
def test_bad_input_carries_the_line(formulas, asks, proves, line):
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(scene(formulas, asks, proves))
    assert e.value.line == line, str(e.value)


def test_holds(golden):
    raw = MolScene.model_validate(golden("p06.scene.json"))
    k = Kernel()
    call = lambda fn, *args: Call(fn=fn, args=list(args))  # noqa: E731
    assert k.holds(raw, call("shape", "NH3", "pyramid")) is True and k.holds(raw, call("shape", "NH3", "tetra")) is False
    assert k.holds(raw, call("model", "H2O", "tetra")) is True and k.holds(raw, call("polar", "CO2")) is False
    assert k.holds(raw, call("lt", "t3", "t2")) is True and k.holds(raw, call("lt", "t1", "t2")) is False
    assert k.holds(raw, call("eq", "n1", "n2")) is True


def test_fast_enough(golden):
    raw = MolScene.model_validate(golden("p06.scene.json"))
    k = Kernel(cache_size=0)
    t0 = time.perf_counter()
    k.evaluate(raw)
    assert time.perf_counter() - t0 < 1.0
