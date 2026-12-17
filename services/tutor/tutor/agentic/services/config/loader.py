# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/config/loader.py (DEFAULT_QUESTION_PARAMS, get_capability_params), DeepTutor 1.6.15.
# Replaces the agents.yaml / main.yaml loader with a shim: the question pipeline's stage budgets and batch limits are
# constants from docs/V14-ARCH.md §8.3; overrides (the turn runtime's ``limits.py`` ``practice`` entry) are merged
# key by key, unknown keys dropped as upstream.
"""Per-stage settings of the question pipeline.

Upstream reads the user's ``agents.yaml`` (stage token budgets) and ``main.yaml``
(``capabilities.deep_question.exploring``). live-tutor keeps the defaults here and lets the turn runtime pass
overrides; nothing is read from disk.

* :func:`get_capability_params` — the stage budgets (``answering`` = the explore loop, ``planning``,
  ``quiz_finish``, ``repair``, ``tool_summarizer``) plus live-tutor's ``batch`` limits.
* :func:`load_question_base_config` — the ``capabilities.deep_question`` section
  :func:`~tutor.agentic.agents.question.request_config.build_question_runtime_config` reads: 2 explore rounds,
  tool-result summarising off.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

#: docs/V14-ARCH.md §8.3 (upstream: 4 000 / 6 000 / 3 000 / 2 500 / 800 output tokens).
DEFAULT_QUESTION_PARAMS: dict[str, Any] = {
    "answering": {"max_tokens": 1200},
    "planning": {"max_tokens": 1500},
    "quiz_finish": {"max_tokens": 1500},
    "repair": {"max_tokens": 1000},
    "tool_summarizer": {"max_tokens": 600},
    # live-tutor: limits of one batch. Calls: ``calls_base + calls_per_question * questions``.
    "batch": {
        "max_questions": 10,
        "max_questions_chat": 5,
        "calls_base": 4,
        "calls_per_question": 3,
        "max_input_tokens": 150_000,
        "max_seconds": 120,
    },
}

#: docs/V14-ARCH.md §8.3: 2 explore rounds (upstream 8), summarising off (upstream on).
DEFAULT_QUESTION_RUNTIME: dict[str, Any] = {
    "exploring": {
        "max_iterations": 2,
        "tool_summarizer": {"enabled": False, "max_tokens": 600},
    },
}

_STAGED_CAPABILITY_DEFAULTS: dict[str, dict[str, Any]] = {
    "question": DEFAULT_QUESTION_PARAMS,
}


def _merge_known(defaults: dict[str, Any], overrides: Any) -> dict[str, Any]:
    out = deepcopy(defaults)
    if not isinstance(overrides, dict):
        return out
    for key, value in overrides.items():
        if key not in out:
            continue  # unknown keys are dropped, as upstream
        if isinstance(out[key], dict):
            out[key] = _merge_known(out[key], value)
        elif type(value) is type(out[key]):
            out[key] = value
    return out


def get_capability_params(capability: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """One capability's per-stage settings: the defaults above merged with ``overrides``.

    Every stage of the default table is present, so callers index without checks.

    Raises:
        KeyError: if ``capability`` has no staged defaults.
    """
    return _merge_known(_STAGED_CAPABILITY_DEFAULTS[capability], overrides)


def load_question_base_config(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """The base config the question capability hands to ``build_question_runtime_config``."""
    exploring = _merge_known(DEFAULT_QUESTION_RUNTIME, overrides)
    return {"capabilities": {"deep_question": exploring}}


__all__ = [
    "DEFAULT_QUESTION_PARAMS",
    "DEFAULT_QUESTION_RUNTIME",
    "get_capability_params",
    "load_question_base_config",
]
