"""``bake``: put an unbaked ``Lesson`` on a timeline (MVP-ARCH §4.3, WP0 handoff §7).

With TTS word boundaries, every word is located in ``Utt.say`` and an op starts at the ``t0`` of
the first word that reaches past its cue offset (so a cue at offset 0 fires with the first word,
not at the start of the audio). Without them (or when too little of the sentence can be aligned)
the timeline is interpolated per character with punctuation weights and ``timing`` is
``"interp"``; that is also the silent, offline path.

An op lasts until the next later cue of its sentence, clamped per kind (``BOUNDS``; a ``fig.show``
that draws a curve, an equation or an electron bridge gets the longer ``SLOW_SHOW``). A jotted
line is clamped to 60–120 ms per written glyph (``glyphs``: what ends up on the board, not the
length of the TeX source), and board lines (``text``, ``math``) never run more than ``TAIL_MS``
past the end of their sentence.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Mapping, Sequence

from contracts import Lesson, Run, TtsResult, TtsWord, Utt

# reveal duration bounds in ms per op kind; text is per character of the jotted line
BOUNDS = {
    "fig.show": (400, 900), "fig.pulse": (500, 1000), "fig.mark": (300, 800), "mat.mark": (300, 800),
    "fig.meas": (400, 900), "fig.view": (800, 2000), "mat.view": (400, 900), "math": (600, 2400),
    "fig.grid": (400, 1200),
    # v0.5 general vocabulary (docs/V05-ARCH.md §2.3): a script table, a line mark, a picture card
    "tab": (600, 2400), "line.mark": (300, 800), "pic": (400, 900),
}
# entities that are drawn stroke by stroke and take longer than a point or a label: a whole curve
# (`f`, `g1`), a piece of one, an equation skeleton, an electron bridge (docs/V02-ARCH.md §2.5), a
# pedigree chart or one generation of it, a molecule, the cage of its electron pairs
# (docs/V03-ARCH.md §2.5). Told from the entity string alone, whatever the figure kind.
SLOW_ENT = re.compile(r"(?:[a-z]\d*|arc\(.*\)|eqn|bridge\(.*\)|wire|chart|gen\(.*\)|mol\(.*\)|cage\(.*\))")
SLOW_SHOW = (700, 1600)
TEXT_MS = (60, 120)  # per written glyph
TAIL_MS = 350  # how far a board line may run past the end of its sentence: the runtime's gap between sentences
# TeX commands that draw nothing themselves; every other command (\perp, \angle, \sqrt …) is one glyph.
# \ce (mhchem) only switches notation: \ce{KMnO4} is 5 glyphs.
TEX_LAYOUT = frozenset({"text", "dfrac", "frac", "tfrac", "mathrm", "mathbf", "mathit", "left", "right", "quad",
                        "qquad", "displaystyle", "limits", "ce"})
_TEX_TOKEN = re.compile(r"\\([A-Za-z]+)|\\.|\S")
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


def glyphs(runs: Sequence[Run]) -> int:
    """Written glyphs of a jotted line. A text run counts its non-space characters; a math run
    counts what gets drawn: ``\\text{-}`` is 1, ``\\dfrac{2 \\sqrt{6}}{3}`` is 4, ``A_1`` is 2."""
    n = 0
    for run in runs:
        if run.t != "math":
            n += sum(not ch.isspace() for ch in run.s)
            continue
        for m in _TEX_TOKEN.finditer(run.s):
            if m.group(1):
                n += m.group(1) not in TEX_LAYOUT
            elif not m.group().startswith("\\"):
                n += m.group() not in "{}_^&~$"
    return max(n, 1)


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
    # an op starts with the first word (character) that reaches past its cue: with the first word
    # for a cue at offset 0, at the end when nothing is spoken after the cue
    starts = [next((t0 for _, k1, t0, _ in cores if k1 > op.at), total) for op in utt.ops]
    marks = sorted({*starts, total})
    ops = []
    for op, t in zip(utt.ops, starts):
        gap = next((m for m in marks if m > t), total) - t  # until the next later cue of this utt
        if op.k == "text":
            n = glyphs(op.runs)
            lo, hi = TEXT_MS[0] * n, TEXT_MS[1] * n
        elif op.k == "fig.show" and any(SLOW_ENT.fullmatch(ent) for ent in op.ents):
            lo, hi = SLOW_SHOW
        else:
            lo, hi = BOUNDS[op.k]
        dur = min(max(gap, lo), hi)
        if op.k in ("text", "math"):
            dur = min(dur, total + TAIL_MS - t)
        ops.append(op.model_copy(update={"t": t, "dur": dur}))
    return utt.model_copy(update={"audio": audio if audio is not None else utt.audio, "dur": total,
                                  "timing": timing, "times": times, "ops": ops})


def bake(lesson: Lesson, tts: Mapping[str, TtsResult | Sequence[TtsWord]] | None = None, *,
         audio: Mapping[str, str] | None = None) -> Lesson:
    """Bake every utterance of the lesson (stanzas and qa branches).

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
              for key in ("stanzas", "qas")}
    return Lesson.model_validate(lesson.model_copy(update=update).model_dump())
