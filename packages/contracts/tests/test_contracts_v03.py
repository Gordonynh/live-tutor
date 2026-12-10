"""v0.3 contracts (docs/V03-ARCH.md): the pedigree and mol3d scene / figure models, ``Fact.source``,
and the golden fixtures of p05 (pedigree) and p06 (molecular shapes) with the values they must
carry. Everything here runs from the day of the design; nothing depends on the builders."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "golden"
SCHEMA = ROOT / "packages" / "contracts" / "schema"
MATERIAL = {"p05": "d5", "p06": "d6"}
TEXTBOOK = "人教版《化学 选择性必修2 物质结构与性质》第二章"


def load(name: str):
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def schema(stem: str):
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ models


def test_scene_union_has_five_kinds():
    any_scene = TypeAdapter(c.AnyScene)
    for pid, cls in (("p01", c.Scene), ("p03", c.PlotScene), ("p04", c.ChemScene), ("p05", c.PedScene), ("p06", c.MolScene)):
        raw = load(f"{pid}.scene.json")
        scene = any_scene.validate_python(raw)
        assert type(scene) is cls and scene.model_dump(mode="json") == raw
        jsonschema.validate(raw, schema("any-scene"))
    with pytest.raises(ValidationError):
        any_scene.validate_python({**load("p05.scene.json"), "kind": "mol3d"})
    bad = load("p05.scene.json")
    bad["inds"][0]["sex"] = "boy"
    with pytest.raises(ValidationError):
        any_scene.validate_python(bad)


def test_fig_union_has_five_kinds():
    figs = TypeAdapter(dict[str, c.AnyFig]).validate_python(
        {pid: next(iter(load(f"{pid}.lesson.json")["figs"].values())) for pid in ("p01", "p03", "p04", "p05", "p06")})
    assert [type(f) for f in figs.values()] == [c.Fig, c.PlotFig, c.ChemFig, c.PedFig, c.MolFig]
    view = TypeAdapter(c.Op).validate_python({"id": "b3.u6.1", "at": 0, "t": 0, "dur": 800, "k": "fig.view", "fig": "M", "spin": 50})
    assert isinstance(view, c.OpFigView) and view.spin == 50
    with pytest.raises(ValidationError):  # a bond is single, double or triple
        c.MolBond(a=0, b=1, order=4)


def test_fact_source_is_left_out_unless_the_value_was_looked_up():
    """Additive: a v0.1 / v0.2 kernel file has no ``source`` key and dumps back without one."""
    for pid in ("p01", "p03", "p04"):
        raw = load(f"{pid}.kernel.json")
        kr = c.KernelResult.model_validate(raw)
        assert all(f.source is None for f in kr.facts.values()) and kr.model_dump(mode="json") == raw
    fact = c.Fact(name="t2", kind="bondangle", expr="angle(NH3)", exact="107", latex="107^\\circ", spoken="一百零七度",
                  float=107.0, deg=None, source=TEXTBOOK)
    assert fact.model_dump(mode="json")["source"] == TEXTBOOK
    assert c.Fact.model_validate_json(fact.model_dump_json()) == fact
    assert "source" not in fact.model_copy(update={"source": None}).model_dump(mode="json")
    props = schema("kernel-result")["$defs"]["Fact"]
    assert "source" in props["properties"] and "source" not in props["required"]


# ------------------------------------------------------------------ golden materials


@pytest.mark.parametrize("name, lines, blocks", [
    ("d5", ["某常染色体隐性遗传病，Ⅰ-1与Ⅰ-2表现正常，生有患病女儿Ⅱ-1和", "正常儿子Ⅱ-2。Ⅱ-2与一个基因型为Aa的正常女性结婚，",
            "求他们生一个患病孩子的概率。"], ["q1", "q1.fig1"]),
    ("d6", ["CH4、NH3、H2O分子的键角依次为109°28'、107°、105°。", "(1)用价层电子对互斥模型判断这三种分子的空间结构，",
            "并指出中心原子的杂化类型;", "(2)解释这三种分子的键角依次减小的原因;", "(3)判断CO₂分子的空间结构和碳原子的杂化类型。"], ["q1"]),
])
def test_golden_index_v03(name, lines, blocks):
    raw = load(f"{name}.index.json")
    jsonschema.validate(raw, schema("anchor-index"))
    idx = c.AnchorIndex.model_validate(raw)
    assert (GOLDEN / idx.pages[0].img).exists() and [b.id for b in idx.blocks] == blocks
    assert [ln.text for ln in idx.blocks[0].lines] == lines  # what RapidOCR really read
    assert all(ln.conf > 0.9 for ln in idx.blocks[0].lines)
    for ln in idx.blocks[0].lines:
        assert all(0.0 <= v <= 1.0 for ch in ln.chars for v in ch.q)


def test_the_pedigree_chart_of_d5_is_a_figure_block_below_the_text():
    idx = c.AnchorIndex.model_validate(load("d5.index.json"))
    question, fig = idx.blocks
    assert (fig.kind, fig.lines) == ("figure", [])  # numerals, numbers and the legend belong to the drawing
    x0, y0, x1, y1 = fig.quad[0], fig.quad[1], fig.quad[4], fig.quad[5]
    assert y0 > max(ln.quad[5] for ln in question.lines)  # under the last text line
    assert 0.15 < x0 < 0.3 and 0.55 < x1 < 0.7 and 0.35 < y0 < 0.5 and 0.8 < y1 < 0.95


# ------------------------------------------------------------------ golden kernel results

NO_NUMBER = ("expr", "interval", "points", "species", "element", "equation", "individual", "genotype", "hybrid")


@pytest.mark.parametrize("pid", ["p05", "p06"])
def test_golden_kernel_v03(pid):
    raw = load(f"{pid}.kernel.json")
    jsonschema.validate(raw, schema("kernel-result"))
    kr = c.KernelResult.model_validate(raw)
    assert kr.model_dump(mode="json") == raw
    scene = TypeAdapter(c.AnyScene).validate_python(load(f"{pid}.scene.json"))
    assert kr.name == scene.name and kr.fig.kind == scene.kind and kr.pts_exact == {} and kr.warnings == []
    assert all(p.status == "proved" for p in kr.proofs.values()) and set(kr.proofs) == {p.name for p in scene.proves}
    assert all(ch.ok for ch in kr.checks.values()) and set(kr.checks) == {ch.name for ch in scene.checks}
    assert {a.name for a in scene.asks} <= set(kr.facts)
    for f in kr.facts.values():
        assert (f.float is None) == (f.kind in NO_NUMBER), f.name
        assert not re.search(r"[一-鿿]", f.latex), f"CJK in the board form of {f.name}"
        assert not re.search(r"\d", f.spoken), f"a digit in the reading of {f.name}"
        assert f.deg is None
    for p in kr.proofs.values():  # math of a board line has no CJK, text has no stray Latin without a blank
        maths = p.board.split("$")[1::2]
        assert not any(re.search(r"[一-鿿]", m) for m in maths), p.board
        assert not re.search(r"\d", p.spoken), p.spoken


def test_golden_p05_values():
    kr = c.KernelResult.model_validate(load("p05.kernel.json"))
    f, fig = kr.facts, kr.fig
    assert isinstance(fig, c.PedFig)
    assert [(f[k].exact, f[k].latex, f[k].spoken) for k in ("g1", "g21", "g23")] == [
        ("Aa", "Aa", "大 A 小 a"), ("aa", "aa", "小 a 小 a"), ("Aa", "Aa", "大 A 小 a")]
    assert (f["d22"].exact, f["d22"].latex) == ("AA:1/3,Aa:2/3", "\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa")
    assert f["d22"].spoken == "三分之一的可能是大 A 大 A，三分之二的可能是大 A 小 a" and f["d22"].kind == "genotype"
    exact = {k: Fraction(f[k].exact) for k in ("p1", "p2", "s1", "s2", "s3", "sn", "pk", "pn", "pboy", "half", "pc", "pcn", "pmb")}
    assert exact == {"p1": Fraction(1, 3), "p2": Fraction(2, 3), "s1": Fraction(1, 4), "s2": Fraction(1, 2), "s3": Fraction(1, 4),
                     "sn": Fraction(3, 4), "pk": Fraction(1, 6), "pn": Fraction(5, 6), "pboy": Fraction(1, 12), "half": Fraction(1, 2),
                     "pc": Fraction(1, 2), "pcn": Fraction(3, 5), "pmb": Fraction(1, 6)}
    # the answer of fixtures/problems/p05_bio_pedigree.md, re-derived from the facts alone
    assert exact["pk"] == exact["p2"] * exact["s3"] and exact["p1"] + exact["p2"] == 1
    assert exact["p1"] / exact["p2"] == exact["s1"] / exact["s2"]  # normal: AA and Aa stay 1 : 2
    assert exact["pc"] == exact["p1"] * Fraction(1, 2) + exact["p2"] * exact["s2"] and exact["pcn"] == exact["pc"] / exact["pn"]
    assert (f["pk"].latex, f["pk"].spoken, f["pk"].kind) == ("\\dfrac{1}{6}", "六分之一", "scalar")
    assert (f["II2"].kind, f["II2"].exact, f["II2"].latex, f["II2"].spoken) == ("individual", "II2", "\\mathrm{II}\\text{-}2", "二代二号")
    assert kr.checks["pk"].model_dump() == {"name": "pk", "expected": "1/6", "got": "1/6", "ok": True}
    assert kr.proofs["m1"].spoken == "一代一号和一代二号都正常，却生出了患病的二代一号，无中生有，是隐性遗传"
    assert kr.proofs["m1"].board == "$\\mathrm{I}\\text{-}1$、$\\mathrm{I}\\text{-}2$ 正常，$\\mathrm{II}\\text{-}1$ 患病，无中生有为隐性"
    assert kr.proofs["m2"].spoken == "隐性遗传看女患者：二代一号患病，她的父亲一代一号却正常，所以致病基因不在 X 染色体上，在常染色体上"
    assert (kr.proofs["m3"].spoken, kr.proofs["m3"].board) == ("这种病是常染色体隐性遗传病", "常染色体隐性遗传")
    assert kr.proofs["x1"].spoken == "这种病不可能是伴 X 染色体隐性遗传"
    assert (kr.proofs["c1"].spoken, kr.proofs["c1"].board) == ("一代一号的基因型一定是大 A 小 a", "$\\mathrm{I}\\text{-}1$ 的基因型是 $Aa$")
    # the chart
    assert [(i.id, i.gen, i.num, i.sex, i.pheno) for i in fig.inds] == [
        ("I1", 1, 1, "male", "normal"), ("I2", 1, 2, "female", "normal"), ("II1", 2, 1, "female", "affected"),
        ("II2", 2, 2, "male", "normal"), ("II3", 2, 3, "female", "normal"), ("III1", 3, 1, "unknown", "unknown")]
    assert [(u.a, u.b, u.kids) for u in fig.unions] == [("I1", "I2", ["II1", "II2"]), ("II2", "II3", ["III1"])]
    assert fig.gens == ["\\mathrm{I}", "\\mathrm{II}", "\\mathrm{III}"]
    x = {i.id: i.x for i in fig.inds}
    assert min(x.values()) == 0 and x["II1"] < x["II2"] < x["II3"] and x["II3"] - x["II2"] >= 1
    assert x["III1"] == (x["II2"] + x["II3"]) / 2 and (x["I1"] + x["I2"]) / 2 == (x["II1"] + x["II2"]) / 2
    rows = [["".join(r.s for r in cell) for cell in row.cells] for row in fig.tables["t"].rows]
    assert rows == [["配子", "A", "a"], ["A", "AA", "Aa"], ["a", "Aa", "aa"]]
    assert [row.key for row in fig.tables["t"].rows] == ["g", "r1", "r2"]


def test_golden_p06_values():
    kr = c.KernelResult.model_validate(load("p06.kernel.json"))
    f, fig = kr.facts, kr.fig
    assert isinstance(fig, c.MolFig) and [m.id for m in fig.mols] == ["CH4", "NH3", "H2O", "CO2"]
    # the answer of fixtures/problems/p06_mol_shape.md, recounted with the school formula
    for i, (a, x, b) in enumerate([(4, 4, 1), (5, 3, 1), (6, 2, 1), (4, 2, 2)], 1):
        lone = Fraction(a - x * b, 2)
        assert int(f[f"a{i}"].exact) == a and int(f[f"x{i}"].exact) == x and int(f[f"e{i}"].exact) == lone
        assert int(f[f"n{i}"].exact) == x + lone
    assert (int(f["b1"].exact), int(f["b4"].exact)) == (1, 2)
    assert [(f[k].exact, f[k].latex, f[k].spoken, f[k].kind) for k in ("h1", "h4")] == [
        ("sp3", "sp^{3}", "s p 三", "hybrid"), ("sp", "sp", "s p", "hybrid")]
    assert [(f[k].exact, f[k].latex, f[k].spoken) for k in ("t1", "t2", "t3", "t4", "t3m")] == [
        ("180*acos(-1/3)/pi", "109^\\circ28'", "一百零九度二十八分"), ("107", "107^\\circ", "一百零七度"), ("105", "105^\\circ", "一百零五度"),
        ("180", "180^\\circ", "一百八十度"), ("209/2", "104.5^\\circ", "一百零四点五度")]
    assert abs(f["t1"].float - math.degrees(math.acos(-1 / 3))) < 1e-6 and round(f["t1"].float * 60) == 109 * 60 + 28
    assert [f[k].source for k in ("t1", "t2", "t3", "t4", "t3m")] == [None, TEXTBOOK, TEXTBOOK, None, "气态水分子的实验测定值"]
    assert all(v.source is None for k, v in f.items() if k not in ("t2", "t3", "t3m"))
    assert [(f[k].kind, f[k].spoken, f[k].latex) for k in ("CH4", "NH3", "H2O", "CO2", "N")] == [
        ("species", "甲烷", "\\ce{CH4}"), ("species", "氨", "\\ce{NH3}"), ("species", "水", "\\ce{H2O}"),
        ("species", "二氧化碳", "\\ce{CO2}"), ("element", "氮", "\\ce{N}")]
    assert [kr.proofs[k].spoken for k in ("s1", "s2", "s3", "s4")] == ["甲烷分子是正四面体形", "氨分子是三角锥形", "水分子是 V 形", "二氧化碳分子是直线形"]
    assert kr.proofs["s3"].board == "$\\ce{H2O}$ 分子是 V 形" and kr.proofs["v2"].spoken == "氨分子的 VSEPR 模型是四面体形"
    assert (kr.proofs["o1"].spoken, kr.proofs["o1"].board) == ("一百零七度小于一百零九度二十八分", "$107^\\circ<109^\\circ28'$")
    assert [kr.proofs[k].spoken for k in ("np1", "po1")] == ["二氧化碳分子是非极性分子", "水分子是极性分子"]
    # the geometry, checked from the figure alone
    assert fig.camera.model_dump() == {"yaw": -20.0, "pitch": 18.0}
    dot = lambda p, q: sum(a * b for a, b in zip(p, q))  # noqa: E731
    want = {"CH4": (5, 0, 1, "正四面体形", 6), "NH3": (4, 1, 1, "三角锥形", 6), "H2O": (3, 2, 1, "V 形", 6), "CO2": (3, 0, 2, "直线形", 1)}
    for m in fig.mols:
        atoms, lobes, order, shape, edges = want[m.id]
        assert (len(m.atoms), len(m.lobes), m.shape, len(m.cage.edges), m.tex) == (atoms, lobes, shape, edges, f"\\ce{{{m.id}}}")
        assert m.atoms[0].pos == (0.0, 0.0, 0.0) and [(b.a, b.b, b.order) for b in m.bonds] == [(0, i, order) for i in range(1, atoms)]
        dirs = [a.pos for a in m.atoms[1:]] + [lp.dir for lp in m.lobes]
        assert [tuple(p) for p in m.cage.pts] == dirs and all(abs(dot(v, v) - 1) < 1e-5 for v in dirs)
        ideal = -1 if m.id == "CO2" else -1 / 3  # every two electron pairs make the ideal angle
        assert all(abs(dot(p, q) - ideal) < 1e-5 for i, p in enumerate(dirs) for q in dirs[:i])
        assert (m.angle.a, m.angle.v, m.angle.b) == (1, 0, 2) and all(lp.at == 0 for lp in m.lobes)
        assert all(0 <= i < j < len(m.cage.pts) for i, j in m.cage.edges) and m.cage.edges == sorted(m.cage.edges)
    assert [a.el for a in fig.mols[1].atoms] == ["N", "H", "H", "H"] and fig.mols[1].lobes[0].dir == (0.0, 0.0, 1.0)
    assert {a.el: a.r for m in fig.mols for a in m.atoms} == {"C": 0.32, "H": 0.22, "N": 0.32, "O": 0.32}


# ------------------------------------------------------------------ golden lessons

PED_ENT = re.compile(r"chart|legend|(?:I|II|III)\d|gen\([123]\)|(?:pair|kids)\((?:I1,I2|II2,II3)\)|ring\((?:I|II|III)\d\)")
MOL_ENT = re.compile(r"(?:mol|lp|ang|cage|shape)\((?:CH4|NH3|H2O|CO2)\)")


@pytest.mark.parametrize("pid", ["p05", "p06"])
def test_golden_lesson_v03(pid):
    raw = load(f"{pid}.lesson.json")
    jsonschema.validate(raw, schema("lesson"))
    lesson = c.Lesson.model_validate(raw)
    assert lesson.model_dump(mode="json") == raw
    kr = c.KernelResult.model_validate(load(f"{pid}.kernel.json"))
    assert lesson.v == c.CONTRACT_VERSION and lesson.figs == {kr.name: kr.fig}
    assert lesson.materials["D1"].id == MATERIAL[pid] and len(lesson.stanzas) == 5
    branches = [q for q in lesson.qas if not q.id.startswith("_")]
    assert len(branches) >= 10 and {"_fallback", "_filler"} <= {q.id for q in lesson.qas}
    assert all(1 <= len(q.utts) <= 3 and q.triggers for q in branches)
    seen: set[str] = set()
    kinds: set[str] = set()
    shown: set[str] = set()
    for sec in [*lesson.stanzas, *lesson.qas]:
        for u in sec.utts:
            assert u.id not in seen
            seen.add(u.id)
            assert u.timing == "interp" and u.audio is None and u.dur > 0
            assert not re.search(r"[@{}$\\]", u.say), u.say  # cues and slots are gone, no LaTeX is spoken
            assert not re.search(r"\d", u.say), f"a digit is spoken in {u.id}: {u.say}"
            assert u.times[0][0] == 0 and u.times[-1][1] == len(u.say) and u.times[-1][3] <= u.dur
            for i, o in enumerate(u.ops, 1):
                kinds.add(o.k)
                assert o.id == f"{u.id}.{i}" and 0 <= o.at <= len(u.say) and 0 <= o.t <= u.dur and o.dur > 0
                if o.k in ("fig.show", "fig.pulse", "fig.meas"):
                    assert all((PED_ENT if pid == "p05" else MOL_ENT).fullmatch(e) for e in o.ents), o.ents
                    shown |= set(o.ents) if sec in lesson.stanzas else set()
                if o.k == "fig.meas":
                    assert all("(" not in e for e in o.ents) if pid == "p05" else all(e.startswith("ang(") for e in o.ents)
                if o.k == "mat.mark":
                    assert not o.coarse and re.fullmatch(r"q1\.L\d\[\d+:\d+\]|q1\.fig1", o.src)
                if o.k == "fig.grid":
                    rows = lesson.figs[o.fig].tables[o.table].rows
                    assert o.cells == sorted(set(o.cells)) and all(r < len(rows) and col < len(rows[r].cells) for r, col in o.cells)
                assert o.k != "fig.mark"
    assert kinds >= {"text", "fig.show", "fig.pulse", "fig.meas", "mat.mark", "mat.view"}
    assert ("fig.grid" in kinds, "fig.view" in kinds) == ((True, False) if pid == "p05" else (False, True))
    if pid == "p05":  # by the end of the lecture every individual and every line of the chart is on the board
        assert shown >= {"gen(1)", "II1", "II2", "II3", "III1", "kids(I1,I2)", "pair(II2,II3)", "kids(II2,II3)", "legend", "ring(II2)"}
    else:
        assert shown >= {f"{fn}({m})" for m in ("CH4", "NH3", "H2O", "CO2") for fn in ("mol", "ang", "shape")} | {"lp(NH3)", "lp(H2O)", "cage(CH4)"}


def test_golden_p05_p06_answers_are_spoken():
    """The last stanza says the answer of the problem file."""
    p05 = c.Lesson.model_validate(load("p05.lesson.json"))
    says = [u.say for u in p05.stanzas[-1].utts]
    assert "两件事要同时发生，概率相乘：三分之二乘四分之一，等于六分之一。" in says
    assert "所以他们生一个患病孩子的概率是六分之一。" in says
    p06 = c.Lesson.model_validate(load("p06.lesson.json"))
    says = [u.say for b in p06.stanzas for u in b.utts]
    for part in ("甲烷分子是正四面体形", "氨分子是三角锥形", "水分子是 V 形", "二氧化碳分子是直线形", "都是 s p 三 杂化", "就是 s p 杂化",
                 "键角减小到一百零七度", "键角只有一百零五度", "键角是一百八十度"):
        assert any(part in s for s in says), part


def test_golden_files_are_what_the_reference_tool_writes():
    tool = ROOT / "fixtures" / "tools" / "build_golden_v03.py"
    done = subprocess.run([sys.executable, str(tool), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr + done.stdout
