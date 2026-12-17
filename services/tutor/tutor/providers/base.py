# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/base.py (LLMProvider, LLMResponse, retry policy) and
# deeptutor/services/llm/exceptions.py (error classes), DeepTutor 1.6.15. Trimmed to text + image
# chat without tools; failures raise ProviderError instead of returning finish_reason="error".
"""Shared types of the provider layer (docs/V04-ARCH.md §2). Fixed by the v0.4 design: the
providers builder implements them, model-use and voice import them. Do not change a signature
without updating docs/handoff/V04-DESIGN.md §3.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

from contracts import Capability, ConnKind, ProviderErrorCode, Role, RoleBinding, RoleSource

DEFAULT_ANTHROPIC_VERSION = "2023-06-01"

# A role can only be served by a model with this capability (docs/V04-ARCH.md §2.4).
ROLE_CAPS: dict[str, Capability] = {
    "lesson_writer": "chat",
    "task": "chat",
    "answerer": "chat",
    "vision": "vision",
    "tts": "tts",
    "stt": "stt",
    "align": "stt_words",
}

# ModelRequest.role (tutor.modelport) -> provider role.
REQUEST_ROLE: dict[str, Role] = {
    "model": "lesson_writer",
    "script": "lesson_writer",
    "repair": "lesson_writer",
    "live": "answerer",
    "vision": "vision",
    # docs/PREP-HARNESS.md §4.1: small extraction / review calls; ``task`` falls back to lesson_writer (hub)
    "analyze": "task",
    "review": "task",
    # v1.0 (docs/V10-ARCH.md §6.1): the optional memory consolidation, one small call per run
    "memory": "task",
    # v0.9c (docs/V09-ARCH.md §3.6, §4.4): the model pass over a low-confidence page, and the optional topic tagging
    "split": "vision",
    "tag": "task",
    # v1.3 (docs/V13-ARCH.md §4.1): the agent loop's rounds (chat, guided learning) and its side calls (open-answer
    # grading, history summary, path naming); no new provider role
    "agent_chat": "answerer",
    "agent_mastery": "answerer",
    "agent_aux": "task",
}

# Retry policy copied from DeepTutor's LLMProvider: transient failures only, 1 / 2 / 4 s.
RETRY_DELAYS_S: tuple[float, ...] = (1.0, 2.0, 4.0)
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504, 529})


@dataclass(frozen=True)
class ResolvedConnection:
    """A connection with its secret, server side only. ``repr`` never shows the key."""

    id: str
    name: str
    kind: ConnKind
    base_url: str
    api_key: str = field(default="", repr=False)
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    api_version: str | None = None
    preset: str | None = None
    origin: Literal["settings", "env"] = "settings"


@dataclass(frozen=True)
class ResolvedRole:
    role: Role
    connection: ResolvedConnection
    binding: RoleBinding
    source: RoleSource

    @property
    def label(self) -> str:
        """``<connection id>:<model>``, safe for logs and ``ready.model``."""
        return f"{self.connection.id}:{self.binding.model}"


@dataclass(frozen=True)
class ImagePart:
    mime: str  # image/png | image/jpeg
    data_b64: str = field(repr=False)


@dataclass(frozen=True)
class ChatMsg:
    role: Literal["user", "assistant"]
    text: str
    images: tuple[ImagePart, ...] = ()


@dataclass(frozen=True)
class ChatRequest:
    model: str
    system: str
    messages: tuple[ChatMsg, ...]
    max_tokens: int = 8192
    effort: Literal["low", "medium", "high"] | None = None  # sent only when the model takes it (ModelInfo.effort)
    timeout_s: float = 300.0
    stop: tuple[str, ...] = ()
    # Prompt caching: the leading ``cache_prefix`` messages are shared with later requests (a step's repair rounds
    # resend its first user turn), so the client marks a cache breakpoint after them as well as after ``system``.
    # 0 = only the system prompt is marked.
    cache_prefix: int = 0
    # Called once per finished call with token counts (``USAGE_KEYS``); counts only, never text.
    on_usage: Callable[[dict[str, int]], None] | None = field(default=None, compare=False, repr=False)


# Usage keys every client reports: uncached input, cache reads, cache writes, output.
USAGE_KEYS = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")


@dataclass(frozen=True)
class ChatResult:
    text: str
    finish: Literal["stop", "length", "refusal"]
    model: str
    usage: dict[str, int] = field(default_factory=dict)


class ProviderError(Exception):
    """A provider call failed. ``public`` is Chinese text safe to show and log: it never holds a
    key, a header or an upstream response body (those can echo credentials or the question)."""

    def __init__(self, code: ProviderErrorCode, public: str, *, status: int | None = None,
                 retry_after: float | None = None, detail: str = "", final: bool = False) -> None:
        super().__init__(f"{code}: {public}")
        self.code = code
        self.public = public
        self.status = status
        self.retry_after = retry_after
        self.detail = detail  # redacted diagnostic for debug logs only
        self.final = final  # never retried, e.g. a timeout after a long silent think (a retry pays for it again)

    @property
    def transient(self) -> bool:
        return not self.final and self.code in ("rate_limited", "timeout", "unreachable", "server")


@runtime_checkable
class ChatClient(Protocol):
    """One connection's chat API. ``make_chat_client(conn)`` returns the Anthropic or the
    OpenAI-compatible implementation. Both raise ProviderError, retry transient failures before
    the first streamed delta, and never retry after it."""

    name: str  # "anthropic" | "openai"

    async def chat(self, req: ChatRequest) -> ChatResult: ...

    def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        """Text deltas. Thinking / reasoning deltas are dropped. Ends normally on a stop; raises
        ProviderError(code="refused") on a refusal and ProviderError on a mid-stream error event."""
        ...

    async def aclose(self) -> None: ...
