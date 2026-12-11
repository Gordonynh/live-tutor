"""WP5-D: the v0.5 board vocabulary in the compiler (both tiers): inline emphasis, term / quote, tab, pic,
mark #tag → line.mark, #tag rules, calc / line1d / diagram figures, plot2d against calc, scheme rules."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, compile, compile_detailed
from boardscript_testkit import FakeVetKernel, fact
from contracts import AnchorIndex, LessonScheme

PROBLEM = "已知 x^2-4x+3=0 与不等式 x^2-3x-4<0。数列首项 a_1=2，公差 3，求第 10 项。"

CALC = """\
fig W calc
  var x real
  func f(x) = x^2 - 3*x - 4
  ask r = solve(eq(x^2 - 4*x + 3, 0), x)
  ask s = solve(lt(x^2 - 3*x - 4, 0), x)
  ask m = value(f, 3)
"""
FACTS = {"W": {"r": fact("r", "{1, 3}", kind="set", latex="\\{1,3\\}", spoken="一或三"),
               "s": fact("s", "Interval.open(-1, 4)", kind="interval", latex="(-1,4)", spoken="大于负一且小于四"),
               "m": fact("m", "-4", spoken="负四")}}
FALLBACK = "\nqa _fallback\n> 这个问题我们课后再看。\n"
USE_ALL = "> 根是 {=W.r}，解集是 {=W.s}，值是 {=W.m}。\n"


def src(body: str, head: str = "", figs: str = CALC) -> str:
    return f"lesson t2 测试\n{head}{figs}\nstanza b1 开始\n{USE_ALL}{body}{FALLBACK}"


def kernel(**kw) -> FakeVetKernel:
    return FakeVetKernel(facts=kw.pop("facts", FACTS), **kw)


def lesson_of(body: str, head: str = "", figs: str = CALC, k=None, **kw):
    return compile(src(body, head, figs), k or kernel(), problem_text=PROBLEM, **kw)


def errs(body: str, head: str = "", figs: str = CALC, k=None, **kw) -> list[str]:
    with pytest.raises(ScriptError) as e:
        lesson_of(body, head, figs, k, **kw)
    return [str(d) for d in e.value.diags]


def ops(lesson):
    return [op for st in [*lesson.stanzas, *lesson.qas] for u in st.utts for op in u.ops]


GEN = "tier general\n"


# ---------------------------------------------------------------- jot: emphasis, term, quote


def test_inline_emphasis_becomes_run_marks():
    body = "> 看。@1 写下。\n@1 jot derive #k1 := 已知 $a_1=2$，**公差** $d=3$，==注意== [[3]]\n"
    op = ops(lesson_of(body))[0]
    got = [(r.t, r.s, r.mark) for r in op.runs]
    assert got == [("text", "已知 ", None), ("math", "a_1=2", None), ("text", "，", None), ("text", "公差", "stress"),
                   ("text", " ", None), ("math", "d=3", None), ("text", "，", None), ("text", "注意", "shade"),
                   ("text", " ", None), ("text", "3", "ring")]
    assert op.tag == "k1"


def test_emphasis_over_math_and_slot_is_one_marked_stretch():
    op = ops(lesson_of("> 看。@1 写下。\n@1 jot conclusion := **$m=${=W.m}**\n"))[0]
    assert [(r.t, r.s, r.mark) for r in op.runs] == [("math", "m=-4", "stress")]


def test_jot_without_emphasis_is_unchanged():
    op = ops(lesson_of("> 看。@1 写下。\n@1 jot derive := 已知 $a_1=2$\n"))[0]
    assert [r.model_dump(mode="json") for r in op.runs] == [{"t": "text", "s": "已知 "}, {"t": "math", "s": "a_1=2"}]


def test_term_card_has_term_runs_and_gloss():
    op = ops(lesson_of("> 看。@1 写下。\n@1 jot term := **公差** | 相邻两项的差\n"))[0]
    assert op.role == "term" and [(r.s, r.mark) for r in op.runs] == [("公差", "stress")]
    assert [r.s for r in op.gloss] == ["相邻两项的差"]


def test_quote_only_in_a_live_answer():
    assert any("jot quote 只用在临场回答" in m for m in errs("> 看。@1 写下。\n@1 jot quote := 为什么\n"))
    text = src("") + "qa live1 为什么\n> 你问的是这个。@1 写下。\n@1 jot quote := 为什么要代五\n"
    lesson = compile(text, kernel(), problem_text=PROBLEM)
    live = [q for q in lesson.qas if q.id == "live1"][0]
    assert live.utts[0].ops[0].role == "quote"


# ---------------------------------------------------------------- tab


def test_tab_rows_style_and_tag():
    body = "> 列表。@1 写下。\n@1 tab #t := n | 1 | 3 / a_n | {=W.m} | $x=1$\n"
    op = ops(lesson_of(body))[0]
    assert op.k == "tab" and op.style == "table" and op.tag == "t"
    cells = [[[(r.t, r.s) for r in cell] for cell in row] for row in op.rows]
    assert cells == [[[("math", "n")], [("math", "1")], [("math", "3")]],
                     [[("math", "a_n")], [("math", "-4")], [("math", "x=1")]]]


def test_tab_pair_and_text_cells():
    op = ops(lesson_of("> 对照。@1 写下。\n@1 tab pair := 甲 | 乙 / 有 $x$ | 无\n"))[0]
    assert op.style == "pair" and [(r.t, r.s) for r in op.rows[1][0]] == [("text", "有 "), ("math", "x")]
    assert op.rows[0][1][0].s == "乙"


def test_tab_exact_tier_rule2_on_cells():
    msgs = errs("> 列表。@1 写下。\n@1 tab := n | 7 / v | 甲是 8\n")
    assert any("[规则2] tab 里的数字 7" in m for m in msgs)
    assert any("[规则2] tab 里的数字 8" in m for m in msgs)


def test_tab_empty_cells_allowed():
    op = ops(lesson_of("> 列表。@1 写下。\n@1 tab := n | 1 / a_n |\n"))[0]
    assert op.rows[1][1] == []


# ---------------------------------------------------------------- pic


def _anchors():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    return AnchorIndex.model_validate(json.loads((root / "fixtures/golden/d1.index.json").read_text(encoding="utf-8")))


def test_pic_crops_a_figure_block():
    text = src("> 看图。@1 这就是题图。\n@1 pic D1.q1.fig1\n", head="use D1\n")
    ix = _anchors()
    lesson = compile(text, kernel(), [ix], problem_text=PROBLEM)
    op = ops(lesson)[0]
    block = [b for b in ix.blocks if b.id == "q1.fig1"][0]
    assert (op.k, op.material, op.page, op.src) == ("pic", "D1", block.page, "q1.fig1")
    assert tuple(op.quad) == tuple(block.quad)
    assert "mat" not in op.model_dump(mode="json")


def test_pic_errors():
    text = src("> 看图。@1 这就是题图。\n@1 pic D1.q1.L1\n", head="use D1\n")
    with pytest.raises(ScriptError) as e:
        compile(text, kernel(), [_anchors()], problem_text=PROBLEM)
    assert "是其中的一行" in str(e.value)
    assert any("不是 use 声明过的材料" in m for m in errs("> 看图。@1 图。\n@1 pic D9.q1.fig1\n"))
    text = src("> 看图。@1 这就是题图。\n@1 pic D1.q1.fig1\n", head="use D1\n")
    lesson = compile(text, kernel(), None, problem_text=PROBLEM)
    assert not ops(lesson) and any("没有锚点索引" in w for w in lesson.warnings)


# ---------------------------------------------------------------- mark #tag → line.mark


def test_line_mark_offsets_in_text_and_formula():
    body = ("> 写下。@1 公式。@2 注意。\n@1 jot derive #k1 := 已知 $a_1=2$，公差为 3\n@1 eq #c1 := a_n=a_1+(n - 1)d\n"
            "@2 mark #k1 ~\"公差\" ring\n@2 mark #c1 ~\"(n-1)d\" shade := 注意是 n 减一\n@2 mark #c1\n")
    o = ops(lesson_of(body))
    text_src = "".join(r.s for r in o[0].runs)
    m1, m2, m3 = o[2:]
    assert (m1.k, m1.tag, text_src[m1.c0:m1.c1], m1.style) == ("line.mark", "k1", "公差", "ring")
    assert (o[1].tex[m2.c0:m2.c1], m2.style, [r.s for r in m2.gloss]) == ("(n - 1)d", "shade", ["注意是 n 减一"])
    assert (m3.c0, m3.c1, m3.style) == (0, len(o[1].tex), "shade")


def test_tag_rules():
    dup = "> 写下。@1 写。\n@1 jot derive #k1 := 甲\n@1 jot derive #k1 := 乙\n"
    assert any("[规则1] 标签 #k1 重复定义" in m for m in errs(dup))
    undef = "> 注意。@1 看。\n@1 mark #k9 ~\"甲\" ring\n"
    assert any("[规则1] 标签 #k9 还没有定义" in m for m in errs(undef))
    on_tab = "> 写下。@1 表。@2 看。\n@1 tab #t := a | b\n@2 mark #t ~\"a\" ring\n"
    assert any("是表格" in m for m in errs(on_tab))
    early = "> 写下。@1 看。@2 写。\n@1 mark #k1 ~\"甲\" ring\n@2 jot derive #k1 := 甲\n"
    assert any("[规则1] 标签 #k1 还没有定义" in m for m in errs(early))
    later = "> 写下。@1 看。@2 写。\n@2 jot derive #k1 := 甲\n@1 mark #k1 ~\"甲\" ring\n"
    assert any("提示点在这个块写出之前" in m for m in errs(later))


def test_qa_marks_only_its_own_blocks():
    text = src("> 写下。@1 写。\n@1 jot derive #k1 := 甲乙\n").replace(
        FALLBACK, "\nqa why 为什么\n> 注意。@1 看。\n@1 mark #k1 ~\"甲\" ring" + FALLBACK)
    with pytest.raises(ScriptError) as e:
        compile(text, kernel(), problem_text=PROBLEM)
    assert "qa 分支里的 mark 只能指向本分支写出的块" in str(e.value)


# ---------------------------------------------------------------- calc, line1d, diagram


def test_calc_rule1_names():
    figs = CALC.replace("ask m = value(f, 3)", "ask m = value(g, 3)\n  ask n = sum(k*y, k, 1, 3)")
    msgs = errs(USE_ALL.replace("。\n", "{=W.n}。\n"), figs=figs)
    assert any("名字 g 还没有定义" in m for m in msgs) and any("名字 y 还没有定义" in m for m in msgs)
    assert not any("名字 k" in m for m in msgs)  # bound by sum


def test_calc_has_no_entities():
    assert any("演算块（calc）" in m for m in errs("> 看。@1 放出。\n@1 show W.r\n"))


LINE = CALC + "\nfig N line1d\n  from W.s\n  pt A = W.r:1\n"


def test_line1d_gets_given_facts_and_entities():
    k = kernel()
    body = "> 画数轴。@1 轴，@2 解集，@3 点。\n@1 show N.axis\n@2 show N.set(s)\n@3 pulse N.A\n"
    lesson = lesson_of(body, figs=LINE, k=k)
    scene = [sc for sc in k.scenes if sc.kind == "line1d"][0]
    assert set(scene.given) == {"W.s", "W.r"} and scene.given["W.s"].kind == "interval"
    assert [op.ents for op in ops(lesson)] == [["axis"], ["set(s)"], ["A"]]
    assert lesson.figs["N"].kind == "line1d"


def test_line1d_errors():
    bad_kind = CALC + "\nfig N line1d\n  from W.m\n"
    assert any("from 取的是区间或有限解集" in m for m in errs("", figs=bad_kind))
    missing = CALC + "\nfig N line1d\n  from Q.s\n"
    assert any("图「Q」不存在" in m for m in errs("", figs=missing))
    no_index = CALC + "\nfig N line1d\n  from W.s\n  pt A = W.r\n"
    assert any("要写 :第几个" in m for m in errs("", figs=no_index))
    body = "> 画。@1 轴。\n@1 show N.set(q)\n"
    assert any("数轴 N 上没有集合 q" in m for m in errs(body, figs=LINE))
    body = "> 画。@1 轴。\n@1 meas N.A = 1\n"
    assert any("meas 不能用在数轴上" in m for m in errs(body, figs=LINE))


def test_line1d_span_numbers_rule2_in_exact_tier():
    figs = CALC + "\nfig N line1d\n  span [-2, 9]\n"
    assert any("[规则2] span 行里的数 9" in m for m in errs("", figs=figs))


DIAGRAM = CALC + '\nfig S diagram\n  pt A (0, 0)\n  box car (0,0) (4,2) "小车"\n  arrow f (4,1) (7,1) "$F=5$"\n'


def test_diagram_entities_and_label_rule2():
    lesson = lesson_of("> 看图。@1 小车，@2 全部。\n@1 show S.car\n@2 show S.all\n",
                       figs=DIAGRAM.replace("$F=5$", "$F$"))
    assert [op.ents for op in ops(lesson)] == [["car"], ["all"]]
    assert any("[规则2] 标签里的数 5" in m for m in errs("", figs=DIAGRAM))
    assert any("[规则5]" in m for m in errs("", figs=DIAGRAM.replace("$F=5$", "$F=力$")))


def test_diagram_general_tier_marks_the_first_show():
    k = kernel(verdicts={"F=5": {"state": "open", "why": "unbound"}})
    lesson = lesson_of("> 看图。@1 小车，@2 再看。\n@1 show S.car\n@2 pulse S.f\n", head=GEN, figs=DIAGRAM, k=k)
    first, second = ops(lesson)
    assert (first.vet, first.vet_why) == ("open", "unbound") and second.vet is None


def test_line1d_general_span_claim_and_given_mark():
    figs = CALC + "\nfig N line1d\n  from W.s\n  span (-1, 4)\n"
    k = kernel()
    lesson = lesson_of("> 画数轴。@1 轴。\n@1 show N.axis\n", head=GEN, figs=figs, k=k)
    claim = [c for c in k.calls[0][1] if c.kind == "set"][0]
    assert (claim.parts, claim.ref) == (["(-1,4)"], "W.s")
    assert ops(lesson)[0].vet == "ok"


# ---------------------------------------------------------------- plot2d against calc (revision 5)


PLOT = CALC + "\nfig G plot2d\n  func f(x) = x^2 - 3*x - 4\n"


def test_plot_func_same_as_calc_is_ok():
    k = kernel(same={"x**2-3*x-4"})
    lesson = lesson_of("> 画图。@1 曲线。\n@1 show G.f\n", head=GEN, figs=PLOT, k=k)
    claim = [c for c in k.calls[0][1] if c.kind == "func"][0]
    assert (claim.parts, claim.ref) == (["x**2-3*x-4"], "W.f")
    assert ops(lesson)[0].vet == "ok"


def test_plot_func_without_a_calc_twin_is_open_plot():
    figs = CALC + "\nfig G plot2d\n  func g(x) = x^2 - 3*x - 4\n"
    lesson = lesson_of("> 画图。@1 曲线。\n@1 show G.g\n", head=GEN, figs=figs)
    op = ops(lesson)[0]
    assert (op.vet, op.vet_why) == ("open", "plot")


def test_plot_func_numbers_are_free_in_general_tier_only():
    figs = PLOT.replace("x^2 - 3*x - 4\n", "x^2 - 3*x - 7\n")
    assert any("[规则2] func 行里的数 7" in m for m in errs("> 画图。@1 曲线。\n@1 show G.f\n", figs=figs))
    lesson_of("> 画图。@1 曲线。\n@1 show G.f\n", head=GEN, figs=figs)


# ---------------------------------------------------------------- scheme, aim, brief


SCHEME = LessonScheme.model_validate({
    "aim": "解方程", "parts": [{"id": "b1", "title": "开始", "brief": "先看题", "kind": "read", "facts": []}]})


def test_scheme_rules():
    text = src("").replace("stanza b1 开始\n", "stanza b1 开始\nbrief 先看题\n")
    compile(text, kernel(), problem_text=PROBLEM, scheme=SCHEME)
    with pytest.raises(ScriptError) as e:
        compile(src(""), kernel(), problem_text=PROBLEM, scheme=SCHEME)
    assert "brief「（没写）」和课纲的「先看题」不一致" in str(e.value)
    with pytest.raises(ScriptError) as e:
        compile(text.replace("stanza b1 开始", "stanza b2 开头"), kernel(), problem_text=PROBLEM, scheme=SCHEME)
    assert "stanza 和课纲对不上" in str(e.value)
    out = compile_detailed(text.replace("lesson t2 测试\n", "lesson t2 测试\naim 别的问题\n"), kernel(),
                           problem_text=PROBLEM, scheme=SCHEME)
    assert any("和课纲的核心问题「解方程」不一致" in str(d) for d in out.diags)


def test_aim_and_brief_numbers_rule2_in_exact_tier():
    text = src("", head="aim 求 77 的值\n")
    with pytest.raises(ScriptError) as e:
        compile(text, kernel(), problem_text=PROBLEM)
    assert "[规则2] aim 里的数字 77" in str(e.value)
    out = compile_detailed(src("", head="tier general\naim 求 77 的值\n"), kernel(), problem_text=PROBLEM)
    assert any("aim 里的数 77" in str(d) and d.severity == "warning" for d in out.diags)
    assert out.lesson.aim == "求 77 的值"


def test_lesson_json_of_the_exact_tier_has_no_new_keys():
    dumped = lesson_of("").model_dump_json()
    for key in ('"tier"', '"aim"', '"brief"', '"vet"', '"vet_why"', '"mark"', '"tag"', '"gloss"'):
        assert key not in dumped
