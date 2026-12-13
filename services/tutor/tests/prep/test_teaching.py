"""讲法修订: the ``[讲法]`` checks (``tutor.prep.teaching``) against the sentences of a real prepared lesson that taught
badly (an octahedron multiple-choice problem): b3.u4 said one clause twice (the slot ``{?F.pbd}`` read out what the
writer had just said), b4.u4 said 「列出方程，解得 h 等于根号三」 without ever writing the equation. Then the same
checks through ``generate.check_script`` with the real compiler: strict rounds fail (so the repair round gets the
diagnostics), the last, non-strict round never does; and ``stream.own_lines`` keeps a pushed stanza's findings out of
later units."""

from __future__ import annotations

from functools import cache

import pytest

from contracts import Lesson
from tutor.prep.generate import check_script
from tutor.prep.materials import text_material
from tutor.prep.stream import own_lines
from tutor.prep.teaching import (hand_wave, hedged_verdict, problem_text, repeated_clause, teaching_problems, utt_lines,
                                 verbatim, writes_equation)
from tutor.prep.toolchain import ScriptError, load_toolchain
from tutor.testing import scenarios_v05 as v05

# The compiled sentences (Utt.say, slots expanded) and board ops of the real lesson, as prep checked them.
B3_U4 = "BD 垂直于平面 AEC，BD 垂直于平面 AEC，所以 BD 垂直于 AE，但这还不够。"
B4_U3 = "用余弦定理，B 到 D 的最短路程是二倍根号三。C 对。"
B4_U4 = "再看 D。表面积是 16，每个侧面的面积都含有 h，列出方程，解得h 等于根号三。"
B4_U5 = "二面角的一半，正切等于 h 除以边长的半长。代入 h 的值，二面角就是三分之二派，也就是 120°。D 对。"
QA4_U2 = "表面积等于 16，列出关于 h 的方程，解得h 等于根号三。"
OPS_B4_U3 = [{"id": "b4.u3.1", "at": 0, "t": 0, "dur": 500, "k": "math",
              "tex": "BD=\\sqrt{AB^2+AD^2-2\\,AB\\cdot AD\\cos\\angle BAD}", "tag": "c1"},
             {"id": "b4.u3.2", "at": 10, "t": 900, "dur": 500, "k": "math", "tex": "=2 \\sqrt{3}"}]
OPS_B4_U4 = [{"id": "b4.u4.1", "at": 0, "t": 0, "dur": 500, "k": "mat.mark", "mat": "D1", "page": 0, "style": "shade",
              "quads": [[0.10638, 0.91111, 0.36585, 0.91023, 0.3659, 0.96889, 0.10643, 0.96977]],
              "src": "q1.L6[2:14]", "coarse": False}]
OPS_B4_U5 = [{"id": "b4.u5.1", "at": 0, "t": 0, "dur": 500, "k": "text", "role": "conclusion",
              "runs": [{"t": "text", "s": "二面角 "}, {"t": "math", "s": "E\\text{-}BC\\text{-}F"},
                       {"t": "text", "s": " 的大小为 "}, {"t": "math", "s": "\\dfrac{2 \\pi}{3}"}]}]
EQ_H = {"id": "x.1", "at": 0, "t": 0, "dur": 500, "k": "math", "tex": "2\\cdot 2\\cdot 2\\sqrt{1+h^2}=16"}
# script lines of those sentences in the real script.bs
LINES = {"b3.u4": 61, "b4.u3": 73, "b4.u4": 76, "b4.u5": 78, "qa.q4.u1": 116, "qa.q4.u2": 117}


def utt(uid: str, say: str, ops: list[dict] | None = None) -> dict:
    return {"id": uid, "say": say, "audio": None, "dur": 1000, "timing": "interp", "times": [], "ops": ops or []}


def lesson(stanzas: dict[str, list[dict]], qas: dict[str, list[dict]] | None = None) -> Lesson:
    return Lesson.model_validate({
        "v": 1, "id": "t", "title": "t", "column_w": 560, "warnings": [], "materials": {}, "figs": {},
        "stanzas": [{"id": sid, "title": sid, "utts": utts} for sid, utts in stanzas.items()],
        "qas": [{"id": qid, "triggers": [] if qid.startswith("_") else ["x"], "utts": utts}
                for qid, utts in (qas or {}).items()]})


def real(b4_u4_ops=None, b4_u5_ops=None) -> Lesson:
    return lesson({"b3": [utt("b3.u4", B3_U4)],
                   "b4": [utt("b4.u3", B4_U3, OPS_B4_U3), utt("b4.u4", B4_U4, b4_u4_ops or OPS_B4_U4),
                          utt("b4.u5", B4_U5, b4_u5_ops or OPS_B4_U5)]},
                  {"q4": [utt("qa.q4.u1", "所有侧面全等，每个侧面的面积都由 h 决定。"), utt("qa.q4.u2", QA4_U2)],
                   "_fallback": [utt("qa._fallback.u1", "这个问题先记下，解得以后再说，解得以后再说。")]})


SOLVE = {"b3": "solve", "b4": "solve"}


# ---------------------------------------------------------------- the two findings on the real sentences


def test_b3_u4_says_one_clause_twice():
    assert repeated_clause(B3_U4) == "BD垂直于平面AEC"
    d = teaching_problems(real(), LINES, SOLVE)
    assert d[0].startswith("第61行 [讲法]") and "「BD垂直于平面AEC」说了两遍" in d[0] and "{?…}" in d[0]
    # a repeat behind 所以 counts; short clauses (「C 对」) and different clauses do not
    assert repeated_clause("AE 平行于 FC，所以 AE 平行于 FC。") == "AE平行于FC"
    assert repeated_clause(B4_U3) is None and repeated_clause("A 对，C 对，D 对。") is None
    assert repeated_clause("BD 垂直于平面 AEC，所以 BD 垂直于 AE。") is None


def test_b4_u4_waves_through_the_equation():
    assert hand_wave(B4_U4) == "列出方程"
    assert not writes_equation(real().stanzas[1].utts[1])  # the material mark is not an equation
    assert not writes_equation(real().stanzas[1].utts[2])  # 「二面角的大小为 2π/3」 names a result, states no relation
    assert writes_equation(real().stanzas[1].utts[0])  # the law of cosines on the board
    d = teaching_problems(real(), LINES, SOLVE)
    b4 = [x for x in d if x.startswith("第76行")]
    assert len(b4) == 1 and "[讲法]" in b4[0] and "「列出方程」" in b4[0] and "@n eq" in b4[0]
    # b4.u5 (「代入 h 的值，二面角就是…」) waves too: the tangent relation is never written
    assert any(x.startswith("第78行 [讲法]") and "「代入」" in x for x in d)


def test_writing_the_equation_clears_it():
    eq = [{**EQ_H, "id": "b4.u4.2"}]
    d = teaching_problems(real(b4_u4_ops=[*OPS_B4_U4, *eq]), LINES, SOLVE)
    assert not any(x.startswith("第76行") for x in d)
    nxt = [{**EQ_H, "id": "b4.u5.2", "tex": "\\tan\\dfrac{\\varphi}{2}=\\dfrac{h}{1}"}]
    d = teaching_problems(real(b4_u5_ops=[*OPS_B4_U5, *nxt]), LINES, SOLVE)
    assert not any(x.startswith(("第76行", "第78行")) for x in d)  # the next sentence's equation covers b4.u4 too
    # a jot with a relation in a math run counts; so does a swap
    jot = {"id": "b4.u4.2", "at": 0, "t": 0, "dur": 500, "k": "text", "role": "derive",
           "runs": [{"t": "text", "s": "表面积 "}, {"t": "math", "s": "S=16"}]}
    assert not any(x.startswith("第76行") for x in teaching_problems(real(b4_u4_ops=[jot]), LINES, SOLVE))


def test_which_sentences_are_checked():
    d = teaching_problems(real(), LINES, SOLVE)
    assert any(x.startswith("第117行 [讲法]") for x in d)  # qa q4: 「列出关于 h 的方程，解得…」 with only a pulse
    assert not any("第" in x and "_fallback" in x for x in d) and len(d) == 4  # reserved qa branches are not checked
    # read / idea / recap stanzas may name a method without doing it; the repeat check still applies there
    d = teaching_problems(real(), LINES, {"b3": "idea", "b4": "recap"})
    assert [x[:9] for x in d] == ["第61行 [讲法]", "第117行 [讲法"]
    # no scheme: every stanza
    assert len(teaching_problems(real(), LINES, None)) == 4
    # 代入 that names a method, with no result after it, is not a hand wave
    assert hand_wave("代入数据前先把各个量换成国际单位：长度用米，时间用秒。") is None
    assert hand_wave("思路是先代入求项，最后用求和公式。") is None
    assert hand_wave("代入以后，第十项等于二十九。") == "代入"
    # an utterance without a script line (the reading stanza b0) is skipped
    assert teaching_problems(real(), {}, SOLVE) == []


def test_utt_lines_follow_the_script():
    src = ("lesson t x\nuse D1\n\nstanza b3 求解\n> 第一句。\n> 第二句。\n@1 pulse F.EA\n\nqa q1 为什么\n> 因为。\n"
           "qa _fallback\n> 记下。\n")
    assert utt_lines(src, None) == {"b3.u1": 5, "b3.u2": 6, "qa.q1.u1": 10, "qa._fallback.u1": 12}
    assert isinstance(utt_lines("@@@ not a script", None), dict)  # never raises


# ---------------------------------------------------------------- through check_script, with the real compiler


@cache
def tc():
    return load_toolchain()


def compile_g01(old: str, new: str, strict: bool):
    case = v05.load_cases()["g01"]
    assert old in case.script, old
    src = case.script.replace(old, new)
    return check_script(tc(), src, text_material(case.problem), case.problem, strict, None, None)


G01_B4 = "> 代进去，@1前十项和等于{=W.s10}。\n@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=155"
G01_B4_WAVE = "> 代入可得，前十项和等于{=W.s10}。"
G01_B2 = "> 等差数列，@1先写通项公式。"
G01_B2_TWICE = "> 等差数列先写通项公式，等差数列先写通项公式，@1写出来是这样。"


def test_check_script_fails_a_strict_round_and_never_the_last():
    assert compile_g01(G01_B4, G01_B4, True)  # the evaluation case itself teaches fine
    with pytest.raises(ScriptError) as e:
        compile_g01(G01_B4, G01_B4_WAVE, True)
    assert [d for d in e.value.diagnostics if "[讲法]" in d and "「代入」" in d]
    with pytest.raises(ScriptError) as e:
        compile_g01(G01_B2, G01_B2_TWICE, True)
    assert [d for d in e.value.diagnostics if "[讲法]" in d and "说了两遍" in d]
    assert compile_g01(G01_B4, G01_B4_WAVE, False)  # the last round (not strict) passes: never failed over teaching
    assert compile_g01(G01_B2, G01_B2_TWICE, False)


def test_stream_raises_only_the_findings_of_the_part_it_checks():
    src = "lesson t x\nstanza b1 a\n> x\nstanza b2 b\n> y\nqa q1 z\n> w\nqa _fallback\n> v\n"
    diags = ["第3行 [讲法] a", "第5行 [讲法] b", "第7行 [讲法] c"]
    assert own_lines(src, diags, True) == ["第5行 [讲法] b", "第7行 [讲法] c"]  # the unit b2 (and the qa after it)
    assert own_lines(src, diags, False) == ["第7行 [讲法] c"]  # the whole-lesson compile: the qa part
    assert own_lines("lesson t x\n", diags, True) == []


# ---------------------------------------------------------------- 读题只看关键: [讲法] 照读

# The material text and the first two stanzas of the real lesson the learner called redundant (lb85c40b0f2): b0 read the
# problem line by line, b1 (审题) then picked out the givens and named the four options.
OCTA = ("C.AB•CB=9\nD.|BC+BA|=2√13\n11.如图，两个共底面的正四棱锥组成一个八面体EABCDF，AB=2,AE=AF，则下列结论正\n确的是\n"
        "A.AE∥平面BCF\nB.AE⊥平面BDF\nC.当AB=AE时，从B点出发沿着该八面体表面到D点的最短路程为2√3\n"
        "D.当该八面体表面积为16时，二面角E—BC—F的大小为120°")
OCTA_B0 = ["我们先把题目读一遍。", "11.如图，两个共底面的正四棱锥组成一个八面体EABCDF，AB等于2,AE等于AF，则下列结论正", "确的是",
           "A.AE平行于平面BCF", "B.AE垂直于平面BDF", "C.当AB等于AE时，从B点出发沿着该八面体表面到D点的最短路程为2根号3",
           "D.当该八面体表面积为16时，二面角E—BC—F的大小为120度"]
OCTA_B1 = ["先看题目。两个共底面的正四棱锥，拼成一个八面体 EABCDF。", "已知条件有两个：底边 AB 等于 2，而且 AE 等于 AF。",
           "看图， E 在上，F 在下，中间是正方形 ABCD。", "前两个选项问线面关系，选项 C 问表面上的最短路程，选项 D 问二面角。",
           "我们逐项判断，每一项先给结论，再给理由。"]


def octa(says: list[str], title: str = "审题", sid: str = "b1") -> Lesson:
    d = lesson({sid: [utt(f"{sid}.u{i}", s) for i, s in enumerate(says, 1)]}).model_dump()
    d["stanzas"][0]["title"] = title
    d["materials"] = {"D1": {"id": "m1", "kind": "photo", "pages": [], "text": OCTA}}
    return Lesson.model_validate(d)


def octa_lines(says: list[str], sid: str = "b1") -> dict[str, int]:
    return {f"{sid}.u{i}": 10 + i for i in range(1, len(says) + 1)}


def test_verbatim_tells_the_reading_from_picking_out():
    share, longest = verbatim(OCTA, "".join(OCTA_B0))
    assert share >= 0.8 and longest >= 60  # b0 reads the problem out
    share, longest = verbatim(OCTA, "".join(OCTA_B1))
    assert share < 0.3 and longest < 16  # b1 picks out the givens: 「AB=2」 and 「AB 等于 2」 compare equal, but are short
    assert verbatim("短", "短") == (0.0, 0)


def test_a_read_stanza_that_reads_the_problem_out_is_flagged():
    diags = teaching_problems(octa(OCTA_B0), octa_lines(OCTA_B0), {"b1": "read"})
    assert len(diags) == 1 and diags[0].startswith("第11行 [讲法] 照读：「审题」") and "mark" in diags[0]
    assert teaching_problems(octa(OCTA_B1), octa_lines(OCTA_B1), {"b1": "read"}) == []
    # only the read part: an idea / solve stanza may quote an option it judges
    assert teaching_problems(octa(OCTA_B0), octa_lines(OCTA_B0), {"b1": "idea"}) == []
    # without a scheme: a stanza titled 读题 / 审题
    assert teaching_problems(octa(OCTA_B0, "读题"), octa_lines(OCTA_B0), None)
    assert teaching_problems(octa(OCTA_B0, "思路"), octa_lines(OCTA_B0), None) == []
    # the reading stanza b0 the script did not write has no line: never checked
    assert teaching_problems(octa(OCTA_B0, "读题", "b0"), {}, None) == []
    # one long quoted run is enough (a stem read out, the options not)
    stem = ["题目是这样的：两个共底面的正四棱锥组成一个八面体EABCDF，AB等于2,AE等于AF，则下列结论正确的是"]
    assert teaching_problems(octa(stem), octa_lines(stem), {"b1": "read"})


@pytest.mark.parametrize("name", ["p01", "p02", "p03", "p04", "p05", "p06", "p08", "p09", "p10", "p11"])
def test_the_hand_written_lessons_pick_out_and_do_not_read(name):
    from pathlib import Path

    root = Path(__file__).resolve().parents[4] / "fixtures"
    l = Lesson.model_validate_json((root / "golden" / f"{name}.lesson.json").read_text(encoding="utf-8"))
    lines = utt_lines((root / "scripts" / f"{name}.bs").read_text(encoding="utf-8"), l)
    assert lines and problem_text(l)
    assert [d for d in teaching_problems(l, lines, None) if "照读" in d] == []


# ---------------------------------------------------------------- 2026-12: [讲法] 留余地, [讲法] 展开图太早

# The two sentences of the real re-prep of lb85c40b0f2 (stanza@v4) that judged option B false without a reason that
# decides it, and the sentence that used to stand there (a contradiction in triangle AEF).
B3_HEDGE = "但这里 AB 只知道等于二，AE 的长度没有给定， FC 和 BF 不一定垂直，所以选项 B 错。"
B6_HEDGE = "选项 B 错，AE 垂直于平面 BDF 的结论不成立，它的依据只是把垂直关系换成了另一组垂直，推不出来。"
B3_DECIDED = "如果 AE 垂直于 EF，三角形 AEF 里 AF 就是斜边，比 AE 长，和 AE 等于 AF 矛盾，所以选项 B 错。"


def test_a_hedged_verdict_on_an_option_is_flagged():
    assert hedged_verdict(B3_HEDGE) == "不一定" and hedged_verdict(B6_HEDGE) == "推不出"
    assert hedged_verdict(B3_DECIDED) is None
    assert hedged_verdict("选项 C 应该是对的。") == "应该是" and hedged_verdict("正确的是 A，也许还有 C。") == "也许"
    # decisive words and sentences that give no verdict are left alone
    assert hedged_verdict("AE 不可能垂直于 EF，所以选项 B 错。") is None
    assert hedged_verdict("只可能是 C 对。") is None
    assert hedged_verdict("所以 x 可能取的值是一和二。") is None  # no verdict
    assert hedged_verdict("物体 A 对 B 的压力可能变大。") is None  # 「A 对 B」 is not a verdict
    assert hedged_verdict("B 对应的点可能在左边。") is None
    assert hedged_verdict("这种情况发生的可能性是二分之一，所以选项 D 对。") is None
    l = lesson({"b3": [utt("b3.u1", B3_HEDGE)], "b6": [utt("b6.u1", B6_HEDGE), utt("b6.u2", B3_DECIDED)]},
               {"q1": [utt("qa.q1.u1", "B 不一定错。")]})
    d = teaching_problems(l, {"b3.u1": 70, "b6.u1": 90, "b6.u2": 91, "qa.q1.u1": 120}, {"b3": "solve", "b6": "recap"})
    assert [x.split("：")[0] for x in d] == ["第70行 [讲法] 留余地", "第90行 [讲法] 留余地", "第120行 [讲法] 留余地"]
    assert "「不一定」" in d[0] and "矛盾" in d[0] and "反例" in d[0]


def test_the_written_lessons_never_hedge_a_verdict():
    """Low false-positive risk: no sentence of the hand-written lessons or the evaluation cases is flagged."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[4] / "fixtures"
    srcs = [p.read_text(encoding="utf-8") for p in sorted((root / "scripts").glob("*.bs"))]
    srcs += [c.script for c in v05.load_cases().values()]
    says = [ln for src in srcs for ln in src.splitlines() if ln.startswith(">")]
    assert len(says) > 500 and [s for s in says if hedged_verdict(s)] == []


OCTA_SRC = """lesson t 八面体
use D1

fig F solid3d
  solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=h
  param h > 0
  seg AE FC BD BF

fig W calc
  var h pos
  ask hc = sqrt(2^2 - (sqrt(2))^2)
  ask t = 2

fig N plane2d
  net F EBC ECD h=W.hc
  seg BD'
  angle t B E D'
  ask bed = ang(B, E, D')
  ask bd = len(B, D')

stanza b1 审题
brief 抓住 AB=2、AE=AF，C 求表面最短路程
> 选项 C @1问的是沿表面从 B 走到 D 的最短路程，@2这就要把表面展开。
@1 mark D1.q1.L5 ~"最短路程" rule
@2 show F.net(EBC,ECD)

stanza b2 思路
brief 先定高，再判断线面关系或求角
> 选项 C 要把侧面展开，展开图里的角 BED 撇，就是@1{=N.bed}。
@1 mark N.ang(B,E,D')
> 高是{=W.hc}，这里先记下{=W.t}。

stanza b3 判断 A、B
brief A 找平行线，B 检查垂直
> 先看选项 A。@1AE 和 FC 平行。
@1 pulse F.AE F.FC
> 顺便看一眼@1展开图。
@1 show N.BD'

stanza b4 判断 C
brief 把侧面 EBC、ECD 沿 EC 展开，连 BD′，用余弦定理求 BD′
> 高是{=W.hc}，@1把侧面 EBC 和 ECD 摊平。
@1 show F.net(EBC,ECD)
> BD 撇是@1{=N.bd}，角 BED 撇是{=N.bed}。
@1 meas N.BD' = {=N.bd}

stanza b5 小结
brief 汇总
> 选项 C 对，@1展开以后 BD 撇是{=N.bd}。
@1 show N.BD'
"""


def octa_script():
    import boardscript

    return boardscript.parse(OCTA_SRC)


def test_the_net_before_the_stanza_that_unfolds_is_flagged():
    from tutor.prep.teaching import early_net, net_figs, net_keys

    script = octa_script()
    assert net_figs(script.scenes) == ({"N"}, {"F"}, {"W.hc"}) and net_keys(OCTA_SRC) == {"N", "W.hc"}
    kinds = {"b1": "read", "b2": "idea", "b3": "solve", "b4": "solve", "b5": "recap"}
    order = [(st.id, kinds[st.id], st.brief) for st in script.stanzas]
    got = early_net(script, kinds, order)
    lines = {st.id: [s.line for s in st.says] for st in script.stanzas}
    # b1 shows F.net(…); b2 says {=N.bed} and marks N.ang(…), then {=W.hc} (folded into the net), not {=W.t}; b3 comes
    # before b4, the stanza whose brief unfolds; b4 and the recap may
    assert [ln for ln, _ in got] == [lines["b1"][0], lines["b2"][0], lines["b2"][1], lines["b3"][1]]
    d = dict(got)
    assert "展开图出现得太早：「审题」" in d[lines["b1"][0]] and "F.net(EBC,ECD)" in d[lines["b1"][0]]
    assert "N.ang(B,E,D')、{=N.bed}" in d[lines["b2"][0]] and "{=W.hc}" in d[lines["b2"][1]]
    assert "{=W.t}" not in d[lines["b2"][1]]
    # the scheme's order knows where the unfolding stanza is before it is written (a streamed unit b3)
    cut = OCTA_SRC[:OCTA_SRC.index("stanza b4")]
    import boardscript

    assert [ln for ln, _ in early_net(boardscript.parse(cut), kinds, order)] == [ln for ln, _ in got]
    # without a scheme the titles decide (审题 / 思路) and the briefs find the unfolding stanza
    assert [ln for ln, _ in early_net(script)] == [ln for ln, _ in got]
    # no stanza says it unfolds: only the read / idea stanzas are known to be early
    flat = [(sid, kind, brief.replace("展开", "处理")) for sid, kind, brief in order]
    assert [ln for ln, _ in early_net(script, kinds, flat)] == [lines["b1"][0], lines["b2"][0], lines["b2"][1]]
    # no net in the script: nothing to say
    assert early_net(boardscript.parse(OCTA_SRC.replace("  net F EBC ECD h=W.hc\n", "  pt B (0, 0)\n")), kinds) == []


def test_check_teaching_reports_the_early_net_in_line_order():
    from tutor.prep.teaching import check_teaching

    script = octa_script()
    stanzas = {st.id: [utt(f"{st.id}.u{i}", "这一句。") for i, _ in enumerate(st.says, 1)] for st in script.stanzas}
    d = check_teaching(OCTA_SRC, lesson(stanzas), {"b1": "read", "b2": "idea", "b3": "solve", "b4": "solve",
                                                   "b5": "recap"})
    assert len(d) == 4 and all("[讲法] 展开图出现得太早" in x for x in d)
    assert [int(x[1:x.index("行")]) for x in d] == sorted(int(x[1:x.index("行")]) for x in d)


# ---------------------------------------------------------------- phase 4: across stanzas (a warning, never an error)


def test_a_sentence_an_earlier_stanza_said_is_a_cross_stanza_repeat():
    from tutor.prep.teaching import cross_repeats

    said = "所以 BD 垂直于平面 AEC。"
    l = lesson({"b2": [utt("b2.u1", said), utt("b2.u2", "一代一号的基因型一定是大 A 小 a，一代二号的基因型一定是大 A 小 a。")],
                "b3": [utt("b3.u1", "BD 垂直于平面 AEC 了。")],  # the whole sentence again (lead and particle ignored)
                "b4": [utt("b4.u1", "再看亲代。一代一号的基因型一定是大A小a，一代二号的基因型一定是大A小a，对得上。"),  # two clauses
                       utt("b4.u2", "BD 垂直于平面 AEC，挤得更厉害，键角只有一百零五度，所以选项 D 对。")],  # taken up again
                "b5": [utt("b5.u1", said)]},  # the summary restates on purpose
               {"q1": [utt("qa.q1.u1", said)]})
    lines = {"b2.u1": 10, "b2.u2": 11, "b3.u1": 20, "b4.u1": 30, "b4.u2": 31, "b5.u1": 40, "qa.q1.u1": 50}
    kinds = {"b2": "solve", "b3": "solve", "b4": "verify", "b5": "recap"}
    assert [(ln, sid, first) for ln, sid, first, _ in cross_repeats(l, lines, kinds)] == [(20, "b3", "b2"), (30, "b4", "b2")]
    # without a scheme the summary is told by its title; the qa branches are never compared; no line, no check
    titled = lesson({"b2": [utt("b2.u1", said)], "小结": [utt("s.u1", said)]})
    assert cross_repeats(titled, {"b2.u1": 1, "s.u1": 2}, None) == []
    assert cross_repeats(l, {"b2.u1": 10}, kinds) == []
    # a repeat inside one stanza is repeated_clause's (one sentence) or nobody's
    same = lesson({"b2": [utt("b2.u1", said), utt("b2.u2", said)]})
    assert cross_repeats(same, {"b2.u1": 1, "b2.u2": 2}, {"b2": "solve"}) == []


def test_the_written_lessons_have_no_cross_stanza_repeat():
    """False-positive check (§11 item 23): the hand-written lessons and the evaluation cases repeat nothing."""
    from pathlib import Path

    from tutor.prep.teaching import cross_stanza_repeats

    root = Path(__file__).resolve().parents[4] / "fixtures"
    for name in ["p01", "p02", "p03", "p04", "p05", "p06", "p08", "p09", "p10", "p11"]:
        l = Lesson.model_validate_json((root / "golden" / f"{name}.lesson.json").read_text(encoding="utf-8"))
        assert cross_stanza_repeats((root / "scripts" / f"{name}.bs").read_text(encoding="utf-8"), l) == [], name
    for cid, case in v05.load_cases().items():
        c = check_script(tc(), case.script, text_material(case.problem), case.problem, False, None, None)
        assert cross_stanza_repeats(case.script, c.lesson) == [], cid


G01_B3 = "> 令 n 等于十，@1第十项等于{=W.a10}。"
G01_B3_AGAIN = "> 公差是正的，所以这个数列一项比一项大。\n" + G01_B3


def test_a_cross_stanza_repeat_is_recorded_and_never_sent_to_a_repair(tmp_path):
    import json

    from .test_v06_stream import Run, scenario_with

    sc = scenario_with((G01_B3, G01_B3_AGAIN), name="again")
    run = Run(tmp_path, sc, tc(), engine="harness")
    assert run.final.status == "ready" and sc.repairs["stanza"] == 0
    teaching = json.loads((run.folder / "meta.json").read_text())["teaching"]
    assert teaching["cross_repeat"] == 1 and teaching["cross_repeat_at"][0]["stanza"] == "b3"
    assert teaching["cross_repeat_at"][0]["first"] == "b2" and "公差" not in json.dumps(teaching, ensure_ascii=False)
    # the strict compile of that script raises no [讲法] for it either
    case = v05.load_cases()["g01"]
    src = case.script.replace(G01_B3, G01_B3_AGAIN)
    assert check_script(tc(), src, text_material(case.problem), case.problem, True, None, None)
