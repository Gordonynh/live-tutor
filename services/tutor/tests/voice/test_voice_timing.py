"""Alignment of recognised words onto a sentence (tutor.tts.timing), offline."""

from __future__ import annotations

import pytest

from contracts.ports import SttResult, TtsResult, TtsWord
from tutor.providers import ProviderError
from tutor.tts.align import align_words, coverage
from tutor.tts.timing import AlignedTts, align_transcript, fold, read_int, read_number

SAY = "所以 BE 等于三分之二倍根号六，二面角是一百二十度。"


@pytest.mark.parametrize("n,zh", [(0, "零"), (2, "二"), (10, "十"), (11, "十一"), (20, "二十"), (105, "一百零五"),
                                  (110, "一百一十"), (120, "一百二十"), (1005, "一千零五"), (1050, "一千零五十"),
                                  (10000, "一万"), (10005, "一万零五"), (120000, "十二万"), (100000001, "一亿零一")])
def test_read_int(n, zh):
    assert read_int(n) == zh


def test_read_number_forms():
    assert [read_number(x) for x in ("2/3", "3.14", "50%", "√6", "√(6)")] == [
        "三分之二", "三点一四", "百分之五十", "根号六", "根号六"]


def test_fold_maps_back_to_the_source():
    text, spans = fold("ＢＥ＝120度，两条")
    assert text == "be一百二十度二条"
    assert spans[2] == spans[5] == (3, 6)  # every reading char of "120" points at "120"


def words(parts: list[str], step: int = 300) -> list[TtsWord]:
    return [TtsWord(text=t, t0=i * step, t1=(i + 1) * step) for i, t in enumerate(parts)]


def test_arabic_digits_and_symbols_align_to_the_reading():
    heard = words(["所以", "BE", "等于", "2/3", "倍", "√6", "，", "二面角", "是", "120", "度"])
    got = align_transcript(SAY, heard, 4000)
    assert [w.text for w in got] == ["所以", "BE", "等于", "三分之二", "倍", "根号六", "二面角", "是", "一百二十", "度"]
    assert coverage(SAY, got) == 1.0
    assert len(align_words(SAY, got)) == len(got)  # bake finds every word
    assert all(a.t1 <= b.t0 for a, b in zip(got, got[1:]))


def test_a_number_split_over_two_words_is_merged():
    got = align_transcript("角是120度", words(["角是", "一百", "二十", "度"]))  # digits in say: one span
    assert [w.text for w in got] == ["角是", "120", "度"]
    assert (got[1].t0, got[1].t1) == (300, 900)


def test_times_are_clamped_to_the_clip():
    got = align_transcript("你好", words(["你", "好"], step=900), 1000)
    assert got[-1].t1 <= 1000 and got[-1].t0 <= got[-1].t1


class FakeTts:
    name = "fake:tts-1:alloy"

    def __init__(self, words=()):
        self.words = list(words)

    async def synthesize(self, say):
        return TtsResult(audio=b"\xff" * 10, mime="audio/mpeg", dur=4000, words=self.words)


class FakeStt:
    name = "fake:whisper-1"

    def __init__(self, result):
        self.result = result
        self.calls = 0

    async def transcribe(self, audio, mime, *, language="zh", words=False):
        self.calls += 1
        assert words
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_aligned_tts_uses_engine_words_without_transcribing():
    stt = FakeStt(SttResult(text=""))
    tts = AlignedTts(FakeTts([TtsWord(text="所以", t0=0, t1=200)]), stt)
    res = await tts.synthesize(SAY)
    assert res.timing == "engine" and stt.calls == 0
    assert tts.name == "fake:tts-1:alloy+align:fake:whisper-1"


async def test_aligned_tts_rejects_a_transcript_of_another_sentence():
    res = await AlignedTts(FakeTts(), FakeStt(SttResult(text="x", words=words(list("完全不同的一句话"))))).synthesize(SAY)
    assert res.words == [] and res.audio


async def test_aligned_tts_survives_any_aligner_failure():
    for err in (ProviderError("server", "x"), RuntimeError("boom")):
        res = await AlignedTts(FakeTts(), FakeStt(err)).synthesize(SAY)
        assert res.words == [] and res.audio


async def test_aligned_tts_accepts_a_good_transcript():
    heard = SttResult(text="", words=words(["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"]))
    res = await AlignedTts(FakeTts(), FakeStt(heard)).synthesize(SAY)
    assert res.timing == "aligned" and coverage(SAY, res.words) >= 0.85


# ---------------------------------------------------------------- FIX4 #5: alignments that only look covered


def test_matched_share_counts_matched_characters_not_the_gaps():
    # two words matching the first and last characters "cover" the whole stretch between them
    from tutor.tts.timing import matched_share
    heard = words(["所", "度"])
    got = align_transcript(SAY, heard, 4000)
    assert coverage(SAY, got) < 0.2 or len(got) == 2  # whatever the stretch, ...
    assert matched_share(SAY, heard) < 0.1  # ... two of ~24 characters matched


@pytest.mark.parametrize("heard,why", [
    (words(["所以", "度"]), "覆盖率"),  # two characters of the sentence
    ([TtsWord(text=t, t0=0, t1=0) for t in ["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"]], None),
    (words(["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"], step=20), "音频"),  # 200 ms of 4 s
    (list(reversed(words(["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"]))), None),
])
def test_judge_alignment_rejects_gamed_timings(heard, why):
    from tutor.tts.timing import judge_alignment
    _, _, reason = judge_alignment(SAY, heard, 4000)
    assert reason is not None and (why is None or why in reason)


def test_judge_alignment_accepts_speech_like_timings():
    from tutor.tts.timing import judge_alignment
    heard = words(["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"])
    got, share, reason = judge_alignment(SAY, heard, 4000)
    assert reason is None and share == 1.0 and len(got) == 10


async def test_aligned_tts_rejects_words_squeezed_into_a_corner():
    heard = SttResult(text="", words=words(["所以", "BE", "等于", "2/3", "倍", "√6", "二面角", "是", "120", "度"], step=20))
    res = await AlignedTts(FakeTts(), FakeStt(heard)).synthesize(SAY)
    assert res.words == [] and res.timing != "aligned"
