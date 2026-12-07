"""Place TTS words on the characters of ``say``.

Reference implementation of §4.3 step 3 (``bake`` in board-script owns the real one); here it
measures how much of a sentence the engine's word list covers.
"""

from __future__ import annotations

from collections.abc import Sequence

from contracts.ports import TtsWord

_LOOKAHEAD = 24  # how far past the cursor a word may start (skipped punctuation, unread symbols)


def _find(say: str, word: str, start: int) -> tuple[int, int] | None:
    """First occurrence of ``word`` in ``say`` at or after ``start``, ignoring case and whitespace
    on both sides. Returns the character span in ``say``."""
    w = [c for c in word.lower() if not c.isspace()]
    if not w:
        return None
    low = say.lower()
    for c0 in range(start, min(len(say), start + _LOOKAHEAD)):
        i, k = c0, 0
        while i < len(say) and k < len(w):
            if low[i] == w[k]:
                k += 1
            elif not (k and low[i].isspace()):
                break
            i += 1
        if k == len(w):
            return c0, i
    return None


def align_words(say: str, words: Sequence[TtsWord]) -> list[tuple[int, int, int, int]]:
    """``[c0, c1, t0, t1]`` per word that can be located, in order. Words that cannot be found
    (the engine normalised the text) are skipped."""
    spans: list[tuple[int, int, int, int]] = []
    cursor = 0
    for w in words:
        hit = _find(say, w.text, cursor)
        if hit is None:
            continue
        spans.append((hit[0], hit[1], w.t0, w.t1))
        cursor = hit[1]
    return spans


def coverage(say: str, words: Sequence[TtsWord]) -> float:
    """Share of the letters and digits of ``say`` that fall inside an aligned word."""
    covered = [False] * len(say)
    for c0, c1, _, _ in align_words(say, words):
        covered[c0:c1] = [True] * (c1 - c0)
    spoken = [i for i, ch in enumerate(say) if ch.isalnum()]
    return sum(covered[i] for i in spoken) / len(spoken) if spoken else 1.0
