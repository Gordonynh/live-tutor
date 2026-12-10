"""Acceptance tests of the voice builder (docs/handoff/V04-DESIGN.md §4.3). Skipped while the stubs
are in place; read-only for the builder."""

from __future__ import annotations

import pytest

from contracts import RoleBinding
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.provider_mock import wav_silence
from tutor.tts import factory as tts_factory
from tutor.tts import timing as tts_timing
from tutor.tts.align import coverage
from tutor.voice import stt as stt_mod


SAY = "所以 BE 等于三分之二倍根号六，二面角是一百二十度。"


def conn(mock) -> ResolvedConnection:
    return ResolvedConnection(id="m", name="mock", kind="openai", base_url=mock.openai_base, api_key=KEY)


async def test_openai_speech_gives_audio_without_words(provider_mock):
    tts = tts_factory.make_tts(conn(provider_mock), RoleBinding(connection="m", model="tts-1", voice="alloy"))
    assert tts.name == "m:tts-1:alloy"
    res = await tts.synthesize(SAY)
    assert res.audio and res.mime == "audio/mpeg" and res.dur > 0 and res.words == []
    assert provider_mock.cfg.log[-1]["body"]["voice"] == "alloy"


async def test_alignment_by_transcribing_the_synthesized_audio(provider_mock):
    c = conn(provider_mock)
    tts = tts_factory.make_tts(c, RoleBinding(connection="m", model="tts-1", voice="alloy"))
    aligner = stt_mod.make_stt(c, RoleBinding(connection="m", model="whisper-1"))
    aligned = tts_timing.AlignedTts(tts, aligner)
    res = await aligned.synthesize(SAY)
    assert res.timing == "aligned" and res.words
    assert coverage(SAY, res.words) >= 0.85
    assert [w.t0 for w in res.words] == sorted(w.t0 for w in res.words)
    assert res.words[-1].t1 <= res.dur + 50
    sent = provider_mock.cfg.log[-1]["body"]
    assert sent["response_format"] == "verbose_json" and sent["timestamp_granularities[]"] == "word"


async def test_alignment_failure_or_mismatch_leaves_words_empty(provider_mock):
    c = conn(provider_mock)
    tts = tts_factory.make_tts(c, RoleBinding(connection="m", model="tts-1", voice="alloy"))
    aligner = stt_mod.make_stt(c, RoleBinding(connection="m", model="whisper-1"))
    provider_mock.cfg.fail = {"/audio/transcriptions": [500, 500, 500, 500]}
    res = await tts_timing.AlignedTts(tts, aligner).synthesize(SAY)
    assert res.audio and res.words == []  # interp at bake time; the sentence still has sound
    provider_mock.reset()
    provider_mock.cfg.spoken.clear()
    provider_mock.cfg.transcript = "完全不同的一句话"
    tts2 = tts_factory.make_tts(c, RoleBinding(connection="m", model="tts-1", voice="nova"))
    provider_mock.cfg.spoken.clear()
    res = await tts_timing.AlignedTts(tts2, aligner).synthesize(SAY)
    assert res.words == []


async def test_stt_plain_and_words(provider_mock):
    provider_mock.cfg.transcript = "为什么角BED是平面角"
    stt = stt_mod.make_stt(conn(provider_mock), RoleBinding(connection="m", model="gpt-4o-transcribe"))
    res = await stt.transcribe(wav_silence(1200), "audio/wav")
    assert res.text == "为什么角BED是平面角"
    assert provider_mock.cfg.log[-1]["body"]["language"] == "zh"
    with pytest.raises(ProviderError):
        await stt.transcribe(wav_silence(1200), "audio/wav", words=True)  # json-only model


async def test_stt_auth_error_is_a_provider_error(provider_mock):
    bad = ResolvedConnection(id="m", name="mock", kind="openai", base_url=provider_mock.openai_base, api_key="nope")
    stt = stt_mod.make_stt(bad, RoleBinding(connection="m", model="whisper-1"))
    with pytest.raises(ProviderError) as e:
        await stt.transcribe(wav_silence(500), "audio/wav")
    assert e.value.code == "auth" and "nope" not in str(e.value)


def test_anthropic_connection_has_no_speech():
    c = ResolvedConnection(id="a", name="a", kind="anthropic", base_url="http://127.0.0.1:9", api_key="k")
    with pytest.raises((ValueError, ProviderError)):
        tts_factory.make_tts(c, RoleBinding(connection="a", model="claude-opus-5-5"))
