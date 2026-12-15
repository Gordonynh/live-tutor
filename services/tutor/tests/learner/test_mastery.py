# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_guided_mastery_updates.py (the compute_mastery cases), DeepTutor 1.6.15.
"""WP10-B, V10-ARCH §9.2 item 3: ``compute_mastery`` (copied unchanged) gives DeepTutor's values on DeepTutor's
inputs."""

import pytest

from tutor.learner.mastery import compute_mastery


def test_compute_mastery_single_correct_is_capped_at_half():
    assert compute_mastery([True]) == 0.5


def test_compute_mastery_cap_progression():
    assert compute_mastery([True]) == 0.5
    assert compute_mastery([True, True]) == 0.8
    assert compute_mastery([True, True, True]) == pytest.approx(1.0)


def test_compute_mastery_empty_is_zero():
    assert compute_mastery([]) == 0.0


def test_compute_mastery_partial_correctness_scales():
    one_of_five = compute_mastery([True, False, False, False, False])
    two_of_five = compute_mastery([True, True, False, False, False])
    three_of_five = compute_mastery([True, True, True, False, False])
    assert one_of_five < two_of_five < three_of_five


def test_compute_mastery_weighs_recent_attempts_more_heavily():
    recovering = compute_mastery([False, True, True])
    declining = compute_mastery([True, True, False])
    assert recovering > declining
    assert recovering == pytest.approx(0.696, abs=1e-3)
    assert declining == pytest.approx(0.643, abs=1e-3)


def test_compute_mastery_takes_bounded_partial_credit():
    """Our qualities (1.0, 0.6, 0.1, 0.0, self 0.7 / 0.2 / 0.8) are partial credit; out-of-range values are clamped."""
    assert compute_mastery([0.6]) == pytest.approx(0.5)
    assert compute_mastery([1.5, -1.0, 1.0]) == pytest.approx((0.85 * 1 + 0.95 * 0 + 1.0 * 1) / 2.8)
    assert compute_mastery([0.0] * 6 + [1.0] * 5) == pytest.approx(1.0)
