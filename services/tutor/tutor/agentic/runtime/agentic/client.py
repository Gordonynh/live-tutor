# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/runtime/agentic/client.py, DeepTutor 1.6.15. Reduced to the seam the loop imports
# (LLMClientConfig, build_completion_kwargs, can_use_native_tool_calling, build_openai_client); the
# provider adapter over live-tutor's ChatClient is installed by the turn runtime (docs/V13-ARCH.md §4.1).
"""Client seam of the agent loop.

The loop calls ``client.chat.completions.create(**kwargs)`` and reads OpenAI-shaped stream chunks
(``choices[0].delta.content`` / ``.tool_calls``, ``finish_reason``, ``usage``). Upstream builds that
client from its own provider stack; live-tutor builds it over ``providers.ChatClient.stream_events``.
That adapter belongs to the turn runtime (WP13-5), which registers a factory with
:func:`set_client_factory`. Tests inject a scripted client the same way, or override
``AgenticLoopPipeline._build_openai_client``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tutor.agentic.services.llm import get_token_limit_kwargs, supports_tools


@dataclass(frozen=True)
class LLMClientConfig:
    """Provider-neutral handle for constructing the loop's OpenAI-shaped client."""

    binding: str
    model: str | None
    api_key: str | list[str] | None = None
    base_url: str | None = None
    api_version: str | None = None
    extra_headers: dict[str, str] | None = None
    reasoning_effort: str | None = None
    wire_api: str = "auto"
    api_format: str = "auto"


ClientFactory = Callable[[LLMClientConfig], Any]
_client_factory: ClientFactory | None = None


def set_client_factory(factory: ClientFactory | None) -> None:
    """Install (or clear, with ``None``) the factory that builds the loop's client."""
    global _client_factory
    _client_factory = factory


def build_openai_client(config: LLMClientConfig) -> Any:
    """Build the OpenAI-shaped client for one turn through the installed factory."""
    if _client_factory is None:
        raise RuntimeError("no agentic client factory installed (set_client_factory)")
    return _client_factory(config)


def build_completion_kwargs(
    *,
    temperature: float,
    model: str | None,
    max_tokens: int,
    binding: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Compose temperature + per-model token-limit kwargs into one dict.

    ``reasoning_effort`` rides along unchanged; the adapter maps it onto the provider's thinking level.
    """
    _ = binding
    kwargs: dict[str, Any] = {"temperature": temperature}
    if model:
        kwargs.update(get_token_limit_kwargs(model, max_tokens))
    else:
        kwargs["max_tokens"] = max_tokens
    if reasoning_effort:
        kwargs["reasoning_effort"] = reasoning_effort
    return kwargs


def can_use_native_tool_calling(
    *, binding: str, model: str | None, api_format: str = "auto"
) -> bool:
    """Whether the bound model takes OpenAI-style function calling (the capability recorded at
    discovery, see ``services.llm.capabilities``); without it the loop answers in prose and parses
    text-form tool calls (``dsml_tool_calls``)."""
    _ = api_format
    return supports_tools(binding, model)


__all__ = [
    "LLMClientConfig",
    "build_completion_kwargs",
    "build_openai_client",
    "can_use_native_tool_calling",
    "set_client_factory",
]
