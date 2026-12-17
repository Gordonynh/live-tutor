# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/mastery.py, DeepTutor 1.6.15. Re-exports tutor.learner.mastery, which is the same file
# copied in v1.0 (docs/V13-ARCH.md §3.2), so there is one copy of the scoring policy.
"""Mastery scoring policy — the one in :mod:`tutor.learner.mastery` (``compute_mastery``)."""

from __future__ import annotations

from tutor.learner.mastery import compute_mastery

__all__ = ["compute_mastery"]
