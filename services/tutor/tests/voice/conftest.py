from __future__ import annotations

from pathlib import Path

import pytest

from contracts import Lesson

ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session")
def lesson() -> Lesson:
    return Lesson.model_validate_json((ROOT / "fixtures/golden/p01.lesson.json").read_text("utf-8"))

# v0.4 provider protocol mock (docs/V04-ARCH.md §8)
from tutor.testing.fixtures import live_env, mock_server, provider_mock  # noqa: E402,F401
