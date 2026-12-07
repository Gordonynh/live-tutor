"""Silent timeline (docs/handoff/WP0.md §7) and the offline ``SilentTts``."""

from __future__ import annotations

from contracts.ports import TtsResult, TtsWord

_COMMA = set("，、,")
_STOP = set("。！？；：.!?;:")


def char_ms(ch: str) -> int:
    """Spoken length of one character in ms when there is no audio."""
    if ch.isspace():
        return 0
    if ch in _COMMA:
        return 260
    if ch in _STOP:
        return 420
    if ch == "-":
        return 60
    if ch.isascii() and ch.isalnum():
        return 240
    if "一" <= ch <= "鿿":
        return 210
    return 120


def interp_times(say: str) -> tuple[list[tuple[int, int, int, int]], int]:
    """``(times, dur)``: one ``[c0, c1, t0, t1]`` span per timed character; untimed characters
    (whitespace) join the span before them, leading ones the span after."""
    times: list[tuple[int, int, int, int]] = []
    t = 0
    start = 0  # first character not yet covered by a span
    for i, ch in enumerate(say):
        ms = char_ms(ch)
        if ms == 0:
            if times:
                c0, _, t0, t1 = times[-1]
                times[-1] = (c0, i + 1, t0, t1)
                start = i + 1
            continue
        times.append((start, i + 1, t, t + ms))
        start = i + 1
        t += ms
    return times, t


class SilentTts:
    """No audio, deterministic length. ``words=False`` (default) returns no word list, so the lesson
    is baked with ``timing: "interp"``; ``words=True`` returns one word per timed character, which
    exercises the word-alignment path offline."""

    name = "none"

    def __init__(self, *, words: bool = False) -> None:
        self._words = words

    async def synthesize(self, say: str) -> TtsResult:
        times, dur = interp_times(say)
        words = [
            TtsWord(text=say[c0:c1].strip(), t0=t0, t1=t1) for c0, c1, t0, t1 in times
        ] if self._words else []
        return TtsResult(audio=b"", dur=dur, words=words)
