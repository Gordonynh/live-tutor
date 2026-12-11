"""Acceptance of builder ``compiler`` (docs/handoff/V03-DESIGN.md §4.3): p05.bs (pedigree) and
p06.bs (mol3d) parse into the golden scenes and compile + bake into the golden lessons, with a
stub kernel that replays the golden kernel results, and once more through the real kernels.

Add your own tests in ``test_v03_*.py``."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, bake, compile, lint, parse

@pytest.fixture(params=["p05", "p06"])
def v3(request) -> str:
    return request.param


def pop_quads(lesson: dict) -> list[list[float]]:
    ops = [op for sec in [*lesson["stanzas"], *lesson["qas"]] for u in sec["utts"] for op in u["ops"]]
    return [q for op in ops if op["k"] == "mat.mark" for q in op.pop("quads")]


def test_model_layer_equals_golden_scene(v3, source, golden):
    script = parse(source(v3))
    assert [s.model_dump(mode="json") for s in script.scenes] == [golden(f"{v3}.scene.json")]
    assert len(script.stanzas) == 5 and script.qas[-1].id == "_filler"


def test_compiled_and_baked_equals_golden(v3, source, kernel, anchors, golden):
    stub = kernel(v3)
    got = bake(compile(source(v3), stub, anchors(v3))).model_dump(mode="json")
    want = golden(f"{v3}.lesson.json")
    got_quads, want_quads = pop_quads(got), pop_quads(want)
    assert got == want  # say, cue offsets, op kinds and order, ents, runs, cells, tex, src and the silent timeline
    assert len(got_quads) == len(want_quads)
    for a, b in zip(got_quads, want_quads):
        assert a == pytest.approx(b, abs=0.002)
    assert [s.model_dump(mode="json") for s in stub.scenes] == [golden(f"{v3}.scene.json")]
    assert stub.asked == []  # no relation marks on these kinds, so the kernel is never asked to confirm one


def test_no_warnings_and_every_ask_is_used(v3, source, kernel, anchors):
    """Also the numeral lint: 三角锥形, 四面体, 二代二号, 一比二比一 … must not be reported."""
    assert lint(source(v3), kernel(v3), anchors(v3)) == []


def test_examples_of_the_specification(source, kernel, anchors):
    """Lines that docs/V03-ARCH.md §2 quotes."""
    p05 = bake(compile(source("p05"), kernel("p05"), anchors("p05")))
    utts = {u.id: u for sec in [*p05.stanzas, *p05.qas] for u in sec.utts}
    u = utts["b2.u4"]  # > 题目说这是常染色体隐性遗传病，我们用图验证一下。@1{?G.m1}。
    assert u.say.endswith("一代一号和一代二号都正常，却生出了患病的二代一号，无中生有，是隐性遗传。")
    assert [(o.k, getattr(o, "ents", None)) for o in u.ops] == [("fig.pulse", ["I1", "I2", "II1"]), ("text", None)]
    assert [r.model_dump() for r in u.ops[1].runs][:2] == [{"t": "math", "s": "\\mathrm{I}\\text{-}1"}, {"t": "text", "s": "、"}]
    u = utts["b4.u2"]  # two grid ops on one cue
    assert [(o.k, o.cells) for o in u.ops] == [("fig.grid", [(1, 0), (1, 1), (1, 2)]), ("fig.grid", [(2, 0), (2, 1), (2, 2)])]
    u = utts["b4.u5"]  # meas on an individual: the tag under the symbol
    assert (u.ops[2].k, u.ops[2].ents, u.ops[2].tex) == ("fig.meas", ["II2"], "\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa")
    frame = utts["b1.u4"].ops[0]  # a mark on a whole block of the material: the figure of the problem
    assert (frame.k, frame.src, frame.style, frame.coarse) == ("mat.mark", "q1.fig1", "frame", False)
    quote = utts["b1.u2"].ops[1]  # Ⅱ folds into two characters, the range still counts characters of the line
    assert (quote.src, quote.style) == ("q1.L1[25:32]", "ring")
    assert all(o.dur > 400 for o in utts["b2.u1"].ops[:1])  # `show G.gen(1)` is drawn stroke by stroke (v0.6: above the shape floor)

    p06 = bake(compile(source("p06"), kernel("p06"), anchors("p06")))
    utts = {u.id: u for sec in [*p06.stanzas, *p06.qas] for u in sec.utts}
    u = utts["b3.u6"]  # > @1转一下看得更清楚：…   @1 view M spin=25 pitch=30
    assert (u.ops[0].k, u.ops[0].fig, u.ops[0].spin, u.ops[0].pitch, u.ops[0].yaw) == ("fig.view", "M", 25, 30, None)
    u = utts["b4.u1"]  # turned back to the front first; then the arc, and its value on the word that says it
    assert u.say == "四对电子如果完全一样，键角就是一百零九度二十八分，甲烷正是这样。"
    assert (u.ops[0].k, u.ops[0].spin, u.ops[0].pitch, u.ops[0].at) == ("fig.view", -25, 18, 0)  # back to the default camera
    assert [(o.k, o.ents, o.at) for o in u.ops[1:]] == [("fig.show", ["ang(CH4)"], 11), ("fig.meas", ["ang(CH4)"], 15)]
    assert u.ops[2].tex == "109^\\circ28'"
    u = utts["b2.u7"]
    assert u.say == "三种分子的价层电子对数都是四，所以中心原子都是 s p 三 杂化。"
    assert [r.model_dump() for r in u.ops[0].runs] == [
        {"t": "text", "s": "价层电子对数都是 "}, {"t": "math", "s": "4"}, {"t": "text", "s": "，中心原子都是 "},
        {"t": "math", "s": "sp^{3}"}, {"t": "text", "s": " 杂化"}]
    assert all(o.dur >= 400 for o in utts["b2.u2"].ops)  # `show M.mol(CH4)`: v0.6 shape cost, never under the floor


def errors(src, kernel, anchors, pid, patch=None) -> list[tuple[int, int | None]]:
    with pytest.raises(ScriptError) as e:
        compile(src, kernel(pid, patch), anchors(pid))
    return [(d.line, d.rule) for d in e.value.diags]


@pytest.mark.parametrize("old, new, rule", [
    ("@0 show G.gen(1)", "@0 show G.gen(4)", 1),  # the chart has three generations
    ("@1 show G.II3 G.pair(II2,II3)", "@1 show G.II3 G.pair(II1,II3)", 1),  # not a couple
    ("@2 show G.kids(II2,II3) G.III1", "@2 show G.kids(II2,II3) G.III2", 1),  # nobody of that name
    ("@0 show G.ring(II2)", "@0 show G.halo(II2)", 1),  # not an entity of a pedigree
    ("@1 grid G.t row=g", "@1 grid G.t row=r3", 1),  # Aa × Aa has two rows of offspring
    ("@1 grid G.t row=g", "@1 grid G.u row=g", 1),  # no such cross table
    ("@0 show G.ring(II2)", "@0 view G spin=20", None),  # a chart cannot be turned
    ("@0 show G.ring(II2)", "@0 mark G.rt(I1,I2,II1)", None),  # no relation marks on a chart
    ("@1 meas G.II3 = {=G.g23}", "@1 meas G.pair(II2,II3) = {=G.g23}", None),  # a tag goes under an individual
    ("> {=G.II3}的基因型题目直接给了，@1是{=G.g23}。", "> {=G.II4}的基因型题目直接给了，@1是{=G.g23}。", 1),  # unknown individual in a slot
    ("@1 jot derive := ${=G.II2}$ 是 $AA$ 的概率：{=G.p1}", "@1 jot derive := ${=G.II2}$ 是 $AA$ 的概率：$\\dfrac{1}{3}$", 2),  # a probability by hand
    ("  ind II2  male    normal    of=I1,I2", "  ind II2  male    normal    of=I1,I9", 1),  # a parent that is not declared
    ("  ask s1   = share(t, AA)", "  ask s1   = share(u, AA)", 1),  # a cross table that is not declared
    ("  ask pmb  = cond(III1, affected, male)", "  ask pmb  = cond(III1, affected, male)\n  ask spare = prob(II1, aa)", 6),  # an ask nobody uses
])
def test_pedigree_rules(old, new, rule, source, kernel, anchors):
    src = source("p05")
    assert src.count(old) == 1, old
    line = src[: src.index(old)].count("\n") + 1 + (new.count("\n") if rule == 6 else 0)
    found = errors(src.replace(old, new), kernel, anchors, "p05")
    assert (line, rule) in found, found


def test_a_refuted_step_cannot_be_spoken(source, kernel, anchors):
    """Rule 3: ``{?G.m3}`` needs a proved ``mode(AR)``. Here the kernel says otherwise."""
    def refute(data: dict) -> None:
        data["proofs"]["m3"]["status"] = "refuted"

    src = source("p05")
    lines = [n for n, ln in enumerate(src.splitlines(), 1) if "{?G.m3}" in ln]
    found = errors(src, kernel, anchors, "p05", refute)
    assert {(n, 3) for n in lines} <= set(found) and len(lines) == 2


@pytest.mark.parametrize("old, new, rule", [
    ("@1 show M.mol(CH4)\n> 孤电子对数", "@1 show M.mol(SO2)\n> 孤电子对数", 1),  # not a molecule of the figure
    ("@2 show M.lp(NH3)\n> 看分子", "@2 show M.lp(CH4)\n> 看分子", 1),  # methane has no lone pairs to show
    ("@1 show M.cage(CH4)\n> @1{=M.CH4}没有", "@1 show M.box(CH4)\n> @1{=M.CH4}没有", 1),  # not an entity of a molecule figure
    ("@1 show M.cage(CH4)\n> @1{=M.CH4}没有", "@1 show M.CH4\n> @1{=M.CH4}没有", 1),  # a molecule is shown as mol(…)
    ("@2 meas M.ang(CH4) = {=M.t1}\n> 孤电子对只被", "@2 meas M.mol(CH4) = {=M.t1}\n> 孤电子对只被", None),  # a value goes on an angle arc
    ("@1 view M spin=25 pitch=30", "@1 mark M.rt(C,H,H)", None),  # no relation marks on molecules
    ("@1 view M spin=25 pitch=30", "@1 grid M.t row=g", None),  # molecules have no tables
    ("  mol CO2", "  mol SF6", 2),  # 6 is not in the problem text
    ("@0 jot derive := 孤电子对数 $=\\dfrac{1}{2}(a-xb)$", "@0 jot derive := 孤电子对数 $=\\dfrac{1}{8}(a-xb)$", 2),  # nor is 8
    ("@1 jot conclusion := 价层电子对数都是 ${=M.n1}$，中心原子都是 ${=M.h1}$ 杂化", "@1 jot conclusion := 价层电子对数都是 ${=M.n1}$，中心原子都是 ${=M.h1} 杂化$", 5),  # Chinese inside math
    ("> 四对电子如果完全一样，@1键角就是@2{=M.t1}，{=M.CH4}正是这样。", "> 四对电子如果完全一样，@1键角就是@2{=M.t1:deg}，{=M.CH4}正是这样。", 1),  # :deg is for kind angle
    ("> 最后看{=M.CO2}。", "> 最后看{=M.SO2}。", 1),  # unknown species slot
    ("  ask t3m = angle(H2O, measured)", "  ask t3m = angle(H2O, measured)\n  ask spare = pairs(NH3)", 6),
])
def test_mol3d_rules(old, new, rule, source, kernel, anchors):
    src = source("p06")
    assert src.count(old) == 1, old
    line = src[: src.index(old)].count("\n") + 1 + (new.count("\n") if rule == 6 else 0)
    found = errors(src.replace(old, new), kernel, anchors, "p06")
    assert (line, rule) in found, found


def test_a_molecule_may_be_turned(source, kernel, anchors):
    """``view`` is legal on mol3d (and still not on plot2d / chem / pedigree)."""
    src = source("p06").replace("@1 view M spin=25 pitch=30", "@1 view M yaw=30 pitch=25")
    lesson = compile(src, kernel("p06"), anchors("p06"))
    op = next(u for b in lesson.stanzas for u in b.utts if u.id == "b3.u6").ops[0]
    assert (op.k, op.yaw, op.pitch, op.spin) == ("fig.view", 30, 25, None)


@pytest.mark.parametrize("bad", [
    "fig G pedigree\n  ind I1 male\n",  # no phenotype
    "fig G pedigree\n  ind A1 male normal\n",  # the id is a generation numeral and a number
    "fig G pedigree\n  ind I1 boy normal\n",  # male / female / unknown
    "fig G pedigree\n  ind I1 male normal\n  ind I2 female sick\n",  # normal / affected / unknown
    "fig G pedigree\n  ind I1 male normal\n  ind I2 female normal height=tall\n",  # of= / geno= / carrier= only
    "fig G pedigree\n  ind I1 male normal\n  mode ZZ\n",  # AD AR XD XR Y
    "fig G pedigree\n  ind I1 male normal\n  mode AR\n  mode AR\n",  # stated once
    "fig G pedigree\n  ind I1 male normal\n  let T = cross(Aa, Aa)\n",  # a table name is lower case
    "fig G pedigree\n  ind I1 male normal\n  func f(x) = x\n",  # a plot2d statement
    "fig M mol3d\n  mol ch4\n",  # not a formula
    "fig M mol3d\n  mol CH4 + NH3\n",  # one molecule per line
    "fig M mol3d\n  mol CH4\n  rxn H2 + O2 -> H2O\n",  # a chem statement
    "fig M mol3d\n  mol CH4\n  ind I1 male normal\n",  # a pedigree statement
])
def test_syntax_errors_carry_the_line(bad):
    with pytest.raises(ScriptError) as e:
        parse("lesson x t\n" + bad + "stanza b1 t\n> 讲稿\nqa _fallback\n> 兜底\n")
    assert [d.line for d in e.value.diags] == [bad.count("\n") + 1]


def test_with_the_real_kernels(v3, source, anchors, golden):
    """End to end through the KernelPort with kernel.bio / kernel.mol."""
    import kernel

    got = bake(compile(source(v3), kernel.Kernel(), anchors(v3))).model_dump(mode="json")
    want = golden(f"{v3}.lesson.json")
    if v3 == "p05":  # the x positions of the chart are the kernel's choice (docs/V03-ARCH.md §6)
        for a, b in zip(got["figs"]["G"]["inds"], want["figs"]["G"]["inds"], strict=True):
            a["x"] = b["x"]
    got_quads, want_quads = pop_quads(got), pop_quads(want)
    assert got == want
    for a, b in zip(got_quads, want_quads):
        assert a == pytest.approx(b, abs=0.002)
