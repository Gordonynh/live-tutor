# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/services/test_parse_language.py, DeepTutor 1.6.15. The prompt-file fallback-chain cases removed (live-tutor
# ships one zh pack per name).
"""Language codes must survive parsing.

``parse_language`` used to be a binary zh/en classifier whose final statement
was ``return "zh"``, so a Japanese book came back with Chinese quizzes — the
prose path normalized the code correctly while quiz, Deep Research and Mastery
Path all ran through this one (issue #712).
"""

from __future__ import annotations

import pytest

from tutor.agentic.services.config import parse_language


@pytest.mark.parametrize("code", ["ja", "ko", "fr", "de", "es", "ru", "ar", "pt", "it"])
def test_a_requested_language_is_not_rewritten_to_chinese(code: str) -> None:
    assert parse_language(code) == code


@pytest.mark.parametrize("value", ["en", "EN", "English", "english"])
def test_english_aliases_resolve_to_en(value: str) -> None:
    assert parse_language(value) == "en"


@pytest.mark.parametrize("value", ["zh", "ZH", "cn", "Chinese", "chinese"])
def test_chinese_aliases_resolve_to_zh(value: str) -> None:
    assert parse_language(value) == "zh"


def test_regional_codes_keep_their_region() -> None:
    assert parse_language("zh-tw") == "zh-tw"
    assert parse_language("pt-BR") == "pt-br"


@pytest.mark.parametrize("value", [None, "", "   ", 0, 5, ["ja"]])
def test_an_unconfigured_language_still_defaults_to_chinese(value: object) -> None:
    """Deployments that never set a language keep the behaviour they shipped with."""
    assert parse_language(value) == "zh"
