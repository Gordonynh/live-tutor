"""``bake``: put an unbaked ``Lesson`` on a timeline (MVP-ARCH §4.3, WP0 handoff §7).

With TTS word boundaries, every word is located in ``Utt.say`` and an op starts at the ``t0`` of
the first word that reaches past its cue offset. Without them (or when too little of the sentence
can be aligned) the timeline is interpolated per character with punctuation weights and
``timing`` is ``"interp"``; that is also the silent, offline path.
"""

from __future__ import annotations

import unicodedata
from difflib import SequenceMatcher
from typing import Mapping, Sequence

from contracts import Lesson, TtsResult, TtsWord, Utt

# reveal duration bounds in ms per op kind; text is per character of the jotted line
BOUNDS = {
    "fig.show": (400, 900), "fig.pulse": (500, 1000), "fig.mark": (300, 800), "mat.mark": (300, 800),
    "fig.meas": (400, 900), "fig.view": (800, 2000), "mat.view": (400, 900), "math": (600, 2400),
}
TEXT_MS = (60, 120)
MIN_COVERAGE = 0.5  # share of spoken characters the word list must account for

Core = tuple[int, int, int, int]  # characters [k0, k1) of say are spoken during [t0, t1) ms


def char_ms(ch: str) -> int:
    """Silent-timeline model: how long one character of ``say`` takes."""
    if ch.isspace():
        return 0
    if ch in "，、,":
        return 260
    if ch in "。！？；：.!?;:":
        return 420
    if ch == "-":
        return 60
    if ch.isascii() and ch.isalnum():
        return 240
    if "一" <= ch <= "鿿":
        return 210
    return 120


def interp(say: str, total: int | None = None) -> tuple[list[Core], int]:
    """One span per timed character; stretched to ``total`` ms when the audio length is known."""
    cores: list[Core] = []
    t = 0
    for i, ch in enumerate(say):
        if ms := char_ms(ch):
            cores.append((i, i + 1, t, t + ms))
            t += ms
    if total and t and total != t:
        cores = [(k0, k1, round(t0 * total / t), round(t1 * total / t)) for k0, k1, t0, t1 in cores]
    return cores, total or t


def align(say: str, words: Sequence[TtsWord]) -> list[Core] | None:
    """Locate each TTS word in ``say``, in order. Punctuation, spacing, case and full/half width
    are ignored; words that cannot be found are skipped. None when the match is too poor."""
    def key(ch: str) -> str:
        return unicodedata.normalize("NFKC", ch).casefold()[:1]

    at = [i for i, ch in enumerate(say) if ch.isalnum()]
    owner = [n for n, w in enumerate(words) for ch in w.text if ch.isalnum()]
    spoken = [key(ch) for w in words for ch in w.text if ch.isalnum()]
    if not at or not spoken:
        return None
    found: dict[int, list[int]] = {}
    hits = 0
    matcher = SequenceMatcher(None, [key(say[i]) for i in at], spoken, autojunk=False)
    for a, b, n in matcher.get_matching_blocks():
        hits += n
        for k in range(n):
            found.setdefault(owner[b + k], []).append(at[a + k])
    if hits < MIN_COVERAGE * len(at):
        return None
    cores: list[Core] = []
    t0 = t1 = 0
    for n in sorted(found):  # matching blocks are monotonic, so the spans are too
        t0 = max(words[n].t0, t0)
        t1 = max(words[n].t1, t0, t1)
        cores.append((min(found[n]), max(found[n]) + 1, t0, t1))
    return cores


def bake_utt(utt: Utt, words: Sequence[TtsWord] | None = None, *, dur: int | None = None,
             audio: str | None = None) -> Utt:
    """Fill ``times``, ``dur``, ``timing`` and every op's ``t`` / ``dur``.

    ``words``: TTS word boundaries (ms from the start of the audio); ``dur``: audio length in ms;
    ``audio``: URL to store in ``Utt.audio`` (left unchanged when None).
    """
    cores = align(utt.say, words) if words else None
    if cores:
        timing, total = "tts", max(dur or 0, cores[-1][3])
    else:
        timing = "interp"
        cores, total = interp(utt.say, dur)
    n = len(cores)
    times = [(cores[i][0] if i else 0, cores[i + 1][0] if i + 1 < n else len(utt.say), cores[i][2], cores[i][3])
             for i in range(n)]
    # an op starts with the first word (character) that reaches past its cue: at the very start
    # of the utterance for a cue at offset 0, at the end when nothing is spoken after the cue
    starts = [next((t0 for _, k1, t0, _ in cores if k1 > op.at), total) if op.at else 0 for op in utt.ops]
    marks = sorted({*starts, total})
    ops = []
    for op, t in zip(utt.ops, starts):
        gap = next((m for m in marks if m > t), total) - t  # until the next later cue of this utt
        if op.k == "text":
            chars = sum(len(run.s) for run in op.runs)
            lo, hi = TEXT_MS[0] * chars, TEXT_MS[1] * chars
        else:
            lo, hi = BOUNDS[op.k]
        ops.append(op.model_copy(update={"t": t, "dur": min(max(gap, lo), hi)}))
    return utt.model_copy(update={"audio": audio if audio is not None else utt.audio, "dur": total,
                                  "timing": timing, "times": times, "ops": ops})


def bake(lesson: Lesson, tts: Mapping[str, TtsResult | Sequence[TtsWord]] | None = None, *,
         audio: Mapping[str, str] | None = None) -> Lesson:
    """Bake every utterance of the lesson (beats and qa branches).

    ``tts``: utt id -> ``TtsResult`` (or just its word list). Utterances without an entry, or
    whose words cannot be aligned, get the interpolated timeline. ``audio``: utt id -> audio URL;
    by default an utterance with a ``TtsResult`` that carries audio gets ``audio/<utt id>.mp3``.
    """
    tts, audio = tts or {}, audio or {}

    def one(utt: Utt) -> Utt:
        entry, url = tts.get(utt.id), audio.get(utt.id)
        if isinstance(entry, TtsResult):
            if url is None and entry.audio:
                url = f"audio/{utt.id}.mp3"
            return bake_utt(utt, entry.words, dur=entry.dur or None, audio=url)
        return bake_utt(utt, entry, audio=url)

    update = {key: [sec.model_copy(update={"utts": [one(u) for u in sec.utts]}) for sec in getattr(lesson, key)]
              for key in ("beats", "qas")}
    return Lesson.model_validate(lesson.model_copy(update=update).model_dump())
