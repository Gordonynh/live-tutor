# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_prompt_language_fallback.py, DeepTutor 1.6.15. Rewritten for the zh-only pack:
# every language lands on it; the notebook prompt tests became topic-prompt tests.
"""Guided-learning prompts resolve to the one shipped pack for every language.

Upstream shipped an English and a Chinese pack and guarded that a Japanese learner did not get Chinese scaffolding.
live-tutor ships the zh pack only (docs/V13-ARCH.md §4.6), so every code lands on it; the output-language directive
still follows the requested language. Upstream's notebook-generation prompt is gone (no notebooks); the topic prompt
built from a library topic takes its place.
"""

from __future__ import annotations

import pytest

from tutor.agentic.learning.prompts import (
    default_module_name,
    get_learning_prompts,
    topic_generation_prompts,
)


@pytest.mark.parametrize("code", ["en", "ja", "ko", "fr", "zh-tw"])
def test_every_language_lands_on_the_shipped_pack(code: str) -> None:
    assert get_learning_prompts(code) == get_learning_prompts("zh")


def test_the_shipped_pack_has_every_section_the_code_reads() -> None:
    pack = get_learning_prompts("zh")
    for key in ("diagnostic", "explain", "feynman", "practice", "error_diagnosis", "review", "topic"):
        assert pack[key]["system"] and pack[key]["user"], key
    assert default_module_name("zh", 2) == pack["default_module_name"].format(index=2)


def test_topic_prompt_carries_the_library_topic_and_the_module_cap() -> None:
    system, user = topic_generation_prompts(
        "zh", name="函数的单调性", goal="会判断并证明单调性", examples_json='["例题一"]', module_limit=5
    )
    assert "{module_limit}" not in system and "5" in system
    assert "函数的单调性" in user and "例题一" in user
    assert "中文（简体）" in system
