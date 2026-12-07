from __future__ import annotations

import pytest

from contracts.ports import TtsPort, TtsResult, TtsWord
from tutor.tts import (
    EdgeTts, FallbackTts, SilentTts, TtsError, TtsUnavailable, align_words, coverage, interp_times,
    mp3_duration_ms,
)

SAY = "第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。"


def test_interp_times_match_the_golden_lesson(lesson):
    for stanza in lesson.stanzas:
        for utt in stanza.utts:
            times, dur = interp_times(utt.say)
            assert dur == utt.dur, utt.id
            assert times == [tuple(t) for t in utt.times], utt.id


async def test_silent_tts():
    silent = SilentTts()
    assert isinstance(silent, TtsPort) and silent.name == "none"
    r = await silent.synthesize(SAY)
    assert (r.audio, r.words) == (b"", []) and r.dur == interp_times(SAY)[1]

    r = await SilentTts(words=True).synthesize(SAY)
    assert r.words[0] == TtsWord(text="第", t0=0, t1=210) and r.words[-1].t1 == r.dur
    assert coverage(SAY, r.words) == 1.0


def test_align_words():
    words = [TtsWord(text=t, t0=i * 100, t1=i * 100 + 90) for i, t in enumerate(["棱", "是", "pc", "过", "B", "作"])]
    assert align_words("棱是 PC，过 B 作", words) == [
        (0, 1, 0, 90), (1, 2, 100, 190), (3, 5, 200, 290), (6, 7, 300, 390), (8, 9, 400, 490), (10, 11, 500, 590)]
    assert align_words("B-PC-D", [TtsWord(text="B - PC-D", t0=0, t1=9)]) == [(0, 6, 0, 9)]  # spaces do not count
    assert align_words("角 BED", [TtsWord(text="角", t0=0, t1=5), TtsWord(text="B E D 的", t0=5, t1=9)]) == [(0, 1, 0, 5)]
    assert align_words("二面角 B-PC-D", [TtsWord(text="二面角", t0=0, t1=5), TtsWord(text="B-PC-D", t0=5, t1=9)])[1][:2] == (4, 10)
    assert coverage("棱是 PC。", words[:2]) == 0.5


def test_mp3_duration():
    frame = bytes([0xFF, 0xF3, 0x64, 0xC4]) + bytes(140)  # MPEG-2 L3, 48 kbps, 24 kHz: 144 bytes, 24 ms
    assert mp3_duration_ms(frame * 50) == 1200
    assert mp3_duration_ms(b"ID3\x04\x00\x00\x00\x00\x00\x05greet" + frame * 5) == 120
    assert mp3_duration_ms(b"") == 0 and mp3_duration_ms(b"not an mp3 at all") == 0


async def test_edge_failure_is_typed(monkeypatch):
    tts = EdgeTts(proxy="http://127.0.0.1:9", timeout_s=5)  # nothing listens on the discard port
    with pytest.raises(TtsUnavailable):
        await tts.synthesize(SAY)
    with pytest.raises(TtsError):
        await tts.synthesize("，。")

    async def hang(self, say):
        import asyncio
        await asyncio.sleep(10)

    monkeypatch.setattr(EdgeTts, "_stream", hang)
    with pytest.raises(TtsUnavailable, match="timed out"):
        await EdgeTts(timeout_s=0.05).synthesize(SAY)


async def test_fallback_goes_silent_and_stops_retrying():
    class Down:
        name = "down"
        calls = 0

        async def synthesize(self, say: str) -> TtsResult:
            self.calls += 1
            raise TtsUnavailable("offline")

    down = Down()
    tts = FallbackTts(down)
    assert tts.name == "down" and not tts.degraded
    for _ in range(5):
        r = await tts.synthesize(SAY)
        assert r.audio == b"" and r.words == [] and r.dur > 0
    assert down.calls == 3 and tts.degraded and isinstance(tts.last_error, TtsUnavailable)  # trip_after=3
    tts.reset()
    assert not tts.degraded
    await tts.synthesize(SAY)
    assert down.calls == 4


async def test_fallback_survives_a_single_hiccup():
    """One failed sentence is silent; the ones after it are voiced again (review defect #8)."""

    class Flaky:
        name = "flaky"

        def __init__(self, bad: set[int]):
            self.bad, self.calls = bad, 0

        async def synthesize(self, say: str) -> TtsResult:
            self.calls += 1
            if self.calls in self.bad:
                raise TtsUnavailable("503")
            if not say.strip("。"):
                raise TtsError("nothing to speak")
            return TtsResult(audio=b"ID3", mime="audio/mpeg", dur=1000, words=[])

    tts = FallbackTts(Flaky({2, 3}))
    assert [bool((await tts.synthesize(SAY)).audio) for _ in range(5)] == [True, False, False, True, True]
    assert not tts.degraded
    tts = FallbackTts(Flaky(set()), trip_after=1)
    assert (await tts.synthesize("。")).audio == b"" and not tts.degraded  # bad input does not trip it
    assert (await tts.synthesize(SAY)).audio == b"ID3"


async def test_edge_words_are_monotonic_and_cover_the_sentence():
    """Needs the edge-tts service; skipped when it cannot be reached."""
    tts = EdgeTts()
    assert tts.name == "edge-tts:zh-CN-XiaoxiaoNeural"
    try:
        r = await tts.synthesize(SAY)
    except TtsUnavailable as e:
        pytest.skip(f"edge-tts unreachable: {e}")
    assert r.mime == "audio/mpeg" and len(r.audio) > 10_000
    assert mp3_duration_ms(r.audio) == r.dur and 5_000 < r.dur < 15_000
    assert r.words, "no WordBoundary events"
    for a, b in zip(r.words, r.words[1:]):
        assert a.t0 <= a.t1 <= b.t0, (a, b)
    assert all(0 <= w.t0 <= w.t1 <= r.dur for w in r.words)
    spans = align_words(SAY, r.words)
    assert all(a[1] <= b[0] and a[2] <= b[2] for a, b in zip(spans, spans[1:]))
    assert coverage(SAY, r.words) >= 0.95
