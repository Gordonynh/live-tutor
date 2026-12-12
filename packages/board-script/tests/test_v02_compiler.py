"""v0.2 compiler (docs/V02-ARCH.md §2): what ``test_v02_golden.py`` does not cover — the model-layer
syntax of ``plot2d`` / ``chem`` beyond p03 / p04, "defined before used" inside a fig block, the
entity tables, ``grid``, ``meas``, the bake bounds and scripts with figures of several kinds.

The kernel is the stub of ``conftest.py`` (it replays a golden result whatever the scene says), so
these tests exercise the compiler only."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, bake, bake_utt, compile, compile_detailed, lint, parse
from boardscript.bake import BOUNDS, ITEM_CAP_MS, SHAPE_MS, SLOW_ENT, SLOW_SHOW, glyphs
from boardscript.parser import formula_elements, species_id
from contracts import KernelPort, KernelResult, Run, Utt

TAIL = "stanza b1 t\n> 讲稿\nqa _fallback\n> 兜底\n"


def model(body: str):
    """The one scene of a script whose fig block is ``body``."""
    return parse("lesson x t\n" + body + TAIL).scenes[0]


def syntax_lines(body: str) -> list[int]:
    with pytest.raises(ScriptError) as e:
        parse("lesson x t\n" + body + TAIL)
    assert all(d.rule is None for d in e.value.diags)
    return e.value.lines


def line_of(src: str, text: str) -> int:
    """1-based number of the one line that contains ``text``."""
    hits = [no for no, ln in enumerate(src.splitlines(), 1) if text in ln]
    assert len(hits) == 1, (text, hits)
    return hits[0]


def found(src: str, kernel, anchors, pid: str) -> list[tuple[int, int | None]]:
    return [(d.line, d.rule) for d in lint(src, kernel(pid), anchors(pid)) if d.severity == "error"]


# ---------------------------------------------------------------- model layer: plot2d


def test_plot2d_statements():
    sc = model("fig G plot2d\n"
               "  func f(x) = exp(x) - ln(x)/e + abs(sin(pi*x))   # 行尾注释\n"
               "  span (0, sqrt(2)]\n"
               "  let f1 = deriv(f)\n"
               "  let f2 = deriv(f1)\n"
               "  let P1 = at(f1, hi/2)\n"
               "  ask v = value(f, (lo + hi)/2)\n"
               "  prove same = eq(v, 2^3)\n"
               "  check v == sqrt(2)/2\n")
    assert sc.kind == "plot2d"
    assert [(f.name, f.var, f.line) for f in sc.funcs] == [("f", "x", 3), ("f1", "x", 5), ("f2", "x", 6)]
    assert sc.funcs[0].expr == "exp(x)-ln(x)/e+abs(sin(pi*x))"  # no blanks; the comment is gone
    assert sc.funcs[2].expr.model_dump() == {"fn": "deriv", "args": ["f1"], "kw": {}}
    assert sc.span.model_dump() == {"lo": "0", "hi": "sqrt(2)", "closed": (False, True), "line": 4}
    assert sc.lets[0].name == "P1" and sc.lets[0].expr.args == ["f1", "hi/2"]
    assert sc.asks[0].expr.args == ["f", "(lo+hi)/2"]
    assert sc.proves[0].expr.args == ["v", "2**3"]  # ^ is written back as **
    assert sc.checks[0].expr == "sqrt(2)/2"


@pytest.mark.parametrize("closed, text", [((True, True), "[1, 2]"), ((True, False), "[1, 2)"),
                                           ((False, True), "(1, 2]"), ((False, False), "(1, 2)"),
                                           ((False, False), "((1), (2))")])
def test_span_brackets(closed, text):
    span = model(f"fig G plot2d\n  func f(x) = x\n  span {text}\n").span
    assert span.closed == closed and (span.lo, span.hi) in {("1", "2"), ("(1)", "(2)")}


@pytest.mark.parametrize("line, why", [
    ("  func f(x) = 3x", "no implicit multiplication"),
    ("  func f(x) = g(x)", "only the whitelisted functions"),
    ("  func x(x) = x", "x is reserved"),
    ("  func e(x) = x", "e is reserved"),
    ("  func ff(x) = x", "one letter plus digits"),
    ("  func f(t) = t", "the variable is x"),
    ("  func f(x) = x; k=1", "junk after the expression"),
    ("  let foo = deriv(f)", "neither a function name nor a point name"),
    ("  let g = at(f, 1)", "a function let takes deriv"),
    ("  let A = deriv(f)", "a point let takes at"),
    ("  let A = mid(B, C)", "a solid3d constructor"),
    ("  ask lo = val(1)", "lo is reserved"),
    ("  ask a = len(A,B)", "a solid3d measure"),
    ("  ask a = coef(f)", "a chem measure"),
    ("  ask a = value(f, 1; k=2)", "no keyword arguments"),
    ("  ask a = value(f, root(f, 1))", "arguments are leaves, not nested calls"),
    ("  ask A = expr(f)", "ask names start in lower case"),
    ("  prove p = perp(AB, CD)", "a solid3d predicate"),
    ("  span [1, 2", "unclosed"),
    ("  span 1, 2", "no brackets"),
    ("  span [1; 2]", "no comma"),
    ("  seg AB", "a solid3d statement"),
    ("  param a > 0", "a solid3d statement"),
    ("  rxn H2 + O2 -> H2O", "a chem statement"),
])
def test_plot2d_syntax_errors(line, why):
    assert syntax_lines("fig G plot2d\n  func f(x) = x\n" + line + "\n") == [4], why


def test_plot2d_needs_a_func_and_one_span():
    assert syntax_lines("fig G plot2d\n  ask a = val(1)\n") == [2]  # reported on the fig line
    assert syntax_lines("fig G plot2d\n  func f(x) = x\n  span [1, 2]\n  span [1, 3]\n") == [5]


# ---------------------------------------------------------------- model layer: chem


def test_rxn_ions_tags_states():
    sc = model("fig R chem\n  rxn MnO4^- + H^+ + Fe^2+ -> Mn^2+ + Fe^3+ + H2O   # 离子方程式\n")
    assert [s.formula for s in sc.rxn.lhs] == ["MnO4^-", "H^+", "Fe^2+"]  # the + of a charge is not a separator
    assert [s.formula for s in sc.rxn.rhs] == ["Mn^2+", "Fe^3+", "H2O"] and sc.rxn.arrow == "->"
    sc = model("fig R chem\n  rxn Ca(OH)2(aq) + CO2 = CaCO3 v + H2O\n")
    assert [(s.formula, s.tag, s.state) for s in [*sc.rxn.lhs, *sc.rxn.rhs]] == [
        ("Ca(OH)2", "aq", None), ("CO2", None, None), ("CaCO3", None, "ppt"), ("H2O", None, None)]
    assert sc.rxn.arrow == "="
    sc = model("fig R chem\n  rxn Cu + HNO3(稀) -> Cu(NO3)2 + NO ^ + H2O\n")
    assert (sc.rxn.lhs[1].formula, sc.rxn.lhs[1].tag) == ("HNO3", "稀") and sc.rxn.rhs[1].state == "gas"
    assert model("fig R chem\n  rxn N2 + H2 <=> NH3\n").rxn.arrow == "<=>"


@pytest.mark.parametrize("formula, sid, elements", [
    ("KMnO4", "KMnO4", ["K", "Mn", "O"]),
    ("Ca(OH)2", "CaOH2", ["Ca", "O", "H"]),
    ("MnO4^-", "MnO4_m", ["Mn", "O"]),
    ("Fe^3+", "Fe_3p", ["Fe"]),
    ("Cr2O7^2-", "Cr2O7_2m", ["Cr", "O"]),
    ("K4[Fe(CN)6]", "K4FeCN6", ["K", "Fe", "C", "N"]),
])
def test_species_id_and_elements(formula, sid, elements):
    assert species_id(formula) == sid
    assert formula_elements(formula) == elements


@pytest.mark.parametrize("bad", ["hcl", "2H2", "Ca(OH2", "CaOH)2", "H2+O2", "()", "Fe^+3", "H2O(浓", "K[Fe(CN]6)"])
def test_not_a_formula(bad):
    assert syntax_lines(f"fig R chem\n  rxn {bad} + O2 -> H2O\n") == [3]


@pytest.mark.parametrize("line, why", [
    ("  rxn H2 + O2 H2O", "no arrow"),
    ("  rxn H2 + O2 -> H2O -> H2", "two arrows"),
    ("  rxn H2 + O2 ->", "nothing on the right"),
    ("  rxn H2 + H2 -> H2O", "the same species twice"),
    ("  rxn Fe^3+ + Fe^3+ -> Fe", "the same ion twice"),
    ("  rxn H2 + O2->H2O", "the arrow needs blanks around it"),
])
def test_rxn_syntax_errors(line, why):
    assert syntax_lines("fig R chem\n" + line + "\n") == [3], why


@pytest.mark.parametrize("line", ["  ask a = len(H2)", "  ask left = coef(H2)", "  prove p = pos(f, i)",
                                  "  let A = at(f, 1)", "  func f(x) = x", "  solid cube", "  ask a = coef(H2; k=1)"])
def test_chem_syntax_errors(line):
    assert syntax_lines("fig R chem\n  rxn H2 + O2 -> H2O\n" + line + "\n") == [4]


def test_chem_needs_a_rxn():
    assert syntax_lines("fig R chem\n  ask a = transfer()\n") == [2]


def test_a_bad_fig_header_is_reported_once():
    """The statements of a figure whose header is wrong are not reported one by one."""
    assert syntax_lines("fig F flat2d\n  solid cube\n  ask a = val(1)\n") == [2]


# ---------------------------------------------------------------- rule 1 inside the fig block


@pytest.mark.parametrize("old, new", [
    ("  let A = at(f, x1)", "  let A = at(f, x9)"),  # no such ask
    ("  let A = at(f, x1)", "  let A = at(h, x1)"),  # no such function
    ("  let g = deriv(f)", "  let g = deriv(h)"),
    ("  ask x1   = root(g, 1)", "  ask x1   = root(h, 1)"),
    ("  ask dom  = interval(span)", "  ask dom  = interval(nope)"),
    ("  prove e1 = localmax(f, A)", "  prove e1 = localmax(f, Z)"),  # no such point
    ("  prove s1 = pos(g, i1)", "  prove s1 = pos(g, i9)"),
    ("  ask t3   = val(lo^3)", "  ask t3   = val(lo^3 + f)"),  # a function is not a number
    ("  ask t3   = val(lo^3)", "  ask t3   = val(lo^3 + fmax)"),  # fmax is asked two lines further down
    ("  func f(x) = x^3 - 3*x + 1", "  func f(x) = x^3 - 3*x + a"),  # only x, pi and e in a function body
    ("  ask gx   = expr(g)", "  ask fx   = expr(g)"),  # defined twice
    ("  ask gx   = expr(g)", "  ask g    = expr(g)"),  # clashes with the function g
    ("  prove s2 = neg(g, i2)", "  prove x1 = neg(g, i2)"),  # clashes with the ask x1
    ("  let B = at(f, x2)", "  let A = at(f, x2)"),  # point defined twice
    ("  check fmin == -1", "  check fmin == -1*zz"),
    ("  check fmin == -1", "  check nope == -1"),
])
def test_plot2d_defined_before_used(old, new, source, kernel, anchors, mutate):
    src, line = mutate(source("p03"), old, new)
    assert (line, 1) in found(src, kernel, anchors, "p03")


def test_plot2d_statements_count_from_their_line(source, kernel, anchors):
    """Source order: ``lo`` / ``hi`` / ``span`` exist after the span line, an ask after its own line."""
    src = source("p03")
    moved = src.replace("  span [-2, 2]\n", "").replace("  ask yc   = value(f, lo)\n", "  ask yc   = value(f, lo)\n  span [-2, 2]\n")
    assert moved != src
    errs = found(moved, kernel, anchors, "p03")
    assert (22, 1) in errs and (26, 1) in errs  # let C = at(f, lo) and ask yc = value(f, lo) come before the span now
    assert not any(line >= 28 for line, _ in errs)  # everything after it is fine
    late = src.replace("  ask x1   = root(g, 1)\n", "").replace("  let B = at(f, x2)\n", "  let B = at(f, x2)\n  ask x1   = root(g, 1)\n")
    assert (20, 1) in found(late, kernel, anchors, "p03")  # let A = at(f, x1) is now above the ask


def test_kernel_is_not_called_for_a_broken_fig_block(source, kernel, anchors, mutate):
    stub = kernel("p03")
    src, line = mutate(source("p03"), "  let A = at(f, x1)", "  let A = at(f, x9)")
    diags = lint(src, stub, anchors("p03"))
    assert stub.scenes == [] and [(d.line, d.rule) for d in diags] == [(line, 1)]  # and no cascade of "unknown figure"


@pytest.mark.parametrize("old, new", [
    ("  ask kox    = ox(K, KMnO4)", "  ask kox    = ox(Na, KMnO4)"),  # element not in the equation
    ("  ask kox    = ox(K, KMnO4)", "  ask kox    = ox(K, NaCl)"),  # species not in the equation
    ("  ask gmn    = gain(Mn)", "  ask gmn    = gain(Fe)"),
    ("  ask lcl2   = loss(Cl, Cl2)", "  ask lcl2   = loss(Cl, Br2)"),
    ("  ask nKCl   = coef(KCl)", "  ask nKCl   = coef(KBr)"),
    ("  ask kl     = atoms(K, left)", "  ask kl     = atoms(K, middle)"),
    ("  ask m      = lcm(gmn, lcl2)", "  ask m      = lcm(gmn, nKCl)"),  # nKCl comes later
    ("  ask acid   = val(nHCl - clox)", "  ask acid   = val(nHCl - Cl2)"),  # a species is not a number
    ("  prove r1 = reduced(Mn)", "  prove r1 = reduced(Fe)"),
    ("  prove r3 = oxidant(KMnO4)", "  prove r3 = oxidant(K2MnO4)"),
    ("  prove r2 = oxidized(Cl)", "  prove kox = oxidized(Cl)"),  # clashes with the ask kox
    ("  check ne == 10", "  check full2 == 10"),
])
def test_chem_defined_before_used(old, new, source, kernel, anchors, mutate):
    src, line = mutate(source("p04"), old, new)
    assert (line, 1) in found(src, kernel, anchors, "p04")


def test_chem_ids_follow_the_formula(kernel):
    """Asks refer to species by id (brackets dropped, charge spelled out), elements by symbol."""
    src = ("lesson x t\nfig R chem\n  rxn MnO4^- + H^+ + Fe^2+ -> Mn^2+ + Fe^3+ + H2O\n"
           "  ask a = ox(Mn, MnO4_m)\n  ask b = coef(Fe_3p)\n  ask c = atoms(O, left)\n  check a == b + c\n" + TAIL)
    errs = [(d.line, d.rule) for d in lint(src, kernel("p04"))]
    assert not any(rule == 1 and line in (4, 5, 6, 7) for line, rule in errs), errs


# ---------------------------------------------------------------- rule 2 and rule 6


def test_rule2_covers_func_span_and_rxn(source, kernel, anchors, mutate):
    src, line = mutate(source("p03"), "  span [-2, 2]", "  span [-2, 7]")
    assert found(src, kernel, anchors, "p03") == [(line, 2)]
    src, line = mutate(source("p03"), "  func f(x) = x^3 - 3*x + 1", "  func f(x) = x^3 - 3*x + 1.5")
    assert found(src, kernel, anchors, "p03") == [(line, 2)]  # compared as whole numbers: 1 and 5 would both be fine
    src, line = mutate(source("p04"), "-> KCl + MnCl2 + Cl2 ^ + H2O", "-> KCl + MnCl2 + Cl2 ^ + H2O + MnO4^3-")
    assert found(src, kernel, anchors, "p04") == [(line, 2)]  # 4 is in the problem, the charge 3 is not


def test_rule2_leaves_asks_and_indices_alone(source, kernel, anchors, mutate):
    """Numbers on ask / prove / check lines and the index of ``root(g, 1)`` are not checked."""
    src, _ = mutate(source("p03"), "  ask t1   = val(-3*lo)", "  ask t1   = val(-97*lo)")
    assert found(src, kernel, anchors, "p03") == []
    src, _ = mutate(source("p04"), "  check ne == 10", "  check ne == 5*2")
    assert found(src, kernel, anchors, "p04") == []


def test_rule2_without_any_text_falls_back_to_the_model_layer(source, kernel):
    """No anchors, no problem text: the numbers of func / span / rxn lines are the whitelist."""
    for pid, old, new, ok in [("p03", "> 研究单调性", "> 在 [-2,2] 上取 3 个点，研究单调性", "> 取 5 个点，研究单调性"),
                              ("p04", "> 这是氧化还原反应", "> 氧有 4 个，这是氧化还原反应", "> 氧有 8 个，这是氧化还原反应")]:
        src = source(pid)
        assert [d for d in lint(src.replace(old, new), kernel(pid)) if d.severity == "error"] == []
        errs = [d for d in lint(src.replace(old, ok), kernel(pid)) if d.severity == "error"]
        assert [d.rule for d in errs] == [2]


MINI = ("lesson m t\nfig G plot2d\n  func f(x) = x^3 - 3*x + 1\n  let g = deriv(f)\n  ask x1 = root(g, 1)\n{extra}"
        "stanza b1 t\n> 先画@1坐标轴。\n@1 show G.axes\nqa _fallback\n> 兜底\n")


@pytest.mark.parametrize("extra, clean", [
    ("", False),  # x1 is asked and never used
    ("  let A = at(f, x1)\n", True),  # a point built on it
    ("  span [x1, 2]\n", True),  # the span
    ("  ask y = value(f, x1)\n  check y == 3\n", True),  # another ask that is itself checked
    ("  prove p = eq(x1, x1)\n", True),
])
def test_rule6_counts_lets_and_span(extra, clean, kernel):
    errs = [(d.line, d.rule) for d in lint(MINI.format(extra=extra), kernel("p03")) if d.severity == "error"]
    assert errs == ([] if clean else [(5, 6)])


def test_species_and_element_facts_are_not_asks(source, kernel, anchors):
    """``{=R.KMnO4}`` / ``{=R.Mn}`` need no ask and rule 6 never asks for them to be used."""
    out = compile_detailed(source("p04"), kernel("p04"), anchors("p04"))
    assert out.diags == []
    u = out.lesson.stanzas[0].utts[0]
    assert u.say == "先看题目。高锰酸钾和浓盐酸反应，生成氯化钾、氯化锰、氯气和水。"
    b3 = out.lesson.stanzas[2].utts[0]
    assert b3.ops[0].runs[0] == Run(t="math", s="\\ce{Mn}") and "\\ce{" not in b3.say


# ---------------------------------------------------------------- entities


def ents_of(src: str, old: str, new: str, stub, anchors, uid: str):
    assert src.count(old) == 1, old
    lesson = compile(src.replace(old, new), stub, anchors)
    return next(u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts if u.id == uid).ops


def test_plot2d_entities(source, kernel, anchors):
    ops = ents_of(source("p03"), "@1 show G.axes\n",
                  "@1 show G.axes G.f G.g G.A G.span G.arc( f , 2 ) G.zone(g,1) G.drop(A) G.tan(B) G.level(C)\n"
                  "@1 pulse G.arc(f,03)\n", kernel("p03"), anchors("p03"), "b4.u1")
    assert ops[0].k == "fig.show" and ops[0].ents == [
        "axes", "f", "g", "A", "span", "arc(f,2)", "zone(g,1)", "drop(A)", "tan(B)", "level(C)"]  # no blanks
    assert ops[1].k == "fig.pulse" and ops[1].ents == ["arc(f,3)"]


@pytest.mark.parametrize("ent", [
    "G.h", "G.E", "G.fx", "G.s1", "G.trend", "G.body", "G.AB", "G.arc(h,1)", "G.zone(f,0)", "G.arc(f,4)",
    "G.arc(g,3)", "G.arc(f,1.5)", "G.arc(f)", "G.arc(f,1,2)", "G.tan(Q)", "G.drop(f)", "G.level(A,B)",
    "G.face(A,B,C)", "G.ang(A,B,C)", "G.coef(f)", "G.x.y",
])
def test_plot2d_non_entities(ent, source, kernel, anchors, mutate):
    src, line = mutate(source("p03"), "@1 show G.axes", f"@1 show {ent}")
    assert found(src, kernel, anchors, "p03") == [(line, 1)]


def test_plot2d_entities_depend_on_the_kernel_figure(source, kernel, anchors):
    def strip(data):
        data["fig"]["span"] = None
        data["fig"]["pts"]["A"]["slope"] = None

    src = source("p03")
    errs = [(d.line, d.rule, d.msg) for d in lint(src, kernel("p03", strip), anchors("p03"))]
    # every line that shows the tangent or the span: one in the lesson, more in the answers that draw the span themselves
    want = {no for no, ln in enumerate(src.splitlines(), 1) if " show " in ln and ("G.tan(A)" in ln or "G.span" in ln)}
    assert {line_of(src, "G.tan(A)"), line_of(src, "@1 show G.span")} <= want
    assert {(line, rule) for line, rule, _ in errs} == {(no, 1) for no in want}
    assert any("span" in msg for _, _, msg in errs) and any("切线" in msg for _, _, msg in errs)


def test_chem_entities(source, kernel, anchors):
    ops = ents_of(source("p04"), "@1 show R.eqn\n",
                  "@1 show R.eqn R.KMnO4 R.coef( Cl2 ) R.coefs R.eqsign R.ox(Cl) R.ox( Mn , MnCl2 ) R.bridge(Cl) R.wire\n",
                  kernel("p04"), anchors("p04"), "b2.u1")
    assert ops[0].ents == ["eqn", "KMnO4", "coef(Cl2)", "coefs", "eqsign", "ox(Cl)", "ox(Mn,MnCl2)", "bridge(Cl)", "wire"]


@pytest.mark.parametrize("ent", [
    "R.Mn", "R.NaCl", "R.nKCl", "R.r1", "R.axes", "R.coef(NaCl)", "R.coef(Mn)", "R.coef(KCl,HCl)", "R.ox(Na)",
    "R.ox(K,Cl2)", "R.ox(Mn,NaCl)", "R.ox(KMnO4)", "R.bridge(K)", "R.bridge(KMnO4)", "R.bridge(Mn,Cl)", "R.wire(Mn)",
    "R.arc(f,1)", "R.face(K,Mn,O)",
])
def test_chem_non_entities(ent, source, kernel, anchors, mutate):
    src, line = mutate(source("p04"), "@1 show R.eqn", f"@1 show {ent}")
    assert found(src, kernel, anchors, "p04") == [(line, 1)]


def test_no_wire_without_a_single_line_bridge(source, kernel, anchors):
    def strip(data):
        data["fig"]["bridges"] = [b for b in data["fig"]["bridges"] if b["id"] != "wire"]

    src = source("p04")
    errs = [(d.line, d.rule) for d in lint(src, kernel("p04", strip), anchors("p04"))]
    assert errs == [(line_of(src, "show R.wire"), 1)]  # qa q7


# ---------------------------------------------------------------- verbs per kind


def test_meas_labels_a_point_of_a_graph(source, kernel, anchors, mutate):
    stub = kernel("p03")
    ops = ents_of(source("p03"), "@1 show G.level(A)\n", "@1 meas G.A G.D = y={=G.fmax}\n", stub, anchors("p03"), "b5.u5")
    assert ops[1].model_dump(include={"k", "fig", "ents", "tex"}) == {"k": "fig.meas", "fig": "G", "ents": ["A", "D"], "tex": "y=3"}
    for bad, rules in [("@1 meas G.f = {=G.fmax}", [1]), ("@1 meas G.drop(A) = {=G.fmax}", [1]),
                       ("@1 meas G.A = 7", [1, 2]),  # by hand (bound to nothing), and not a number of the problem
                       ("@1 meas G.A = 最大", [1, 5]),
                       # FIX3 §5: the value is a coordinate of that point (A = (−1, 3), B = (1, −1))
                       ("@1 meas G.B = y={=G.fmax}", [1]), ("@1 meas G.A G.B = y={=G.fmax}", [1]),
                       ("@1 meas G.A = {=G.dom}", [1])]:  # an interval is nobody's coordinate
        src, line = mutate(source("p03"), "@1 show G.level(A)", bad)
        assert sorted(found(src, kernel, anchors, "p03")) == [(line, r) for r in rules], bad
    for good in ("@1 meas G.A = x={=G.x1}", "@1 meas G.A = ({=G.x1}, {=G.ya})", "@1 meas G.B = y={=G.fmin}"):
        src, line = mutate(source("p03"), "@1 show G.level(A)", good)
        assert found(src, kernel, anchors, "p03") == [], good


def test_meas_on_an_equation_is_refused_once(source, kernel, anchors, mutate):
    """``rule=None``, and the slot inside still counts as a use (no rule 6 error on top)."""
    src, line = mutate(source("p04"), "@2 jot conclusion := 转移电子数：${=R.ne}$", "@2 meas R.Cl2 = MEAS")
    src = src.replace("{=R.ne}", "若干").replace("MEAS", "{=R.ne}").replace("  check ne == 10", "#")
    assert src.count("R.ne") == 1 and src.count("check") == 0  # the meas is the only use of the ask left
    assert found(src, kernel, anchors, "p04") == [(line, None)]


@pytest.mark.parametrize("pid, old, action", [
    ("p03", "@1 show G.axes", "@1 view G yaw=20"),
    ("p03", "@1 show G.axes", "@1 view G pitch=10 spin=5"),
    ("p03", "@1 show G.axes", "@1 mark G.rt(A,B,C)"),
    ("p03", "@1 show G.axes", "@1 mark G.eq(AB,CD)"),
    ("p03", "@1 show G.axes", "@1 mark G.A"),
    ("p04", "@1 show R.eqn", "@1 view R spin=20"),
    ("p04", "@1 show R.eqn", "@1 mark R.par(AB,CD)"),
    ("p04", "@1 show R.eqn", "@1 grid R.trend row=x"),
    ("p03", "@1 show G.axes", "@1 grid D1.trend"),
    ("p03", "@1 show G.axes", "@1 grid G.trend rows=x"),
])
def test_verbs_a_kind_does_not_have(pid, old, action, source, kernel, anchors, mutate):
    stub = kernel(pid)
    src, line = mutate(source(pid), old, action)
    assert [(d.line, d.rule) for d in lint(src, stub, anchors(pid))] == [(line, None)]
    assert stub.asked == []  # refused before the kernel is asked about any relation


def test_material_actions_do_not_depend_on_the_figure_kind(source, kernel, anchors):
    for pid, n in (("p03", 5), ("p04", 4)):
        lesson = compile(source(pid), kernel(pid), anchors(pid))
        ops = [op for u in lesson.stanzas[0].utts for op in u.ops]
        assert [op.k for op in ops].count("mat.mark") + [op.k for op in ops].count("mat.view") == n


def test_grid_on_a_solid(source, kernel, anchors, mutate):
    src, line = mutate(source("p01"), "@1 show F.body", "@1 grid F.trend row=x")
    assert found(src, kernel, anchors, "p01") == [(line, None)]


@pytest.mark.parametrize("opts, rule", [
    ("to=3", 1), ("col=3 to=2", 1), ("col=0", 1), ("col=6", 1), ("col=2 to=6", 1), ("col=1.5", 1), ("col=-1", 1),
    ("col=d", 1), ("row=2", 1), ("row=y", 1), ("row=x.d", 1),
])
def test_grid_selection_errors(opts, rule, source, kernel, anchors, mutate):
    src, line = mutate(source("p03"), "@1 grid G.trend row=x", f"@1 grid G.trend {opts}")
    assert found(src, kernel, anchors, "p03") == [(line, rule)]


def test_grid_reference_errors(source, kernel, anchors, mutate):
    for ref in ("G", "G.table", "G.trend.x", "G.trend(x)", "H.trend"):
        src, line = mutate(source("p03"), "@1 grid G.trend row=x", f"@1 grid {ref}")
        assert found(src, kernel, anchors, "p03") == [(line, 1)], ref
    for bad in ("@1 grid", "@1 grid G.trend row", "@1 grid G.trend row=x row=d", "@1 grid G.trend, row=x"):
        src, line = mutate(source("p03"), "@1 grid G.trend row=x", bad)
        with pytest.raises(ScriptError) as e:
            parse(src)
        assert e.value.lines == [line], bad


def test_grid_in_a_qa_branch(source, kernel, anchors):
    src = source("p03").replace("@1 pulse G.zone(f,1) G.zone(f,2) G.zone(f,3)\n", "@1 grid G.trend row=d col=1 to=5\n")
    lesson = compile(src, kernel("p03"), anchors("p03"))
    op = next(q for q in lesson.qas if q.id == "q7").utts[1].ops[0]
    assert (op.k, op.table, op.cells) == ("fig.grid", "trend", [(1, c) for c in range(6)])


def test_proof_slots_need_a_proved_statement(source, kernel, anchors):
    def refute(data):
        data["proofs"]["s2"]["status"] = "refuted"
        data["proofs"]["e1"]["status"] = "unknown"

    src, stub = source("p03"), kernel("p03", refute)
    errs = [(d.line, d.rule) for d in lint(src, stub, anchors("p03"))]
    assert errs == [(line_of(src, "{?G.s2}"), 3), (line_of(src, "{?G.e1}"), 3)] and stub.asked == []


def test_failed_check_is_an_error_or_a_warning(source, kernel, anchors):
    def off(data):
        data["checks"]["ne"].update(got="12", ok=False)

    with pytest.raises(ScriptError) as e:
        compile(source("p04"), kernel("p04", off), anchors("p04"))
    assert [(d.line, d.rule) for d in e.value.diags] == [(line_of(source("p04"), "check ne == 10"), 6)]
    lesson = compile(source("p04"), kernel("p04", off), anchors("p04"), strict_checks=False)
    assert len(lesson.warnings) == 1 and "check ne" in lesson.warnings[0]


# ---------------------------------------------------------------- the kernel boundary


class KindKernel:
    """Replays a golden result per figure kind (a lesson with several figures)."""

    def __init__(self, load, **by_kind: str):
        self.results = {kind: KernelResult.model_validate(load(f"{pid}.kernel.json")) for kind, pid in by_kind.items()}
        self.scenes, self.asked = [], []

    def evaluate(self, scene):
        self.scenes.append(scene)
        return self.results[scene.kind]

    def holds(self, scene, rel):
        self.asked.append((scene.kind, rel.fn))
        return True


def test_one_lesson_three_kinds(source, golden):
    """Several fig blocks of different kinds in one script: each goes to the kernel as its own
    scene, the entity tables and verbs are picked per figure."""
    def block(pid: str) -> str:  # the fig block of a fixture without its asks (nothing here uses them)
        lines = source(pid).splitlines()
        a = next(i for i, ln in enumerate(lines) if ln.startswith("fig "))
        b = next(i for i, ln in enumerate(lines) if ln.startswith("stanza "))
        return "\n".join(ln for ln in lines[a:b] if ln.strip() and not ln.startswith("  ask") and not ln.startswith("  check")) + "\n"

    plot = "fig G plot2d\n  func f(x) = x^3 - 3*x + 1\n  let g = deriv(f)\n  let A = at(f, 1)\n"
    src = ("lesson mix 三种图\n" + block("p01") + plot + block("p04")
           + "stanza b1 一起看\n> 先看@1立体图，@2再看函数图像，@3最后看方程式。\n"
             "@1 show F.body\n@1 mark F.rt(B,A,D)\n@2 show G.f G.A\n@2 grid G.trend row=x\n@3 show R.eqn R.ox(Mn)\n@3 view F spin=20\n"
             "qa _fallback\n> 兜底\n")
    stub = KindKernel(golden, solid3d="p01", plot2d="p03", chem="p04")
    assert isinstance(stub, KernelPort)
    out = compile_detailed(src, stub)
    assert [s.kind for s in stub.scenes] == ["solid3d", "plot2d", "chem"]
    assert {name: fig.kind for name, fig in out.lesson.figs.items()} == {"F": "solid3d", "G": "plot2d", "R": "chem"}
    assert [(op.k, op.fig) for op in out.lesson.stanzas[0].utts[0].ops] == [
        ("fig.show", "F"), ("fig.mark", "F"), ("fig.show", "G"), ("fig.grid", "G"), ("fig.show", "R"), ("fig.view", "F")]
    assert stub.asked == [("solid3d", "perp")]  # only the solid's relation mark is confirmed
    # the same entity name means different things on different figures
    bad = src.replace("@2 show G.f G.A", "@2 show G.body").replace("@3 show R.eqn R.ox(Mn)", "@3 show R.A F.eqn")
    assert [(d.line, d.rule) for d in lint(bad, KindKernel(golden, solid3d="p01", plot2d="p03", chem="p04"))] == [
        (bad.splitlines().index("@2 show G.body") + 1, 1), (bad.splitlines().index("@3 show R.A F.eqn") + 1, None)]


def test_kernel_answering_with_another_kind(source, kernel, anchors):
    diags = lint(source("p03"), kernel("p04"), anchors("p03"))
    assert [(d.line, d.rule) for d in diags] == [(7, None)]  # the fig line; the lesson's references do not cascade


def test_kernel_errors_keep_their_line(source, anchors):
    class Refusing:
        def evaluate(self, scene):
            e = ValueError("g 没有第 3 个零点")
            e.line = 15
            raise e

        def holds(self, scene, rel):
            return None

    diags = lint(source("p03"), Refusing(), anchors("p03"))
    assert [(d.line, d.rule) for d in diags] == [(15, None)] and "没有第 3 个零点" in diags[0].msg

    class Unfinished:
        def evaluate(self, scene):
            raise NotImplementedError("scaffold")

        holds = Refusing.holds

    assert [(d.line, d.rule) for d in lint(source("p04"), Unfinished(), anchors("p04"))] == [(7, None)]


def test_solid3d_references_with_numbers_are_still_refused(source, kernel, anchors, mutate):
    """``ref_args`` now accepts numbers (``arc(f,1)``); on a solid they are not point names."""
    src, line = mutate(source("p01"), "@1 show F.body", "@1 show F.face(P,1,C)")
    assert found(src, kernel, anchors, "p01") == [(line, 1)]


# ---------------------------------------------------------------- bake


def test_bake_bounds_for_v02():
    assert BOUNDS["fig.grid"] == (400, 1200) and SLOW_SHOW == (700, 1600)
    slow = ["f", "g1", "arc(f,1)", "arc(g,2)", "eqn", "bridge(Mn)", "bridge(Cl)", "wire"]
    fast = ["axes", "A", "A1", "span", "zone(f,1)", "drop(A)", "tan(A)", "level(A)", "KMnO4", "coef(KCl)", "coefs",
            "eqsign", "ox(Mn)", "ox(Mn,KMnO4)", "body", "PC", "face(P,A,C)", "ang(A,B,C)"]
    assert all(SLOW_ENT.fullmatch(e) for e in slow) and not any(SLOW_ENT.fullmatch(e) for e in fast)


def utt(ops: list[dict], say: str = "这一句话足够长，长到每个动作都能用满它的时间上限，后面还有很多很多很多很多字。") -> Utt:
    base = {"at": 0, "t": 0, "dur": 0}
    return Utt.model_validate({"id": "b1.u1", "say": say, "audio": None, "dur": 0, "timing": "interp", "times": [],
                               "ops": [{"id": f"b1.u1.{i}", **base, **op} for i, op in enumerate(ops, 1)]})


def test_slow_entities_get_more_time():
    long = bake_utt(utt([{"k": "fig.show", "fig": "G", "ents": ["A"]}, {"k": "fig.show", "fig": "G", "ents": ["A", "arc(f,1)"]},
                         {"k": "fig.grid", "fig": "G", "table": "trend", "cells": [[0, 0]]},
                         {"k": "fig.pulse", "fig": "G", "ents": ["f"]}]))
    # v0.6 (§5.2): pen ops cost by REVEAL_COST: a point is the 400 ms shape floor, an arc is measured longer, a grid
    # cell is its text (floor 400); one pen: each starts 80 ms after the previous ends. The pulse keeps BOUNDS.
    assert [op.dur for op in long.ops] == [400, 576, 400, BOUNDS["fig.pulse"][1]]
    assert [op.t for op in long.ops] == [0, 480, 480 + 576 + 80, 0]
    short = bake_utt(utt([{"k": "fig.show", "fig": "R", "ents": ["coefs"]}, {"k": "fig.show", "fig": "R", "ents": ["eqn"]},
                          {"k": "fig.grid", "fig": "G", "table": "trend", "cells": [[0, 0]]}], say="嗯"))
    assert [op.dur for op in short.ops] == [400, 400, 400]  # the floors: a short sentence never squeezes a shape below


def test_ce_draws_nothing_itself():
    assert glyphs([Run(t="math", s="\\ce{KMnO4}")]) == 5
    assert glyphs([Run(t="math", s="\\ce{2KMnO4 + 16HCl = 2KCl}")]) == 6 + 1 + 5 + 1 + 4  # blanks do not count


def test_baked_goldens_use_the_new_bounds(source, kernel, anchors):
    lesson = bake(compile(source("p03"), kernel("p03"), anchors("p03")))
    ops = {op.id: op for sec in lesson.stanzas for u in sec.utts for op in u.ops}
    # v0.6 (§5.2): shapes by stroke length measured on the figure, grids by the text of their cells
    assert ops["b4.u2.1"].ents == ["arc(f,1)"] and ops["b4.u2.1"].dur >= SHAPE_MS
    assert all(SHAPE_MS <= op.dur <= ITEM_CAP_MS for op in ops.values() if op.k == "fig.grid")


# ---------------------------------------------------------------- with the real kernels


@pytest.fixture
def real():
    """The real kernel (plot2d → kernel.func, chem → kernel.chem)."""
    import kernel

    return kernel.Kernel()


def test_real_kernels_accept_the_fixture_scenes(real, source, anchors):
    for pid in ("p03", "p04"):
        assert lint(source(pid), real, anchors(pid)) == []


@pytest.mark.parametrize("pid, old, new", [
    ("p03", "  ask x2   = root(g, 2)", "  ask x2   = root(g, 3)"),  # g has two real zeros
    ("p03", "  ask xmin = argmin(f, span)", "  ask xmin = argmin(f, i1)"),  # no minimum on an unbounded open interval
    ("p03", "  ask fx   = expr(f)", "  ask fx   = expr(f, 1)"),  # the number of arguments is the kernel's to check
    ("p04", "  ask mn2    = ox(Mn, MnCl2)", "  ask mn2    = ox(Mn, KCl)"),  # manganese is in the equation, not in KCl
    ("p04", "  ask gmn    = gain(Mn)", "  ask gmn    = gain(K)"),  # potassium does not change
    ("p04", "  ask kl     = atoms(K, left)", "  ask kl     = atoms(K)"),
])
def test_what_the_compiler_leaves_to_the_kernel(pid, old, new, real, source, anchors, mutate):
    """Meaning and arity pass rule 1 and come back as one diagnostic on the statement's own line."""
    src, line = mutate(source(pid), old, new)
    assert [(d.line, d.rule) for d in lint(src, real, anchors(pid))] == [(line, None)]


def test_real_kernel_check_mismatch(real, source, anchors, mutate):
    src, line = mutate(source("p03"), "  check fmax == 3", "  check fmax == 2")
    assert [(d.line, d.rule) for d in lint(src, real, anchors("p03"))] == [(line, 6)]
    lesson = compile(src, real, anchors("p03"), strict_checks=False)
    assert any("check fmax" in w for w in lesson.warnings)
    assert "最大值是三" in next(u.say for u in lesson.stanzas[4].utts if u.id == "b5.u5")  # the kernel's value wins


def test_ion_ids_reach_the_real_kernel(real):
    """The ids the compiler derives from the ``rxn`` line are the ids the kernel answers with."""
    src = ("lesson ion 离子方程式\nfig R chem\n  rxn MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O\n"
           "  ask n = coef(Fe_2p)\n  ask o = ox(Mn, MnO4_m)\n"
           "stanza b1 配平\n> @1先写骨架。@2亚铁离子配{=R.n}，锰是{=R.o}。\n"
           "@1 show R.eqn R.MnO4_m R.H_p\n@2 show R.coef(Fe_2p) R.ox(Mn,MnO4_m) R.bridge(Fe) R.bridge(Mn)\n"
           "qa _fallback\n> 兜底\n")
    lesson = compile(src, real)
    assert [t.id for t in lesson.figs["R"].terms] == ["MnO4_m", "Fe_2p", "H_p", "Mn_2p", "Fe_3p", "H2O"]
    assert lesson.stanzas[0].utts[0].say == "先写骨架。亚铁离子配五，锰是正七价。"
    assert [op.ents for op in lesson.stanzas[0].utts[0].ops] == [
        ["eqn", "MnO4_m", "H_p"], ["coef(Fe_2p)", "ox(Mn,MnO4_m)", "bridge(Fe)", "bridge(Mn)"]]


def test_another_function_through_the_real_kernel(real):
    """A lesson that is not one of the fixtures: quadratic, half-open span, two pieces."""
    src = ("lesson quad 二次函数\nfig G plot2d\n  func f(x) = x^2 - 2*x\n  let g = deriv(f)\n  span [0, 3)\n"
           "  ask x0 = root(g, 1)\n  let V = at(f, x0)\n  ask low = value(f, x0)\n  ask dn = decr(f)\n  prove fall = falling(f, dn)\n"
           "stanza b1 看图\n> @1先画图，最低点 V 的纵坐标是{=G.low}，{?G.fall}。\n"
           "@1 show G.axes G.f G.V G.span G.arc(f,2) G.zone(f,1) G.tan(V)\n@1 grid G.trend col=2\n@1 meas G.V = {=G.low}\n"
           "qa _fallback\n> 兜底\n")
    out = compile_detailed(src, real)
    assert out.diags == [] and out.lesson.figs["G"].span.closed == (True, False)
    assert out.lesson.stanzas[0].utts[0].say == "先画图，最低点 V 的纵坐标是负一，f(x) 在区间负无穷到一上单调递减。"
    show, grid, meas = out.lesson.stanzas[0].utts[0].ops
    assert grid.cells == [(0, 0), (0, 2), (1, 0), (1, 2), (2, 0), (2, 2)] and meas.tex == "-1"
    for bad in ("G.arc(f,3)", "G.zone(g,2)"):  # f has two pieces, its derivative one
        errs = lint(src.replace("G.arc(f,2)", bad), real)
        assert [(d.line, d.rule) for d in errs] == [(13, 1)], bad
