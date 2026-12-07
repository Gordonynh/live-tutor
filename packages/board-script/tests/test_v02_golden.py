"""Acceptance of builder ``compiler`` (docs/handoff/V02-DESIGN.md §4.3): p03.bs (plot2d) and p04.bs
(chem) parse into the golden scenes and compile + bake into the golden lessons, with a stub kernel
that replays the golden kernel results, and once more through the real kernels.
Add your own tests in ``test_v02_*.py``."""

from __future__ import annotations

import pytest

import boardscript
from boardscript import ScriptError, bake, compile, lint, parse

KIND = {"p03": "plot2d", "p04": "chem"}


@pytest.fixture(params=["p03", "p04"])
def v2(request) -> str:
    return request.param


def test_both_kinds_are_switched_on():
    assert set(KIND.values()) <= set(boardscript.FIG_KINDS)


def pop_quads(lesson: dict) -> list[list[float]]:
    ops = [op for sec in [*lesson["stanzas"], *lesson["qas"]] for u in sec["utts"] for op in u["ops"]]
    return [q for op in ops if op["k"] == "mat.mark" for q in op.pop("quads")]


def test_model_layer_equals_golden_scene(v2, source, golden):
    script = parse(source(v2))
    assert [s.model_dump(mode="json") for s in script.scenes] == [golden(f"{v2}.scene.json")]
    assert len(script.stanzas) == 5 and script.qas[-1].id == "_filler"


def test_compiled_and_baked_equals_golden(v2, source, kernel, anchors, golden):
    stub = kernel(v2)
    got = bake(compile(source(v2), stub, anchors(v2))).model_dump(mode="json")
    want = golden(f"{v2}.lesson.json")
    got_quads, want_quads = pop_quads(got), pop_quads(want)
    assert got == want  # say, cue offsets, op kinds and order, ents, runs, cells, tex, src and the silent timeline
    assert len(got_quads) == len(want_quads)
    for a, b in zip(got_quads, want_quads):
        assert a == pytest.approx(b, abs=0.002)
    assert [s.model_dump(mode="json") for s in stub.scenes] == [golden(f"{v2}.scene.json")]
    assert stub.asked == []  # no relation marks on these kinds, so the kernel is never asked to confirm one


def test_no_warnings_and_every_ask_is_used(v2, source, kernel, anchors):
    assert lint(source(v2), kernel(v2), anchors(v2)) == []


def errors(src, kernel, anchors, pid) -> list[tuple[int, int | None]]:
    with pytest.raises(ScriptError) as e:
        compile(src, kernel(pid), anchors(pid))
    return [(d.line, d.rule) for d in e.value.diags]


@pytest.mark.parametrize("old, new, rule", [
    ("@1 show G.arc(f,1)\n@2 show G.arc(f,2)", "@1 show G.arc(f,4)\n@2 show G.arc(f,2)", 1),  # f has three pieces
    ("@1 show G.span", "@1 show G.spam", 1),  # not an entity of the figure
    ("@1 show G.C G.D", "@1 show G.C G.E", 1),  # no point E
    ("@1 grid G.trend row=x", "@1 grid G.trend row=y", 1),  # no such row
    ("@1 grid G.trend row=d col=1", "@1 grid G.trend row=d col=6", 1),  # the table has columns 1–5
    ("@1 grid G.trend row=x", "@1 grid G.table row=x", 1),  # no such table
    ("@1 show G.axes", "@1 view G spin=20", None),  # only a solid can be turned
    ("@1 show G.axes", "@1 mark G.rt(A,B,C)", None),  # no relation marks on a graph
    ("> 第二问把 x 限制在@1{=G.dom}这一段上。", "> 第二问把 x 限制在@1{=G.dom:deg}这一段上。", 1),  # :deg is for angles
    ("> 第二问把 x 限制在@1{=G.dom}这一段上。", "> 第二问把 x 限制在@1 [-5,5] 这一段上。", 2),  # 5 is not in the problem
    ("  func f(x) = x^3 - 3*x + 1", "  func f(x) = x^3 - 4*x + 1", 2),  # nor is 4
    ("  ask t1   = val(-3*lo)", "  ask t1   = val(-3*lo)\n  ask spare = val(hi)", 6),  # an ask nobody uses
])
def test_plot2d_rules(old, new, rule, source, kernel, anchors):
    src = source("p03")
    assert src.count(old) == 1, old
    line = src[: src.index(old)].count("\n") + 1 + (new.count("\n") if rule == 6 else 0)
    found = errors(src.replace(old, new), kernel, anchors, "p03")
    assert (line, rule) in found, found


@pytest.mark.parametrize("old, new, rule", [
    ("@1 show R.eqn", "@1 show R.equation", 1),  # not an entity
    ("@1 show R.ox(Mn,KMnO4)", "@1 show R.ox(Mn,KCl)", 1),  # there is no manganese in KCl
    ("@1 show R.coef(KCl)", "@1 show R.coef(NaCl)", 1),  # no such species
    ("@1 show R.bridge(Mn)", "@1 show R.bridge(K)", 1),  # potassium does not change
    ("@1 show R.eqsign", "@1 meas R.KCl = {=R.nKCl}", None),  # meas is for solids and graph points
    ("> @1先把方程式的骨架写下来。", "> @1先把方程式的骨架写下来，{=R.NaCl}不在里面。", 1),  # unknown species slot
    ("@1 jot derive := 最小公倍数 ${=R.m}$", "@1 jot derive := 最小公倍数 $10$", 2),  # a computed number written by hand
    ("  ask times  = val(clox / nKMnO4)", "  ask times  = val(clox / nKMnO4)\n  ask spare  = coef(KCl)", 6),
])
def test_chem_rules(old, new, rule, source, kernel, anchors):
    src = source("p04")
    assert src.count(old) == 1, old
    line = src[: src.index(old)].count("\n") + 1 + (new.count("\n") if rule == 6 else 0)
    found = errors(src.replace(old, new), kernel, anchors, "p04")
    assert (line, rule) in found, found


@pytest.mark.parametrize("bad", [
    "fig G plot2d\n  func f(x) = x^3 -\n",  # incomplete expression
    "fig G plot2d\n  func F(x) = x\n",  # function names are lower case
    "fig G plot2d\n  func f(x) = x\n  span [1, 2\n",  # unclosed interval
    "fig G plot2d\n  func f(x) = x\n  solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n",  # a solid3d statement
    "fig R chem\n  rxn KMnO4 + HCl KCl\n",  # no arrow
    "fig R chem\n  rxn KMnO4 + hcl -> KCl\n",  # not a formula
    "fig R chem\n  rxn H2 + O2 -> H2O\n  func f(x) = x\n",  # a plot2d statement
    "fig R chem\n  rxn H2 + O2 -> H2O\n  rxn H2 + O2 -> H2O\n",  # one reaction per figure
])
def test_syntax_errors_carry_the_line(bad):
    with pytest.raises(ScriptError) as e:
        parse("lesson x t\n" + bad + "stanza b1 t\n> 讲稿\nqa _fallback\n> 兜底\n")
    assert [d.line for d in e.value.diags] == [bad.count("\n") + 1]


def test_grid_selects_cells(source, kernel, anchors):
    """row / col / to → explicit cells, always with the header cell of each selected row."""
    src = source("p03").replace("@1 grid G.trend row=x\n", "@1 grid G.trend row=x col=2 to=4\n@1 grid G.trend\n@1 grid G.trend col=5\n")
    lesson = compile(src, kernel("p03"), anchors("p03"))
    ops = next(u for b in lesson.stanzas for u in b.utts if u.id == "b3.u1").ops
    assert ops[0].cells == [(0, 0), (0, 2), (0, 3), (0, 4)]
    assert ops[1].cells == [(r, col) for r in range(3) for col in range(6)]
    assert ops[2].cells == [(0, 0), (0, 5), (1, 0), (1, 5), (2, 0), (2, 5)]


def test_with_the_real_kernels(v2, source, anchors, golden):
    """End to end through the KernelPort with kernel.func / kernel.chem."""
    import kernel

    got = bake(compile(source(v2), kernel.Kernel(), anchors(v2))).model_dump(mode="json")
    want = golden(f"{v2}.lesson.json")
    if v2 == "p03":  # window, ticks and curve samples are the kernel's choice (docs/V02-ARCH.md §4.1)
        for key in ("window", "xticks", "yticks"):
            got["figs"]["G"][key] = want["figs"]["G"][key]
        for name, curve in got["figs"]["G"]["curves"].items():
            curve["paths"] = want["figs"]["G"]["curves"][name]["paths"]
    got_quads, want_quads = pop_quads(got), pop_quads(want)
    assert got == want
    for a, b in zip(got_quads, want_quads):
        assert a == pytest.approx(b, abs=0.002)
