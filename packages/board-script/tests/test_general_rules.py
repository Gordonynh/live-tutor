"""WP5-D: the general tier of the compiler: vet calls, block marks, rules G1–G8 (docs/V05-ARCH.md §2.4.2, §2.5)."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, compile, compile_detailed, lint
from contracts import LessonScheme
from boardscript_testkit import FakeVetKernel, StubKernel, fact

PROBLEM = "等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 和前 10 项和 S_10。"

CALC = """\
fig W calc
  var n int > 0
  func a(n) = 2 + 3*(n - 1)
  let a1 = 2
  let d = 3
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  check a10 == 29
"""

NOCHECK = CALC.replace("  check a10 == 29\n", "")  # for tests that take the checked conclusion away (rule G5)

FACTS = {"W": {"a10": fact("a10", "29", spoken="二十九"), "s10": fact("s10", "155", spoken="一百五十五")}}


def script(body: str, head: str = "tier general\naim 求第十项和前十项和\n", calc: str = CALC) -> str:
    return f"lesson t1 等差数列\n{head}{calc}\n{body}\nqa _fallback\n> 这个问题我们课后再看。\n"


BASE = """\
stanza b1 求第十项
brief 用通项公式求第十项
> 先写通项公式，@1 代入得到第十项是 {=W.a10}。
@1 eq #c1 := a_n=a_1+(n-1)d
> 所以 @1 第十项就是它。
@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}
stanza b2 求和
brief 求前十项和
> 前十项和是 {=W.s10}。@1 写下来。
@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}
"""


VALUES = {"a_{10}": "29", "S_{10}": "155"}  # what the real vet layer binds through calc (a_{10} → a(10))


def kernel(**kw) -> FakeVetKernel:
    return FakeVetKernel(facts=kw.pop("facts", FACTS), values={**VALUES, **kw.pop("values", {})}, **kw)


def build(body: str = BASE, k: FakeVetKernel | None = None, **kw):
    k = k or kernel()
    return compile_detailed(script(body, **{x: kw.pop(x) for x in ("head", "calc") if x in kw}), k,
                            problem_text=PROBLEM, **kw), k


def ops(lesson):
    return [op for st in [*lesson.stanzas, *lesson.qas] for u in st.utts for op in u.ops]


def errors(body: str, k: FakeVetKernel | None = None, **kw) -> list[str]:
    with pytest.raises(ScriptError) as e:
        build(body, k, **kw)
    return [str(d) for d in e.value.diags]


# ---------------------------------------------------------------- tier, aim, brief, one vet call


def test_general_lesson_has_tier_aim_brief_and_marks():
    out, k = build()
    lesson = out.lesson
    assert lesson.tier == "general" and lesson.aim == "求第十项和前十项和"
    assert [s.brief for s in lesson.stanzas] == ["用通项公式求第十项", "求前十项和"]
    assert len(k.calls) == 1  # one vet call per compile
    basis, claims, budget = k.calls[0]
    assert budget == 20000 and set(basis.facts) == {"W.a10", "W.s10"}
    assert basis.problem == PROBLEM and "10" in basis.numbers
    assert [c.parts for c in claims] == [["a_n=a_1+(n-1)d"], ["a_{10}=29"], ["S_{10}=155"]]
    eq_op, jot1, jot2 = ops(lesson)
    assert (eq_op.vet, eq_op.vet_why) == ("open", "unbound")  # the fake cannot bind a_n: open, never ok
    assert jot1.vet == "ok" and jot1.vet_why is None  # slot-backed, ok claim
    assert jot2.vet == "ok"
    assert eq_op.tag == "c1" and jot1.tag == "k1"
    assert out.vet and all(v.state in ("ok", "open") for _, v in out.vet)


def test_exact_tier_lesson_has_no_marks_and_no_vet_call():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq #c1 := a_n=a_1+(n-1)d")
    k = kernel()
    lesson = compile(script(body, head="aim 求第十项和前十项和\n"), k, problem_text=PROBLEM)
    assert lesson.tier == "exact" and not k.calls
    assert all(op.vet is None for op in ops(lesson))
    assert "tier" not in lesson.model_dump(mode="json")


def test_general_tier_needs_a_kernel_with_vet(golden):
    class NoVet:
        def __init__(self):
            self.inner = kernel()

        def evaluate(self, scene):
            return self.inner.evaluate(scene)

        def holds(self, scene, rel):
            return None

    msgs = errors(BASE, NoVet())
    assert any("没有 vet" in m and m.startswith("第2行") for m in msgs)


def test_vet_crash_leaves_everything_open_with_a_warning():
    out, _ = build(k=kernel(vet_error=RuntimeError("boom")), calc=NOCHECK)
    assert any("核验层出错" in w for w in out.lesson.warnings)
    marks = [op.vet for op in ops(out.lesson)]
    assert "ok" not in [m for m, op in zip(marks, ops(out.lesson)) if op.k == "math"]


def test_budget_is_passed_through():
    _, k = build(vet_budget_ms=800)
    assert k.calls[0][2] == 800


# ---------------------------------------------------------------- G1: bad never reaches the board


def test_bad_claim_is_a_line_numbered_vet_error():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq #c1 := a_{10}=2+9\\times 3=28")
    msgs = errors(body)
    bad = [m for m in msgs if "[核验]" in m]
    assert len(bad) == 1 and bad[0].startswith("第16行 [核验] eq「a_{10}=2+9\\times 3=28」不成立：")
    assert "左边等于 29，右边等于 28" in bad[0]


def test_bad_counter_comes_from_the_kernel():
    k = kernel(verdicts={"x^2-4x+3=(x-1)(x-3)^2": {"state": "bad", "counter": "丢掉了解 x=3"}})
    body = BASE.replace("a_n=a_1+(n-1)d", "x^2-4x+3=(x-1)(x-3)^2")
    msgs = errors(body, k)
    assert any("[核验]" in m and "丢掉了解 x=3" in m for m in msgs)


def test_lint_reports_vet_errors_without_raising():
    src = script(BASE.replace("a_n=a_1+(n-1)d", "2+3=6"))
    diags = lint(src, kernel(), problem_text=PROBLEM)
    assert any("[核验]" in d.msg for d in diags)


# ---------------------------------------------------------------- block composition (revision 4)


def test_text_number_outside_math_must_be_accounted_mixed_text():
    body = BASE.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}",
                        "@1 jot conclusion := 由 $a_{10}=29$ 得前十项和为 154")
    out, _ = build(body)
    jot = ops(out.lesson)[2]
    assert (jot.vet, jot.vet_why) == ("open", "text")


def test_text_number_found_in_ok_claim_side_is_fine():
    body = BASE.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}",
                        "@1 jot conclusion := 由 $a_{10}=2+27=29$ 知第十项是 29")
    out, _ = build(body)
    assert ops(out.lesson)[2].vet == "ok"
    # FIX5 #7: the prose says 29 is the tenth term, but no claim of the block names a_{10}
    body = BASE.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}",
                        "@1 jot conclusion := 由 $2+27=29$ 知第十项是 29")
    out, _ = build(body)
    assert (ops(out.lesson)[2].vet, ops(out.lesson)[2].vet_why) == ("open", "text")


def test_number_of_an_earlier_ok_block_is_accounted():
    body = BASE.replace("@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}", "@1 jot conclusion #k1 := $2+27=29$")
    body += "> 再看一遍。@1 好。\n@1 jot remark := $S_{10}=155$，其中 $27$ 是上面算的\n"
    out, _ = build(body)
    assert ops(out.lesson)[-1].vet == "ok"  # a formula number of an earlier ok block
    # FIX5 #7: a number in the prose of a block with claims must be one its own claims write
    prose = body.replace("其中 $27$ 是", "其中 27 是")
    last = ops(build(prose)[0].lesson)[-1]
    assert (last.vet, last.vet_why) == ("open", "text")
    alone = BASE + "> 再看一遍。@1 好。\n@1 jot remark := 第十项是 29\n"
    last = ops(build(alone)[0].lesson)[-1]
    assert (last.vet, last.vet_why) == ("open", "text")  # numbers but nothing checkable of its own


def test_relation_word_in_own_text_makes_the_block_open():
    body = BASE.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}",
                        "@1 jot conclusion := 数列单调递增，$S_{10}=${=W.s10}")
    out, _ = build(body)
    jot = ops(out.lesson)[2]
    assert (jot.vet, jot.vet_why) == ("open", "text")


def test_plain_words_get_no_mark():
    body = BASE + "> 记住方法。@1 好。\n@1 jot remark := 先写通项，再代入\n"
    out, _ = build(body)
    assert ops(out.lesson)[-1].vet is None


def test_a_restatement_of_the_problem_gets_no_mark():
    """2026-12-13: a block without claims whose numbers are all the problem's, prose numbers written with the problem's
    own measure word, restates the data (nothing derived, nothing to check): no mark, like plain words. A number the
    problem does not have, a prose number the problem does not write that way, or a relation word keeps it open."""
    def last(jot: str):
        op = ops(build(BASE + f"> 再看题。@1 好。\n@1 jot derive := {jot}\n")[0].lesson)[-1]
        return op.vet, op.vet_why

    assert last("已知首项 $a_1$ 是 2，公差是 3，求前 10 项和") == ("open", "text")  # 「是 2」: no measure word
    assert last("求 $a_{10}$ 和前 10 项和") == (None, None)  # 「10 项」 as the problem writes it
    assert last("求前 12 项和") == ("open", "text")  # not a number of the problem
    assert last("求前 3 项和") == ("open", "text")  # a number of the problem, but not of 「…项」
    assert last("等差数列单调，求前 10 项和") == ("open", "text")  # a relation word


def test_a_condition_is_no_claim_but_the_condition_of_the_claims_after_it():
    """2026-12-13 (g03): 「$n\\ge2$ 时，$a_n=…$」「若 $x>0$，则 …」 — the relation before 时 (or after 当 / 若 up to 时 / ， / 则) is
    the condition of the claims after it in the block, up to the end of the sentence; a bracket after a relation is its
    condition; a relation asked about (「检验 $n=1$ 是否适用」) is no claim. The kernel gets the condition in
    ``Claim.when``."""
    def claims_of(jot: str):
        _, k = build(BASE + f"> 再看。@1 好。\n@1 jot derive := {jot}\n")
        return [(c.parts, c.when) for c in k.calls[-1][1] if c.line == k.calls[-1][1][-1].line]

    assert claims_of(r"$n\ge2$ 时，$a_n=3n-1$") == [(["a_n=3n-1"], [r"n\ge2"])]
    assert claims_of(r"当 $n=1$ 时 $a_1=2$，$a_2=5$") == [(["a_1=2", "a_2=5"], ["n=1"])]  # ，-joined: one claim
    assert claims_of(r"若 $n>1$，则 $a_n>2$") == [(["a_n>2"], ["n>1"])]
    assert claims_of(r"$n>3$ 或 $n<2$ 时 $a_n\ne8$") == [([r"a_n\ne8"], [r"n>3 \text{或} n<2"])]
    assert claims_of(r"$n\ge2$ 时 $a_n=3n-1$。另有 $a_1=2$") == [(["a_n=3n-1"], [r"n\ge2"]), (["a_1=2"], [])]
    assert claims_of(r"$a_n=a_{n-1}+3\ (n\geq2)$") == [(["a_n=a_{n-1}+3"], [r"n\geq2"])]
    assert claims_of(r"检验 $n=1$ 是否适用，$a_1=2$") == [(["a_1=2"], [])]


def test_a_condition_without_a_claim_keeps_its_numbers():
    """The other direction: a condition no claim is stated under (「先求首项 → $n\\ge2$ 时相减」) is no claim, but its numbers
    are the block's own, so the block stays open (never a restatement of the problem); a continued line keeps the
    condition of the line it continues."""
    op = ops(build(BASE + "> 思路。@1 好。\n@1 jot headline := 先求首项 → $n\\ge2$ 时相减\n")[0].lesson)[-1]
    assert (op.vet, op.vet_why) == ("open", "text")
    op = ops(build(BASE + "> 思路。@1 好。\n@1 jot headline := 检验 $n=1$ 是否适用\n")[0].lesson)[-1]
    assert op.vet is None  # 1 is free: plain words
    _, k = build(BASE + "> 写。@1 好。\n@1 eq := a_n=S_n-S_{n-1}\\ (n\\geq2)\n> 再写。@1 好。\n@1 eq := =3n-1\n")
    tail = k.calls[-1][1][-2:]
    assert [(c.parts, c.when) for c in tail] == [(["a_n=S_n-S_{n-1}"], [r"n\geq2"]), (["S_n-S_{n-1} =3n-1"], [r"n\geq2"])]


def test_a_quoted_prose_number_next_to_a_claim_needs_the_problems_words():
    """FIX5 #7 with problem quotes: in a block with claims a prose number is backed only when the problem writes it with
    the same two characters after it (「前 10 项和」); 「前 10 个数的和」 does not quote it."""
    def last(jot: str):
        op = ops(build(BASE + f"> 写结论。@1 好。\n@1 jot conclusion := {jot}\n")[0].lesson)[-1]
        return op.vet, op.vet_why

    assert last("前 10 项和是 {=W.s10}") == ("ok", None)
    assert last("前 10 个数的和是 {=W.s10}") == ("open", "text")


def test_a_term_definition_may_use_relation_words():
    """A ``jot term`` defines a word: its relation words (独立, 相等) describe the notion, not the problem's objects."""
    body = BASE + "> 先说概念。@1 好。\n@1 jot term := 等差数列 | 相邻两项的差都相等\n"
    assert ops(build(body)[0].lesson)[-1].vet is None
    body = BASE + "> 先说概念。@1 好。\n@1 jot remark := 相邻两项的差都相等\n"
    assert ops(build(body)[0].lesson)[-1].vet == "open"


def test_a_space_between_a_relation_and_its_value_slot_keeps_one_claim():
    """2026-12-13 (g09 「排法数 $C_5^3=$ {=W.m}」 was open / parse: the space cut 「C_5^3=」 from its value)."""
    k = kernel(verdicts={"a_{10}=29": {"state": "ok", "sides": ["29"]}})
    body = BASE.replace("所以 $a_{10}=${=W.a10}", "所以 $a_{10}=$ {=W.a10}")
    out, k = build(body, k)
    assert ["a_{10}=29"] in [c.parts for c in k.calls[0][1]]
    assert ops(out.lesson)[1].vet == "ok"


def test_open_claim_opens_the_block_with_its_reason():
    k = kernel(verdicts={"a_{10}=29": {"state": "open", "why": "timeout"}})
    out, _ = build(k=k, calc=NOCHECK)
    assert (ops(out.lesson)[1].vet, ops(out.lesson)[1].vet_why) == ("open", "timeout")


def test_or_joined_math_segments_are_one_claim():
    k = kernel(verdicts={"x=1|x=3": {"state": "ok", "sides": ["1", "3"]}})
    body = BASE + "> 解方程。@1 得到两个根。\n@1 jot derive := $x=1$ 或 $x=3$\n"
    out, k = build(body, k)
    claim = k.calls[0][1][-1]
    assert claim.parts == ["x=1", "x=3"] and claim.join == "any"
    assert ops(out.lesson)[-1].vet == "ok"


# ---------------------------------------------------------------- chains and continuations


def test_consecutive_eq_lines_chain_and_continuation_gets_last_side():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq #c1 := a_n=a_1+(n-1)d\n@1 eq := =3n-1")
    _, k = build(body)
    c1, c2 = k.calls[0][1][:2]
    assert c2.parts == ["a_1+(n-1)d =3n-1"] and c2.prev == c1.id and c1.prev is None


def test_implication_splits_into_steps_and_jot_breaks_the_default_chain():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d",
                        "@1 eq := x^2-4x+3=0 \\Rightarrow (x-1)(x-3)=0\n@1 eq := x-1=0")
    _, k = build(body)
    a, b, c = k.calls[0][1][:3]
    assert (a.parts, b.parts, c.parts) == (["x^2-4x+3=0"], ["(x-1)(x-3)=0"], ["x-1=0"])
    assert b.prev == a.id and c.prev == b.id
    body2 = body.replace("@1 eq := x-1=0", "@1 jot remark := 于是\n@1 eq := x-1=0")
    _, k2 = build(body2)
    last = [c for c in k2.calls[0][1] if c.parts == ["x-1=0"]][0]
    assert last.prev is None


def test_named_chain_links_across_other_lines():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d",
                        "@1 eq chain=L := x+1=3\n@1 jot remark := 另一方面\n@1 eq chain=L := x=2")
    _, k = build(body)
    first = [c for c in k.calls[0][1] if c.parts == ["x+1=3"]][0]
    second = [c for c in k.calls[0][1] if c.parts == ["x=2"]][0]
    assert second.prev == first.id


def test_premise_chain_shows_no_tick():
    """chain_premise: the head was copied wrong; the kernel keeps every step open (premise)."""
    k = kernel(verdicts={"x^2-4x-3=0": {"state": "open", "why": "premise"},
                         "x=2\\pm\\sqrt{7}": {"state": "open", "why": "premise"}})
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq := x^2-4x-3=0\n@1 eq := x=2\\pm\\sqrt{7}")
    out, k = build(body, k)
    maths = [op for op in ops(out.lesson) if op.k == "math"]
    assert [(m.vet, m.vet_why) for m in maths] == [("open", "premise"), ("open", "premise")]
    assert k.calls[0][1][1].prev == k.calls[0][1][0].id


def test_continuation_without_a_formula_before_is_an_error():
    body = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq := =3n-1")
    assert any("前面没有公式可接" in m for m in errors(body))


# ---------------------------------------------------------------- G2 / G8 on the narration


def test_g2_number_said_but_nowhere_is_an_error():
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 所以 @1 第十项是七十七。")
    msgs = errors(body)
    assert any(m.startswith("第17行 [规则2] 讲稿说了『七十七』，板上和题目里都没有这个数") for m in msgs)


def test_g2_number_said_before_the_sentence_that_writes_it_says_so():
    """2026-12-13: a number said a sentence before the eq that writes it is still an error (先写后说), but the message
    says it is written later, so the repair moves the eq up instead of guessing (prep counts it as ``2:said_early``)."""
    early = BASE.replace("> 所以 @1 第十项就是它。", "> 第十项是二加二十七。\n> @1 写出来。\n@1 eq := 2+27=29")
    msgs = errors(early)
    assert any("讲稿说了『二十七』" in m and "后面的句子才写上板" in m for m in msgs), msgs
    never = BASE.replace("> 所以 @1 第十项就是它。", "> 第十项是二加二十七。")  # never written: the old message
    msgs = errors(never)
    assert any("讲稿说了『二十七』" in m and "后面的句子" not in m for m in msgs), msgs


def test_g2_numbers_from_problem_and_slots_are_free():
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 首项是二，公差是三，@1 第十项是二十九。")
    out, _ = build(body)
    assert all(u.vet is None for u in out.lesson.stanzas[0].utts)


def test_g2_nearby_number_far_away_marks_the_sentence_open():
    """a 十等于二十八: 28 only on the board of another stanza → open, not an error."""
    body = BASE + """\
stanza b3 回顾
brief 回头看
> 再说一遍，@1 a 十等于二十八。
@1 jot remark := 好
"""
    body = body.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}",
                        "@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}，$4\\times 7=28$")
    out, _ = build(body)
    utt = out.lesson.stanzas[2].utts[0]
    assert utt.vet == "open"


def test_g2_number_in_this_sentences_ok_block_is_fine():
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 所以 @1 二加二十七等于二十九。") \
        .replace("@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}", "@1 jot conclusion #k1 := $2+27=29$")
    out, _ = build(body)
    assert out.lesson.stanzas[0].utts[1].vet is None


def test_g2_number_only_in_an_open_claim_marks_the_sentence_open():
    k = kernel(verdicts={"x=7": {"state": "open", "why": "unbound", "sides": ["7"]}})
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 所以 @1 x 等于七。") \
        .replace("@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}", "@1 jot conclusion #k1 := 所以 $x=7$")
    out, _ = build(body, k, calc=NOCHECK)
    assert out.lesson.stanzas[0].utts[1].vet == "open"


def test_g8_property_without_proof_or_ok_block_is_open():
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 所以数列单调递增，@1 第十项就是它。") \
        .replace("@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}", "@1 jot remark #k1 := 看图")
    out, _ = build(body, calc=NOCHECK)
    assert out.lesson.stanzas[0].utts[1].vet == "open"


def test_g8_property_with_an_ok_block_under_it_is_fine():
    body = BASE.replace("> 所以 @1 第十项就是它。", "> 公差大于零所以递增，@1 第十项就是它。")
    out, _ = build(body)
    assert out.lesson.stanzas[0].utts[1].vet is None


# ---------------------------------------------------------------- G4 / G5 / G6 / G7


OPEN_BODY = BASE.replace("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq #c1 := a_n=a_1+(n-1)d\n@1 eq := S_n=\\frac{n(a_1+a_n)}{2}")


def test_g4_too_many_open_claims_error_in_early_rounds_warning_last():
    msgs = errors(OPEN_BODY, open_rule="error")
    assert any("[规则G4] 板书的数学断言有 2/4 条未核验" in m for m in msgs)
    out, _ = build(OPEN_BODY)  # default: warn
    assert any("[规则G4]" in w for w in out.lesson.warnings)


def test_g4_in_a_streamed_check_faults_only_a_stanza_over_the_limit_itself():
    """Partial compile (the harness checks one stanza at a time): b1's open claims were accepted already, so b2, whose
    own claim checks out, is not sent back for the lesson-wide share; b1 alone (the last stanza) still is, on its own
    line instead of the tier line."""
    msgs = [m for m in _partial(OPEN_BODY) if "G4" in m]
    assert not msgs
    b1_only = OPEN_BODY.split("stanza b2")[0]
    msgs = [m for m in _partial(b1_only) if "G4" in m]
    assert msgs and "这一段 2/3 条" in msgs[0] and not msgs[0].startswith("第2行") and not msgs[0].startswith("第3行")


def _partial(body: str) -> list[str]:
    try:
        build(body, open_rule="error", partial=True)
    except ScriptError as e:
        return [str(d) for d in e.diags]
    return []


def test_g4_quiet_under_the_limit():
    out, _ = build()
    assert not any("G4" in w for w in out.lesson.warnings)


def test_g5_conclusion_must_match_the_checked_answer():
    body = BASE.replace("@1 jot conclusion #k1 := 所以 $a_{10}=${=W.a10}", "@1 jot conclusion #k1 := 代入即可") \
        .replace("> 先写通项公式，@1 代入得到第十项是 {=W.a10}。", "> 先写通项公式，@1 代入。")
    msgs = errors(body)
    assert any("[规则G5]" in m and "W.a10" in m and m.startswith("第11行") for m in msgs)


def test_g5_with_scheme_looks_at_recap_and_last_solve():
    scheme = LessonScheme.model_validate({
        "aim": "求第十项和前十项和", "answer": "W.s10",
        "parts": [{"id": "b1", "title": "求第十项", "brief": "用通项公式求第十项", "kind": "solve", "facts": ["W.a10"]},
                  {"id": "b2", "title": "求和", "brief": "求前十项和", "kind": "recap", "facts": ["W.s10"]}]})
    out, _ = build(scheme=scheme)
    assert out.lesson.stanzas[1].brief == "求前十项和"
    body = BASE.replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}", "@1 jot conclusion := 求和完毕")
    body = body.replace("> 前十项和是 {=W.s10}。", "> 求和。")
    msgs = errors(body, scheme=scheme)
    assert any("[规则G5]" in m and "W.s10" in m and "recap" in m for m in msgs)


def test_g5_dual_differ_wants_an_open_conclusion():
    facts = {"W": {"a10": fact("a10", "29", spoken="二十九", vet="open", vet_why="model"),
                   "s10": fact("s10", "155", spoken="一百五十五")}}
    out, _ = build(k=kernel(facts=facts, dual={"W": "differ"}))
    jot = ops(out.lesson)[1]
    assert (jot.vet, jot.vet_why) == ("open", "model")
    assert out.lesson.stanzas[0].utts[0].vet == "open"  # the sentence says the open answer by its slot
    assert out.lesson.figs["W"].dual == "differ"


def test_g6_coordinates_outside_a_diagram():
    body = BASE + "> 看这个点。@1 好。\n@1 jot remark := 点 (1, 2) 在直线上\n"
    assert any("[规则G6]" in m for m in errors(body))


def test_g7_plain_number_cell_not_found_opens_the_table():
    body = BASE + "> 列表。@1 好。\n@1 tab := 项 | 值 / 甲 | 37\n"
    out, _ = build(body)
    tab = ops(out.lesson)[-1]
    assert tab.k == "tab" and (tab.vet, tab.vet_why) == ("open", "text")


def test_g7_bound_table_checks_every_cell_and_names_the_wrong_one():
    vals = {"a_{1}": "2", "a_{2}": "5", "a_{3}": "8"}
    body = BASE + "> 列表。@1 好。\n@1 tab #t := n | 1 | 2 | 3 / a_n | 2 | 5 | 9\n"
    msgs = errors(body, kernel(values=vals))
    assert any("[核验] 表格第2行第4格「a_{3}=9」不成立：左边等于 8，右边等于 9" in m for m in msgs)
    ok_body = body.replace("| 9", "| 8")
    out, k = build(ok_body, kernel(values=vals))
    assert [c.parts[0] for c in k.calls[0][1][-3:]] == ["a_{1}=2", "a_{2}=5", "a_{3}=8"]
    assert ops(out.lesson)[-1].vet == "ok"


def test_g7_column_heads_bind_too():
    vals = {"a(1)": "2", "a(2)": "5"}
    body = BASE + "> 列表。@1 好。\n@1 tab := n | a(n) / 1 | 2 / 2 | 5\n"
    _, k = build(body, kernel(values=vals))
    assert [c.parts[0] for c in k.calls[0][1][-2:]] == ["a(1)=2", "a(2)=5"]


# ---------------------------------------------------------------- rules 1, 3, 4, 5, 6 still hold


def test_rule5_no_chinese_in_a_formula():
    body = BASE.replace("a_n=a_1+(n-1)d", "a_n=首项")
    assert any("[规则5]" in m for m in errors(body))


def test_rule6_unused_ask():
    body = BASE.replace("> 前十项和是 {=W.s10}。@1 写下来。", "> 前十项和。@1 写下来。") \
        .replace("@1 jot conclusion := 前十项和 $S_{10}=${=W.s10}", "@1 jot conclusion := 前十项和")
    assert any("[规则6]" in m and "s10" in m for m in errors(body))


def test_rule1_unknown_fact():
    body = BASE.replace("{=W.s10}。", "{=W.s9}。")
    assert any("[规则1]" in m and "W.s9" in m for m in errors(body))


def test_rule4_mark_quote_must_match():
    body = BASE + "> 注意这里。@1 看。\n@1 mark #c1 ~\"(n+1)d\" ring\n"
    assert any("[规则4]" in m and "(n+1)d" in m for m in errors(body))


def test_rule3_unproved_relation_slot():
    from contracts import Proof
    k = kernel()
    real = k.evaluate

    def evaluate(scene):
        res = real(scene)
        res.proofs["q"] = Proof(name="q", expr="gt(s10,100)", status="unknown", spoken="和大于一百", board="和大于 100")
        return res

    k.evaluate = evaluate
    body = BASE.replace("> 前十项和是 {=W.s10}。", "> 前十项和是 {=W.s10}，{?W.q}。")
    assert any("[规则3]" in m for m in errors(body, k))


def test_rule2_still_applies_to_calc_constants():
    calc = CALC.replace("let d = 3", "let d = 4")
    assert any("[规则2] let 行里的数 4" in m for m in errors(BASE, calc=calc))


def test_template_stub_kernel_still_compiles_exact_lessons(source, kernel, anchors):
    lesson = compile(source("p01"), kernel("p01"), anchors("p01"))
    assert lesson.tier == "exact"
    assert isinstance(kernel("p01"), StubKernel)
