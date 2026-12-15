# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/scheduler.py (SpacedRepetitionScheduler: schedule_review, retrievability,
# forgetting_risk, replay, hydrate, _resolved_quality, _snap_interval_index) and models.py (RepetitionState,
# LearningEvidence), DeepTutor 1.6.15. One knowledge type (intervals 1, 3, 7, 14, 30 days); no LearningProgress, error
# records, review queue, debug mode or retention re-targeting; dataclasses instead of pydantic.
"""Review state of one topic (docs/V10-ARCH.md §2.3, §4.2): stability, difficulty, forgetting risk, next review.

The algorithm is DeepTutor's baseline (exponential forgetting with a cold-start prior, not a fitted FSRS): a correct
answer grows stability more when it was harder to recall and well spaced, a failure shrinks it, and practice inside
one short session refreshes recall without counting as another durable review. ``replay`` folds a list of reviews in
order and gives exactly the state that applying ``schedule_review`` one by one gives, so the stats can always be
rebuilt from evidence (§9.2 item 3).

Times are seconds since the epoch; intervals are days.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, fields, replace
from typing import Literal

INTERVALS: tuple[int, ...] = (1, 3, 7, 14, 30)
"""The interval sequence (days) of the one knowledge type a worked problem is."""
INITIAL_DIFFICULTY = 0.4
DAY = 86400.0

DEFAULT_DESIRED_RETENTION = 0.9
MIN_DESIRED_RETENTION = 0.7
MAX_DESIRED_RETENTION = 0.99
_MIN_STABILITY_DAYS = 0.5
_FAIL_QUALITY = 0.5
_EPS = 1e-6
# Short-interval practice is not another durable retrieval. The threshold uses a fixed baseline interval, not the
# configurable recall target, so changing that target cannot alter replayed transitions.
_SAME_SESSION_DAYS = 0.25


def validate_desired_retention(value: float) -> float:
    desired = float(value)
    if not math.isfinite(desired) or not MIN_DESIRED_RETENTION <= desired <= MAX_DESIRED_RETENTION:
        raise ValueError(f"desired_retention must be between {MIN_DESIRED_RETENTION} and {MAX_DESIRED_RETENTION}")
    return desired


@dataclass
class RepetitionState:
    next_review_at: float
    interval_index: int = 0
    consecutive_correct: int = 0
    consecutive_wrong: int = 0
    # ``stability == 0`` means "never hydrated": ``hydrate`` fills it from ``interval_index`` without moving the due time.
    difficulty: float = 0.3
    stability: float = 0.0
    retrievability: float = 1.0
    desired_retention: float = DEFAULT_DESIRED_RETENTION
    review_count: int = 0
    lapse_count: int = 0
    last_review_at: float | None = None
    # The review (or initial schedule) that set ``next_review_at``; practice inside one session moves
    # ``last_review_at`` but keeps this anchor.
    last_scheduled_at: float | None = None
    scheduled_after_failure: bool = False

    def copy(self) -> RepetitionState:
        return replace(self)

    def dump(self) -> dict[str, float | None]:
        """Every field as a number (booleans 0 / 1): the form stored in ``topic_stats.base_json``."""
        return {k: (float(v) if isinstance(v, (bool, int)) else v) for k, v in asdict(self).items()}

    @classmethod
    def load(cls, data: dict[str, float | None]) -> RepetitionState:
        kinds = {f.name: f.type for f in fields(cls)}
        out: dict[str, object] = {}
        for k, v in data.items():
            if k not in kinds:
                continue
            t = str(kinds[k])
            if v is None:
                out[k] = None
            elif t.startswith("int"):
                out[k] = int(v)
            elif t.startswith("bool"):
                out[k] = bool(v)
            else:
                out[k] = float(v)
        return cls(**out)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Review:
    """One graded piece of evidence (DeepTutor's ``LearningEvidence``, only the fields the scheduler reads)."""

    timestamp: float
    quality: float | None = None
    result: Literal["correct", "incorrect", "partial"] = "incorrect"
    assessment_type: Literal["quiz", "qualitative", "review"] = "quiz"
    hints_used: int = 0
    attempt_count: int = 1


class Retention:
    """DeepTutor's ``SpacedRepetitionScheduler`` for one knowledge type."""

    def __init__(self, *, desired_retention: float = DEFAULT_DESIRED_RETENTION) -> None:
        self.desired_retention = validate_desired_retention(desired_retention)

    @staticmethod
    def _stability_from_interval(interval_days: float, desired_retention: float) -> float:
        retention = min(max(desired_retention, _EPS), 1.0 - _EPS)
        if interval_days <= 0:
            return _MIN_STABILITY_DAYS
        return max(_MIN_STABILITY_DAYS, interval_days / -math.log(retention))

    @staticmethod
    def _interval_from_stability(stability: float, desired_retention: float) -> float:
        retention = min(max(desired_retention, _EPS), 1.0 - _EPS)
        return max(_EPS, max(stability, _EPS) * -math.log(retention))

    def _scheduled_interval_days(self, state: RepetitionState) -> float:
        if state.review_count == 0 and INTERVALS[0] == 0:
            return 0.0
        interval_days = self._interval_from_stability(state.stability, state.desired_retention)
        if state.scheduled_after_failure:
            interval_days = min(interval_days, max(interval_days * 0.5, _MIN_STABILITY_DAYS * 0.2))
        return interval_days

    def hydrate(self, state: RepetitionState) -> RepetitionState:
        """Fill the retention fields of a state that only has ``interval_index``; ``next_review_at`` stays."""
        if state.stability > 0:
            if state.difficulty <= 0:
                state.difficulty = INITIAL_DIFFICULTY
            return state
        max_index = len(INTERVALS) - 1
        state.interval_index = max(0, min(state.interval_index, max_index))
        state.desired_retention = state.desired_retention or DEFAULT_DESIRED_RETENTION
        state.stability = self._stability_from_interval(float(INTERVALS[state.interval_index]), state.desired_retention)
        state.difficulty = INITIAL_DIFFICULTY
        if state.retrievability <= 0:
            state.retrievability = 1.0
        return state

    def get_initial_state(self, *, now: float | None = None,
                          desired_retention: float | None = None) -> RepetitionState:
        first_interval = float(INTERVALS[0])
        moment = time.time() if now is None else now
        desired = self.desired_retention if desired_retention is None else validate_desired_retention(desired_retention)
        stability = self._stability_from_interval(first_interval, DEFAULT_DESIRED_RETENTION)
        initial_interval = first_interval if first_interval == 0 else self._interval_from_stability(stability, desired)
        return RepetitionState(next_review_at=moment + initial_interval * DAY, difficulty=INITIAL_DIFFICULTY,
                               stability=stability, retrievability=1.0, desired_retention=desired,
                               last_scheduled_at=moment)

    def schedule_next(self, state: RepetitionState, is_correct: bool) -> RepetitionState:
        review = Review(timestamp=time.time(), assessment_type="review",
                        result="correct" if is_correct else "incorrect", quality=1.0 if is_correct else 0.0)
        return self.schedule_review(state, review)

    def schedule_review(self, state: RepetitionState, review: Review, *, now: float | None = None) -> RepetitionState:
        """Apply one review to ``state`` in place (and return it)."""
        self.hydrate(state)
        event_moment = review.timestamp if now is None else now
        # A late write keeps its own timestamp but cannot move the last review backwards in time.
        moment = max(event_moment, state.last_review_at) if state.last_review_at is not None else event_moment
        quality = resolved_quality(review)
        max_index = len(INTERVALS) - 1

        # A successful delayed retrieval is stronger evidence than an immediate repetition: measure the state before
        # applying the review.
        previous_stability = max(state.stability, _EPS)
        previous_retrievability = self.retrievability(state, now=moment)
        elapsed_days = max(0.0, moment - state.last_review_at) / DAY if state.last_review_at is not None else 0.0
        same_session_days = min(_SAME_SESSION_DAYS,
                                self._interval_from_stability(previous_stability, DEFAULT_DESIRED_RETENTION) * 0.5)
        if state.last_review_at is not None and elapsed_days < same_session_days:
            if quality >= _FAIL_QUALITY:
                # Repeated practice refreshes recall, but must not multiply stability or postpone the deadline.
                state.review_count += 1
                state.last_review_at = moment
                state.retrievability = 1.0
                state.consecutive_wrong = 0
                return state
            if state.scheduled_after_failure and (review.result == "partial"
                                                  or review.assessment_type == "qualitative"):
                # Formative follow-ups within an active repair episode are not repeated independent lapses.
                state.review_count += 1
                state.last_review_at = moment
                state.retrievability = max(quality, 0.2)
                return state
        spacing_ratio = min(elapsed_days / previous_stability, 4.0)

        # Surprising failures raise difficulty; strong retrieval lowers it.
        outcome_error = (1.0 - quality) - state.difficulty
        surprise = previous_retrievability - quality
        state.difficulty = float(min(0.95, max(0.05, state.difficulty + 0.12 * outcome_error + 0.08 * surprise)))

        if quality < _FAIL_QUALITY:
            state.consecutive_wrong += 1
            state.consecutive_correct = 0
            state.lapse_count += 1
            retention_factor = 0.55 - 0.25 * previous_retrievability
            difficulty_factor = 1.0 - 0.25 * state.difficulty
            state.stability = max(_MIN_STABILITY_DAYS * 0.1, previous_stability * retention_factor * difficulty_factor)
            state.retrievability = max(quality, 0.2)
            if state.consecutive_wrong >= 2:
                state.consecutive_wrong = 0
        else:
            state.consecutive_wrong = 0
            state.consecutive_correct += 1
            retrieval_effort = 1.0 + (1.0 - previous_retrievability) * 1.5
            spacing_bonus = 1.0 + spacing_ratio * 0.15
            learnability = 1.35 - 0.6 * state.difficulty
            quality_strength = max(0.0, (quality - _FAIL_QUALITY) / (1.0 - _FAIL_QUALITY))
            growth = 1.0 + quality_strength * learnability * retrieval_effort * spacing_bonus
            if quality >= 0.8 and state.consecutive_correct >= 2:
                growth *= 1.15
            state.stability = max(_MIN_STABILITY_DAYS, previous_stability * growth)
            state.retrievability = 1.0
            if state.consecutive_correct >= 2:
                state.consecutive_correct = 0

        state.review_count += 1
        state.last_review_at = moment
        state.last_scheduled_at = moment
        state.scheduled_after_failure = quality < _FAIL_QUALITY
        interval_days = self._scheduled_interval_days(state)
        state.next_review_at = moment + interval_days * DAY
        state.interval_index = _snap_interval_index(interval_days, max_index)
        return state

    def retrievability(self, state: RepetitionState, *, now: float | None = None) -> float:
        moment = time.time() if now is None else now
        stability = max(state.stability, _EPS)
        anchor = state.last_review_at if state.last_review_at is not None else state.next_review_at
        elapsed_days = max(0.0, (moment - anchor) / DAY)
        return float(min(1.0, max(0.0, math.exp(-elapsed_days / stability))))

    def forgetting_risk(self, state: RepetitionState, *, now: float | None = None) -> float:
        """1 - recall, plus up to 0.25 when overdue (a week overdue = full) and 0.1 per lapse (at most 0.2)."""
        moment = time.time() if now is None else now
        risk = 1.0 - self.retrievability(state, now=moment)
        if moment > state.next_review_at:
            overdue_days = (moment - state.next_review_at) / DAY
            risk += min(overdue_days / 7.0, 0.25)
        if state.lapse_count:
            risk += min(0.1 * state.lapse_count, 0.2)
        return float(min(1.0, max(0.0, risk)))

    def replay(self, reviews: list[Review], *, now: float | None = None, desired_retention: float | None = None,
               initial_state: RepetitionState | None = None) -> RepetitionState:
        """The state after ``reviews`` (in the given order) from ``initial_state`` (not changed), or from the initial
        state at the first review's time."""
        if initial_state is not None:
            if desired_retention is not None:
                raise ValueError("initial_state already contains desired_retention")
            state = initial_state.copy()
            for event in reviews:
                self.schedule_review(state, event, now=event.timestamp)
            return state
        if not reviews:
            return self.get_initial_state(now=now, desired_retention=desired_retention)
        state = self.get_initial_state(now=reviews[0].timestamp, desired_retention=desired_retention)
        for event in reviews:
            self.schedule_review(state, event, now=event.timestamp)
        return state


def resolved_quality(review: Review) -> float:
    if review.quality is not None:
        quality = float(review.quality)
    elif review.result == "correct":
        quality = 1.0
    elif review.result == "partial":
        quality = 0.4
    else:
        quality = 0.0
    if review.quality is None:
        quality -= min(0.25, review.hints_used * 0.08)
        quality -= min(0.2, max(0, review.attempt_count - 1) * 0.05)
    return max(0.0, min(1.0, quality))


def _snap_interval_index(interval_days: float, max_index: int) -> int:
    nearest = min(range(len(INTERVALS)), key=lambda i: abs(float(INTERVALS[i]) - interval_days))
    return max(0, min(nearest, max_index))


__all__ = ["DAY", "DEFAULT_DESIRED_RETENTION", "INTERVALS", "RepetitionState", "Retention", "Review",
           "resolved_quality", "validate_desired_retention"]
