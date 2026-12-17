# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/config.py, DeepTutor 1.6.15. Replaces the settings resolver with a shim: the turn
# runtime scopes an LLMConfig (binding = live-tutor provider id, model, limits) for the turn; token-limit rule kept.
"""LLM configuration seen by the agent loop.

The loop reads a handful of fields (binding, model, reasoning effort, context window, max tokens). In
live-tutor the turn runtime builds that record from the provider role bound to the request and scopes it
with :func:`set_scoped_llm_config`; no secrets live here (the client adapter owns the provider object).
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
import re
from typing import Any


@dataclass
class LLMConfig:
    binding: str = "live-tutor"
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    api_version: str | None = None
    extra_headers: dict[str, str] | None = None
    wire_api: str = "auto"
    api_format: str = "auto"
    reasoning_effort: str | None = None
    context_window: int | None = None
    max_tokens: int = 4096
    temperature: float = 0.7
    extra: dict[str, Any] = field(default_factory=dict)

    def model_copy(self, update: dict[str, Any] | None = None) -> "LLMConfig":
        return replace(self, **(update or {}))

    def get_api_key(self) -> str:
        return self.api_key or ""


_DEFAULT = LLMConfig()
_SCOPED_LLM_CONFIG: ContextVar[LLMConfig | None] = ContextVar("agentic_scoped_llm_config", default=None)


def set_scoped_llm_config(config: LLMConfig | None) -> Token[LLMConfig | None]:
    return _SCOPED_LLM_CONFIG.set(config)


def reset_scoped_llm_config(token: Token[LLMConfig | None]) -> None:
    _SCOPED_LLM_CONFIG.reset(token)


def get_llm_config() -> LLMConfig:
    """The config scoped for this turn, else an empty default (tests, direct callers)."""
    return _SCOPED_LLM_CONFIG.get() or _DEFAULT


def uses_max_completion_tokens(model: str) -> bool:
    """Newer OpenAI models (o-series, gpt-4o, gpt-5+) take ``max_completion_tokens``."""
    model_lower = (model or "").lower()
    patterns = [r"^o\d", r"^gpt-4o", r"^gpt-[5-9]", r"^gpt-\d{2,}"]
    return any(re.match(pattern, model_lower) for pattern in patterns)


def get_token_limit_kwargs(model: str, max_tokens: int) -> dict[str, int]:
    if uses_max_completion_tokens(model):
        return {"max_completion_tokens": max_tokens}
    return {"max_tokens": max_tokens}


__all__ = [
    "LLMConfig",
    "get_llm_config",
    "get_token_limit_kwargs",
    "reset_scoped_llm_config",
    "set_scoped_llm_config",
    "uses_max_completion_tokens",
]
