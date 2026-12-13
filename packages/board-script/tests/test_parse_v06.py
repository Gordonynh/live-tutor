"""v0.6 grammar (docs/V05-ARCH.md §3.3, §3.4, §4.4; handoff docs/handoff/V06-A.md): ``poll`` blocks (``>`` question,
``+`` right, ``-`` hint, ``=`` reveal, ``opt … why=``), the verbs ``swap`` / ``wipe`` / ``page``, and the
``% <calc statement>`` lines of a live answer with ``fold_imports``. Parse only: compiling these (rules P1–P4,
tag references, the live calc block's evaluation) is WP6-B's / WP6-K's work."""

from __future__ import annotations

import pytest

from contracts import CalcScene, Fact

from boardscript import ScriptError, parse
from boardscript.nodes import CalcImport, Opt, PollBlock, Slot
from boardscript.parser import LIVE_FIG, OPT_LETTERS, POLL_GROUPS, POLL_KINDS, VERBS, emphasis, fold_imports

HEAD = """lesson p08 等差数列
tier general
fig W calc
  var n int > 0
  var x real
  func a(n) = 2 + 3*(n - 1)
  ask a10 = value(a, 10)
  ask s = solve(lt(x^2 - 4*x + 3, 0), x)
stanza b4 通项
> 通项是三n减一。@1
@1 eq #k1 := a_n=3n-1
"""

OPEN = r"""poll k1 after=b4 open expect={=W.a10} wait=30
> 那你来算一下，第十项是多少？
+ 对，@1就是{=W.a10}。
@1 eq := a_{10}={=W.a10}
- 提示一下：把十代进通项公式。
= 我们一起算：@1三乘十减一，等于{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}
"""

CHOICE = r"""poll k2 after=b4 choice wait=45
> 这个不等式的解集是哪一个？
opt A {=W.s}
opt B $\{x\mid x<1\}$ why=把不等号方向弄反了
opt C $(-\infty, 1)$ why=忘了开口方向
+ 选对了。
- 再看看开口方向。
= 正确的是 A，{=W.s}。
"""

TAIL = """stanza b5 小结
> 好。
"""


def errors(src: str) -> list[tuple[int, str]]:
    with pytest.raises(ScriptError) as e:
        parse(src)
    return [(d.line, d.msg) for d in e.value.diags]


def one_error(src: str, line: int, *words: str) -> None:
    errs = errors(src)
    assert len(errs) == 1 and errs[0][0] == line, errs
    assert all(w in errs[0][1] for w in words), errs[0][1]


def line_of(src: str, start: str) -> int:
    return next(i for i, ln in enumerate(src.splitlines(), 1) if ln.strip().startswith(start))


# ------------------------------------------------------------------ poll blocks


def test_vocabulary():
    assert {"swap", "wipe", "page"} <= VERBS
    assert POLL_KINDS == ("open", "choice") and OPT_LETTERS == "ABCD"
    assert POLL_GROUPS == {">": "ask", "+": "right", "-": "hint", "=": "reveal"}
    assert LIVE_FIG == "Z"


def test_open_poll():
    script = parse(HEAD + OPEN + TAIL)
    assert [s.id for s in script.stanzas] == ["b4", "b5"] and script.qas == []
    (k1,) = script.polls
    assert isinstance(k1, PollBlock)
    assert (k1.id, k1.after, k1.kind, k1.wait, k1.line) == ("k1", "b4", "open", 30, line_of(HEAD + OPEN, "poll k1"))
    assert k1.expect == Slot("=", "W", "a10")
    assert [len(g) for g in (k1.ask, k1.right, k1.hint, k1.reveal)] == [1, 1, 1, 1]
    assert k1.opts == []
    right = k1.right[0]
    assert right.parts[0] == "对，" and right.parts[3] == Slot("=", "W", "a10")
    assert [(a.verb, a.cue) for a in right.actions] == [("eq", 1)]
    assert k1.reveal[0].actions[0].text == ["a_{10}=3\\times10-1=", Slot("=", "W", "a10")]
    assert k1.hint[0].actions == [] and k1.ask[0].actions == []


def test_choice_poll():
    (k2,) = parse(HEAD + CHOICE + TAIL).polls
    assert (k2.kind, k2.expect, k2.wait) == ("choice", None, 45)
    assert [(o.letter, o.value, o.why) for o in k2.opts] == [
        ("A", Slot("=", "W", "s"), None),
        ("B", r"\{x\mid x<1\}", "把不等号方向弄反了"),
        ("C", r"(-\infty, 1)", "忘了开口方向"),
    ]
    assert all(isinstance(o, Opt) for o in k2.opts)


def test_keys_in_any_order_literal_expect_and_default_wait():
    src = HEAD + "poll k1 expect=$29$ open after=b4\n> 第十项？\n+ 对。\n- 想想。\n= 是 $29$。\n"
    (k1,) = parse(src).polls
    assert (k1.expect, k1.wait, k1.after) == ("29", None, "b4")
    src = HEAD + "poll k1 after=b4 open expect={=W.a10:deg}\n> 问\n+ 对\n- 提示\n= 揭晓\n"
    assert parse(src).polls[0].expect == Slot("=", "W", "a10", "deg")


def test_two_polls_after_one_stanza_and_several_lines_per_group():
    src = HEAD + OPEN.replace("+ 对，", "+ 很好。\n+ 对，") + CHOICE + TAIL
    script = parse(src)
    assert [p.id for p in script.polls] == ["k1", "k2"]
    assert len(script.polls[0].right) == 2 and script.polls[0].right[1].actions[0].verb == "eq"


def test_poll_ends_at_the_next_section():
    src = HEAD + OPEN + "qa q1 为什么\n> 因为。\n"
    script = parse(src)
    assert script.qas[0].says[0].parts == ["因为。"] and len(script.polls[0].reveal) == 1


@pytest.mark.parametrize("header, words", [
    ("poll k1 open expect={=W.a10}", ("after=",)),
    ("poll k1 after=b4 expect={=W.a10}", ("open", "choice")),
    ("poll k1 after=b4 free", ("看不懂", "free")),
    ("poll k1 after=b4 open open expect={=W.a10}", ("两次",)),
    ("poll k1 after=b4 open expect={=W.a10} wait=3", ("wait=", "5", "120")),
    ("poll k1 after=b4 open expect={=W.a10} wait=x", ("wait=",)),
    ("poll k1 after=b4 open expect=29", ("expect=", "29")),
    ("poll k1 after=b4 open expect={?W.q}", ("关系",)),
    ("poll k1 after=b4 open expect={=W.a10:min}", (":deg",)),
    ("poll k1 after=b-4 open expect={=W.a10}", ("after=",)),
    ("poll 1-k after=b4 open expect={=W.a10}", ("poll <id>",)),
])
def test_bad_poll_header_is_one_error_and_skips_the_block(header, words):
    src = HEAD + header + "\n> 问\n+ 对\n@1 eq := x\n- 提示\n= 揭晓\nopt A {=W.s}\n" + TAIL
    one_error(src, line_of(src, "poll"), *words)


def test_poll_before_any_stanza():
    src = "lesson x t\npoll k1 after=b4 open expect=$1$\n> 问\n+ 对\n- 提示\n= 揭晓\n"
    one_error(src, 2, "stanza 后面")


def test_duplicate_poll_id():
    src = HEAD + OPEN + OPEN
    one_error(src, line_of(HEAD + OPEN, "poll k1") + len(OPEN.splitlines()), "重复")


@pytest.mark.parametrize("drop, words", [
    ("> ", ("> 行",)), ("+ ", ("+ 行",)), ("- ", ("- 行",)), ("= ", ("= 行",)),
])
def test_every_group_is_required(drop, words):
    body = "\n".join(ln for ln in OPEN.splitlines() if not ln.startswith(drop))
    body = "\n".join(ln for ln in body.splitlines() if not (ln.startswith("@") and drop in "+="))  # orphan actions
    src = HEAD + body + "\n" + TAIL
    one_error(src, line_of(src, "poll k1"), *words)


def test_open_poll_needs_expect_and_no_options():
    src = HEAD + OPEN.replace(" expect={=W.a10}", "") + TAIL
    one_error(src, line_of(src, "poll k1"), "expect=")
    src = HEAD + OPEN.replace("> 那你", "opt A {=W.s}\n> 那你") + TAIL
    one_error(src, line_of(src, "opt A"), "open", "opt")


def test_choice_options():
    one_error(HEAD + CHOICE.replace("opt B", "opt C").replace("opt C $(", "opt D $(") + TAIL,
              line_of(HEAD + CHOICE, "opt B"), "应是 B")
    src = HEAD + "\n".join(ln for ln in CHOICE.splitlines() if not ln.startswith(("opt B", "opt C"))) + "\n" + TAIL
    one_error(src, line_of(src, "poll k2"), "至少要两个")
    five = CHOICE.replace("+ 选对了。", "opt D {=W.s} why=甲\nopt E {=W.s} why=乙\n+ 选对了。")
    one_error(HEAD + five + TAIL, line_of(HEAD + five, "opt E"), "最多 4")
    for bad in ("opt B {=W.s} because", "opt B 29 why=x", "opt b", "opt B {=W.s} why=  "):
        src = HEAD + CHOICE.replace(CHOICE.splitlines()[3], bad) + TAIL
        assert len(errors(src)) == 1, bad


def test_poll_lines_outside_a_poll():
    for bad in ("+ 对。", "- 提示。", "= 揭晓。", "opt A {=W.s}"):
        src = HEAD + bad + "\n"
        one_error(src, line_of(src, bad[:5]), "poll 块")


def test_action_and_say_errors_inside_a_poll():
    src = HEAD + OPEN.replace("+ 对，@1就是", "+ 对，@1@1就是") + TAIL
    one_error(src, line_of(src, "+ 对"), "两次")  # the eq under it stays attached: no second error
    src = HEAD + OPEN.replace("> 那你来算一下，第十项是多少？\n", "@1 eq := x\n> 那你来算一下，第十项是多少？\n") + TAIL
    one_error(src, line_of(src, "@1 eq := x"), "跟在一句讲稿")
    src = HEAD + OPEN.replace("@1 eq := a_{10}={=W.a10}", "@1 fly F") + TAIL
    one_error(src, line_of(src, "@1 fly"), "未知的动词")


def test_headers_and_figs_after_a_poll():
    for extra, words in (("tier exact", "脚本头"), ("fig V calc", "第一个 stanza 之前"), ("brief 一句话", "stanza 下面")):
        src = HEAD + OPEN + extra + "\n"
        one_error(src, line_of(src, extra), words)


def test_a_script_without_polls_has_none():
    assert parse(HEAD + TAIL).polls == []


# ------------------------------------------------------------------ swap / wipe / page


def actions(body: str):
    return parse(HEAD + body).stanzas[0].says[0].actions


def test_swap_wipe_page():
    acts = actions("@2 swap #k1 := a_n=3n-1={=W.a10}\n@0 wipe #k1\n@0 page\n")
    swap, wipe, page = acts[1:]
    assert (swap.verb, swap.cue, swap.tag, swap.text) == ("swap", 2, "k1", ["a_n=3n-1=", Slot("=", "W", "a10")])
    assert swap.pieces is None and swap.refs == []
    assert (wipe.verb, wipe.cue, wipe.tag, wipe.text) == ("wipe", 0, "k1", None)
    assert (page.verb, page.tag, page.text, page.refs) == ("page", None, None, [])


@pytest.mark.parametrize("line, words", [
    ("@1 swap #k1", ("swap #标签 := 新内容",)),
    ("@1 swap k1 := x", ("swap #标签",)),
    ("@1 swap #k1 :=   ", ("swap #标签",)),
    ("@1 swap #k1 #k2 := x", ("swap #标签",)),
    ("@1 wipe", ("wipe #标签",)),
    ("@1 wipe #k1 #k2", ("一次一个",)),
    ("@1 wipe k1", ("wipe #标签",)),
    ("@1 page now", ("page 后面不写",)),
])
def test_bad_rewrites(line, words):
    src = HEAD + line + "\n"
    one_error(src, line_of(src, line[:7]), *words)


def test_emphasis_for_a_text_swap():
    acts = actions("@2 swap #k1 := 公差是 **三**，$a_n$ 不变\n")
    pieces = emphasis(acts[1].text)
    assert [(p.mark, p.parts) for p in pieces] == [(None, ("公差是 ",)), ("stress", ("三",)), (None, ("，$a_n$ 不变",))]
    with pytest.raises(ValueError, match="配对"):
        emphasis(["公差是 **三"])


# ------------------------------------------------------------------ live answers: `% ` lines


LIVE = """qa live1 现场回答
% let t = W.a10          # 取前面算出的第十项
% let k = 2
% ask u = value(k*t + 1)
% prove big = holds(gt(u, 50))
> 所以是{=Z.u}。
@1 eq := 2a_{10}+1={=Z.u}
"""


def test_live_calc_block():
    script = parse(HEAD + TAIL + LIVE)
    z = script.figs[-1]
    assert [f.scene.name for f in script.figs] == ["W", LIVE_FIG]
    assert z.live == "live1" and z.line == line_of(HEAD + TAIL + LIVE, "% let t")
    assert z.imports == [CalcImport("t", "W.a10", z.line)]
    sc = z.scene
    assert isinstance(sc, CalcScene) and sc.kind == "calc"
    assert [d.name for d in sc.lets] == ["k"] and sc.asks[0].expr.args == ["k*t+1"]
    assert sc.proves[0].expr.args == ["gt(u,50)"]
    assert script.qas[0].says[0].parts[1].fig == "Z"
    assert all(f.live is None and f.imports == [] for f in script.figs[:-1])


def test_fold_imports():
    z = parse(HEAD + TAIL + LIVE).figs[-1]
    fact = Fact(name="a10", kind="scalar", expr="value(a, 10)", exact="29", latex="29", spoken="二十九", float=29.0, deg=None)
    folded = fold_imports(z, {"W.a10": fact})
    assert [(d.name, d.expr, d.line) for d in folded.lets] == [("t", "29", z.line), ("k", "2", z.line + 1)]
    assert z.scene.lets[0].name == "k"  # the parsed scene is not changed
    with pytest.raises(ScriptError) as e:
        fold_imports(z, {})
    assert e.value.diags[0].line == z.line and "不存在" in e.value.diags[0].msg
    interval = fact.model_copy(update={"kind": "interval", "exact": "Interval.open(1, 3)", "float": None})
    with pytest.raises(ScriptError, match="不是一个数"):
        fold_imports(z, {"W.a10": interval})
    w = parse(HEAD + TAIL).figs[0]
    assert fold_imports(w, {}) is w.scene


@pytest.mark.parametrize("body, bad, words", [
    ("qa live1 现场回答\n> 先说。\n% ask u = value(2)\n", "% ask", ("第一句讲稿",)),
    ("qa live1 现场回答\n% fly u = 2\n> 好。\n", "% fly", ("calc 语句", "fly")),
    ("qa live1 现场回答\n% let T = W.a10\n% ask u = value(2)\n> 好。\n", "% let T", ("小写字母",)),
    ("qa live1 现场回答\n% let t = Z.u\n% ask u = value(2)\n> 好。\n", "% let t", ("Z 自己",)),
    ("qa live1 现场回答\n% let t = W.a10\n% let t = W.s\n% ask u = value(2)\n> 好。\n", "% let t = W.s", ("已经用过",)),
    ("qa live1 现场回答\n% ask u = value(2)\n> 好。\nqa live2 又一个\n% ask v = value(3)\n> 好。\n", "% ask v",
     ("只有一个",)),
])
def test_bad_live_lines(body, bad, words):
    src = HEAD + TAIL + body
    one_error(src, line_of(src, bad), *words)


def test_live_lines_outside_a_qa_branch():
    src = HEAD + "% ask u = value(2)\n"
    one_error(src, line_of(src, "%"), "qa 分支")
    src = HEAD + OPEN + "% ask u = value(2)\n"
    one_error(src, line_of(src, "%"), "qa 分支")


def test_live_block_needs_an_ask_and_its_own_name():
    src = HEAD + TAIL + "qa live1 现场回答\n% let t = W.a10\n> 好。\n"
    one_error(src, line_of(src, "% let t"), "至少要有一条 ask")
    src = HEAD.replace("fig W calc", "fig Z calc").replace("W.", "Z.") + TAIL + "qa live1 现场回答\n% ask u = value(2)\n> 好。\n"
    one_error(src, line_of(src, "% ask"), "已经有图「Z」")


def test_a_bad_live_statement_is_reported_once():
    src = HEAD + TAIL + "qa live1 现场回答\n% ask u = sum(2\n> 好。\n"
    one_error(src, line_of(src, "% ask"), "不完整")  # no second "needs an ask" error
