# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/config/loader.py, DeepTutor 1.6.15. Replaces the YAML settings loader with a shim:
# parse_language copied; get_chat_params returns the chat loop budget from docs/V13-ARCH.md §8.2.
"""Settings the agent loop reads.

Upstream reads ``agents.yaml``; live-tutor's limits live in ``agentic/limits.py`` (turn runtime), which
passes the per-turn round and token budgets to the pipeline constructor. :func:`get_chat_params` only
supplies the defaults a pipeline starts from.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

#: Chat defaults (docs/V13-ARCH.md §8.2): 4 rounds, 1 500 output tokens per round. ``settlement_rounds``
#: is the number of tool-capable rounds after the exploration budget before the forced tool-less finish
#: (upstream 3); 0 gives §10's "4 rounds + one finishing call".
DEFAULT_CHAT_PARAMS: dict[str, Any] = {
    "temperature": 0.2,
    "max_rounds": 4,
    "settlement_rounds": 0,
    "exploring": {"max_tokens": 1500},
    "responding": {"max_tokens": 1500},
}


def get_chat_params() -> dict[str, Any]:
    return deepcopy(DEFAULT_CHAT_PARAMS)


def parse_language(language: Any) -> str:
    """Normalise a language setting; defaults to ``zh`` when nothing is configured."""
    if not isinstance(language, str) or not language.strip():
        return "zh"

    from tutor.agentic.services.prompt.language import normalize_language

    code = normalize_language(language)
    if code in ("en", "english"):
        return "en"
    if code in ("zh", "chinese", "cn"):
        return "zh"
    return code


__all__ = ["DEFAULT_CHAT_PARAMS", "get_chat_params", "parse_language"]
