"""Word timings for engines that give none (v0.4, docs/V04-ARCH.md §5.2).

    tts = AlignedTts(inner, aligner, min_coverage=0.85)

``synthesize(say)``: inner result with words → returned as is (``timing="engine"``). Without words
and with audio: transcribe the audio with ``aligner.transcribe(audio, mime, words=True)``, map the
recognised words onto ``say`` and keep them only when the transcript matched at least ``min_coverage``
of the folded letters and digits of ``say`` one by one, and the times look like speech (``judge_alignment``,
FIX4 #5: enough words, in order, spread over most of the audio, a plausible time per character);
then ``timing="aligned"``. Otherwise
the words stay empty and bake interpolates. An aligner failure never fails the sentence. ``name`` is
``f"{inner.name}+align:{aligner.name}"`` so the cache keeps aligned and unaligned results apart.

Mapping (``align_transcript``): both sides are folded the same way (full-width → half-width,
lower case, punctuation and spaces dropped, 两 → 二, Arabic numbers → their Chinese reading:
``120`` → 一百二十, ``2/3`` → 三分之二, ``3.5`` → 三点五, ``50%`` → 百分之五十, ``√6`` → 根号六),
then matched character by character (``difflib.SequenceMatcher``, which keeps the order). Each
recognised word becomes the stretch of ``say`` its characters matched, timed by the word; words
whose stretches overlap (a number the recogniser split) are merged. The words returned are
substrings of ``say``, so ``align_words`` and bake place them exactly.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from contracts import SttPort, TtsPort, TtsResult
from contracts.ports import TtsWord

log = logging.getLogger("tutor.tts")

# FIX4 #5: what an alignment must look like before a lesson uses it.
MIN_COVERAGE = 0.85  # share of the folded characters of the sentence the transcript matched, one by one
MIN_SPAN = 0.6  # the words must spread over this share of the audio
MS_PER_CHAR = (30, 1500)  # plausible speaking time per folded character, over the span of the words
MAX_INSTANT = 0.3  # share of the words allowed to last 0 ms

_DIGITS = "零一二三四五六七八九"
_SMALL = ((1000, "千"), (100, "百"), (10, "十"))
_SAME = {"两": "二", "〇": "零", "壹": "一", "贰": "二"}
_TOKEN = re.compile(r"√\s*\(?\s*\d+(?:\.\d+)?\s*\)?|\d+(?:\.\d+)?\s*%|\d+\s*/\s*\d+|\d+(?:\.\d+)?|.", re.S)


def _below_10000(n: int) -> str:
    out, zero = "", False
    for value, unit in _SMALL:
        d, n = divmod(n, value)
        if d:
            if zero:
                out += "零"
            out += _DIGITS[d] + unit
            zero = False
        elif out:
            zero = True
    if n:
        if zero and out:
            out += "零"
        out += _DIGITS[n]
    return out


def read_int(n: int) -> str:
    """Chinese reading of a non-negative integer: 10 → 十, 120 → 一百二十, 1005 → 一千零五."""
    if n == 0:
        return "零"
    if n >= 10**12:
        return "".join(_DIGITS[int(c)] for c in str(n))
    yi, rest = divmod(n, 10**8)
    wan, ge = divmod(rest, 10**4)
    out, skipped = "", False
    for group, unit in ((yi, "亿"), (wan, "万"), (ge, "")):
        if not group:
            skipped = skipped or bool(out)
            continue
        if out and (skipped or group < 1000):
            out += "零"
        out += _below_10000(group) + unit
        skipped = False
    if out.startswith("一十"):
        out = out[1:]
    return out


def read_number(text: str) -> str:
    """Chinese reading of ``12``, ``3.14``, ``2/3``, ``50%``, ``√6`` (other text unchanged)."""
    t = "".join(text.split())
    if t.startswith("√"):
        return "根号" + read_number(t[1:].strip("()"))
    if t.endswith("%"):
        return "百分之" + read_number(t[:-1])
    if "/" in t:
        num, den = t.split("/", 1)
        return read_number(den) + "分之" + read_number(num)
    if "." in t:
        whole, frac = t.split(".", 1)
        return read_int(int(whole)) + "点" + "".join(_DIGITS[int(c)] for c in frac)
    try:
        return read_int(int(t))
    except ValueError:
        return t


def fold(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Folded letters and digits of ``text`` and, for each, the span of ``text`` it came from."""
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in _TOKEN.finditer(text):
        tok = m.group()
        rep = read_number(tok) if len(tok) > 1 or tok.isdigit() else unicodedata.normalize("NFKC", tok).lower()
        for ch in rep:
            ch = _SAME.get(ch, ch)
            if ch.isalnum():
                chars.append(ch)
                spans.append((m.start(), m.end()))
    return "".join(chars), spans


def align_transcript(say: str, words: Sequence[TtsWord], dur: int | None = None) -> list[TtsWord]:
    """Recognised ``words`` (any spelling of the numbers) → words of ``say`` with their times."""
    return _align(say, words, dur)[0]


def matched_share(say: str, words: Sequence[TtsWord]) -> float:
    """Share of the folded characters of ``say`` that a character of the transcript matched (in
    order). Unlike ``align.coverage`` this does not count the characters between two matches: a
    two-character transcript matching the first and last character of a sentence scores 2/n."""
    return _align(say, words, None)[1]


def judge_alignment(say: str, heard: Sequence[TtsWord], dur: int | None,
                    min_coverage: float = MIN_COVERAGE) -> tuple[list[TtsWord], float, str | None]:
    """The aligned words, the matched share, and why they cannot be used (None: usable). Besides
    coverage (FIX4 #5): enough words for the sentence, times in order, spread over at least
    ``MIN_SPAN`` of the audio, a plausible time per character, few zero-length words."""
    words, share, n_chars = _align(say, heard, dur)
    if not words:
        return [], 0.0, "没有对上的字"
    if share < min_coverage:
        return words, share, f"覆盖率 {share:.0%} 不到 {min_coverage:.0%}"
    if len(words) < min(3, max(1, n_chars // 4)):
        return words, share, f"只对上了 {len(words)} 个词"
    if any(b.t0 < a.t0 or b.t0 < a.t1 for a, b in zip(words, words[1:])):
        return words, share, "时间不是单调的"
    span = words[-1].t1 - words[0].t0
    if dur and dur > 0 and n_chars >= 4 and span < MIN_SPAN * dur:
        return words, share, f"词只占了音频的 {span / dur:.0%}"
    per = span / max(1, n_chars)
    if n_chars >= 4 and not MS_PER_CHAR[0] <= per <= MS_PER_CHAR[1]:
        return words, share, f"每个字 {per:.0f} 毫秒，不像在说话"
    if len(words) >= 3 and sum(w.t1 <= w.t0 for w in words) > MAX_INSTANT * len(words):
        return words, share, "太多词没有时长"
    return words, share, None


def _align(say: str, words: Sequence[TtsWord], dur: int | None) -> tuple[list[TtsWord], float, int]:
    say_f, say_spans = fold(say)
    tr_chars: list[str] = []
    tr_info: list[tuple[int, int, int]] = []  # word index, t0, t1 per folded transcript char
    for wi, w in enumerate(words):
        wf, _ = fold(w.text)
        n = len(wf)
        for k, ch in enumerate(wf):
            tr_chars.append(ch)
            tr_info.append((wi, w.t0 + (w.t1 - w.t0) * k // n, w.t0 + (w.t1 - w.t0) * (k + 1) // n))
    if not say_f or not tr_chars:
        return [], 0.0, len(say_f)
    per_word: dict[int, list[int]] = {}  # word index → [c0, c1, t0, t1]
    sm = SequenceMatcher(None, "".join(tr_chars), say_f, autojunk=False)
    blocks = sm.get_matching_blocks()
    share = sum(b.size for b in blocks) / len(say_f)
    for block in blocks:
        for k in range(block.size):
            wi, t0, t1 = tr_info[block.a + k]
            c0, c1 = say_spans[block.b + k]
            cur = per_word.get(wi)
            if cur is None:
                per_word[wi] = [c0, c1, t0, t1]
            else:
                cur[0], cur[1] = min(cur[0], c0), max(cur[1], c1)
                cur[2], cur[3] = min(cur[2], t0), max(cur[3], t1)
    merged: list[list[int]] = []
    for wi in sorted(per_word):
        c0, c1, t0, t1 = per_word[wi]
        if merged and c0 < merged[-1][1]:  # overlapping stretches: one number split in two words
            prev = merged[-1]
            prev[1], prev[3] = max(prev[1], c1), max(prev[3], t1)
            continue
        merged.append([c0, c1, t0, t1])
    out: list[TtsWord] = []
    limit = dur if dur and dur > 0 else None
    for c0, c1, t0, t1 in merged:
        if out:
            t0 = max(t0, out[-1].t0)
            out[-1].t1 = min(out[-1].t1, t0)
        if limit is not None:
            t0, t1 = min(t0, limit), min(t1, limit)
        out.append(TtsWord(text=say[c0:c1], t0=t0, t1=max(t1, t0)))
    return out, share, len(say_f)


class AlignedTts:
    def __init__(self, inner: TtsPort, aligner: SttPort, *, min_coverage: float = MIN_COVERAGE) -> None:
        self.inner = inner
        self.aligner = aligner
        self.min_coverage = min_coverage
        self.name = f"{inner.name}+align:{aligner.name}"
        self.last_coverage: float | None = None  # of the last sentence the aligner answered (diagnostics)

    async def synthesize(self, say: str) -> TtsResult:
        res = await self.inner.synthesize(say)
        self.last_coverage = None
        if res.words or not res.audio:
            return res
        try:
            heard = await self.aligner.transcribe(res.audio, res.mime, words=True)
        except Exception as e:  # noqa: BLE001 - alignment is best effort; the sentence keeps its sound
            log.info("alignment skipped (%s): %s", self.aligner.name, getattr(e, "code", type(e).__name__))
            return res
        words, self.last_coverage, why = judge_alignment(say, heard.words, res.dur, self.min_coverage)
        if why is not None:
            log.info("alignment rejected: %s", why)
            return res
        return res.model_copy(update={"words": words, "timing": "aligned"})
