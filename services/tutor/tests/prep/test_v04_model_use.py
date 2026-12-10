"""Acceptance tests of the model-use builder (docs/handoff/V04-DESIGN.md §4.2): the ModelPort adapter,
prep for unknown problems with the repair loop, and live answers grounded in the lesson. They use
``tutor.testing.FakeHub`` so they do not wait for the providers builder. Skipped while the stubs are
in place; read-only for the builder."""

from __future__ import annotations

import shutil

import pytest

from contracts import LessonState
from tutor.live.chain import LIVE_QA, NEUTRAL_FALLBACK, LiveBrain
from tutor.modelport import ModelNotConfigured, ModelRequest, Msg
from tutor.modelport.provider import ProviderModel
from tutor.prep.pipeline import prepare
from tutor.providers import ProviderError
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.voice.brain import AskContext



def req(role: str, text: str = "题目") -> ModelRequest:
    return ModelRequest(role=role, system="s", messages=[Msg(role="user", content=text)])


# ------------------------------------------------------------------ ModelPort adapter


async def test_request_roles_map_to_provider_roles():
    chat = FakeChat(lambda r: r.model)
    model = ProviderModel(FakeHub({"lesson_writer": ("c", "writer-m"), "answerer": ("c", "answer-m")}, chat=chat))
    assert await model.complete(req("script")) == "writer-m"
    assert await model.complete(req("repair")) == "writer-m"
    assert "".join([d async for d in model.stream(req("live"))]) == "answer-m"
    with pytest.raises(ModelNotConfigured):
        await model.complete(req("vision"))


async def test_no_lesson_writer_is_model_not_configured():
    with pytest.raises(ModelNotConfigured):
        await ProviderModel(FakeHub({})).complete(req("script"))


# ------------------------------------------------------------------ prep


def unknown(p01_text: str) -> str:
    return p01_text.replace("PA=2", "PA=2 ") + "\n（本题为测试用改写）"  # not the fixture's problem_key


async def test_unknown_problem_is_written_by_the_model_with_bounded_repairs(deps, p01_text, p01_script):
    chat = FakeChat(["lesson p99 坏脚本\n", p01_script])  # first answer does not compile
    deps.model = ProviderModel(FakeHub({"lesson_writer": ("conn", "m")}, chat=chat))
    states: list[LessonState] = []
    final = await prepare("u1", deps, text=unknown(p01_text), on_state=states.append)
    assert final.status == "ready", final.message
    assert final.model == "conn:m"
    repairs = [s.progress for s in states if s.progress and s.progress.step == "repair"]
    assert repairs and repairs[0].attempt == 2 and repairs[0].max_attempts >= 3
    assert all(p01_text[:20] not in (s.progress.detail or "") for s in states if s.progress)
    assert len(chat.calls) >= 2


async def test_provider_errors_become_specific_reasons(deps, p01_text):
    chat = FakeChat(ProviderError("auth", "密钥无效", status=401))
    deps.model = ProviderModel(FakeHub({"lesson_writer": ("conn", "m")}, chat=chat))
    final = await prepare("u2", deps, text=unknown(p01_text))
    assert final.status == "failed" and final.reason == "model_auth"
    assert "密钥" in (final.message or "")


async def test_fixtures_still_replay_without_any_call(deps, p01_text, replay):
    chat = FakeChat(AssertionError("must not be called"))
    from tutor.modelport.provider import ReplayFirst  # documented in docs/V04-ARCH.md §4.1

    deps.model = ReplayFirst(replay, ProviderModel(FakeHub({"lesson_writer": ("conn", "m")}, chat=chat)))
    final = await prepare("p01", deps, text=p01_text)
    assert final.status == "ready" and final.model == "replay" and not chat.calls


# ------------------------------------------------------------------ live answers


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


async def test_a_miss_goes_to_the_model_and_comes_back_compiled(p01_lesson, package):
    reply = "> 因为 @1{?F.c3}，所以 BE 的长是{=F.be}。\n@1 pulse F.BE\n"  # FIX4 #4: a relation only as a {?} slot
    hub = FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(reply))
    brain = LiveBrain(p01_lesson, hub, package)
    question = "这条高为什么在三角形外面不会出现"
    assert brain.match(question, ctx()) == LIVE_QA
    utts = [u async for u in brain.answer(question, ctx())]
    assert utts and "{" not in utts[0].say and "三分之二" in utts[0].say  # slot read out by the kernel
    assert any(op.k == "fig.pulse" for op in utts[0].ops)
    assert utts[0].id.startswith("qa.live")  # qa block "live<turn>" spliced into the script (V04-ARCH §4.2)
    assert utts[0].audio is None or utts[0].audio.startswith("/api/sessions/s/audio/")
    system = hub.chat.calls[0].system + hub.chat.calls[0].messages[0].text
    assert "F.be" in system and "b4" in system  # kernel facts and the current stanza are in the prompt


async def test_an_untraceable_number_downgrades_to_the_fallback(p01_lesson, package):
    hub = FakeHub({"answerer": ("conn", "m")}, chat=FakeChat("> 所以 BE 等于 7。\n"))
    brain = LiveBrain(p01_lesson, hub, package)
    question = "这条高为什么在三角形外面不会出现"  # misses every branch (a hit never reaches the model)
    assert brain.match(question, ctx()) == LIVE_QA
    utts = [u async for u in brain.answer(question, ctx())]
    assert "7" not in "".join(u.say for u in utts)
    assert [u.say for u in utts] == [NEUTRAL_FALLBACK]  # FIX4 #9: not "a model is needed" when one is set


async def test_a_hit_never_calls_the_model(p01_lesson, package):
    chat = FakeChat(AssertionError("must not be called"))
    brain = LiveBrain(p01_lesson, FakeHub({"answerer": ("conn", "m")}, chat=chat), package)
    assert brain.match("为什么角BED是平面角", ctx()) == "q1"
    assert [u async for u in brain.answer("为什么角BED是平面角", ctx())]
    assert not chat.calls


async def test_model_failure_plays_the_fallback(p01_lesson, package):
    hub = FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(ProviderError("timeout", "超时")))
    brain = LiveBrain(p01_lesson, hub, package)
    utts = [u async for u in brain.answer("这条高为什么在三角形外面不会出现", ctx())]
    assert [u.say for u in utts] == [NEUTRAL_FALLBACK]
    assert utts[0].id == "qa._fallback.u1" and utts[0].dur > 0
