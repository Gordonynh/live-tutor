"""FIX4 #1 and #2 on prep with a model, through the real compiler and kernel: a Chinese numeral the
model made up is a problem the repair loop must fix (not a warning to ignore); the writing steps
(fig, script) ask for a 32K budget (v0.5's scheme 8K), stream it, and a reply cut at the limit fails
as ``model_truncated``."""

from __future__ import annotations

import json

import pytest

from contracts import ConnectionIn, LessonState, RoleAssign, RoleBinding
from tutor.modelport.provider import ProviderModel, ReplayFirst
from tutor.prep import generate
from tutor.prep.pipeline import all_utts, prepare
from tutor.prep.toolchain import load_toolchain
from tutor.providers import ProviderError, ProviderHub
from tutor.testing import KEY
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.testing.scenarios import PROBLEM, scripted
from tutor.testing.scenarios_v05 import classify

MADE_UP = "> 所以 AC 等于七，二面角是一百度。\n"


@pytest.fixture
def real(deps):
    deps.toolchain = load_toolchain()
    deps.package_meta = True
    deps.materials.golden_dir = deps.lessons_dir
    return deps


def with_numeral(always: bool):
    """``scripted`` whose script answers carry a made-up Chinese numeral (the first one only, or all)."""
    seen = {"n": 0}

    def answer(req) -> str:
        text = req.system + "".join(m.text for m in req.messages)
        out = scripted(text)
        if classify(req.system) == "script":  # script@v2 or its repair
            seen["n"] += 1
            if always or seen["n"] == 1:
                head, sep, rest = out.partition("\n> ")
                out = head + "\n" + MADE_UP + "> " + rest
        return out

    return answer


async def run(deps, chat) -> tuple[LessonState, list[LessonState], FakeChat]:
    hub = FakeHub({"lesson_writer": ("conn", "writer")}, chat=chat)
    deps.model = ReplayFirst(deps.model, ProviderModel(hub))
    states: list[LessonState] = []
    final = await prepare("cube", deps, text=PROBLEM, on_state=states.append)
    return final, states, chat


async def test_a_made_up_chinese_numeral_is_sent_back_for_repair(real):
    final, _, chat = await run(real, FakeChat(with_numeral(always=False)))
    assert final.status == "ready", final.message
    says = "".join(u.say for u in all_utts(final.lesson))
    assert "等于七" not in says and "一百度" not in says
    fixes = [c.messages[-1].text for c in chat.calls if "没有通过编译" in c.messages[-1].text]
    assert any("[规则2]" in f and "七" in f for f in fixes)


async def test_a_numeral_the_model_never_removes_fails_the_step(real):
    final, _, _ = await run(real, FakeChat(with_numeral(always=True)))
    assert final.status == "failed" and final.reason == "script_error"
    # the student reads a sentence; the diagnostic is the debug view's (prep/failure.py)
    assert "[规则2]" not in final.message and "[规则2]" in final.progress.detail


async def test_the_writing_steps_ask_for_a_32k_budget(real):
    chat = FakeChat(lambda req: scripted(req.system + "".join(m.text for m in req.messages)))
    final, _, _ = await run(real, chat)
    assert final.status == "ready"
    writing = [c for c in chat.calls if classify(c.system) in ("fig", "script")]
    assert len(writing) == 4 and {c.max_tokens for c in writing} == {generate.WRITE_MAX_TOKENS} == {32_000}
    # v0.5: the scheme is a short JSON object and gets the smaller budget
    schemes = [c for c in chat.calls if classify(c.system) == "scheme"]
    assert len(schemes) == 1 and {c.max_tokens for c in schemes} == {generate.SCHEME_MAX_TOKENS} == {8_000}


async def test_a_truncated_reply_is_its_own_failure_and_not_repaired(real):
    chat = FakeChat(ProviderError("truncated", "模型的输出到了长度上限，被截断了"))
    final, _, _ = await run(real, chat)
    assert final.status == "failed" and final.reason == "model_truncated"
    assert len(chat.calls) == 1  # no repair round for a cut reply


async def test_truncation_through_the_protocol_mock(real, provider_mock, tmp_path):
    """Opus 5.5 thinks before it writes; thinking counts toward max_tokens. With almost all of the
    32K budget spent thinking, the reply stops at ``max_tokens``: one streamed call, then failed."""
    provider_mock.cfg.reply = lambda body: scripted(json.dumps(body, ensure_ascii=False))
    provider_mock.cfg.thinking_tokens = 31_990
    hub = ProviderHub(tmp_path / "settings" / "providers.json", env={})
    a = hub.upsert(None, ConnectionIn(name="A", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY))
    await hub.detect(a.id)
    hub.assign([RoleAssign(role="lesson_writer", binding=RoleBinding(connection=a.id, model="claude-opus-5-5"))])
    try:
        real.model = ReplayFirst(real.model, ProviderModel(hub))
        final = await prepare("cube", real, text=PROBLEM)
        assert final.status == "failed" and final.reason == "model_truncated"
        calls = [e for e in provider_mock.cfg.log if e["path"].endswith("/v1/messages")]
        assert len(calls) == 1
        body = calls[0]["body"]
        assert body["max_tokens"] == 32_000 and body.get("stream") is True
        assert body.get("thinking", {}).get("type") in (None, "adaptive")
    finally:
        await hub.aclose()
