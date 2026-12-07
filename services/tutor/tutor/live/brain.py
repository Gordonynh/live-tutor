"""QaBrain: pick the qa branch for a student's question (§9.2).

The question and every trigger phrase are normalised (NFKC, lower case, no punctuation or
spaces). Score of a (question, trigger) pair, highest over all triggers wins:

* trigger inside the question → 0.6 + 0.4·len(trigger)/len(question)   (always a hit)
* question inside the trigger → len(question)/len(trigger)
* otherwise                   → Jaccard index of the two character-bigram sets

A best score ≥ 0.35 selects that branch, anything lower the ``_fallback`` branch. Branches whose
id starts with ``_`` are never matched by triggers.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import AsyncIterator, Callable

from contracts import Lesson, Utt

THRESHOLD = 0.35
FALLBACK = "_fallback"


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(c for c in s if c.isalnum())


def _bigrams(s: str) -> set[str]:
    return {s[i : i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


def score(question: str, trigger: str) -> float:
    q, t = normalize(question), normalize(trigger)
    if not q or not t:
        return 0.0
    if len(t) >= 2 and t in q:
        return 0.6 + 0.4 * len(t) / len(q)
    if len(q) >= 2 and q in t:
        return len(q) / len(t)
    a, b = _bigrams(q), _bigrams(t)
    return len(a & b) / len(a | b)


@dataclass(frozen=True)
class QaMatch:
    qa: str  # id of the branch to play
    score: float  # best trigger score, 0..1
    hit: bool  # False: nothing reached the threshold, ``qa`` is the fallback


def match_qa(lesson: Lesson, text: str, threshold: float = THRESHOLD) -> QaMatch:
    best_id, best = FALLBACK, 0.0
    for qa in lesson.qas:
        if qa.id.startswith("_"):
            continue
        s = max((score(text, t) for t in qa.triggers), default=0.0)
        if s > best:
            best_id, best = qa.id, s
    if best >= threshold:
        return QaMatch(best_id, best, True)
    return QaMatch(FALLBACK, best, False)


class QaBrain:
    """The brain of one voice session (``tutor.voice.Brain``): answers from the lesson's qa branches."""

    name = "replay"

    def __init__(self, lesson: Lesson, threshold: float = THRESHOLD):
        self.lesson = lesson  # the session layer reads it for echo detection and turn.end
        self.threshold = threshold

    def match(self, text: str, ctx: object = None) -> str:
        """Id of the branch that will be played (``_fallback`` when nothing matches) → ``ruling.qa``."""
        return match_qa(self.lesson, text, self.threshold).qa

    async def answer(self, text: str, ctx: object = None) -> AsyncIterator[Utt]:
        """The baked sentences of the matched branch. ``Utt.audio`` stays relative to the lesson
        base URL (``/api/lessons/<id>/``)."""
        qa_id = self.match(text, ctx)
        for qa in self.lesson.qas:
            if qa.id == qa_id:
                for utt in qa.utts:
                    yield utt


def brain_factory(lessons: Callable[[str], Lesson | None]) -> Callable[[str], QaBrain]:
    """For ``tutor.voice.create_router``: ``lesson_id -> QaBrain``; LookupError when the lesson
    is unknown or not ready."""

    def make(lesson_id: str) -> QaBrain:
        lesson = lessons(lesson_id)
        if lesson is None:
            raise LookupError(lesson_id)
        return QaBrain(lesson)

    return make
