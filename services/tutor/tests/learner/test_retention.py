# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_scheduler.py (the cases about one knowledge type: initial state, correct /
# wrong updates, boundaries, the retention baseline, replay, legacy hydration, the qualitative repair follow-ups),
# DeepTutor 1.6.15. Knowledge-type sequences, the review queue, error records and re-targeting are not ported.
"""WP10-B, V10-ARCH §9.2 item 3: the adapted scheduler, and ``replay`` = step-by-step ``schedule_review``."""

import math
import random
import time
from dataclasses import asdict

import pytest

from tutor.learner.retention import INTERVALS, RepetitionState, Retention, Review


@pytest.fixture
def scheduler():
    return Retention()


def _evidence(*, quality: float, result: str = "correct", ts: float | None = None) -> Review:
    return Review(timestamp=time.time() if ts is None else ts, assessment_type="quiz",
                  result="correct" if result == "correct" else "incorrect", quality=quality)


def _qual(ts: float, quality: float, result: str) -> Review:
    return Review(timestamp=ts, quality=quality, result=result, assessment_type="qualitative")


def test_interval_sequence():
    assert INTERVALS == (1, 3, 7, 14, 30)


def test_initial_state(scheduler):
    state = scheduler.get_initial_state()
    assert state.interval_index == 0
    assert state.consecutive_correct == 0
    assert state.consecutive_wrong == 0
    assert abs(state.next_review_at - time.time() - 86400) < 5


# ── correct advances ──


def test_first_correct(scheduler):
    state = scheduler.get_initial_state()
    initial_stability = state.stability
    before = state.next_review_at
    state = scheduler.schedule_next(state, True)
    assert state.consecutive_correct == 1
    assert state.consecutive_wrong == 0
    assert state.review_count == 1
    assert state.stability > initial_stability
    assert state.next_review_at > before
    assert state.last_review_at is not None


def test_same_session_success_does_not_extend_due_time(scheduler):
    state = scheduler.get_initial_state()
    state = scheduler.schedule_next(state, True)
    after_one = state.stability
    due_after_one = state.next_review_at
    state = scheduler.schedule_next(state, True)
    assert state.consecutive_correct == 1
    assert state.stability == after_one
    assert state.next_review_at == due_after_one
    assert state.review_count == 2
    assert state.lapse_count == 0


def test_success_at_due_time_extends_interval(scheduler):
    start = 1_700_000_000.0
    state = scheduler.get_initial_state(now=start)
    scheduler.schedule_review(state, _evidence(quality=1.0, ts=start))
    first_stability = state.stability
    due = state.next_review_at
    scheduler.schedule_review(state, _evidence(quality=1.0, ts=due))
    assert state.stability > first_stability
    assert state.next_review_at > due


# ── wrong retreats ──


def test_wrong_shortens_stability_and_interval(scheduler):
    state = scheduler.get_initial_state()
    state = scheduler.schedule_next(state, True)
    after_success = state.stability
    due_after_success = state.next_review_at - state.last_review_at
    state = scheduler.schedule_next(state, False)
    assert state.consecutive_wrong == 1
    assert state.consecutive_correct == 0
    assert state.lapse_count == 1
    assert state.stability < after_success
    assert (state.next_review_at - state.last_review_at) < due_after_success


def test_two_consecutive_wrong_resets(scheduler):
    state = scheduler.get_initial_state()
    state = scheduler.schedule_next(state, True)
    state = scheduler.schedule_next(state, False)
    state = scheduler.schedule_next(state, False)
    assert state.consecutive_wrong == 0
    assert state.lapse_count == 2


# ── boundaries ──


def test_cant_go_below_zero(scheduler):
    state = scheduler.get_initial_state()
    state = scheduler.schedule_next(state, False)
    assert state.interval_index == 0
    assert state.stability > 0
    assert state.next_review_at > time.time() - 1


def test_cant_exceed_sequence(scheduler):
    state = scheduler.get_initial_state()
    state.interval_index = len(INTERVALS) - 1
    state.stability = 0.0
    scheduler.hydrate(state)
    state = scheduler.schedule_next(state, True)
    assert state.interval_index == len(INTERVALS) - 1


# ── adaptive retention baseline ──


def test_quality_differentiates_correct_updates(scheduler):
    easy = scheduler.get_initial_state()
    hard = scheduler.get_initial_state()
    now = time.time()
    scheduler.schedule_review(easy, _evidence(quality=1.0, ts=now), now=now)
    scheduler.schedule_review(hard, _evidence(quality=0.6, ts=now), now=now)
    assert easy.stability > hard.stability
    assert easy.next_review_at > hard.next_review_at


def test_delayed_success_grows_stability_more_than_immediate_repetition(scheduler):
    start = 1_700_000_000.0
    immediate = scheduler.get_initial_state(now=start)
    delayed = scheduler.get_initial_state(now=start)
    first = _evidence(quality=1.0, ts=start)
    scheduler.schedule_review(immediate, first, now=start)
    scheduler.schedule_review(delayed, first, now=start)
    scheduler.schedule_review(immediate, _evidence(quality=1.0, ts=start + 60), now=start + 60)
    scheduler.schedule_review(delayed, _evidence(quality=1.0, ts=start + 7 * 86400), now=start + 7 * 86400)
    assert delayed.stability > immediate.stability
    assert delayed.difficulty < immediate.difficulty


def test_six_one_minute_reviews_do_not_turn_into_a_long_interval(scheduler):
    start = 1_700_000_000.0
    state = scheduler.get_initial_state(now=start)
    scheduler.schedule_review(state, _evidence(quality=1.0, ts=start))
    first_stability = state.stability
    first_due = state.next_review_at
    for index in range(1, 6):
        scheduler.schedule_review(state, _evidence(quality=1.0, ts=start + index * 60))
    assert state.stability == first_stability
    assert state.next_review_at == first_due
    assert state.review_count == 6


def test_live_transition_equals_replay_with_path_retention_and_mixed_assessments(scheduler):
    start = 1_700_000_000.0
    events = [
        Review(timestamp=start, assessment_type="qualitative", result="correct", quality=0.9),
        _evidence(quality=1.0, ts=start + 60),  # not yet due
        _evidence(quality=0.0, result="incorrect", ts=start + 86400),
        _evidence(quality=1.0, ts=start + 86460),
        _evidence(quality=1.0, ts=start + 8 * 86400),
    ]
    live = scheduler.get_initial_state(now=start, desired_retention=0.82)
    for event in events:
        scheduler.schedule_review(live, event)
    replayed = scheduler.replay(events, desired_retention=0.82)
    assert asdict(replayed) == asdict(live)


def test_replay_from_legacy_starting_state_is_non_mutating(scheduler):
    baseline = RepetitionState(interval_index=2, next_review_at=1_700_000_000.0, desired_retention=0.85)
    event = _evidence(quality=1.0, ts=1_700_000_000.0 + 86400)
    live = baseline.copy()
    scheduler.schedule_review(live, event)
    replayed = scheduler.replay([event], initial_state=baseline)
    assert asdict(replayed) == asdict(live)
    assert baseline.stability == 0.0
    assert scheduler.replay([], initial_state=baseline) == baseline


@pytest.mark.parametrize("invalid", [0.5, 1.0, float("nan"), float("inf")])
def test_invalid_retention_is_rejected(scheduler, invalid):
    with pytest.raises(ValueError):
        scheduler.get_initial_state(desired_retention=invalid)


def test_replay_matches_stepwise_updates(scheduler):
    now = 1_700_000_000.0
    events = [
        _evidence(quality=1.0, ts=now),
        _evidence(quality=0.0, result="incorrect", ts=now + 86400),
        _evidence(quality=1.0, ts=now + 2 * 86400),
    ]
    replayed = scheduler.replay(events)
    stepwise = scheduler.get_initial_state(now=events[0].timestamp)
    for event in events:
        scheduler.schedule_review(stepwise, event, now=event.timestamp)
    assert replayed.stability == pytest.approx(stepwise.stability)
    assert replayed.next_review_at == pytest.approx(stepwise.next_review_at)
    assert replayed.lapse_count == stepwise.lapse_count == 1
    assert replayed.review_count == 3


def test_hydrates_legacy_interval_index_without_changing_due(scheduler):
    due = 1_700_000_000.0 + 3 * 86400
    state = RepetitionState(interval_index=2, consecutive_correct=1, next_review_at=due)
    assert state.stability == 0.0
    scheduler.hydrate(state)
    assert state.stability == pytest.approx(INTERVALS[2] / -math.log(0.9))
    assert state.next_review_at == due
    assert state.difficulty > 0


def test_forgetting_risk_orders_overdue_lapsed_topics_first(scheduler):
    """The queue test's ordering, on ``forgetting_risk`` directly (there is no review queue here)."""
    now = time.time()
    risky = scheduler.get_initial_state(now=now - 10 * 86400)
    risky.last_review_at = now - 10 * 86400
    risky.next_review_at = now - 5 * 86400
    risky.stability = 2.0
    risky.lapse_count = 2
    safe = scheduler.get_initial_state(now=now)
    safe.last_review_at = now
    safe.next_review_at = now - 10
    safe.stability = 30.0
    assert scheduler.forgetting_risk(risky, now=now) > scheduler.forgetting_risk(safe, now=now)
    assert 0.0 <= scheduler.forgetting_risk(safe, now=now) <= 1.0


# ── qualitative repair follow-ups ──


def test_formative_partial_followups_do_not_compound_lapses_or_stability_loss(scheduler):
    start = 1_700_000_000.0
    state = RepetitionState(interval_index=0, consecutive_correct=0, consecutive_wrong=0, next_review_at=start,
                            difficulty=0.4, stability=2.0, retrievability=0.7, desired_retention=0.7, review_count=1,
                            lapse_count=0, last_review_at=start - (-2.0 * math.log(0.7)) * 86400,
                            last_scheduled_at=start, scheduled_after_failure=False)
    assert scheduler.retrievability(state, now=start) == pytest.approx(0.7)

    scheduler.schedule_review(state, _qual(start, 0.2, "partial"), now=start)
    assert state.lapse_count == 1
    assert state.review_count == 2
    assert state.stability == pytest.approx(0.6585, rel=1e-3)
    assert state.scheduled_after_failure is True
    initial_due = state.next_review_at
    assert (initial_due - start) / 60 == pytest.approx(169.107, rel=1e-3)

    scheduler.schedule_review(state, _qual(start + 240, 0.2, "partial"), now=start + 240)
    assert state.lapse_count == 1
    assert state.review_count == 3
    assert state.stability == pytest.approx(0.6585, rel=1e-3)
    assert state.next_review_at == initial_due
    assert state.retrievability == pytest.approx(0.2)

    scheduler.schedule_review(state, _qual(start + 480, 1.0, "correct"), now=start + 480)
    assert state.lapse_count == 1
    assert state.review_count == 4
    assert state.stability == pytest.approx(0.6585, rel=1e-3)
    assert state.next_review_at == initial_due
    assert state.retrievability == 1.0
    assert state.consecutive_wrong == 0


def test_qualitative_repair_replays_consistently(scheduler):
    start = 1_700_000_000.0
    events = [_qual(start, 0.2, "partial"), _qual(start + 180, 0.2, "partial"), _qual(start + 420, 1.0, "correct")]
    live = scheduler.get_initial_state(now=start, desired_retention=0.7)
    for ev in events:
        scheduler.schedule_review(live, ev, now=ev.timestamp)
    replayed = scheduler.replay(events, desired_retention=0.7)
    assert replayed.stability == pytest.approx(live.stability)
    assert replayed.lapse_count == live.lapse_count == 1
    assert replayed.review_count == live.review_count == 3
    assert replayed.next_review_at == pytest.approx(live.next_review_at)
    assert replayed.scheduled_after_failure == live.scheduled_after_failure


def test_delayed_retrieval_after_qualitative_repair_succeeds_or_fails_independently(scheduler):
    start = 1_700_000_000.0
    state = scheduler.get_initial_state(now=start, desired_retention=0.7)
    for ev in (_qual(start, 0.2, "partial"), _qual(start + 240, 0.2, "partial"), _qual(start + 480, 1.0, "correct")):
        scheduler.schedule_review(state, ev, now=ev.timestamp)
    assert state.lapse_count == 1
    post_repair_stability = state.stability
    due_time = state.next_review_at

    success_state = state.copy()
    scheduler.schedule_review(success_state, _qual(due_time + 60, 1.0, "correct"), now=due_time + 60)
    assert success_state.lapse_count == 1
    assert success_state.stability > post_repair_stability
    assert success_state.scheduled_after_failure is False
    assert success_state.next_review_at > due_time + 60

    fail_state = state.copy()
    scheduler.schedule_review(fail_state, _qual(due_time + 60, 0.2, "partial"), now=due_time + 60)
    assert fail_state.lapse_count == 2
    assert fail_state.stability < post_repair_stability
    assert fail_state.scheduled_after_failure is True


# ── live-tutor: replay is exactly the step-by-step path (§9.2 item 3) ──


@pytest.mark.parametrize("seed", range(5))
def test_replay_equals_incremental_schedule_review_exactly(scheduler, seed):
    rnd = random.Random(seed)
    ts = 1_700_000_000.0
    events = []
    for _ in range(60):
        ts += rnd.choice([30, 600, 3 * 3600, 86400, 3 * 86400, 10 * 86400])
        if rnd.random() < 0.3:
            events.append(_qual(ts, rnd.choice([0.7, 0.2, 0.8]), "partial"))
        else:
            q = rnd.choice([1.0, 0.6, 0.1, 0.0])
            events.append(_evidence(quality=q, result="correct" if q >= 0.6 else "incorrect", ts=ts))
    live = scheduler.get_initial_state(now=events[0].timestamp)
    for event in events:
        scheduler.schedule_review(live, event)
    assert asdict(scheduler.replay(events)) == asdict(live)
    # and from a folded middle state: replaying the rest from it gives the same end
    middle = scheduler.replay(events[:25])
    restored = RepetitionState.load(middle.dump())
    assert asdict(restored) == asdict(middle)
    assert asdict(scheduler.replay(events[25:], initial_state=restored)) == asdict(live)
