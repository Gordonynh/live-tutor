"""V11-FIX1: fewer fallbacks of live answers and a slimmer drawing cheat sheet (docs/V11-ARCH.md §15 items 1–2,
docs/handoff/V11-FIX1.md).

1. Only the acknowledgement went out and a later sentence fails for any re-askable reason: one re-ask that goes on from
   the second sentence (``reask_next``), the ``%`` block that passed is kept. live@v3 and live@v4 alike.
2. Two sentences or more went out: the failing sentence is dropped and the answer ends quietly (``trimmed``), no
   ``_fallback``; a figure only the dropped sentence cites is never sent.
3. ``strict``: 「异面直线所成角」 as a notion name is no relation claim (only in a sentence that names no point).
4. ``drawsheet``: only what the lesson can use.

Scripted mock models only (``tutor.testing.FakeChat``); the compiler and kernel are the real ones, on p01."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from contracts import Lesson, Utt
from contracts.session import LiveFig
from tutor.live import answerer as A
from tutor.live import drawing as dr
from tutor.live import strict
from tutor.live.answerer import Fallback, LiveAnswerer
from tutor.live.board import Sentence
from tutor.live.chain import LiveBrain
from tutor.prep.toolchain import load_toolchain
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.voice.brain import AskContext

ROOT = Path(__file__).resolve().parents[4]
GOLDEN = ROOT / "fixtures" / "golden"
QUESTION = "为什么PC垂直于平面BDE"  # matches no qa branch of p01
ACK = "> 好问题，我们看一下。"
GOOD2 = "> @1BE 和 DE 都和 PC 垂直，@2{?F.c3}。\n@1 pulse F.BE F.DE\n@2 mark F.rt(B,E,P)"
GOOD2_SAY = "BE 和 DE 都和 PC 垂直，BE 垂直于 PC。"
BAD_RELATION = "> BE 垂直于 PC。"  # a relation word without a {?} slot
BAD_NUMBER = "> 所以 BE 等于 9。"  # a bare number (and 等于 without a slot)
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
PUT = lambda *a: None  # noqa: E731
ROLE = FakeHub({"answerer": ("conn", "m")}).resolve("answerer")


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


def answerer(p01, tc, draw: bool) -> LiveAnswerer:
    lesson, folder = p01
    a = LiveAnswerer(lesson, folder, toolchain=lambda: tc, draw=draw)
    a.warm()
    return a


async def run(a: LiveAnswerer, reply) -> tuple[list[Utt | LiveFig], FakeChat, Fallback | None]:
    c = ctx()
    chat = FakeChat(reply)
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


# ------------------------------------------------------------------ 1. re-ask after the acknowledgement


@pytest.mark.parametrize("draw", [False, True], ids=["v3", "v4"])
@pytest.mark.parametrize("bad, reason, why", [
    (BAD_RELATION, "relation", "关系结论没有 {?} 槽位"),
    (BAD_NUMBER, "number", "数字"),
    ("> " + "很" * 121 + "。", "too_long", "不能超过"),
    ("> 再看。\n这一行不是讲稿", "sanitize", "不是 % 演算行"),  # a stray line in the second sentence
    ("> 它的长是{=F.xq}。", "compile", "<diagnostics>"),  # a slot the lesson does not have
])
async def test_any_fixable_failure_after_the_acknowledgement_asks_once_to_go_on(p01, tc, draw, bad, reason, why):
    a = answerer(p01, tc, draw)
    got, chat, stop = await run(a, [f"{ACK}\n{bad}\n> 第三句。\n", f"{GOOD2}\n"])
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY]
    assert kinds(got) == ["qa.live1.u1", "qa.live1.u2"] and a.reasks == 1 and len(chat.calls) == 2
    again = chat.calls[1].messages
    assert [m.role for m in again] == ["user", "assistant", "user"]
    assert again[1].text.startswith(ACK) and bad.splitlines()[0].strip() in again[1].text  # everything written so far
    fix = again[2].text
    assert "<diagnostics>" in fix and why in fix and "第一句已经说给学生听了，不要重复" in fix and "从第二句开始重写" in fix
    # live@v3 never hears of drawing; live@v4 may draw in the second try (there was no block)
    assert ("画图" in fix) is draw and ("`%` 块" in fix) is draw
    a.close_turn("ok")
    assert a.last_reason is None


async def test_v3_keeps_its_calc_lines_and_the_second_try_cites_them(p01, tc):
    a = answerer(p01, tc, draw=False)
    first = "% let t = F.be\n% ask u = t^2\n> 好问题，我们算一下。\n" + BAD_NUMBER + "\n"
    got, chat, stop = await run(a, [first, "> 它的平方是{=Z.u}。\n"])
    assert stop is None and says(got) == ["好问题，我们算一下。", "它的平方是三分之八。"]
    fix = chat.calls[1].messages[2].text
    assert "`%` 演算行已经通过检查，照样保留" in fix and "不要再写 `%` 行" in fix and "画图" not in fix
    # a % line in the second try is refused (v3: calc lines only before the first sentence); one re-ask only
    got, chat, stop = await run(answerer(p01, tc, draw=False), [first, "% ask w = t^3\n> 它的立方是{=Z.w}。\n"])
    assert stop is not None and stop.reason == "sanitize" and says(got) == ["好问题，我们算一下。"] and len(chat.calls) == 2


async def test_a_second_try_that_says_the_first_sentence_again_does_not_repeat_it(p01, tc):
    again = f"{ACK}\n@0 pulse F.BE\n{GOOD2}\n"  # the model ignored 「不要重复」
    got, _, stop = await run(answerer(p01, tc, draw=False), [f"{ACK}\n{BAD_RELATION}\n", again])
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY]


async def test_v4_keeps_a_block_that_passed_and_sends_its_figures_once(p01, tc):
    a = answerer(p01, tc, draw=True)
    got, chat, stop = await run(a, [f"{ACK}\n{BLOCK}\n> 截面 BDE 和 PC 垂直。\n", f"{REST}\n"])
    assert stop is None and len(chat.calls) == 2 and not a._dropped
    assert kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]
    fix = chat.calls[1].messages[2].text
    assert "`%` 块已经通过检查，照样保留" in fix and "不要再写 `%` 行" in fix
    assert chat.calls[1].messages[1].text.startswith(f"{ACK}\n{BLOCK}")


async def test_v4_solves_a_kept_block_again_when_the_first_request_ended_before_it_was_solved(p01, tc):
    too_long = "> " + "很" * 121 + "。"  # fails at its own line, right after the block closed
    got, chat, stop = await run(answerer(p01, tc, draw=True), [f"{ACK}\n{BLOCK}\n{too_long}\n", f"{REST}\n"])
    assert stop is None and len(chat.calls) == 2
    assert kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]


async def test_v4_without_a_block_may_draw_in_the_second_try(p01, tc):
    got, chat, stop = await run(answerer(p01, tc, draw=True), [f"{ACK}\n{BAD_RELATION}\n", f"{BLOCK}\n{REST}\n"])
    assert stop is None and kinds(got) == ["qa.live1.u1", "fig:F", "fig:Y", "qa.live1.u2", "qa.live1.u3"]
    assert "需要的话可以先写 `%` 块" in chat.calls[1].messages[2].text


async def test_a_drawing_that_fails_still_goes_on_from_the_block(p01, tc):
    """v1.1's continue re-ask is unchanged for a failing % block (the model rewrites it, drawing optional)."""
    block = "% on F\n% let Q = divide(P, A, 2)\n% seg AQ"
    got, chat, stop = await run(answerer(p01, tc, draw=True), [f"{ACK}\n{block}\n> @1看 AQ。\n@1 show F.AQ\n", f"{GOOD2}\n"])
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY]
    assert chat.calls[1].messages[1].text == f"{ACK}\n{block}" and "从 `%` 块开始重写" in chat.calls[1].messages[2].text


async def test_one_re_ask_per_answer(p01, tc):
    got, chat, stop = await run(answerer(p01, tc, draw=False), [f"{ACK}\n{BAD_RELATION}\n", f"{BAD_NUMBER}\n"])
    assert stop is not None and stop.reason == "number" and says(got) == ["好问题，我们看一下。"] and len(chat.calls) == 2


async def test_the_poll_guard_holds_in_the_second_try_and_in_a_dropped_sentence(p01, tc, monkeypatch):
    from contracts import Poll, PollKey, PollValue

    ask = [Utt(id="poll.k9.ask.u1", say="BE 多长？", audio=None, dur=0, timing="interp", times=[], ops=[])]
    poll = Poll(id="k9", after="b3", kind="open", wait_ms=30000, ask=ask, hint=[],
                key=PollKey(expect=PollValue(kind="length", exact="2*sqrt(6)/3", latex="", spoken="三分之二倍根号六")))
    monkeypatch.setattr(A, "pending_polls", lambda lesson, *at: [poll])
    leak = "> BE 的长是{=F.be}。"  # the real guard (vetlive.poll_leak): the slot reads 三分之二倍根号六
    got, chat, stop = await run(answerer(p01, tc, draw=False), [f"{ACK}\n{leak}\n", f"{GOOD2}\n"])
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY]
    assert "小题 k9" in chat.calls[1].messages[2].text and "三分之二倍根号六" not in chat.calls[1].messages[2].text
    a = answerer(p01, tc, draw=False)
    got, chat, stop = await run(a, f"{ACK}\n{GOOD2}\n{leak}\n")
    assert stop is None and a.trimmed == "poll" and all("根号" not in s for s in says(got)) and len(chat.calls) == 1


# ------------------------------------------------------------------ 2. drop a bad later sentence quietly


@pytest.mark.parametrize("draw", [False, True], ids=["v3", "v4"])
async def test_a_bad_third_sentence_is_dropped_and_the_answer_ends_quietly(p01, tc, draw):
    a = answerer(p01, tc, draw)
    got, chat, stop = await run(a, f"{ACK}\n{GOOD2}\n{BAD_NUMBER}\n")
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY] and len(chat.calls) == 1
    assert a.trimmed == "number" and a.reasks == 0
    a.close_turn("ok")
    assert a.last_reason == "number"  # <last> still tells the model what went wrong
    a.close_turn("relation")
    assert a.last_reason == "relation"


async def test_a_figure_only_the_dropped_sentence_cites_is_never_sent(p01, tc):
    second = "> @1BE、DE 都和 PC 垂直，@2所以 {?F.zc1}。\n@1 pulse F.BE F.DE"
    third = "> @1在截面里，EO 垂直于 BD。\n@1 show Y.all"  # cites Y, and states a relation without a slot
    a = answerer(p01, tc, draw=True)
    got, chat, stop = await run(a, f"{ACK}\n{BLOCK}\n{second}\n{third}\n")
    assert stop is None and a.trimmed == "relation" and len(chat.calls) == 1
    assert kinds(got) == ["qa.live1.u1", "fig:F", "qa.live1.u2"]  # no fig:Y


async def test_after_a_re_ask_a_bad_third_sentence_is_dropped_too(p01, tc):
    a = answerer(p01, tc, draw=False)
    got, chat, stop = await run(a, [f"{ACK}\n{BAD_RELATION}\n", f"{GOOD2}\n{BAD_NUMBER}\n"])
    assert stop is None and says(got) == ["好问题，我们看一下。", GOOD2_SAY] and len(chat.calls) == 2
    assert a.trimmed == "number" and a.reasks == 1


async def test_unfixable_failures_after_two_sentences_still_fall_back(p01, tc):
    a = answerer(p01, tc, draw=False)
    got, _, stop = await run(a, f"{ACK}\n{GOOD2}\n> 再看一下。\n!fallback\n")  # declined: not a bad sentence
    assert stop is not None and stop.reason == "model_declined" and a.trimmed is None and len(says(got)) == 2


async def test_the_chain_plays_no_fallback_and_logs_only_codes(p01, caplog):
    lesson, folder = p01
    b = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(f"{ACK}\n{GOOD2}\n{BAD_NUMBER}\n")), folder)
    caplog.set_level(logging.DEBUG)
    got = [x async for x in b.answer(QUESTION, ctx())]
    assert [u.say for u in got] == ["好问题，我们看一下。", GOOD2_SAY]
    assert not [u for u in got if u.id.startswith("qa._fallback.")]  # so the session sends no notice model_fallback
    assert b.live.last_reason == "number"
    b2 = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat([f"{ACK}\n{BAD_RELATION}\n", f"{GOOD2}\n"])),
                   folder)
    assert [u.say for u in [x async for x in b2.answer(QUESTION, ctx())]] == ["好问题，我们看一下。", GOOD2_SAY]
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("tutor"))
    assert "2 sentences, trimmed" in text and "later sentence dropped, answer ends (number)" in text
    assert "re-ask to go on from the second sentence (relation)" in text and "2 sentences, ok" in text
    for secret in [QUESTION, "好问题", "BE", "PC", "等于", "垂直", "第一句已经说给学生听了"]:
        assert secret not in text.replace("tutor.live", "")


# ------------------------------------------------------------------ 3. strict: a notion name is not a claim


@pytest.mark.parametrize("line", [
    "> 异面直线所成角是立体几何的高频考点，@1关键就是先平移，再放进三角形里求角。",  # eval C3 (live@v3)
    "> @1求异面直线所成的角，选择填空里经常出现，关键就是把它们平移成相交直线。",  # eval C3 (live@v4)
    "> 常考异面直线所成角。",
])
def test_the_notion_name_of_skew_lines_is_no_relation_claim(line):
    assert strict.problems(line) == []


@pytest.mark.parametrize("line", [
    "> 这两条异面直线所成的角怎么找？",  # 这两条: two lines of the figure are said to be skew
    "> 它们是异面直线所成的角。",
    "> AC 与 BC₁ 是异面直线。",
    "> 异面直线所成的角就是角 A₁BC₁。",  # names a point: the notion is tied to the figure
    "> 求异面直线所成角时，先说明它们异面。",  # the notion blanked, 异面 is still a claim
    "> 异面直线所成角是高频考点，PA 和 BC 就是异面直线。",
    "> 正方形对角线互相平分，O 是 AC 的中点。",  # eval A1 (live@v4): still a claim
    "> 我们要证的就是 BD 垂直于这个三角形所在的平面。",  # eval B3 (live@v4): still a claim
])
def test_relation_claims_still_need_a_slot(line):
    assert "关系结论没有 {?} 槽位" in strict.problems(line)


def test_the_notion_sentence_compiles_as_an_answer(p01, tc):
    a = answerer(p01, tc, draw=False)
    utt, _ = a.compile_sentence(1, [], Sentence("> @1求异面直线所成的角，关键就是把它们平移成相交直线。"))
    assert utt.say == "求异面直线所成的角，关键就是把它们平移成相交直线。"


# ------------------------------------------------------------------ 4. the drawsheet: only what the lesson can use


def test_the_drawsheet_of_a_solid_lesson_has_no_templates_and_is_short(p01):
    lesson, _ = p01
    sheet = dr.drawsheet(dr.drawable(lesson), dr.can_draw_new(lesson), dr.has_round(lesson))
    assert not dr.has_round(lesson)
    assert len(sheet) < 1700  # v1.1: 2693 characters on p01 (docs/handoff/V11-FIX1.md)
    for gone in ("solid3d 模板", "% fig Y solid3d", "rim=", "net F side", "坐标字面量", "solid cylinder"):
        assert gone not in sheet
    assert "% fig Y plane2d" in sheet and "flat F BDE O" in sheet and "net F EBC ECD" in sheet
    assert "solid3d 构造子（let）：divide foot meet mid" in sheet and sheet.count("> ") == 3  # one example


def test_round_lines_only_for_a_round_solid_and_templates_only_for_a_new_solid():
    assert "net F side PA" in dr.drawsheet({"F": "solid3d"}, True, True)
    assert "轴、母线、半径不写 seg 也能 show" in dr.drawsheet({"F": "solid3d"}, False, True)
    assert "net F side" not in dr.drawsheet({"F": "solid3d"}, True, False)
    plane = dr.drawsheet({"N": "plane2d"}, True)  # no solid in the lesson: a new solid3d is the way to draw one
    assert "% fig Y solid3d" in plane and "solid3d 模板" in plane and "% fig Y plane2d" not in plane
    assert "flat" not in plane and "solid3d 模板" not in dr.drawsheet({"N": "plane2d"}, False)
