# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/__init__.py, DeepTutor 1.6.15. Replaces the LLM service facade with a shim that
# re-exports only what the agent loop imports; the provider factory and clients are live-tutor's providers/.
"""LLM service names the agent loop imports (docs/V13-ARCH.md §0.2, §4.1).

Model calls do not go through here: the loop talks to an OpenAI-shaped client built by
``runtime.agentic.client`` over live-tutor's providers. This package keeps the error classes, capability
flags, configuration record and small helpers the loop reads.
"""

from .capabilities import supports_streaming, supports_tools, supports_vision
from .config import LLMConfig, get_llm_config, get_token_limit_kwargs
from .exceptions import (
    LLMAPIError,
    LLMAuthenticationError,
    LLMConfigError,
    LLMError,
    LLMModelNotFoundError,
    LLMProviderError,
    LLMProviderTransportError,
    LLMRateLimitError,
    LLMReasoningBudgetExhausted,
    LLMTimeoutError,
)
from .multimodal import MultimodalResult, prepare_multimodal_messages
from .types import TRUNCATED_FINISH_REASONS, StreamOutcome, finish_was_truncated
from .utils import clean_thinking_tags

__all__ = [
    "LLMAPIError",
    "LLMAuthenticationError",
    "LLMConfig",
    "LLMConfigError",
    "LLMError",
    "LLMModelNotFoundError",
    "LLMProviderError",
    "LLMProviderTransportError",
    "LLMRateLimitError",
    "LLMReasoningBudgetExhausted",
    "LLMTimeoutError",
    "MultimodalResult",
    "StreamOutcome",
    "TRUNCATED_FINISH_REASONS",
    "clean_thinking_tags",
    "finish_was_truncated",
    "get_llm_config",
    "get_token_limit_kwargs",
    "prepare_multimodal_messages",
    "supports_streaming",
    "supports_tools",
    "supports_vision",
]
