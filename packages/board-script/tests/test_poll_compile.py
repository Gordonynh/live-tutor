"""WP6-B: compiling ``poll`` blocks in the exact tier (docs/V05-ARCH.md §3.4, §9.2 acceptance 1 and 10;
docs/handoff/V06-B.md). The lesson is the hand-written sample ``fixtures/scripts/p03-poll.bs`` (p03 with an open poll
after b2 and a choice poll after b3) against the golden p03 kernel result; every rule gets a positive and a
negative case by editing one line of it."""

from __future__ import annotations

import json

import pytest

from contracts import AnchorIndex, KernelResult, Lesson

from boardscript import ScriptError, compile, compile_detailed, lint
from boardscript.compiler import POLL_VERBS
from boardscript_testkit import GOLDEN, SCRIPTS, StubKernel, swap

SRC = (SCRIPTS / "p03-poll.bs").read_text(encoding="utf-8")
P03 = (SCRIPTS / "p03.bs").read_text(encoding="utf-8")


def _kernel() -> StubKernel:
    return StubKernel(KernelResult.model_validate(json.loads((GOLDEN / "p03.kernel.json").read_text(encoding="utf-8"))))


def _anchors() -> AnchorIndex:
    return AnchorIndex.model_validate(json.loads((GOLDEN / "d3.index.json").read_text(encoding="utf-8")))


def build(src: str = SRC, **kw) -> Lesson:
    return compile(src, _kernel(), _anchors(), **kw)


def errors(src: str, **kw) -> list[str]:
    return [str(d) for d in lint(src, _kernel(), _anchors(), **kw) if d.severity == "error"]


def edit(old: str, new: str, src: str = SRC) -> tuple[str, int]:
    return swap(src, old, new)


# ---------------------------------------------------------------- the sample


def test_the_sample_compiles_with_two_polls_and_no_warnings():
    out = compile_detailed(SRC, _kernel(), _anchors())
    assert out.diags == []
    polls = out.lesson.polls
    assert [(p.id, p.after, p.kind, p.wait_ms) for p in polls] == [("k1", "b2", "open", 30000), ("k2", "b3", "choice", 45000)]
    k1, k2 = polls
    assert [u.id for u in k1.ask] == ["poll.k1.ask.u1"] and [u.id for u in k1.right] == ["poll.k1.right.u1"]
    assert [u.id for u in k1.hint] == ["poll.k1.hint.u1"] and [u.id for u in k1.reveal] == ["poll.k1.reveal.u1"]
    assert k1.right[0].ops[0].id == "poll.k1.right.u1.1" and k1.right[0].ops[0].k == "text"
    assert k1.key.slot == "G.x1" and k1.key.expect.exact == "-1" and k1.key.expect.spoken == "负一"
    assert k1.opts == [] and k1.key.letter is None
    assert k2.key.slot == "G.down" and k2.key.letter == "A"
    assert set(k2.key.opts) == {"A", "B", "C"} and set(k2.key.why) == {"B", "C"}
    assert [(o.letter, o.tex) for o in k2.opts] == [("A", "(-1,1)"), ("B", "(-\\infty,-1)"), ("C", "(1,+\\infty)")]
    assert all(set(o.model_dump()) == {"letter", "tex", "spoken"} for o in k2.opts)  # no right flag on an option


def test_the_choice_card_is_the_first_op_of_the_first_question():
    k2 = build().polls[1]
    card = k2.ask[0].ops[0]
    assert card.k == "poll" and card.poll == "k2" and card.at == 0 and card.id == "poll.k2.ask.u1.1"
    assert [r.model_dump() for r in card.stem] == [{"t": "text", "s": "先猜一猜：函数在哪一段上单调递减？"}]
    assert card.opts == k2.opts
    assert build().polls[0].ask[0].ops == []  # an open poll has no card


def test_polls_follow_their_stanza_order_not_the_file_order():
    k2_block = SRC[SRC.index("poll k2"):SRC.index("stanza b4")]
    src = SRC.replace(k2_block, "")
    src = src.replace("qa _fallback", k2_block + "qa _fallback")  # written at the end of the file
    assert [p.id for p in build(src).polls] == ["k1", "k2"]


def test_without_polls_the_lesson_has_no_polls_key():
    lesson = build(P03)
    assert lesson.polls == [] and "polls" not in json.loads(lesson.model_dump_json())


def test_rule_6_counts_option_slots_as_used():
    # G.t3 is referenced only in qa q10; take it out there and make it an option instead
    src = SRC.replace("三次项是{=G.t3}，", "")
    assert any("ask t3 没有被引用过" in e for e in errors(src))
    src = src.replace("opt C {=G.i3}", "opt C {=G.t3}")
    assert not any("ask t3 没有被引用过" in e for e in errors(src))


# ---------------------------------------------------------------- after, count, verbs


def test_after_must_name_a_stanza():
    src, _ = edit("poll k1 after=b2", "poll k1 after=b9")
    assert any("after=b9 不是任何 stanza" in e for e in errors(src))
    src, _ = edit("poll k1 after=b2", "poll k1 after=q1")
    assert any("after=q1 不是任何 stanza" in e for e in errors(src))


def test_at_most_four_polls():
    k1 = SRC[SRC.index("poll k1"):SRC.index("stanza b3")]
    extra = "".join(k1.replace("poll k1 after=b2", f"poll k{i} after=b6") for i in (3, 4, 5))
    src = SRC.replace("# ---- 问答分支", extra + "# ---- 问答分支")
    assert any("一课最多 4 个 poll" in e for e in errors(src))
    assert not any("一课最多" in e for e in errors(src, partial=True))


@pytest.mark.parametrize("verb", ["@1 page", "@1 wipe #k9", "@1 swap #k9 := x", "@1 view G yaw=10", "@1 pic D1.q1"])
def test_a_poll_sentence_has_no_rewrite_wipe_page(verb):
    src = SRC.replace("+ 对，@1较小的根就是{=G.x1}。\n@1 jot derive := $x_1=${=G.x1}",
                      f"+ 对，@1较小的根就是{{=G.x1}}。\n{verb}")
    assert any("poll 的句子里不能用" in e for e in errors(src))
    assert {"eq", "tab", "jot", "mark", "show", "pulse", "meas", "grid"} == POLL_VERBS


# ---------------------------------------------------------------- P1


def test_p1_the_exact_tier_wants_a_slot():
    src, line = edit("poll k1 after=b2 open expect={=G.x1}", "poll k1 after=b2 open expect=$-1$")
    assert any(e.startswith(f"第{line}行 [规则P1]") and "要写槽位" in e for e in errors(src))


def test_p1_the_value_is_a_number_set_or_interval():
    src, line = edit("expect={=G.x1}", "expect={=G.gx}")  # an expression
    assert any(e.startswith(f"第{line}行 [规则P1]") and "是 expr" in e for e in errors(src))
    src, _ = edit("expect={=G.x1}", "expect={=G.nope}")
    assert any("事实 G.nope 不存在" in e for e in errors(src))
    src, _ = edit("expect={=G.x1}", "expect={=G.x1:deg}")
    assert any("不是角" in e for e in errors(src))


# ---------------------------------------------------------------- P2


def test_p2_the_question_may_not_state_the_answer():
    src, line = edit("> 令导数等于零，你来算一算：较小的那个根是多少？", "> 较小的根是{=G.x1}吗？")
    assert any(e.startswith(f"第{line}行 [规则P2]") and "问题句" in e for e in errors(src))
    src, line = edit("> 令导数等于零，你来算一算：较小的那个根是多少？", "> 是不是负一？")  # by hand, in words
    assert any(e.startswith(f"第{line}行 [规则P2]") and "负一" in e for e in errors(src))


def test_p2_nor_may_the_hint_in_words_or_on_the_board():
    src, line = edit("- 提示一下：让括号里的两个因式分别等于零。", "- 提示一下：@1看这个因式。\n@1 jot derive := $x_1=${=G.x1}")
    assert any(e.startswith(f"第{line}行 [规则P2]") and "提示句" in e for e in errors(src))
    src, _ = edit("- 提示一下：让括号里的两个因式分别等于零。", "- 提示一下：答案是负数。")  # no value: fine
    assert errors(src) == []


def test_p2_the_reveal_must_state_it():
    old = "= 我们一起看：@1x 加一等于零，就得到 x 等于{=G.x1}。\n@1 jot derive := $x_1=${=G.x1}\n"
    src = SRC.replace(old, "= 我们一起看：让 x 加一等于零。\n")
    line = SRC[:SRC.index(old)].count("\n") + 1
    assert any(e.startswith(f"第{line}行 [规则P2]") and "揭晓句" in e for e in errors(src))


def test_p2_a_choice_reveal_may_name_the_letter_only():
    src, _ = edit("= 正确的是 A，就是{=G.down}，这一段导数是负的。", "= 正确的是 A，这一段导数是负的。")
    assert errors(src) == []
    src, line = edit("= 正确的是 A，就是{=G.down}，这一段导数是负的。", "= 这一段导数是负的。")
    assert any(e.startswith(f"第{line}行 [规则P2]") for e in errors(src))


# ---------------------------------------------------------------- P3


def test_p3_the_answer_may_not_come_before_the_question():
    # p03's own order: the roots are said in b2, then the poll asks for the smaller one
    k1 = SRC[SRC.index("poll k1"):SRC.index("stanza b3")]
    src = SRC.replace(k1, "").replace("stanza b4 第一问", k1.replace("after=b2", "after=b3") + "stanza b4 第一问")
    errs = errors(src)
    assert any("[规则P3] poll k1 跟在 stanza b3 后面" in e and "负一" in e and "stanza b3" in e for e in errs)


def test_p3_reads_titles_and_briefs_which_the_scheme_rail_shows_first():
    src, _ = edit("stanza b6 第二问：闭区间上的最值", "stanza b6 第二问：最小值是负一")
    assert any("[规则P3]" in e and "标题" in e for e in errors(src))
    src, _ = edit("brief 比较区间端点和极值点的函数值，定出最大值和最小值", "brief 端点负一处也取到最小值")
    assert any("[规则P3]" in e and "brief" in e for e in errors(src))


def test_p3_counts_the_interval_said_by_a_proof_slot_and_a_table():
    # the trend table (fig.grid) and {?G.s2} show (-1,1) before k2 when the table comes first
    k2 = SRC[SRC.index("poll k2"):SRC.index("stanza b4")]
    src = SRC.replace(k2, "").replace("stanza b5 画出图像", k2.replace("after=b3", "after=b4") + "stanza b5 画出图像")
    assert any("[规则P3] poll k2" in e for e in errors(src))


# ---------------------------------------------------------------- P4


def test_p4_options_are_distinct_and_exactly_one_is_right():
    src, _ = edit("opt C {=G.i3} why=右边这一段导数也是正的，函数在递增", "opt C {=G.i2} why=重复了")
    assert any("[规则P4]" in e and "同一个值" in e for e in errors(src))  # G.i2 = G.down
    src, _ = edit("opt A {=G.down}", "opt A {=G.dom}")
    assert any("[规则P4]" in e and "看不出哪个选项是对的" not in e and "没有一个选项等于期望答案" in e
               for e in errors(src.replace("poll k2 after=b3 choice", "poll k2 after=b3 choice expect={=G.down}")))


def test_p4_wrong_options_need_a_why_without_numbers_the_right_one_none():
    src, line = edit("opt B {=G.i1} why=这一段导数是正的，函数在递增", "opt B {=G.i1}")
    errs = errors(src.replace("poll k2 after=b3 choice", "poll k2 after=b3 choice expect={=G.down}"))
    assert any(e.startswith(f"第{line}行 [规则P4]") and "要写 why=" in e for e in errs)
    src, line = edit("opt B {=G.i1} why=这一段导数是正的，函数在递增", "opt B {=G.i1} why=在负二处导数是正的")
    assert any(e.startswith(f"第{line}行 [规则P4]") and "不能有数" in e for e in errors(src))
    src, line = edit("opt A {=G.down}", "opt A {=G.down} why=这是对的")
    errs = errors(src.replace("poll k2 after=b3 choice", "poll k2 after=b3 choice expect={=G.down}"))
    assert any(e.startswith(f"第{line}行 [规则P4]") and "不要写 why=" in e for e in errs)


def test_p4_without_expect_the_one_option_without_why_is_right():
    lesson = build(SRC.replace("poll k2 after=b3 choice", "poll k2 after=b3 choice expect={=G.down}"))
    assert lesson.polls[1].key.letter == "A"  # same as without expect=
    src, _ = edit("opt C {=G.i3} why=右边这一段导数也是正的，函数在递增", "opt C {=G.i3}")
    assert any("看不出哪个选项是对的" in e for e in errors(src))


def test_p4_options_are_slots_in_the_exact_tier():
    src, line = edit("opt C {=G.i3} why=右边这一段导数也是正的，函数在递增", "opt C $(1,2)$ why=随便写的")
    assert any(e.startswith(f"第{line}行 [规则P4]") and "要写槽位" in e for e in errors(src))


def test_errors_carry_lines_and_never_crash():
    with pytest.raises(ScriptError) as e:
        build(edit("poll k1 after=b2", "poll k1 after=b9")[0])
    assert all(d.line > 0 for d in e.value.diags)
