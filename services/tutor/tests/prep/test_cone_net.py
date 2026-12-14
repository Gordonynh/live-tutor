"""§11 item 28 (docs/PREP-HARNESS.md): the cone lesson le3c927b2a7 (底面半径 1、母线长 4，绕侧面一周回到 A) stopped
after b3 without its answer. Offline, no model call: the drafts below are the ones that prep got back for b4 (from the
answer cache), checked by the same code as a stanza in a real prep (``stream._Run.check`` after ``normalize.unit``)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from contracts import LessonScheme, ProblemCard

from tutor.prep import stream
from tutor.prep.generate import Written
from tutor.prep.harness import analyze as an
from tutor.prep.harness import normalize
from tutor.prep.materials import text_material
from tutor.prep.reading import TEMP_QAS
from tutor.prep.scheme import check_scheme
from tutor.prep.toolchain import Compiled, ScriptError, load_toolchain

pytest.importorskip("kernel")

PROBLEM = "已知圆锥的底面半径为1，母线长为4，A为底面圆周上一点。一只小虫从A出发，沿圆锥侧面绕一周回到A，求小虫爬行的最短路程。"
FIG = r"""lesson c01 圆锥侧面绕一周最短路程
use D1

fig F solid3d
  solid cone base=circle(O; r=1) apex=P slant=4 rim=A(0)
  ask l = slant(body)
  ask side = lateral(body)

fig N plane2d
  net F side PA
  seg AA'
  angle t A P A'
  ask apa = ang(A, P, A')
  ask aa = len(A, A')
  check apa == pi/2
  check aa == 4*sqrt(2)"""
B1, B2, B3 = r"""stanza b1 审题
brief 抓住底面半径 1、母线长 4，路径是绕侧面一周回到 A，求最短路程
> 这是一道圆锥侧面上的最短路径题。先抓已知：@1底面半径是 1，@2母线长是{=F.l}。
@0 view D1 focus=q1
@1 mark D1.q1.L1 ~"圆锥的底面半径为1" rule
@2 mark D1.q1.L1 ~"母线长为4" ring
> 再看路径：@1小虫从 A 出发，沿侧面绕一周又回到 A。
@1 mark D1.q1.L1 ~"沿圆锥侧面绕一周回到A" shade
> 题目要求的是@1小虫爬行的最短路程。
@1 mark D1.q1.L1 ~"求小虫爬行的最短路程" rule
> @1图上 A 是底面圆周上的一点，@2母线 PA 的长度就是{=F.l}。
@1 show F.body F.A
@2 pulse F.PA""", r"""stanza b2 思路：展开侧面化曲为直
brief 曲面上的最短路径要把侧面沿母线剪开，铺成平面图形，两点之间线段最短
> 小虫是在圆锥的侧面上爬，路径是一条曲线，直接在立体图上没法量它的长度。
> 我们的办法是把侧面沿母线 PA 剪开，再卷开摊平，曲面就变成了平面图形。
> 在平面上，两点之间线段最短，所以绕一周回到 A 的最短路径，就是展开图里连接两个 A 的那条线段。
> 要把它算出来，得先知道展开图是什么形状，这里要用到侧面积，它等于{=F.side}。
> 下面就按这个思路，先把侧面展开，再连线求长度。""", r"""stanza b3 求解：侧面展开成扇形
brief 沿母线 PA 剪开，侧面展开成扇形；弧长等于底面圆周长，半径是母线长，结合侧面积求圆心角
> @1现在沿母线 PA 把侧面剪开，卷开摊平，@2得到一个扇形。
@1 show F.net(PA)
@2 show N.PAA' N.P N.A N.A'
> 扇形的半径，就是圆锥的母线长，也就是@1{=F.l}。
@1 jot derive #r1 := 扇形半径 $=$ 母线长 $={=F.l}$
> 扇形的弧长，等于圆锥底面的圆周长，所以@1扇形的面积，也就是圆锥的侧面积，等于{=F.side}。
@1 eq #s1 := S=\pi rl={=F.side}
> 圆心角是@1角 APA 撇，扇形的面积等于圆心角占整圆的比例，乘以以母线为半径的圆的面积。
@1 show N.t
> 按这个关系，@1圆心角 APA 撇的大小是{=N.apa}。
@1 eq #t1 := \angle APA'={=N.apa}
> 这样展开图的形状就定下来了：半径是母线长，圆心角是{=N.apa}。"""
SCHEME = '{"aim": "圆锥侧面上从 A 绕一周回到 A 的最短路径，要转化成平面上的什么线段，并求它的长", "parts": [{"id": "b1", "title": "审题", "brief": "抓住底面半径 1、母线长 4，路径是绕侧面一周回到 A，求最短路程", "kind": "read", "facts": ["F.l"], "poll": null}, {"id": "b2", "title": "思路：展开侧面化曲为直", "brief": "曲面上的最短路径要把侧面沿母线剪开，铺成平面图形，两点之间线段最短", "kind": "idea", "facts": [], "poll": null}, {"id": "b3", "title": "求解：侧面展开成扇形", "brief": "沿母线 PA 剪开，侧面展开成扇形；弧长等于底面圆周长，半径是母线长，结合侧面积求圆心角", "kind": "solve", "facts": ["F.l", "F.side"], "poll": null}, {"id": "b4", "title": "求解：连 AA′ 求路程", "brief": "回到 A 的路径对应扇形两条半径端点 A、A′ 的连线，在三角形 APA′ 中用勾股定理求 AA′", "kind": "solve", "facts": [], "poll": null}, {"id": "b5", "title": "小结", "brief": "圆锥侧面最短路程：展开成扇形，弧长等于底面周长，再连两端点求弦长", "kind": "recap", "facts": [], "poll": null}], "answer": null}'
# b4 as prep got it back: the second repair round's input (attempt 2) and the fresh draft (attempt 4)
B4_REPAIRED = r"""stanza b4 求解：连 AA′ 求路程
brief 回到 A 的路径对应扇形两条半径端点 A、A′ 的连线，在三角形 APA′ 中用勾股定理求 AA′
> 小虫绕一周回到 A，@1在展开图里，就是从 A 走到 A 撇。
@1 show N.A N.A'
> 两点之间线段最短，所以@1最短路径就是线段 AA 撇。
@1 show N.AA'
> 在三角形 APA 撇里，@1PA 和 PA 撇都是母线长，等于{=F.l}，@2夹角是{=N.apa}。
@1 mark N.eq(PA,PA')
@2 mark N.t ring
> 夹角是这个度数，所以三角形 APA 撇是等腰直角三角形，AA 撇是斜边，用勾股定理：@1AA 撇的平方，等于 PA 的平方加 PA 撇的平方。
@1 eq #g1 := AA'^2=PA^2+PA'^2
> 把两条半径都换成母线长，@1AA 撇就是根号下母线长的平方的两倍，结果是@2{=N.aa}。
@1 eq #g2 := AA'=\sqrt{PA^2+PA'^2}
@2 eq := ={=N.aa}
> 所以@1小虫爬行的最短路程是{=N.aa}。
@1 meas N.AA' = {=N.aa}"""
B4_FRESH = r"""stanza b4 求解：连 AA′ 求路程
brief 回到 A 的路径对应扇形两条半径端点 A、A′ 的连线，在三角形 APA′ 中用勾股定理求 AA′
> 小虫从 A 出发绕一周回到 A，@1在展开图里，起点是 A，终点就是剪开处的另一个点 A 撇。
@1 pulse N.A N.A'
> 两点之间线段最短，所以@1最短路径就是线段 AA 撇。
@1 show N.AA'
> 展开图里 PA 和 PA 撇都是扇形的半径，@1都等于{=F.l}，@2夹角是{=N.apa}。
@1 meas N.PA N.PA' = {=F.l}
@2 mark N.t
> 夹角是直角，所以@1三角形 APA 撇是直角三角形，AA 撇是斜边，@2用勾股定理。
@1 mark N.rt(A,P,A')
@2 eq #g1 := AA'^2=PA^2+PA'^2
> 两条直角边都是母线长，@1把它们代进去，再开方，AA 撇就是{=N.aa}。
@1 eq #g2 := AA'=\sqrt{PA^2+PA'^2}={=N.aa}
> @1所以小虫爬行的最短路程是{=N.aa}。
@1 jot conclusion := 最短路程为 ${=N.aa}$
@1 meas N.AA' = {=N.aa}"""
CARD = '{"givens": [{"quote": "已知圆锥的底面半径为1", "anchor": "D1.q1.L1", "name": "r", "value": "1"}, {"quote": "母线长为4", "anchor": "D1.q1.L1", "name": "l", "value": "4"}, {"quote": "A为底面圆周上一点", "anchor": "D1.q1.L1", "name": null, "value": null}, {"quote": "一只小虫从A出发，沿圆锥侧面绕一周回到A", "anchor": "D1.q1.L1", "name": null, "value": null}], "parts": [{"id": "1", "asks": "小虫沿圆锥侧面绕一周回到 A 的最短爬行路程", "kind": "value", "methods": ["展开图", "余弦定理"]}], "quantities": [{"name": "r", "meaning": "圆锥底面圆的半径", "part": null}, {"name": "l", "meaning": "圆锥的母线长", "part": null}, {"name": "θ", "meaning": "侧面展开图扇形的圆心角", "part": "1"}, {"name": "L", "meaning": "小虫爬行的最短路程（展开图中两点间的线段长）", "part": "1"}], "figure": "solid3d"}'


@pytest.fixture(scope="module")
def run():
    """A ``stream._Run`` with only what ``build`` / ``check`` read: the real compiler, kernel and checks."""
    r = object.__new__(stream._Run)
    r.job = SimpleNamespace(toolchain=load_toolchain(lint=False), bundle=text_material(PROBLEM), problem=PROBLEM)
    r.tier, r.fig_src, r.keep_figs, r.dual = "exact", FIG, True, None
    r.scheme = LessonScheme.model_validate(json.loads(SCHEME))
    r.dropped_after, r.split = set(), stream.Splitter()
    return r


def _check(run, units: list[str], strict: bool = True) -> Compiled:
    return run.check(run.build(units, TEMP_QAS), strict)


def _tidy(run, text: str) -> tuple[str, dict]:
    figs = normalize.figs_of(_check(run, [B1, B2, B3]).kernel)
    out, n = normalize.unit(text, [B1, B2, B3], figs)
    return out, dict(n)


@pytest.mark.parametrize("draft", [B4_REPAIRED, B4_FRESH])
def test_the_b4_drafts_prep_got_back_now_pass(run, draft):
    # they were refused for the exponent of AA'^2 = PA^2 + PA'^2 (rule 2: no 2 in the problem text; the compiler lets a
    # square through now, packages/board-script tests/test_net_round.py) and for `mark N.t`, which normalize makes a pulse
    with pytest.raises(ScriptError) as e:
        _check(run, [B1, B2, B3, draft])
    assert [d for d in e.value.diagnostics if "[规则1] mark 后面要么是关系标记" in d]
    assert not [d for d in e.value.diagnostics if "[规则2]" in d]
    text, n = _tidy(run, draft)
    assert n == {"mark_pulse": 1} and "@2 pulse N.t" in text and "mark N.t" not in text
    lesson = _check(run, [B1, B2, B3, text]).lesson
    assert lesson.stanzas[-1].id == "b4"


def test_mark_on_a_figure_entity_is_a_pulse_and_nothing_else_moves():
    figs = {"N": ({"aa"}, set()), "F": ({"l"}, set())}
    text = ("stanza b4 x\n> 夹角@1，@2边。\n@1 mark N.t ring\n@2 mark N.eq(PA,PA')\n"
            "> 题目@1。\n@1 mark D1.q1.L1 ~\"母线长为4\" ring\n> 标签@1。\n@1 mark #e1")
    out, n = normalize.unit(text, ["stanza b1 y\n> 写。@1\n@1 eq #e1 := a=1"], figs)
    assert dict(n) == {"mark_pulse": 1} and "@1 pulse N.t\n" in out
    assert "@2 mark N.eq(PA,PA')" in out and '@1 mark D1.q1.L1 ~"母线长为4" ring' in out and "@1 mark #e1" in out
    assert normalize.unit("stanza b4 x\n> 夹角@1。\n@1 mark Q.t", [], figs)[1] == {}  # not a figure of the lesson


def test_a_card_with_l_and_big_l_is_not_a_duplicate():
    card = ProblemCard.model_validate(json.loads(CARD))  # what the task model wrote, twice (card:dup ×2)
    assert [q.name for q in card.quantities] == ["r", "l", "θ", "L"]
    an.check_card(card, PROBLEM, {"D1.q1.L1": PROBLEM})  # no CardError
    same = card.model_copy(update={"quantities": [*card.quantities, card.quantities[1].model_copy(update={"name": "l_"})]})
    with pytest.raises(an.CardError) as e:
        an.check_card(same, PROBLEM, {"D1.q1.L1": PROBLEM})
    assert dict(e.value.causes) == {"card:dup": 1}


def test_a_brief_may_repeat_a_given_written_right_after_a_cjk_character(run):
    scheme = run.scheme
    found = [d for d in check_scheme(scheme, {}, PROBLEM, "exact", set()) if "题目原文没有的数" in d]
    assert found == []  # b1's brief 「底面半径 1、母线长 4」: 1 and 4 are in 「半径为1」「母线长为4」
    bad = scheme.model_copy(update={"parts": [scheme.parts[0].model_copy(update={"brief": "母线长 5"}), *scheme.parts[1:]]})
    assert any("题目原文没有的数 5" in d for d in check_scheme(bad, {}, PROBLEM, "exact", set()))


def test_a_lesson_cut_short_before_its_answer_closes_with_it(run):
    src = run.build([B1, B2, B3], TEMP_QAS)
    compiled = run.check(src, False)
    written = Written(src, compiled, {}, {}, tier="exact", scheme=run.scheme)
    say, slot = stream.closing(written)  # the scheme has no answer: the ask of the last check, N.aa = 4√2
    assert slot == "N.aa" and say == stream.CLOSING_ANSWER.format(answer="四倍根号二")
    text, _ = _tidy(run, B4_FRESH)
    src = run.build([B1, B2, B3, text], TEMP_QAS)
    said = Written(src, run.check(src, False), {}, {}, tier="exact", scheme=run.scheme)
    assert stream.closing(said) == (stream.CLOSING, None)  # b4 said {=N.aa}: nothing to add
    assert stream.closing(Written(src, Compiled(compiled.lesson), {}, {}, tier="exact")) == (stream.CLOSING, None)
