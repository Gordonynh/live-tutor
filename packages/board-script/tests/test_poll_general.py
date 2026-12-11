"""WP6-B: polls in the general tier, the scheme ↔ poll correspondence and ``partial=True`` (docs/V05-ARCH.md §3.4,
§3.5; revisions 1 and 11). A fake kernel with vet (``FakeVetKernel``) stands in for the real one."""

from __future__ import annotations

import pytest

from contracts import LessonScheme

from boardscript import ScriptError, compile_detailed, lint
from boardscript_testkit import FakeVetKernel, fact

PROBLEM = "已知等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 及前 10 项和 S_10。"
VALUES = {"a_{10}": "29", "S_{10}": "155", "a_1": "2", "d": "3"}
HEAD = r"""lesson g 等差数列
tier general
aim 求第十项和前十项和
fig W calc
  var n int > 0
  func a(n) = 2 + 3*(n - 1)
  let a1 = 2
  let d = 3
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)

stanza b1 读题
brief 已知首项和公差
> 首项是二，公差是三，@1先把它们写下来。
@1 jot derive := 已知 $a_1=2$，$d=3$
"""
POLL = r"""
poll k1 after=b1 open expect={=W.a10}
> 先算一算：第十项是多少？
+ 对，@1就是{=W.a10}。
@1 eq := a_{10}={=W.a10}
- 提示：把十代进通项。
= 三乘十减一，@1等于{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}
"""
REST = r"""
stanza b2 第十项
brief 代入通项求第十项
> 令 n 等于十，@1第十项是{=W.a10}。
@1 eq #c1 := a_{10}=3\times10-1={=W.a10}

stanza b3 前十项和
brief 用求和公式
> 前十项和是@1{=W.s10}。
@1 eq := S_{10}={=W.s10}

qa _fallback
> 我们接着讲。
"""
SRC = HEAD + POLL + REST
SCHEME = {"aim": "求第十项和前十项和", "answer": "W.s10", "parts": [
    {"id": "b1", "title": "读题", "brief": "已知首项和公差", "kind": "read", "facts": [],
     "poll": {"expect": "W.a10", "kind": "open"}},
    {"id": "b2", "title": "第十项", "brief": "代入通项求第十项", "kind": "solve", "facts": ["W.a10"]},
    {"id": "b3", "title": "前十项和", "brief": "用求和公式", "kind": "recap", "facts": ["W.s10"]}]}


def kernel(**facts_over) -> FakeVetKernel:
    facts = {"a10": fact("a10", "29", spoken="二十九"), "s10": fact("s10", "155", spoken="一百五十五")}
    facts.update(facts_over)
    return FakeVetKernel(facts={"W": facts}, values=VALUES)


def scheme(**change) -> LessonScheme:
    data = {**SCHEME, "parts": [dict(p) for p in SCHEME["parts"]]}
    for pid, poll in change.items():
        next(p for p in data["parts"] if p["id"] == pid)["poll"] = poll
    return LessonScheme.model_validate(data)


def build(src: str = SRC, k: FakeVetKernel | None = None, **kw):
    return compile_detailed(src, k or kernel(), problem_text=PROBLEM, **kw)


def errors(src: str = SRC, k: FakeVetKernel | None = None, **kw) -> list[str]:
    return [str(d) for d in lint(src, k or kernel(), problem_text=PROBLEM, **kw) if d.severity == "error"]


# ---------------------------------------------------------------- the general tier


def test_a_general_poll_compiles_and_its_sentences_are_vetted():
    out = build()
    (k1,) = out.lesson.polls
    assert k1.key.slot == "W.a10" and k1.key.expect.spoken == "二十九"
    assert [op.vet for op in k1.right[0].ops] == ["ok"] and [op.vet for op in k1.reveal[0].ops] == ["ok"]
    assert all("[规则P" not in w for w in out.lesson.warnings)


def test_p1_an_answer_the_second_reading_did_not_confirm_is_refused():
    k = kernel(s10=fact("s10", "155", spoken="一百五十五", vet="open", vet_why="model"))
    poll = POLL.replace("expect={=W.a10}", "expect={=W.s10}").replace("先算一算：第十项是多少？", "前十项和是多少？")
    poll = poll.replace("对，@1就是{=W.a10}。\n@1 eq := a_{10}={=W.a10}", "对，@1就是{=W.s10}。\n@1 eq := S_{10}={=W.s10}")
    poll = poll.replace("三乘十减一，@1等于{=W.a10}。\n@1 eq := a_{10}=3\\times10-1={=W.a10}", "前十项和等于{=W.s10}。")
    src = HEAD + poll + REST
    errs = errors(src, k)
    assert any("[规则P1]" in e and "W.s10 没有被独立确认" in e for e in errs)
    assert not any("[规则P1]" in e for e in errors(src))  # confirmed: fine
    # the calc block's dual reading differed and the scheme names W.s10 as the answer: refused too
    k2 = kernel()
    k2.dual = {"W": "differ"}
    assert any("[规则P1]" in e for e in errors(src, k2, scheme=scheme(b1={"expect": "W.s10", "kind": "open"})))


def test_p1_a_literal_equal_to_a_fact_becomes_that_fact():
    (k1,) = build(SRC.replace("expect={=W.a10}", "expect=$29$")).lesson.polls
    assert k1.key.slot == "W.a10" and k1.key.expect.exact == "29"


def test_p1_another_literal_must_be_the_value_of_an_ok_claim():
    poll = POLL.replace("expect={=W.a10}", "expect=$31$").replace("{=W.a10}", "三十一")
    poll = poll.replace("@1 eq := a_{10}=三十一", "@1 eq := 3\\times10+1=31").replace(
        "@1 eq := a_{10}=3\\times10-1=三十一", "@1 eq := 3\\times10+1=31")
    out = build(HEAD + poll + REST)
    key = out.lesson.polls[0].key
    assert key.slot is None and key.expect.exact == "31" and key.expect.spoken == "三十一"
    lonely = poll.replace("@1 eq := 3\\times10+1=31", "@1 jot derive := 就是这个数")
    assert any("[规则P1]" in e and "$31$ 不是任何核验通过的式子的值" in e for e in errors(HEAD + lonely + REST))


def test_p1_an_unreadable_literal_is_refused():
    errs = errors(SRC.replace("expect={=W.a10}", "expect=$\\sqrt{2}$"))
    assert any("[规则P1]" in e and "读不出精确值" in e for e in errs)


def test_a_general_choice_may_use_readable_literal_distractors():
    poll = r"""
poll k1 after=b1 choice
> 第十项是哪一个？
opt A {=W.a10}
opt B $28$ why=少加了一个公差
opt C $30$ why=多加了一
+ 选对了。
- 再看看通项公式。
= 正确的是 A，{=W.a10}。
"""
    (k1,) = build(HEAD + poll + REST).lesson.polls
    assert k1.key.letter == "A" and [o.tex for o in k1.opts] == ["29", "28", "30"]
    assert k1.key.opts["B"].spoken == "二十八"
    same = poll.replace("opt C $30$", "opt C $29$")
    assert any("[规则P4]" in e and "同一个值" in e for e in errors(HEAD + same + REST))


# ---------------------------------------------------------------- scheme ↔ poll


def test_the_scheme_and_the_polls_correspond():
    assert errors(scheme=scheme()) == []
    assert any("[规则P] 课纲要求 b1 段讲完后提问" in e for e in errors(HEAD + REST, scheme=scheme()))
    errs = errors(scheme=scheme(b1={"expect": "W.s10", "kind": "open"}))
    assert any("课纲里 b1 段要问的是 W.s10" in e for e in errs)
    errs = errors(scheme=scheme(b1={"expect": "W.a10", "kind": "choice"}))
    assert any("课纲里 b1 段的提问是 choice" in e for e in errs)


def test_a_poll_the_scheme_does_not_ask_for_is_an_error():
    poll = POLL.replace("expect={=W.a10}", "expect={=W.s10}").replace("after=b1", "after=b2")
    poll = poll.replace("先算一算：第十项是多少？", "前十项和是多少？").replace("{=W.a10}", "{=W.s10}")
    poll = poll.replace("a_{10}={=W.s10}", "S_{10}={=W.s10}").replace("a_{10}=3\\times10-1={=W.s10}", "S_{10}={=W.s10}")
    src = HEAD + REST.replace("\nstanza b3", poll + "\nstanza b3")
    errs = errors(src, scheme=scheme())
    assert any("课纲里 b2 段后面没有提问" in e for e in errs)
    assert any("课纲要求 b1 段讲完后提问" in e for e in errs)


def test_a_poll_is_written_right_after_its_stanza_when_a_model_writes_the_lesson():
    src = HEAD + REST.replace("\nstanza b3", POLL + "\nstanza b3")  # after b2's sentences, but after=b1
    assert any("要紧跟在 stanza b1 后面写" in e for e in errors(src, scheme=scheme()))
    assert not any("要紧跟在" in e for e in errors(src))  # a hand-written lesson may put it anywhere


# ---------------------------------------------------------------- partial=True (streamed prep)

PREFIX = HEAD + POLL + "\nqa _fallback\n> 我们接着讲。\n"


def test_a_streamed_prefix_compiles_with_partial():
    out = build(PREFIX, scheme=scheme(), partial=True)
    assert [st.id for st in out.lesson.stanzas] == ["b1"] and [p.id for p in out.lesson.polls] == ["k1"]
    errs = errors(PREFIX, scheme=scheme())
    assert any("ask s10 没有被引用过" in e for e in errs)  # rule 6 …
    assert any("stanza 和课纲对不上" in e for e in errs)  # … and the whole scheme, when not partial


def test_partial_skips_the_qa_structure_and_the_missing_polls_of_later_parts():
    no_qa = HEAD + POLL
    assert errors(no_qa, scheme=scheme(), partial=True) == []
    assert any("缺少 qa _fallback" in e for e in errors(no_qa, scheme=scheme()))
    # a prefix without the scheme's poll of b1: the stream drops a poll that does not compile (poll_dropped)
    assert errors(HEAD, scheme=scheme(), partial=True) == []


def test_partial_still_checks_p1_to_p4():
    leak = PREFIX.replace("先算一算：第十项是多少？", "第十项是二十九吗？")
    assert any("[规则P2]" in e for e in errors(leak, scheme=scheme(), partial=True))


def test_partial_drops_rule_g5_which_needs_the_recap():
    two = HEAD + POLL + REST.split("\nstanza b3")[0] + "\nqa _fallback\n> 我们接着讲。\n"
    sch = LessonScheme.model_validate({**SCHEME, "parts": SCHEME["parts"][:2]})
    full = [str(d) for d in lint(two, kernel(), problem_text=PROBLEM, scheme=sch)]
    assert any("[规则G5]" in d for d in full)
    out = build(two, scheme=scheme(), partial=True)
    assert not any("[规则G5]" in w for w in out.lesson.warnings)


def test_partial_is_a_keyword_of_compile_and_lint():
    import boardscript

    lesson = boardscript.compile(PREFIX, kernel(), problem_text=PROBLEM, scheme=scheme(), partial=True)
    assert lesson.polls[0].id == "k1"
    with pytest.raises(ScriptError):
        boardscript.compile(PREFIX, kernel(), problem_text=PROBLEM, scheme=scheme())
