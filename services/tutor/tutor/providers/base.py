# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/base.py (LLMProvider, LLMResponse, retry policy) and
# deeptutor/services/llm/exceptions.py (error classes), DeepTutor 1.6.15. Trimmed to text + image
# chat; failures raise ProviderError instead of returning finish_reason="error". v1.3 (WP13-1): tool calls
# restored from ToolCallRequest / LLMResponse.tool_calls / thinking_blocks as frozen dataclasses (ToolSpec,
# ToolCall, ThinkingBlock, ChatEvent) and a stream_events method instead of the dict-shaped chat_stream hooks.
"""Shared types of the provider layer (docs/V04-ARCH.md §2). Fixed by the v0.4 design: the
providers builder implements them, model-use and voice import them. Do not change a signature
without updating docs/handoff/V04-DESIGN.md §3.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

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
    # v1.4 (docs/V14-ARCH.md §4.1): the question pipeline (explore, plan, one call per question, repair) and the
    # follow-up on one question; both ``answerer`` (they must keep the JSON protocol), no new provider role
    "agent_practice": "answerer",
    "agent_practice_followup": "answerer",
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
class ToolSpec:
    """A tool the model may call (v1.3, docs/V13-ARCH.md §4.1): name, description and a JSON Schema object for the
    arguments. The Anthropic client sends ``{name, description, input_schema}``, the OpenAI-compatible one
    ``{"type": "function", "function": {name, description, parameters}}``. Keep the order and the schema stable
    between requests: tool definitions lead the cached prefix."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}}, hash=False)


@dataclass(frozen=True)
class ToolCall:
    """A tool call the model made: the provider's id, the tool name and the arguments as the JSON text the model
    wrote (not parsed here; a small model can write broken JSON and the caller decides how to repair it)."""

    id: str
    name: str
    arguments: str = "{}"


@dataclass(frozen=True)
class ThinkingBlock:
    """A signed Anthropic thinking block of an assistant turn. With thinking on, a turn that called tools has to
    send its thinking blocks back unchanged with the tool results (DeepTutor ``thinking_blocks``). ``redacted``
    blocks carry only ``data``. Never logged."""

    thinking: str = field(default="", repr=False)
    signature: str = field(default="", repr=False)
    redacted: bool = False
    data: str = field(default="", repr=False)


@dataclass(frozen=True)
class ChatMsg:
    """One turn. ``tool`` (v1.3): the result of the call ``tool_call_id``, in ``text``. An ``assistant`` turn can
    carry the ``tool_calls`` it made, the ``thinking`` blocks to replay (Anthropic) and its ``reasoning`` text
    (OpenAI-compatible thinking models that want ``reasoning_content`` back). All default to empty, and a message
    without them is sent exactly as before."""

    role: Literal["user", "assistant", "tool"]
    text: str
    images: tuple[ImagePart, ...] = ()
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    thinking: tuple[ThinkingBlock, ...] = ()
    reasoning: str = field(default="", repr=False)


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
    # v1.3 tool calling (docs/V13-ARCH.md §4.1). Empty ``tools``: the request body is byte for byte what it was before.
    # ``tool_choice``: None (the endpoint's default, auto), "auto", "required" (some tool), "none", or a tool name
    # (that tool). A client drops the tools for a model that cannot call them (``takes_tools``).
    tools: tuple[ToolSpec, ...] = ()
    tool_choice: str | None = None


# Usage keys every client reports: uncached input, cache reads, cache writes, output.
USAGE_KEYS = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")


FinishReason = Literal["stop", "tool_calls", "length", "refusal"]


@dataclass(frozen=True)
class ChatResult:
    text: str
    finish: FinishReason
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    tool_calls: tuple[ToolCall, ...] = ()  # v1.3: only when the request had tools


@dataclass(frozen=True)
class ChatEvent:
    """One event of ``stream_events`` (v1.3). Kinds:

    * ``text``: a text delta (``text``);
    * ``reasoning``: a thinking / reasoning delta (``text``); for the caller's state only, never shown or logged;
    * ``thinking``: a finished signed thinking block (``block``, Anthropic) to replay with the tool results;
    * ``tool_call_delta``: part of tool call ``index`` (0, 1, … in the order the calls start). ``id`` and ``name``
      are whole values when set (assign, do not append); ``args_delta`` is the next piece of the arguments JSON;
    * ``usage``: token counts (``USAGE_KEYS``), once, just before ``finish``;
    * ``finish``: the last event; ``reason`` is stop | tool_calls | length | refusal.
    """

    kind: Literal["text", "reasoning", "thinking", "tool_call_delta", "usage", "finish"]
    text: str = ""
    index: int = 0
    id: str | None = None
    name: str | None = None
    args_delta: str = ""
    usage: dict[str, int] | None = None
    reason: FinishReason | None = None
    block: ThinkingBlock | None = None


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


@runtime_checkable
class ToolChatClient(ChatClient, Protocol):
    """v1.3: a chat client that can stream tool calls. Both real clients implement it; the agent loop's adapter
    (``agentic/runtime/agentic/client.py``) wraps it."""

    def takes_tools(self, model: str) -> bool:
        """Whether ``tools`` are sent for this model (``discovery.takes_tools``)."""
        ...

    def stream_events(self, req: ChatRequest) -> AsyncIterator[ChatEvent]:
        """Text, reasoning, thinking blocks and tool-call deltas, then ``usage`` and ``finish``. Retries transient
        failures before the first event only. A refusal or a cut-off is a ``finish`` reason here, not an error;
        an error event mid-stream raises ProviderError."""
        ...


def tool_choice_kind(choice: str | None) -> Literal["default", "auto", "required", "none", "named"]:
    if choice is None:
        return "default"
    if choice in ("auto", "required", "none"):
        return choice  # type: ignore[return-value]
    return "named"
