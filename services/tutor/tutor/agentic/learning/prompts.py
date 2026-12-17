# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/prompts.py, DeepTutor 1.6.15. The pack is agentic/prompts/zh/learning.v1.yaml, read
# through the prompt manager (one zh pack for every language); the notebook prompts removed (no notebooks); the topic
# prompt takes library example questions instead of learning sources (docs/V13-ARCH.md §4.7).
"""Mastery Path LLM prompt templates (docs/V13-ARCH.md §4.6).

The prompt text lives in ``tutor/agentic/prompts/zh/learning.v1.yaml``. live-tutor ships Chinese only, so every
language reads the same pack. The module-level constants remain as the Chinese defaults for older tests/imports.
"""

from __future__ import annotations

from typing import Any

from tutor.agentic.services.config import parse_language
from tutor.agentic.services.prompt.language import append_language_directive

#: The pack's agent name (``learning.v<N>.yaml``, newest wins).
PACK = "learning"


def _get_nested(data: dict[str, Any], path: str, default: str = "") -> str:
    value: Any = data
    for part in path.split("."):
        if not isinstance(value, dict):
            return default
        value = value.get(part)
    return value if isinstance(value, str) else default


def get_learning_prompts(language: str = "zh") -> dict[str, Any]:
    """Load the Mastery Path LLM prompts (the zh pack whatever the language)."""
    from tutor.agentic.services.prompt import get_prompt_manager

    parse_language(language)
    return get_prompt_manager().load_prompts("learning", PACK, "zh")


def prompt_text(language: str, path: str, default: str = "") -> str:
    return _get_nested(get_learning_prompts(language), path, default)


def topic_generation_prompts(
    language: str,
    *,
    name: str,
    goal: str,
    examples_json: str,
    module_limit: int = 8,
) -> tuple[str, str]:
    """System and user prompt for drafting a route from a library topic: its leaf names and up to three example
    question stems (``examples_json``) replace upstream's learning sources (§4.7)."""
    prompts = get_learning_prompts(language)
    system_prompt = _get_nested(
        prompts,
        "topic.system",
        "You design coherent mastery-learning routes and return JSON only.",
    )
    user_template = _get_nested(
        prompts,
        "topic.user",
        "Design a route for {name}: {goal}. Examples: {examples_json}",
    )
    system_prompt = append_language_directive(system_prompt, parse_language(language))
    # The cap travels in the prompt as well as being enforced after the fact:
    # a model told "3-8 modules" will not offer fourteen, so raising the
    # server-side limit alone would change nothing.
    system_prompt = system_prompt.replace("{module_limit}", str(max(3, int(module_limit or 8))))
    return system_prompt, user_template.format(name=name, goal=goal, examples_json=examples_json)


def default_module_name(language: str, index: int) -> str:
    template = prompt_text(language, "default_module_name", "模块 {index}")
    return template.format(index=index)


DIAGNOSTIC_SYSTEM = prompt_text("zh", "diagnostic.system")
DIAGNOSTIC_USER = prompt_text("zh", "diagnostic.user")
EXPLAIN_SYSTEM = prompt_text("zh", "explain.system")
EXPLAIN_USER = prompt_text("zh", "explain.user")
FEYNMAN_SYSTEM = prompt_text("zh", "feynman.system")
FEYNMAN_USER = prompt_text("zh", "feynman.user")
PRACTICE_SYSTEM = prompt_text("zh", "practice.system")
PRACTICE_USER = prompt_text("zh", "practice.user")
ERROR_DIAGNOSIS_SYSTEM = prompt_text("zh", "error_diagnosis.system")
ERROR_DIAGNOSIS_USER = prompt_text("zh", "error_diagnosis.user")
REVIEW_SYSTEM = prompt_text("zh", "review.system")
REVIEW_USER = prompt_text("zh", "review.user")


__all__ = [
    "DIAGNOSTIC_SYSTEM",
    "DIAGNOSTIC_USER",
    "ERROR_DIAGNOSIS_SYSTEM",
    "ERROR_DIAGNOSIS_USER",
    "EXPLAIN_SYSTEM",
    "EXPLAIN_USER",
    "FEYNMAN_SYSTEM",
    "FEYNMAN_USER",
    "PRACTICE_SYSTEM",
    "PRACTICE_USER",
    "REVIEW_SYSTEM",
    "REVIEW_USER",
    "default_module_name",
    "get_learning_prompts",
    "prompt_text",
    "topic_generation_prompts",
]
