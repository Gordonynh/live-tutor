"""WP11-4: drawing in live answers (docs/V11-ARCH.md §3, §4, §5, §8; §10.2 WP11-4 items 1–4 and 6).

Scripted mock models only (``tutor.testing.FakeChat``); the compiler and the kernel are the real ones, on the p01
package (``fixtures/scripts/p01.bs``): a square pyramid with figure F (solid3d). The §3.7 answer draws on F (a proof)
and a new figure Y (``flat F BDE O``)."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from contracts import Lesson, Poll, PollKey, PollValue, Utt
from contracts.session import LiveFig, PlaneAdd, SolidAdd
from tutor.live import answerer as A
from tutor.live import drawing as dr
from tutor.live.answerer import Fallback, LiveAnswerer
from tutor.live.chain import LiveBrain, brain_factory
from tutor.prep.prompts import prompt
from tutor.prep.toolchain import load_toolchain
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.voice.brain import AskContext
from tutor.voice.session import CLIENT_CAPS

ROOT = Path(__file__).resolve().parents[4]
GOLDEN = ROOT / "fixtures" / "golden"
QUESTION = "为什么PC垂直于平面BDE"  # matches no qa branch of p01
ACK = "> 好问题，我们把截面单独画出来看。"
BLOCK = """% on F
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% flat F BDE O
% seg EO
% angle t B E D
% prove zc2 = perp(EO, BD)"""
REST = """> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {?F.zc1}。
@1 pulse F.BE F.DE
@2 show Y.all
> @1在截面里，角 BED 就是我们要的平面角，@2{?Y.zc2}。
@1 mark Y.ang(B,E,D)
@2 pulse Y.EO"""
ANSWER = f"{ACK}\n{BLOCK}\n{REST}\n"  # §3.7: the block after the first sentence (the recommended place)
SAYS = ["好问题，我们把截面单独画出来看。", "BE、DE 都和 PC 垂直，又在平面 BDE 里相交，所以 PC 垂直于平面 BDE。",
        "在截面里，角 BED 就是我们要的平面角，EO 垂直于 BD。"]
PLAIN = """> 好问题，我们看一下。
> @1BE 和 DE 都和 PC 垂直，@2{?F.c3}。
@1 pulse F.BE F.DE
@2 mark F.rt(B,E,P)
"""
PUT = lambda *a: None  # noqa: E731  (no clips: interpolated timing)


@pytest.fixture(scope="module")
def p01(tmp_path_factory) -> tuple[Lesson, Path]:
    d = tmp_path_factory.mktemp("p01") / "p01"
    d.mkdir()
    shutil.copy(ROOT / "fixtures" / "scripts" / "p01.bs", d / "script.bs")
    shutil.copy(GOLDEN / "p01.kernel.json", d / "kernel.json")
    return Lesson.model_validate_json((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8")), d


@pytest.fixture(scope="module")
def tc():
    return load_toolchain(memo=True)


def ctx(stanza: str = "b3", utt: str = "b3.u1", **kw) -> AskContext:
    return AskContext(session="s", lesson_id="p01", via="typed", stanza=stanza, utt=utt, ms=500, **kw)


def answerer(p01, tc, draw: bool = True, warm: bool = True) -> LiveAnswerer:
    lesson, folder = p01
    a = LiveAnswerer(lesson, folder, toolchain=lambda: tc, draw=draw)
    if warm:
        a.warm()
    return a


ROLE = FakeHub({"answerer": ("conn", "m")}).resolve("answerer")


async def run(a: LiveAnswerer, reply, c: AskContext | None = None) -> tuple[list[Utt | LiveFig], FakeChat, Fallback | None]:
    """Answer ``QUESTION`` with the scripted reply(s); what came out, the model, and the Fallback that stopped it."""
    c = c or ctx()
    chat = reply if isinstance(reply, FakeChat) else FakeChat(reply)
    req = a.request(ROLE, QUESTION, c, [], "_live")
    got: list[Utt | LiveFig] = []
    stop = None
    try:
        async for x in a.answer(chat, req, 1, None, PUT, question=QUESTION, ctx=c):
            got.append(x)
    except Fallback as e:
        stop = e
    return got, chat, stop


def says(got) -> list[str]:
    return [x.say for x in got if isinstance(x, Utt)]


def kinds(got) -> list[str]:
    return [f"fig:{x.name}" if isinstance(x, LiveFig) else x.id for x in got]


def shape(u: Utt) -> str:
    return u.model_dump_json()


# ------------------------------------------------------------------ item 1: the §3.7 answer


async def test_the_37_answer_sends_the_figures_right_before_the_second_sentence(p01, tc):
    got, chat, stop = await run(answerer(p01, tc), ANSWER)
    assert stop is None and len(chat.calls) == 1
    assert kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]
    assert says(got) == SAYS
    f, y = got[1], got[2]
    assert f.add == SolidAdd(kind="solid3d", pts={}, segs={}) and f.fig is None  # only a proof was added
    assert y.fig is not None and y.fig.kind == "plane2d" and y.add is None
    assert set(y.fig.pts) == {"B", "D", "E", "O"} and {"BDE", "EO", "t"} <= set(y.fig.items)
    # the first sentence is the one an answer without the drawing gives, byte for byte
    plain, _, _ = await run(answerer(p01, tc), f"{ACK}\n> @1BE 和 DE 都和 PC 垂直。\n@1 pulse F.BE F.DE\n")
    assert shape(plain[0]) == shape(got[0])


async def test_the_additions_hold_only_the_new_points_and_segments(p01, tc):
    block = "% on F\n% let M = mid(P, C)\n% seg OM\n% ask zom = len(O, M)"
    reply = f"{ACK}\n{block}\n> @1连接 OM，@2它的长是{{=F.zom}}。\n@1 show F.OM F.M\n@2 meas F.OM = {{=F.zom}}\n"
    got, _, stop = await run(answerer(p01, tc), reply)
    assert stop is None and kinds(got) == ["qa.live1.u1", "fig:F", "qa.live1.u2"]
    add = got[1].add
    assert isinstance(add, SolidAdd) and list(add.pts) == ["M"] and add.segs == {"OM": ("O", "M")}
    lesson, _ = p01
    assert add.pts["M"] == tuple((a + b) / 2 for a, b in zip(lesson.figs["F"].pts["P"], lesson.figs["F"].pts["C"]))


async def test_the_block_before_the_first_sentence_works_too(p01, tc):
    got, chat, stop = await run(answerer(p01, tc), f"{BLOCK}\n{ACK}\n{REST}\n")
    assert stop is None and says(got) == SAYS
    assert kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]  # cited from sentence 2 on


# ------------------------------------------------------------------ item 2: the kernel cache


async def test_sentences_two_and_three_hit_the_memo_kernel(p01):
    tc = load_toolchain(memo=True)  # its own counters
    a = answerer(p01, tc)
    memo = tc.kernel
    h0, m0 = memo.hits, memo.misses
    got, _, stop = await run(a, ANSWER)
    assert stop is None and len(says(got)) == 3
    assert memo.misses - m0 == 2  # F with the drawing and Y, solved once (presolve); everything else from the cache
    assert memo.hits - h0 == 5  # sentence 1: F; sentences 2 and 3: F with the drawing and Y
    assert memo.cut == 0
    # a second answer that does not draw solves nothing new
    h1, m1 = memo.hits, memo.misses
    got, _, _ = await run(a, PLAIN, ctx("b4", "b4.u2"))
    assert len(says(got)) == 2 and memo.misses == m1 and memo.hits - h1 == 2


# ------------------------------------------------------------------ item 3: failures, re-asks


async def test_an_undefined_point_before_the_first_sentence_asks_again_whole(p01, tc):
    bad = "% on F\n% seg XQ\n" + ACK + "\n> @1看 BE。\n@1 pulse F.BE\n"
    got, chat, stop = await run(answerer(p01, tc), [bad, PLAIN])
    assert stop is None and len(chat.calls) == 2 and says(got)[0] == "好问题，我们看一下。"
    again = chat.calls[1].messages
    assert [m.role for m in again] == ["user", "assistant", "user"] and "% seg XQ" in again[1].text
    assert "<diagnostics>" in again[2].text and "% seg XQ" in again[2].text and "还没有播给学生" in again[2].text


async def test_a_far_point_after_the_first_sentence_asks_to_go_on_from_the_block(p01, tc):
    a = answerer(p01, tc)
    block = "% on F\n% let Q = divide(P, A, 2)\n% seg AQ"
    bad = f"{ACK}\n{block}\n> @1看 AQ。\n@1 show F.AQ\n"
    good = "> @1BE 和 DE 都和 PC 垂直，@2{?F.c3}。\n@1 pulse F.BE F.DE\n@2 mark F.rt(B,E,P)\n"
    got, chat, stop = await run(a, [bad, good])
    assert stop is None and len(chat.calls) == 2
    assert says(got) == ["好问题，我们把截面单独画出来看。", "BE 和 DE 都和 PC 垂直，BE 垂直于 PC。"]
    assert not [x for x in got if isinstance(x, LiveFig)]
    again = chat.calls[1].messages
    assert again[1].text == f"{ACK}\n{block}"  # what was written up to the end of the block, not the sentence after it
    assert "新点在图外面" in again[2].text and "第一句已经说给学生听了，不要重复" in again[2].text
    assert [u.id for u in got] == ["qa.live1.u1", "qa.live1.u2"] and a.reasks == 1


async def test_a_drawing_that_changes_the_lesson_figure_is_refused(p01, tc, monkeypatch):
    real = dr.live_figs

    def moved(compiled, base, on, new):
        k = compiled.kernel["F"]
        pts = dict(k.fig.pts)
        pts["A"] = (0.0, 0.0, 0.5)
        compiled.kernel["F"] = k.model_copy(update={"fig": k.fig.model_copy(update={"pts": pts})})
        return real(compiled, base, on, new)

    monkeypatch.setattr(dr, "live_figs", moved)
    got, chat, stop = await run(answerer(p01, tc), [ANSWER, "> @1看 BE。\n@1 pulse F.BE\n"])
    assert stop is None and len(chat.calls) == 2 and "改变了原图" in chat.calls[1].messages[2].text
    assert not [x for x in got if isinstance(x, LiveFig)]


async def test_a_drawing_over_the_deadline_is_draw_time(p01, monkeypatch):
    tc = load_toolchain(memo=True)
    a = answerer(p01, tc)
    monkeypatch.setattr(dr, "DRAW_BUDGET_S", 0.0)  # every kernel operator of the drawing is past the deadline
    got, chat, stop = await run(a, [ANSWER, "> @1看 BE。\n@1 pulse F.BE\n"])
    assert stop is None and len(chat.calls) == 2 and "太慢" in chat.calls[1].messages[2].text
    assert says(got) == [SAYS[0], "看 BE。"]
    # nothing cut short was kept: the same drawing without a deadline solves in full
    monkeypatch.setattr(dr, "DRAW_BUDGET_S", 1.5)
    got, _, stop = await run(a, ANSWER)
    assert stop is None and says(got) == SAYS


def _pending_poll() -> Poll:
    ask = [Utt(id="poll.k9.ask.u1", say="E 到 BD 的距离是多少？", audio=None, dur=0, timing="interp", times=[], ops=[])]
    value = PollValue(kind="length", exact="sqrt(6)/3", latex="\\frac{\\sqrt{6}}{3}", spoken="三分之根号六")
    return Poll(id="k9", after="b3", kind="open", wait_ms=30000, ask=ask, hint=[], key=PollKey(expect=value))


async def test_a_figure_label_stating_a_pending_answer_is_draw_poll(p01, tc, monkeypatch):
    poll = _pending_poll()
    monkeypatch.setattr(A, "pending_polls", lambda lesson, *at: [poll])
    got, chat, stop = await run(answerer(p01, tc), [ANSWER, "> @1看 BE。\n@1 pulse F.BE\n"])
    assert stop is None and len(chat.calls) == 2
    assert "图上写出了小题的答案" in chat.calls[1].messages[2].text
    assert not [x for x in got if isinstance(x, LiveFig)] and says(got) == [SAYS[0], "看 BE。"]
    with pytest.raises(Fallback) as e:
        answerer(p01, tc).presolve(1, [], BLOCK.splitlines())
    assert e.value.reason == "draw_poll"
    monkeypatch.undo()  # without the poll the same drawing goes out
    assert [f.name for f in answerer(p01, tc).presolve(1, [], BLOCK.splitlines())] == ["F", "Y"]


@pytest.mark.parametrize("second", ["drawing again", "no sentence"])
async def test_after_the_re_ask_a_failing_drawing_is_dropped(p01, tc, second):
    bad = "% on F\n% seg XQ"
    first = f"{ACK}\n{bad}\n> @1看 BE。\n@1 pulse F.BE\n"
    if second == "drawing again":  # the drawing is dropped, the sentence keeps going without its action on it
        again = f"{bad}\n> @1BE 和 DE 都和 PC 垂直，@2{{?F.c3}}。\n@1 pulse F.BE F.DE\n@2 show F.XQ\n"
        a = answerer(p01, tc)
        got, chat, stop = await run(a, [first, again])
        assert stop is None and says(got) == [SAYS[0], "BE 和 DE 都和 PC 垂直，BE 垂直于 PC。"]
        assert a._dropped and (a.close_turn("ok") or a.last_reason) == "draw"
    else:  # the narration cites the drawing: no way to say it without the figure, the answer stops (_fallback)
        again = f"{bad}\n> 截面里{{?Y.zc2}}。\n"
        got, chat, stop = await run(answerer(p01, tc), [first, again])
        assert stop is not None and stop.reason == "compile" and says(got) == [SAYS[0]]
    assert len(chat.calls) == 2


async def test_a_drawing_number_not_in_the_problem_is_draw(p01, tc):
    got, chat, stop = await run(answerer(p01, tc), [f"{ACK}\n% on F\n% let Q = divide(P, A, 7)\n> 看。\n", PLAIN])
    assert len(chat.calls) == 2 and "画图行里的数不在题目原文里" in chat.calls[1].messages[2].text


async def test_the_chain_plays_the_fallback_when_a_sentence_needs_the_dropped_drawing(p01):
    lesson, folder = p01
    reply = "% on F\n% seg XQ\n% prove zc1 = perp(PC, plane(B,D,E))\n> 所以{?F.zc1}。\n"
    b = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat([reply, reply])), folder, draw=True)
    got = [x async for x in b.answer(QUESTION, ctx())]
    assert got and all(isinstance(x, Utt) and x.id.startswith("qa._fallback.") for x in got)
    assert len(b.hub.chat.calls) == 2 and b.live.last_reason == "compile"


def test_the_reason_codes_leave_their_last_code(p01, tc):
    a = answerer(p01, tc, warm=False)
    for reason, last in [("draw", "draw"), ("draw_time", "draw"), ("draw_poll", "number"), ("ok", None)]:
        a.close_turn(reason)
        assert a.last_reason == last
    assert dr.DRAW_REASONS <= A.REASK


# ------------------------------------------------------------------ item 4: v4 without drawing = v3


async def test_an_answer_without_drawing_compiles_the_same_under_v4_and_v3(p01, tc):
    v4, _, s4 = await run(answerer(p01, tc, draw=True), PLAIN, ctx("b4", "b4.u2"))
    v3, _, s3 = await run(answerer(p01, tc, draw=False), PLAIN, ctx("b4", "b4.u2"))
    assert s4 is None and s3 is None and [shape(u) for u in v4] == [shape(u) for u in v3]
    calc = "% let t = F.be\n% ask u = t^2\n> 好问题，我们算一下。\n> 它的平方是{=Z.u}。\n"
    v4, _, _ = await run(answerer(p01, tc, draw=True), calc)
    v3, _, _ = await run(answerer(p01, tc, draw=False), calc)
    assert says(v4) == says(v3) == ["好问题，我们算一下。", "它的平方是三分之八。"]
    assert [shape(u) for u in v4] == [shape(u) for u in v3]


def _v10_system(a: LiveAnswerer) -> str:
    """The live@v3 system prompt rendered the v1.0 way (the request code of v1.0, inlined)."""
    from tutor.live.board import entity_list, facts_table
    from tutor.prep.prompts import LIVE_MODE, RULES, cheatsheet

    pkg = a.package()
    return prompt("live", 3).render(cheatsheet=cheatsheet("live"), rules=RULES, problem=pkg.problem.strip() or "（无）",
                                    figs="\n\n".join(pkg.view.figs.values()) or "（没有图）",
                                    facts=facts_table(pkg.results), entities=entity_list(pkg.results),
                                    mode=LIVE_MODE[pkg.tier])


def test_without_draw_the_request_is_v10s(p01, tc):
    off = answerer(p01, tc, draw=False, warm=False)
    req = off.request(ROLE, QUESTION, ctx(), [], "_live")
    assert req.system == _v10_system(off) and "（live@v3）" in req.system and "drawsheet" not in req.system
    assert req.messages[0].text.endswith("只输出 `%` 演算行（可选，放在最前面）、`> ` 讲稿行和 `@n` 动作行；答不了就只输出 !fallback。")
    on = answerer(p01, tc, draw=True, warm=False)
    req4 = on.request(ROLE, QUESTION, ctx(), [], "_live")
    assert "（live@v4）" in req4.system and "【现场画图】" in req4.system and "flat F BDE O" in req4.system
    assert req4.messages[0].text.endswith(A.TASK_V4)
    assert req4.messages[0].text.replace(A.TASK_V4, "") == req.messages[0].text.split("请用一到三句回答")[0]


def test_a_lesson_without_a_figure_to_draw_on_stays_on_v3(p01, tc):
    lesson, folder = p01
    calc_only = lesson.model_copy(update={"figs": {}})
    a = LiveAnswerer(calc_only, folder, toolchain=lambda: tc, draw=True)
    assert not a.drawing() and "（live@v3）" in a.request(ROLE, QUESTION, ctx(), [], "_live").system


async def test_v3_still_refuses_a_block_after_the_first_sentence(p01, tc):
    got, chat, stop = await run(answerer(p01, tc, draw=False), ANSWER)
    # v1.0: the % line ends the answer before the first sentence is compiled (one whole re-ask, the same reply)
    assert says(got) == [] and stop is not None and stop.reason == "sanitize" and len(chat.calls) == 2


# ------------------------------------------------------------------ caps.draw: factory → brain → answerer


def test_caps_draw_reaches_the_answerer_through_the_factory(p01):
    from contracts.session import ClientCaps

    lesson, folder = p01
    make = brain_factory(lambda _id: lesson, None, folder.parent)
    assert make("p01").draw is False and make("p01").live.draw is False  # no greet: no caps
    token = CLIENT_CAPS.set(ClientCaps.model_construct(draw=True))
    try:
        b = make("p01")
    finally:
        CLIENT_CAPS.reset(token)
    assert b.draw is True and b.live.draw is True and b.live.drawing()
    b.draw = False  # the session's hook (a brain with a bool draw flag) keeps both in step
    assert b.live.draw is False and isinstance(b.draw, bool)


async def test_the_brain_passes_figures_on_and_does_not_count_them_as_sentences(p01, caplog):
    lesson, folder = p01
    b = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(ANSWER)), folder, draw=True)
    caplog.set_level(logging.DEBUG)
    got = [x async for x in b.answer(QUESTION, ctx())]
    assert kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]
    assert b.live.said == ["".join(SAYS)]  # what the turn said: the sentences only
    # item 6: the log has reason codes, counts and milliseconds, never the question, the answer or the drawing
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("tutor"))
    for secret in [QUESTION, *SAYS, *BLOCK.splitlines(), "BDE", "zc1", "flat", "截面"]:
        assert secret not in text
    assert "3 sentences, ok" in text and "drawing of 7 lines solved in" in text


async def test_logs_of_failures_carry_only_codes(p01, tc, caplog):
    caplog.set_level(logging.DEBUG)
    block = "% on F\n% let Q = divide(P, A, 2)\n% seg AQ\n> @1看 AQ。\n@1 show F.AQ\n"
    await run(answerer(p01, tc), [f"{ACK}\n{block}", block])
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("tutor"))
    assert "re-ask to go on from the % block (draw)" in text and "drawing dropped (draw)" in text
    for secret in [QUESTION, "AQ", "divide", "截面", "新点在图外面"]:
        assert secret not in text
