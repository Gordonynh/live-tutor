"""COPY-1: the pre-lesson card says mastery in words the student reads, never a decimal (learner/primer.py)."""
from __future__ import annotations

from tutor.learner.primer import tenths


def test_mastery_in_tenths() -> None:
    assert tenths(0.62) == "掌握了六成"
    assert tenths(0.04) == "还没掌握"
    assert tenths(0.97) == "都掌握了"
    assert tenths(1.7) == "都掌握了" and tenths(-1) == "还没掌握"
    assert all("." not in tenths(x / 100) for x in range(101))
