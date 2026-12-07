"""Regressions for the compiler defects of the independent v0.2 review:

* 5: rule 2 was not applied to ``eq`` lines, and numbers written as Chinese numerals in the
  narration were not looked at;
* 8: a bridge the kernel cannot place (the atoms that change sit in several species) has to be a
  compile error on the ``show`` line;
* 14 (third item): ``$x_1=${=G.x1}`` came out as two math runs, so the ``=`` was spaced on
  one side only.

Expected values are written by hand from the scripts and the problem texts."""

from __future__ import annotations

import pytest

from boardscript import compile, compile_detailed, lint
from boardscript.compiler import spoken_numbers, zh_number

# ---------------------------------------------------------------- 5: rule 2 on eq lines


@pytest.mark.parametrize("pid, old, new, bad", [
    # the review's mutation: a wrong derivative written out by hand (the problem text of p03 has 1, 2, 3)
    ("p03", "@2 eq := ={=G.gx}", "@2 eq := =3x^2-5", ["5"]),
    # a hand-balanced equation with a wrong coefficient, the asks still used elsewhere (p04 has 2 and 4)
    ("p04", "@1 eq := {=R.full}", r"@1 eq := \ce{2KMnO4 + 14HCl = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O}", ["14", "5", "8"]),
    # what p02 used to do: 6 is computed (A1M = √6), the problem only says 2
    ("p02", r"=\dfrac{{=F.aa1}}{{=F.a1m}}", r"=\dfrac{2}{\sqrt{6}}", ["6"]),
    ("p01", "@2 eq := ={=F.cosphi}", r"@2 eq := =-\dfrac{1}{2}=\cos 120^\circ", ["120"]),  # 1 is free, 2 is given
])
def test_eq_numbers_outside_slots_must_be_given(pid, old, new, bad, source, kernel, anchors, mutate):
    src, line = mutate(source(pid), old, new)
    diags = [d for d in lint(src, kernel(pid), anchors(pid)) if d.rule == 2]
    assert [(d.line, d.severity) for d in diags] == [(line, "error")] * len(bad)
    assert [d.msg.split()[2] for d in diags] == bad  # "eq 里的数字 <n> 没有出现在题目原文里…"
    assert all("槽位" in d.msg for d in diags)


@pytest.mark.parametrize("pid, old, new", [
    ("p03", "@1 eq := f'(x)=0", "@1 eq := f'(x)=0"),  # as shipped: 0 is the structure of the equation
    ("p03", "@1 eq := f'(x)=0", "@1 eq := f'(x_1)=f'(x_{2})=0\\cdot 1"),  # the index of a name is a name; 1 is free
    ("p03", "@1 eq := f'(x)=0", "@1 eq := f'(x)=3x^2-3"),  # 3 and 2 are in the problem text: rule 2 as ever
    ("p02", r"=\dfrac{{=F.aa1}}{{=F.a1m}}", r"=\dfrac{AA_1}{A_{1}M}=\dfrac{2}{{=F.a1m}}"),  # point names; 2 is given
])
def test_what_an_eq_line_may_still_write(pid, old, new, source, kernel, anchors, mutate):
    src, _ = mutate(source(pid), old, new)
    assert lint(src, kernel(pid), anchors(pid)) == []


def test_p02_writes_its_fraction_with_slots(source, kernel, anchors, golden):
    """The fraction 2/√6 is now ``AA1`` over ``A1M`` from the kernel; the compiled line is the
    same as before (AA1 = 2, A1M = √6: Pythagoras on legs 2 and √2)."""
    assert r"\dfrac{2}{\sqrt{6}}" not in source("p02")
    lesson = compile(source("p02"), kernel("p02"), anchors("p02"))
    op = lesson.stanzas[3].utts[1].ops[0]
    assert (op.id, op.tex) == ("b4.u2.1", r"\sin\angle A_1MA=\dfrac{AA_1}{A_1M}=\dfrac{2}{\sqrt{6}}")
    assert golden("p02.lesson.json")["stanzas"][3]["utts"][1]["ops"][0]["tex"] == op.tex


# ---------------------------------------------------------------- 5: Chinese numerals in the narration


@pytest.mark.parametrize("text, value", [
    ("二", "2"), ("两", "2"), ("十", "10"), ("十六", "16"), ("二十", "20"), ("一百二十", "120"), ("一百零二", "102"),
    ("一千零五", "1005"), ("两千", "2000"), ("三万五千", "35000"), ("零", "0"), ("一点五", "1.5"), ("二零二五", "2025"),
    ("三四", None), ("十三四", None),  # "three or four": not one number
])
def test_reading_a_numeral(text, value):
    assert zh_number(text) == value


@pytest.mark.parametrize("text, found", [
    ("最大值是五", ["5"]), ("高锰酸钾配三", ["3"]), ("一共转移十二个电子", ["1", "12"]), ("每个锰原子得到五个电子", ["5"]),
    ("余弦的绝对值是二分之一", ["2", "1"]), ("是 OE 的两倍", ["2"]), ("正七价", ["7"]), ("一百二十度", ["120"]),
    # words, ordinals and small counts of things are not values
    ("第二问求二面角 B-PC-D", []), ("这是一个三次函数", []), ("在直角三角形 A1AM 里", []), ("先把四棱锥画出来", []),
    ("比较这四个值", []), ("分成三段", []), ("检查三样", []), ("二氧化锰和四氧化三铁", []), ("五水合硫酸铜", []),
    ("等于三根号二", ["3", "2"]), ("百分之二十", ["20"]), ("十分之三", ["10", "3"]), ("十分重要", []), ("两根之和", []),
])
def test_which_numerals_count_as_values(text, found):
    assert [v for _, v in spoken_numbers(text)] == found


@pytest.mark.parametrize("pid, old, new, word", [
    ("p03", "最大值@1是{=G.fmax}，在", "最大值@1是五，在", "五"),  # the kernel says 3; no fact of p03 holds a 5
    ("p04", "所以{=R.KMnO4}配@1{=R.nKMnO4}，", "所以高锰酸钾配@1三，", "三"),  # coefficients are 2 16 2 2 5 8
    ("p04", "一共得到{=R.ne}个电子", "一共得到十二个电子", "十二"),  # 10 electrons
    ("p01", "@1的大小是{=F.phi:deg}。", "@1的大小是一百五十度。", "一百五十"),  # 120°
    ("p02", "所以 @5A1M 等于@6{=F.a1m}。", "所以 @5A1M 等于@6根号七。", "七"),  # √6
])
def test_a_spoken_number_no_fact_holds_is_a_warning(pid, old, new, word, source, kernel, anchors, mutate):
    src, line = mutate(source(pid), old, new)
    diags = lint(src, kernel(pid), anchors(pid))
    hits = [d for d in diags if d.rule == 2]
    assert [(d.line, d.severity) for d in hits] == [(line, "warning")] and f"「{word}」" in hits[0].msg
    assert all(d.severity == "warning" or d.rule == 6 for d in diags)  # an ask may be left unused by the edit
    if not [d for d in diags if d.severity == "error"]:  # it still compiles; the finding is in Lesson.warnings
        assert any(f"「{word}」" in w for w in compile(src, kernel(pid), anchors(pid)).warnings)


@pytest.mark.parametrize("new", ["最大值五 ${=G.fmax}$", "最大值 ${=G.fmax}$，不是五"])  # before and after the formula
def test_the_same_check_reads_jot_text(new, source, kernel, anchors, mutate):
    src, line = mutate(source("p03"), "@1 jot conclusion := 最大值 ${=G.fmax}$", "@1 jot conclusion := " + new)
    diags = lint(src, kernel("p03"), anchors("p03"))
    assert [(d.line, d.rule, d.severity) for d in diags] == [(line, 2, "warning")] and "jot 里的数「五」" in diags[0].msg


@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04"])
def test_the_four_lessons_have_no_findings(pid, source, kernel, anchors):
    """第二问, 三角形, 两个零点, 分三步, 二分之一 (|cos| of p01, a fact), 根号二倍 (2 is given) …"""
    out = compile_detailed(source(pid), kernel(pid), anchors(pid))
    assert out.diags == [] and out.lesson.warnings == []


def test_given_and_computed_numbers_pass(source, kernel, anchors, mutate):
    # 2 is in the problem text of p04 (KMnO₄ … Cl₂ … H₂O), 16 is the coefficient of HCl, +7 the state of Mn
    src, _ = mutate(source("p04"), "> 氯只能来自{=R.HCl}，所以{=R.HCl}配@1{=R.nHCl}。",
                    "> 氯只能来自{=R.HCl}，所以{=R.HCl}配@1十六，不是二，锰是正七价。")
    diags = lint(src, kernel("p04"), anchors("p04"))
    assert [d for d in diags if d.rule == 2] == []


# ---------------------------------------------------------------- 14: one math run around the =


def test_math_after_math_is_one_run(source, kernel, anchors):
    lesson = compile(source("p03"), kernel("p03"), anchors("p03"))
    runs = {op.id: [(r.t, r.s) for r in op.runs] for sec in lesson.stanzas for u in sec.utts for op in u.ops if op.k == "text"}
    assert runs["b2.u3.2"] == [("math", "x_1=-1")] and runs["b2.u3.3"] == [("math", "x_2=1")]
    assert runs["b5.u4.2"] == [("math", "f(-2)=-1")] and runs["b5.u4.4"] == [("math", "f(2)=3")]
    lesson = compile(source("p04"), kernel("p04"), anchors("p04"))
    runs = {op.id: [(r.t, r.s) for r in op.runs] for sec in lesson.stanzas for u in sec.utts for op in u.ops if op.k == "text"}
    assert runs["b4.u2.2"] == [("math", "=16")]
    # text between two formulas still separates them
    assert runs["b4.u2.1"] == [("math", r"\ce{Cl}"), ("text", "："), ("math", "2+4+10")]
    assert runs["b3.u1.1"] == [("math", r"\ce{Mn}"), ("text", "："), ("math", r"+7\to+2"), ("text", "，每个原子得 "), ("math", "5e^-")]


def test_run_joining_in_a_small_script(kernel):
    src = ("lesson t 测试\nfig F solid3d\n  solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2\n  ask bd = len(B,D)\n"
           "stanza b1 测\n> @1看这里。\n"
           "@1 jot derive := $BD=${=F.bd}，所以 {=F.bd}$=BD$ 而 $BD$ $=$ {=F.bd}\n"
           "qa _fallback\n> 兜底\n")
    op = compile(src, kernel("p01")).stanzas[0].utts[0].ops[0]
    assert [(r.t, r.s) for r in op.runs] == [
        ("math", r"BD=2 \sqrt{2}"), ("text", "，所以 "), ("math", r"2 \sqrt{2}=BD"), ("text", " 而 "), ("math", "BD"),
        ("text", " "), ("math", "="), ("text", " "), ("math", r"2 \sqrt{2}")]  # a blank between them keeps runs apart


# ---------------------------------------------------------------- 8: a bridge the kernel cannot place


@pytest.fixture
def real():
    import kernel

    return kernel.Kernel()


AMMONIA = ("lesson nh3 氨的催化氧化\nfig R chem\n  rxn NH3 + O2 -> NO + H2O\n  ask ne = transfer()\n"
           "stanza b1 线桥\n> @1先写骨架，转移{=R.ne}个电子。\n@1 show R.eqn\n@1 show {ENT}\n"
           "qa _fallback\n> 兜底\n")


def test_a_split_bridge_is_refused_on_the_show_line(real):
    """4NH3 + 5O2 = 4NO + 6H2O: the ten O atoms end up in NO (4) and H2O (6). The bridge of N and
    the single-line bridge (N of NH3 -> O of O2) have definite ends."""
    diags = lint(AMMONIA.replace("{ENT}", "R.bridge(O)"), real)
    assert [(d.line, d.rule, d.severity) for d in diags] == [(8, 1, "error")]
    assert "线桥画不出来" in diags[0].msg and "(NO, H2O)" in diags[0].msg and "bridge(N)" in diags[0].msg
    out = compile_detailed(AMMONIA.replace("{ENT}", "R.bridge(N) R.wire"), real)
    assert out.lesson.stanzas[0].utts[0].ops[1].ents == ["bridge(N)", "wire"]
    assert out.lesson.stanzas[0].utts[0].say == "先写骨架，转移二十个电子。"  # 4 N x 5
    assert [b.id for b in out.lesson.figs["R"].bridges] == ["bridge(N)", "wire"]
    assert any("bridge(O): not drawn" in w for w in out.lesson.warnings)  # the author is told even without a show


def test_a_split_wire_is_refused_too(real):
    """2Al + 2NaOH + 2H2O = 2NaAlO2 + 3H2: the six H come from NaOH and from H2O."""
    src = AMMONIA.replace("NH3 + O2 -> NO + H2O", "Al + NaOH + H2O -> NaAlO2 + H2 ^")
    for ent, what in (("R.wire", "单线桥画不出来"), ("R.bridge(H)", "线桥画不出来")):
        diags = lint(src.replace("{ENT}", ent), real)
        assert [(d.line, d.rule) for d in diags] == [(8, 1)] and what in diags[0].msg and "(NaOH, H2O)" in diags[0].msg
    assert lint(src.replace("{ENT}", "R.bridge(Al)"), real) == []
    # an element that simply does not change keeps the old message
    diags = lint(src.replace("{ENT}", "R.bridge(Na)"), real)
    assert "化合价没有变" in diags[0].msg


def test_electron_bookkeeping_reaches_the_lesson(real):
    """KMnO4 + H2S + H2SO4 used to be refused (two balancings). 2, 5, 3 -> 1, 2, 5, 8; 10 electrons."""
    src = ("lesson h2s 硫化氢\nfig R chem\n  rxn KMnO4 + H2S + H2SO4 -> K2SO4 + MnSO4 + S v + H2O\n"
           "  ask a = coef(KMnO4)\n  ask b = coef(H2S)\n  ask c = coef(H2SO4)\n  ask ne = transfer()\n  ask full = equation()\n"
           "stanza b1 配平\n> @1高锰酸钾配{=R.a}，硫化氢配{=R.b}，硫酸配{=R.c}，转移{=R.ne}个电子。\n"
           "@1 show R.eqn R.coefs R.bridge(Mn) R.bridge(S) R.wire\n@1 eq := {=R.full}\n"
           "qa _fallback\n> 兜底\n")
    out = compile_detailed(src, real)
    assert out.lesson.stanzas[0].utts[0].say == "高锰酸钾配二，硫化氢配五，硫酸配三，转移十个电子。"
    assert out.lesson.stanzas[0].utts[0].ops[1].tex == r"\ce{2KMnO4 + 5H2S + 3H2SO4 = K2SO4 + 2MnSO4 + 5S v + 8H2O}"
    assert [w for w in out.lesson.warnings if "independent balancings" in w and "S in state +6 does not change" in w]
