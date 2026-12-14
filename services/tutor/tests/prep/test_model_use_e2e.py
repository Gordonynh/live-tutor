"""model-use builder's end-to-end tests: a NEW problem (no hand-written lesson, not a fixture)
prepared by a scripted model through the real compiler and kernel, with a broken first answer in
the fig and script steps (v0.5: the scheme step between them passes at once), to a ready package;
then a live answer on that package.

1. ``FakeHub`` / ``FakeChat`` (no network at all).
2. The real ``ProviderHub`` against the local protocol mock (``tutor.testing.provider_mock``):
   lesson_writer on an Anthropic-kind connection, answerer and tts on an OpenAI-compatible one.
   No key: the mock accepts only ``lt-mock-key``.
"""

from __future__ import annotations

import json

import pytest

from contracts import ConnectionIn, LessonState, RoleAssign, RoleBinding
from tutor.live.chain import LIVE_QA, LiveBrain
from tutor.modelport.provider import ProviderModel, ReplayFirst
from tutor.prep.pipeline import PrepDeps, all_utts, prepare
from tutor.prep.toolchain import load_toolchain
from tutor.prep.wiring import RoleTts
from tutor.providers import ProviderHub
from tutor.testing import KEY
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.testing.scenarios import PROBLEM, QUESTION, scripted
from tutor.tts import SilentTts
from tutor.voice.brain import AskContext
from tutor.voice.clips import SessionClips

def ctx() -> AskContext:
    return AskContext(session="sess1", lesson_id="cube", via="typed", stanza="b3", utt="b3.u1", ms=300)


@pytest.fixture
def real(deps):
    deps.toolchain = load_toolchain()
    deps.package_meta = True
    deps.materials.golden_dir = deps.lessons_dir  # no golden photo stands in for typed text
    return deps


def check_ready(final: LessonState, states: list[LessonState], folder, model: str) -> None:
    assert final.status == "ready", final.message
    assert final.model == model
    steps = [(s.progress.step, s.progress.attempt) for s in states if s.progress and s.status == "model"]
    assert steps == [("fig", 1), ("repair", 2), ("scheme", 1), ("script", 1), ("repair", 2)]
    lesson = final.lesson
    assert lesson.id == "cube" and [s.id for s in lesson.stanzas] == ["b1", "b2", "b3", "b4", "b5"]
    assert lesson.tier in (None, "exact") and final.tier == "exact"  # a template figure: the exact tier
    assert lesson.aim and all(s.brief for s in lesson.stanzas)  # the scheme's aim and briefs
    says = [u.say for u in all_utts(lesson)]
    assert "所以正切值等于 AA1 除以 AC，结果是二分之根号二。" in says and not any("√" in s for s in says)
    kernel = json.loads((folder / "kernel.json").read_text(encoding="utf-8"))
    assert kernel["F"]["facts"]["t"]["exact"] == "sqrt(2)/2"
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["model"] == model and meta["prompts"] == {"fig": "fig@v7", "scheme": "scheme@v9", "script": "script@v8",
                                                           "repair": "repair@v2"}
    assert meta["tier"] == "exact" and meta["attempts"] == {"fig": 2, "scheme": 1, "script": 2}
    material = json.loads((folder / "material.json").read_text(encoding="utf-8"))
    assert material["material"]["kind"] == "text" and material["index"]["blocks"][0]["lines"][0]["id"] == "q1.L1"
    assert not any(PROBLEM[:12] in (s.progress.detail or "") for s in states if s.progress)


async def test_a_new_problem_end_to_end_with_a_scripted_model(real):
    chat = FakeChat(lambda req: scripted(req.system + "".join(m.text for m in req.messages)))
    hub = FakeHub({"lesson_writer": ("conn", "writer"), "answerer": ("conn", "answer")}, chat=chat)
    real.model = ReplayFirst(real.model, ProviderModel(hub))
    states: list[LessonState] = []
    final = await prepare("cube", real, text=PROBLEM, on_state=states.append)
    folder = real.lessons_dir / "cube"
    check_ready(final, states, folder, "conn:writer")
    assert len(chat.calls) == 5  # fig, its repair, scheme, script, its repair
    fix = chat.calls[1].messages[-1].text
    assert "[规则1]" in fix or "Z" in fix  # the fig diagnostic names the unknown point
    assert "[规则2]" in chat.calls[4].messages[-1].text  # the untraceable 2.83

    brain = LiveBrain(final.lesson, hub, folder, SessionClips())
    assert brain.match(QUESTION, ctx()) == LIVE_QA
    utts = [u async for u in brain.answer(QUESTION, ctx())]
    assert [u.say for u in utts] == ["正切值是对边比邻边，AA1 比 AC，结果是二分之根号二。"]
    assert [op.k for op in utts[0].ops] == ["fig.pulse"] and utts[0].id == "qa.live1.u1"
    assert "{=F.t}" in chat.calls[-1].system and "二分之根号二" in chat.calls[-1].system


async def test_a_new_problem_through_the_protocol_mock(real, provider_mock, tmp_path):
    def reply(body: dict) -> str:
        return scripted(json.dumps(body, ensure_ascii=False))

    provider_mock.cfg.reply = reply
    hub = ProviderHub(tmp_path / "settings" / "providers.json", env={})
    a = hub.upsert(None, ConnectionIn(name="A", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY))
    o = hub.upsert(None, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base, api_key=KEY))
    await hub.detect(a.id)
    await hub.detect(o.id)
    hub.assign([
        RoleAssign(role="lesson_writer", binding=RoleBinding(connection=a.id, model="claude-opus-5-5")),
        RoleAssign(role="answerer", binding=RoleBinding(connection=o.id, model="deepseek-chat")),
        RoleAssign(role="tts", binding=RoleBinding(connection=o.id, model="tts-1", voice="alloy")),
    ])
    try:
        real.model = ReplayFirst(real.model, ProviderModel(hub))
        real.tts = RoleTts(hub, SilentTts())
        states: list[LessonState] = []
        final = await prepare("cube", real, text=PROBLEM, on_state=states.append)
        folder = real.lessons_dir / "cube"
        check_ready(final, states, folder, f"{a.id}:claude-opus-5-5")
        messages = [e for e in provider_mock.cfg.log if e["path"].endswith("/v1/messages")]
        assert len(messages) == 5 and all(KEY not in json.dumps(e, ensure_ascii=False) for e in provider_mock.cfg.log)
        speech = [e for e in provider_mock.cfg.log if e["path"].endswith("/audio/speech")]
        assert len(speech) == len(list(all_utts(final.lesson)))  # the lesson was voiced by the tts role
        assert all(u.audio and u.audio.startswith("audio/") for u in all_utts(final.lesson))

        clips = SessionClips()
        brain = LiveBrain(final.lesson, hub, folder, clips)
        assert brain.name == f"replay+{o.id}:deepseek-chat"
        utts = [u async for u in brain.answer(QUESTION, ctx())]
        assert [u.say for u in utts] == ["正切值是对边比邻边，AA1 比 AC，结果是二分之根号二。"]
        assert utts[0].audio == "/api/sessions/sess1/audio/qa.live1.u1." + utts[0].audio.rsplit(".", 1)[1]
        assert clips.get("sess1", utts[0].audio.rsplit("/", 1)[1]) is not None
        chats = [e for e in provider_mock.cfg.log if e["path"].endswith("/chat/completions")]
        assert chats and chats[-1]["body"].get("stream") is True
    finally:
        await hub.aclose()


def test_the_deps_of_the_app_write_v04_packages(settings):
    from tutor.prep.wiring import default_deps

    d = default_deps(settings, "silent")
    assert isinstance(d, PrepDeps) and d.package_meta and isinstance(d.model, ReplayFirst)
    assert d.model.name == "replay" and d.tts.name == "none"
    d2 = default_deps(settings)  # no forced engine: the tts role, else LT_TTS
    assert isinstance(d2.tts, RoleTts) and d2.tts.name == "none"
