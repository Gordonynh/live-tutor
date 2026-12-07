"""Is what the microphone heard just the tutor's own voice coming back? (§5, §9.3)

Speech recognition of an echo is a stretch of the sentence being played, with a few wrong
characters. A question about that sentence shares words with it but not one continuous stretch.
So the score is a fuzzy-substring match: 1 − (fewest edits that turn the heard text into some
substring of the spoken text) / (length of the heard text).
"""

from __future__ import annotations

import unicodedata

ECHO_THRESHOLD = 0.6

# Words a student uses to ask and the tutor's sentence does not contain: with one of these in
# the heard text it is a question about the sentence ("为什么 DE 垂直于 PC"), not its echo.
_ASKING = (
    "为什么", "为啥", "怎么", "什么", "吗", "是不是", "能不能", "可不可以", "多少", "哪", "请问", "老师",
    "不懂", "没懂", "没听", "不明白", "不理解", "再讲", "再说", "解释", "等一下", "等等", "慢点",
)


def normalize(text: str) -> str:
    """NFKC, lower case, letters and digits only (drops punctuation and whitespace)."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).lower() if ch.isalnum())


def echo_similarity(heard: str, say: str) -> float:
    """0..1; 1 means ``heard`` occurs verbatim inside ``say`` (after ``normalize``)."""
    a, b = normalize(heard), normalize(say)
    if not a or not b:
        return 0.0
    row = [0] * (len(b) + 1)  # a match may start anywhere in b
    for i, ca in enumerate(a, 1):
        prev_diag, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev_diag, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev_diag + (ca != cb))
    return max(0.0, 1.0 - min(row) / len(a))


def is_echo(heard: str, says: list[str], threshold: float = ECHO_THRESHOLD) -> bool:
    """``says``: the sentence being played and, if known, the one before it, in play order."""
    candidates = [s for s in says if s]
    h, spoken = normalize(heard), normalize("".join(candidates))
    if any(w in h and w not in spoken for w in _ASKING):
        return False
    if len(candidates) > 1:
        candidates.append("".join(candidates))  # heard text may straddle the sentence boundary
    return any(echo_similarity(heard, s) >= threshold for s in candidates)
