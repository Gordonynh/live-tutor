"""WP6-B: ``swap #tag`` / ``wipe #tag`` / ``page`` (docs/V05-ARCH.md §4.4), tag references from poll sentences, and
the imported names of a live answer's ``% `` calc block (docs/handoff/V06-A.md §5.3)."""

from __future__ import annotations

import pytest

from boardscript import compile_detailed, lint
from boardscript_testkit import FakeVetKernel, fact

PROBLEM = "已知等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 及前 10 项和 S_10。"
VALUES = {"a_{10}": "29", "S_{10}": "155", "a_1": "2", "d": "3", "a_n": "29"}
HEAD = r"""lesson g 等差数列
tier general
fig W calc
  var n int > 0
  func a(n) = 2 + 3*(n - 1)
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  ask s = solve(lt(n^2 - 4*n + 3, 0), n)

stanza b1 第十项
> 令 n 等于十，@1第十项是{=W.a10}。
@1 eq #c1 := a_{10}=3\times10-1={=W.a10}
> @1先记一句话。
@1 jot derive #k1 := 这是**第十项**
"""
TAIL = r"""
stanza b9 前十项和
> 前十项和是@1{=W.s10}，解集是{=W.s}。
@1 eq := S_{10}={=W.s10}

qa _fallback
> 我们接着讲。
"""


def kernel() -> FakeVetKernel:
    facts = {"a10": fact("a10", "29", spoken="二十九"), "s10": fact("s10", "155", spoken="一百五十五"),
             "s": fact("s", "Interval.open(1, 3)", kind="interval", latex="(1,3)", spoken="一到三")}
    return FakeVetKernel(facts={"W": facts, "Z": {"u": fact("u", "59", spoken="五十九")}}, values=VALUES)


def build(body: str, src_head: str = HEAD, **kw):
    return compile_detailed(src_head + body + TAIL, kernel(), problem_text=PROBLEM, **kw)


def errors(body: str, src_head: str = HEAD, **kw) -> list[str]:
    return [str(d) for d in lint(src_head + body + TAIL, kernel(), problem_text=PROBLEM, **kw) if d.severity == "error"]


def ops(lesson, kind: str):
    return [op for st in lesson.stanzas for u in st.utts for op in u.ops if op.k == kind]


# ---------------------------------------------------------------- swap


def test_swap_rewrites_a_formula_block_and_the_new_formula_is_vetted():
    out = build("> 化简以后，@1只留下结果。\n@1 swap #c1 := a_{10}={=W.a10}\n")
    (op,) = ops(out.lesson, "swap")
    assert op.tag == "c1" and op.tex == "a_{10}=29" and op.runs is None and op.vet == "ok"
    assert op.id == "b1.u3.1"


def test_swap_rewrites_a_text_block_with_inline_emphasis():
    out = build("> @1改一下。\n@1 swap #k1 := 这是**第十项**的值 {=W.a10}\n")
    (op,) = ops(out.lesson, "swap")
    assert op.tex is None and [(r.t, r.s, r.mark) for r in op.runs] == [
        ("text", "这是", None), ("text", "第十项", "stress"), ("text", "的值 ", None), ("math", "29", None)]
    assert any("强调记号没有配对" in e for e in errors("> @1改一下。\n@1 swap #k1 := 这是**第十项\n"))


def test_swap_of_a_formula_is_a_whole_formula():
    assert any("swap 的新内容要写完整的式子" in e for e in errors("> @1接着写。\n@1 swap #c1 := =29\n"))


def test_swap_needs_a_jot_or_eq_block_written_before():
    assert any("标签 #zz 还没有定义：swap 只能改写" in e for e in errors("> @1改。\n@1 swap #zz := x=1\n"))
    tab = "> @1列表。\n@1 tab #t := n | 1 / a_n | 2\n> @1改表。\n@1 swap #t := n | 2\n"
    assert any("#t 是表格；swap 只能改写 jot 或 eq 写出的块" in e for e in errors(tab))
    later = "> @1先改@2再写。\n@2 eq #c9 := a_{10}={=W.a10}\n@1 swap #c9 := a_{10}={=W.a10}\n"
    assert any("swap #c9 的提示点在这个块写出之前" in e for e in errors(later))


def test_exact_tier_swap_obeys_rule_2():
    head = HEAD.replace("tier general\n", "")
    errs = errors("> @1改一下。\n@1 swap #c1 := a_{10}=31\n", head)
    assert any("[规则2] swap 里的数字 31 没有出现在题目原文里" in e for e in errs)


def test_mark_after_a_swap_quotes_the_new_content():
    body = "> 化简，@1只留下结果。\n@1 swap #c1 := a_{10}={=W.a10}\n> @1看这里。\n@1 mark #c1 ~\"a_{10}=29\"\n"
    assert errors(body) == []
    old = body.replace('~"a_{10}=29"', '~"3\\times10-1"')
    assert any("[规则4]" in e and "没有精确匹配" in e for e in errors(old))


# ---------------------------------------------------------------- wipe and page


def test_wipe_removes_a_block_and_nothing_uses_it_afterwards():
    out = build("> @1擦掉。\n@1 wipe #k1\n")
    (op,) = ops(out.lesson, "wipe")
    assert op.tag == "k1" and op.k == "wipe"
    after = "> @1擦掉。\n@1 wipe #k1\n> @1再标。\n@1 mark #k1 ~\"第十项\"\n"
    assert any("#k1 在第" in e and "已经擦掉了（wipe），mark 不能再用它" in e for e in errors(after))
    again = "> @1擦掉。\n@1 wipe #k1\n> @1再擦。\n@1 wipe #k1\n"
    assert any("wipe 不能再用它" in e for e in errors(again))
    assert any("wipe 只能擦掉" in e for e in errors("> @1擦。\n@1 wipe #nope\n"))


def test_page_turns_the_board_and_the_old_blocks_are_gone():
    out = build("\nstanza b2 换页\n> @0好，换一页。\n@0 page\n")
    (op,) = ops(out.lesson, "page")
    assert op.id == "b2.u1.1" and op.at == 0
    gone = "\nstanza b2 换页\n> @0好，换一页。@1再看。\n@0 page\n@1 mark #c1\n"
    assert any("换页（page）之前" in e for e in errors(gone))
    fresh = "\nstanza b2 换页\n> @0好，换一页。@1写。@2标。\n@0 page\n@1 jot derive #k2 := 新的一页\n@2 mark #k2\n"
    assert errors(fresh) == []


@pytest.mark.parametrize("line", ["@1 swap #k1 := x", "@1 wipe #k1", "@1 page"])
def test_qa_branches_do_not_rewrite_wipe_or_page(line):
    src = HEAD + TAIL.replace("qa _fallback\n> 我们接着讲。", f"qa q1 为什么\n> @1因为。\n{line}\n\nqa _fallback\n> 我们接着讲。")
    errs = [str(d) for d in lint(src, kernel(), problem_text=PROBLEM) if d.severity == "error"]
    assert any("qa 分支里不能用" in e for e in errs)


def test_v05_scripts_with_the_new_verbs_no_longer_crash():
    # before WP6-B these raised IndexError inside the compiler (V06-A §0)
    for body in ("> @1a。\n@1 swap #c1 := a_{10}={=W.a10}\n", "> @1a。\n@1 wipe #c1\n", "> @0a。\n@0 page\n"):
        build(body)


# ---------------------------------------------------------------- tags seen from a poll

POLL = r"""
poll k1 after=b1 open expect={=W.s10}
> 你来算：前十项和是多少？
@0 mark #c1
+ 对，就是{=W.s10}。
- 提示：首项加末项。
= 前十项和等于{=W.s10}。
"""


def test_a_poll_marks_the_blocks_of_its_stanza():
    out = build(POLL)
    assert [op.k for op in out.lesson.polls[0].ask[0].ops] == ["line.mark"]


def test_a_poll_does_not_mark_a_block_written_after_its_stanza():
    body = "\nstanza b2 再写\n> @1写一块。\n@1 jot derive #k5 := 后面的块\n" + POLL.replace("@0 mark #c1", "@0 mark #k5")
    assert any("poll 的句子里的 mark 只能指向它跟着的那一段及以前" in e for e in errors(body))


def test_a_poll_does_not_mark_a_block_wiped_before_it():
    body = "> @1擦掉。\n@1 wipe #c1\n" + POLL
    assert any("已经擦掉了（wipe）" in e for e in errors(body))


def test_a_stanza_does_not_mark_a_block_a_poll_wrote():
    body = POLL.replace("+ 对，就是{=W.s10}。", "+ 对，@1就是{=W.s10}。\n@1 jot derive #p1 := 答对了") + \
        "\nstanza b2 后来\n> @1标一下。\n@1 mark #p1\n"
    assert any("标签 #p1 还没有定义" in e for e in errors(body))


# ---------------------------------------------------------------- the live calc block (% lines)

LIVE = r"""
qa live1 现场回答
% let t = W.a10
% ask u = value(2*t + 1)
> 所以是{=Z.u}。
"""


def test_imported_names_are_defined_and_folded_into_lets_for_the_kernel():
    k = kernel()
    src = HEAD + TAIL + LIVE
    out = compile_detailed(src, k, problem_text=PROBLEM)
    z = next(sc for sc in k.scenes if sc.name == "Z")
    assert [(d.name, d.expr) for d in z.lets] == [("t", "29")]
    assert out.lesson.qas[-1].utts[0].say == "所以是五十九。"
    assert not any("还没有定义" in str(d) for d in out.diags)


def test_an_imported_fact_counts_as_used_and_must_be_a_number():
    head = HEAD.replace("> 令 n 等于十，@1第十项是{=W.a10}。\n@1 eq #c1 := a_{10}=3\\times10-1={=W.a10}\n",
                        "> 令 n 等于十，@1算第十项。\n@1 eq #c1 := a_n=3n-1\n")
    errs = [str(d) for d in lint(head + TAIL + LIVE, kernel(), problem_text=PROBLEM) if d.severity == "error"]
    assert not any("ask a10 没有被引用过" in e for e in errs)
    bad = LIVE.replace("% let t = W.a10", "% let t = W.s")
    errs = [str(d) for d in lint(HEAD + TAIL + bad, kernel(), problem_text=PROBLEM) if d.severity == "error"]
    line = (HEAD + TAIL + bad).splitlines().index("% let t = W.s") + 1
    assert any(e.startswith(f"第{line}行") and "W.s 不是一个数" in e for e in errs)
