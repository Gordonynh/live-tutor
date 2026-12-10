"""FIX4 #4: a live model answer states no number and no relation outside a kernel slot."""

from __future__ import annotations

import shutil

import pytest

from tutor.live import strict
from tutor.live.chain import NEUTRAL_FALLBACK, LiveBrain
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.voice.brain import AskContext

MISS = "这条高为什么在三角形外面不会出现"

BLOCKED = [
    "> 所以 BE 等于 seven。", "> 所以 BE 等于 nine hundred。", "> 所以 BE 等于Ⅶ。", "> 所以 BE 等于⑦。",
    "> 所以 BE 等于叁。", "> 所以 BE 等于玖。", "> 所以 BE 等于捌。", "> 所以 BE 是廿。", "> 买了一打。",
    "> 所以 BE 等于五个单位。", "> 所以 BE 长九根火柴。", "> 所以 BE 等于 1。", "> 所以 BE 等于 1 加 1。",
    "> 所以 BE 等于 1e1。", "> 所以 BE 等于７。", "> 所以 BE 是三分之二。", "> 所以 BE 是 PA 的两倍。",
    "> 所以 BE 垂直于 BD。", "> 所以二面角是直角。", "> 所以 PA 等于 BE。", "> 答案选 D。",
    "> @1BE 垂直于 PC。", "> 所以 BE 等于七。", "> 所以 BE 等于三分之二倍根号六。",
]
ALLOWED = [
    "> 正切值是对边比邻边，@1AA1 比 AC，结果是{=F.t}。", "> 先看 @1BE，它的长是{=F.be}。",
    "> 第一句，BE 的长是{=F.be}。", "> 嗯，我看一下。", "> 我们分三步来看，先连接 AC 和 BD。",
    "> 这两个平面的交线是 PC。", "> 因为 {?F.c3}，所以 BE 的长是{=F.be}。", "> 这是一个四棱锥。",
    "> CH4 分子里碳是中心原子。", "> 作为一个例子，看 A1C。", "> 再看一遍这个三角形。",
]


@pytest.mark.parametrize("line", BLOCKED)
def test_the_reviewers_bypasses_are_blocked(line):
    assert strict.problems(line)


@pytest.mark.parametrize("line", ALLOWED)
def test_ordinary_teacher_talk_passes(line):
    assert strict.problems(line) == []


@pytest.fixture
def package(tmp_path, root, p01_lesson):
    d = tmp_path / "p01"
    d.mkdir()
    shutil.copy(root / "fixtures/scripts/p01.bs", d / "script.bs")
    shutil.copy(root / "fixtures/golden/p01.kernel.json", d / "kernel.json")
    (d / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
    return d


def ctx() -> AskContext:
    return AskContext(session="s", lesson_id="p01", via="typed", stanza="b4", utt="b4.u2", ms=500)


@pytest.mark.parametrize("line", ["> 所以 BE 等于五个单位。", "> 所以二面角是直角。", "> 所以 PA 等于 BE。", "> 答案选 D。"])
async def test_a_blocked_sentence_plays_the_neutral_fallback(p01_lesson, package, line):
    b = LiveBrain(p01_lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(line + "\n")), package)
    assert [u.say async for u in b.answer(MISS, ctx())] == [NEUTRAL_FALLBACK]


async def test_a_number_written_on_the_board_drops_the_actions_only(p01_lesson, package):
    reply = "> 先看 @1BE 的长，是{=F.be}。\n@1 jot $BE=7$\n"
    b = LiveBrain(p01_lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(reply)), package)
    utts = [u async for u in b.answer(MISS, ctx())]
    assert [u.say for u in utts] == ["先看 BE 的长，是三分之二倍根号六。"] and utts[0].ops == []
