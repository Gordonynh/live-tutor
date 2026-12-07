from __future__ import annotations

from pathlib import Path

import pytest

from contracts import Lesson

ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session")
def lesson() -> Lesson:
    return Lesson.model_validate_json((ROOT / "fixtures/golden/p01.lesson.json").read_text("utf-8"))
