# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/runtime/agentic/client.py, DeepTutor 1.6.15. Reduced to the seam the loop imports
# (LLMClientConfig, build_completion_kwargs, can_use_native_tool_calling, build_openai_client) plus the
# provider adapter (_ProviderOpenAIAdapter / _ProviderOpenAIStream / _openai_stream_chunk, rewritten over
# live-tutor's ToolChatClient.stream_events); login adapters, key pools, SSL and pooling cut (WP13-5).
"""Client seam of the agent loop, and the adapter over live-tutor's providers.

The loop calls ``client.chat.completions.create(**kwargs)`` and reads OpenAI-shaped stream chunks
(``choices[0].delta.content`` / ``.tool_calls`` / ``.reasoning_content``, ``finish_reason``, ``usage``,
``provider_specific_fields.thinking_blocks``). :class:`ProviderOpenAIAdapter` gives it exactly that over a
``providers.base.ToolChatClient``: the OpenAI-shaped request is translated into a ``ChatRequest`` and every
``ChatEvent`` back into a chunk (docs/V13-ARCH.md §4.1).

What the adapter guarantees:

* **Thinking goes back, never out.** Anthropic's signed thinking blocks arrive as ``provider_specific_fields``
  (the loop puts them on the assistant message as ``thinking_blocks``) and DeepSeek-style reasoning as
  ``delta.reasoning_content`` (the loop keeps it as ``reasoning_content``). On the next request both are read off
  the assistant message into ``ChatMsg.thinking`` / ``ChatMsg.reasoning``, so a tool continuation is accepted.
  Nothing here logs them; the SSE bridge drops the loop's ``thinking`` events.
* **A byte-stable cache prefix.** Tool definitions are sorted by name. A request the loop sends without tools
  (its forced tool-free finish) keeps the turn's tool list with ``tool_choice="none"``: the tools lead the cached
  prefix, and dropping them would also leave ``tool_use`` blocks without definitions. ``cache_prefix`` covers the
  whole conversation so far, so later rounds read the earlier ones from the cache.
* **Refusal and cut-off are finish reasons** (``content_filter`` / ``length``), not errors, so the loop can continue
  a truncated round.

The turn runtime binds one adapter per turn with :func:`bind_turn_client` (a context variable, so two turns
running at once never share a client) and installs :func:`turn_client_factory` with :func:`set_client_factory`.
Tests inject a scripted client the same way, or override ``AgenticLoopPipeline._build_openai_client``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
import json
from types import SimpleNamespace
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


# ---------------------------------------------------------------- the per-turn client

_TURN_CLIENT: ContextVar[Any] = ContextVar("agentic_turn_client", default=None)


def bind_turn_client(client: Any) -> Token[Any]:
    """Make ``client`` the one :func:`turn_client_factory` returns in this context (one turn's task)."""
    return _TURN_CLIENT.set(client)


def reset_turn_client(token: Token[Any]) -> None:
    _TURN_CLIENT.reset(token)


def turn_client_factory(config: LLMClientConfig) -> Any:
    """The factory the turn runtime installs: the adapter bound to the current turn."""
    _ = config
    client = _TURN_CLIENT.get()
    if client is None:
        raise RuntimeError("no client bound to this turn (bind_turn_client)")
    return client


# ---------------------------------------------------------------- request translation

_EFFORTS = ("low", "medium", "high")
_FINISH = {"stop": "stop", "tool_calls": "tool_calls", "length": "length", "refusal": "content_filter"}


def _text_of(content: Any) -> str:
    """The text of an OpenAI message content (a string, or a list of parts; non-text parts are dropped: this
    version sends no images to the agent loop)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return str(content)


def _thinking_blocks(raw: Any) -> tuple[Any, ...]:
    from tutor.providers.base import ThinkingBlock

    blocks: list[ThinkingBlock] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "redacted_thinking":
            blocks.append(ThinkingBlock(redacted=True, data=str(item.get("data") or "")))
        elif item.get("type") == "thinking" and item.get("signature"):
            blocks.append(ThinkingBlock(thinking=str(item.get("thinking") or ""),
                                        signature=str(item.get("signature") or "")))
    return tuple(blocks)


def _block_dict(block: Any) -> dict[str, Any]:
    if block.redacted:
        return {"type": "redacted_thinking", "data": block.data}
    return {"type": "thinking", "thinking": block.thinking, "signature": block.signature}


def chat_messages(messages: list[dict[str, Any]]) -> tuple[str, tuple[Any, ...]]:
    """``(system, ChatMsg…)`` from the loop's OpenAI-shaped messages.

    The first system message is the system prompt; a later one (a context checkpoint, a conversation summary)
    becomes user text, as does anything a provider cannot take as its own role. Adjacent plain user messages are
    joined with a blank line (Anthropic wants alternating turns; the join is deterministic, so the cache prefix
    stays stable). Bookkeeping keys (``_context_snapshot``, ``_provider_response_state``) are ignored.
    """
    from tutor.providers.base import ChatMsg, ToolCall

    system = ""
    out: list[ChatMsg] = []
    for index, message in enumerate(messages):
        role = message.get("role")
        if role == "system":
            text = _text_of(message.get("content"))
            if index == 0 and not system:
                system = text
                continue
            role, message = "user", {"role": "user", "content": text}
        if role == "tool":
            out.append(ChatMsg(role="tool", text=_text_of(message.get("content")),
                               tool_call_id=str(message.get("tool_call_id") or "")))
            continue
        if role == "assistant":
            calls = []
            for call in message.get("tool_calls") or []:
                fn = call.get("function") if isinstance(call, dict) else None
                if not isinstance(fn, dict):
                    continue
                arguments = fn.get("arguments")
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments or {}, ensure_ascii=False)
                calls.append(ToolCall(id=str(call.get("id") or ""), name=str(fn.get("name") or ""),
                                      arguments=arguments or "{}"))
            reasoning = message.get("reasoning_content")
            out.append(ChatMsg(role="assistant", text=_text_of(message.get("content")), tool_calls=tuple(calls),
                               thinking=_thinking_blocks(message.get("thinking_blocks")),
                               reasoning=reasoning if isinstance(reasoning, str) else ""))
            continue
        text = _text_of(message.get("content"))
        if out and out[-1].role == "user" and not out[-1].images:
            prior = out[-1].text.rstrip()
            out[-1] = ChatMsg(role="user", text=f"{prior}\n\n{text}" if prior else text)
        else:
            out.append(ChatMsg(role="user", text=text))
    return system, tuple(out)


def tool_specs(tools: Any) -> tuple[Any, ...]:
    """``ToolSpec``s from OpenAI tool schemas, **sorted by name** (byte-stable cache prefix, §8.3)."""
    from tutor.providers.base import ToolSpec

    specs: list[ToolSpec] = []
    for tool in tools or []:
        fn = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        params = fn.get("parameters")
        specs.append(ToolSpec(name=str(fn["name"]), description=str(fn.get("description") or ""),
                              parameters=params if isinstance(params, dict) else {"type": "object", "properties": {}}))
    return tuple(sorted(specs, key=lambda s: s.name))


def _tool_choice(choice: Any) -> str | None:
    if isinstance(choice, dict):
        fn = choice.get("function")
        name = fn.get("name") if isinstance(fn, dict) else None
        return str(name) if name else "required"
    if isinstance(choice, str) and choice:
        return choice
    return None


def _has_tool_protocol(messages: tuple[Any, ...]) -> bool:
    return any(m.role == "tool" or m.tool_calls for m in messages)


# ---------------------------------------------------------------- chunks


def openai_stream_chunk(
    *,
    content: str | None = None,
    reasoning_content: str | None = None,
    tool_call: tuple[int, str | None, str | None, str] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
    provider_specific_fields: dict[str, Any] | None = None,
) -> Any:
    """One OpenAI-shaped chunk (upstream ``_openai_stream_chunk``). ``tool_call``: ``(index, id, name,
    arguments piece)``; id and name only when the provider set them (the loop assigns them, appends arguments)."""
    tool_calls = None
    if tool_call is not None:
        index, call_id, name, piece = tool_call
        tool_calls = [SimpleNamespace(index=index, id=call_id, type="function",
                                      function=SimpleNamespace(name=name, arguments=piece))]
    delta_fields: dict[str, Any] = {"content": content, "tool_calls": tool_calls}
    if reasoning_content is not None:
        delta_fields["reasoning_content"] = reasoning_content
    choices = [SimpleNamespace(delta=SimpleNamespace(**delta_fields), finish_reason=finish_reason,
                               provider_specific_fields=provider_specific_fields)]
    return SimpleNamespace(choices=choices if usage is None else [], usage=usage)


def usage_frame(usage: dict[str, int]) -> dict[str, Any]:
    """Provider ``USAGE_KEYS`` counts as the chat-completions usage the loop's tracker reads."""
    uncached = int(usage.get("input_tokens", 0))
    read = int(usage.get("cache_read_tokens", 0))
    write = int(usage.get("cache_write_tokens", 0))
    out = int(usage.get("output_tokens", 0))
    prompt = uncached + read + write
    return {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out,
            "prompt_tokens_details": {"cached_tokens": read}}


class ProviderOpenAIStream:
    """The chunks of one ``stream_events`` call (upstream ``_ProviderOpenAIStream``, without its queue task: the
    events are read as the loop reads the chunks)."""

    def __init__(self, client: Any, request: Any) -> None:
        self._client = client
        self._request = request
        self._iter: AsyncIterator[Any] | None = None
        self._events: Any = None

    def __aiter__(self) -> "ProviderOpenAIStream":
        if self._iter is None:
            self._iter = self._chunks()
        return self

    async def __anext__(self) -> Any:
        if self._iter is None:
            self.__aiter__()
        assert self._iter is not None
        return await self._iter.__anext__()

    async def close(self) -> None:
        for gen in (self._iter, self._events):
            close = getattr(gen, "aclose", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # noqa: BLE001 - closing a finished or failed stream
                    pass

    async def _chunks(self) -> AsyncIterator[Any]:
        blocks: list[dict[str, Any]] = []
        self._events = self._client.stream_events(self._request)
        async for event in self._events:
            kind = event.kind
            if kind == "text":
                if event.text:
                    yield openai_stream_chunk(content=event.text)
            elif kind == "reasoning":
                if event.text:
                    yield openai_stream_chunk(reasoning_content=event.text)
            elif kind == "thinking":
                if event.block is not None:
                    blocks.append(_block_dict(event.block))
                    # the loop assigns the list: send all blocks so far
                    yield openai_stream_chunk(provider_specific_fields={"thinking_blocks": list(blocks)})
            elif kind == "tool_call_delta":
                yield openai_stream_chunk(tool_call=(event.index, event.id, event.name, event.args_delta))
            elif kind == "usage":
                yield openai_stream_chunk(usage=usage_frame(event.usage or {}))
            elif kind == "finish":
                yield openai_stream_chunk(finish_reason=_FINISH.get(event.reason or "stop", "stop"))


class ProviderOpenAIAdapter:
    """OpenAI chat-completions facade over a live-tutor ``ToolChatClient`` (upstream ``_ProviderOpenAIAdapter``).

    ``model``: the bound model (the loop's ``model`` kwarg is ignored: it is the same name). ``effort``: the role's
    thinking level when the loop sends none. ``max_output``: the model listing's output cap. ``on_usage``: called
    with each call's token counts (``USAGE_KEYS``), for spend. ``tools_allowed``: asked before each request; False
    (a per-turn token or time limit ran out) sends the tools with ``tool_choice="none"`` so the model has to answer.
    ``requests`` keeps every ``ChatRequest`` sent (counts only are ever logged).
    """

    def __init__(self, client: Any, *, model: str, effort: str | None = None, max_output: int | None = None,
                 timeout_s: float = 120.0, on_usage: Callable[[dict[str, int]], None] | None = None,
                 tools_allowed: Callable[[], bool] | None = None) -> None:
        self._client = client
        self.model = model
        self.effort = effort if effort in _EFFORTS else None
        self.max_output = max_output
        self.timeout_s = timeout_s
        self.on_usage = on_usage
        self.tools_allowed = tools_allowed
        self.turn_tools: tuple[Any, ...] = ()
        self.requests: list[Any] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create_completion))

    def takes_tools(self) -> bool:
        probe = getattr(self._client, "takes_tools", None)
        return bool(probe(self.model)) if callable(probe) else False

    def request(self, kwargs: dict[str, Any]) -> Any:
        """The ``ChatRequest`` for one ``create(**kwargs)``."""
        from tutor.providers.base import ChatRequest

        system, messages = chat_messages(list(kwargs.get("messages") or []))
        tools = tool_specs(kwargs.get("tools"))
        choice = _tool_choice(kwargs.get("tool_choice")) if tools else None
        if tools:
            self.turn_tools = tools
        elif self.turn_tools:
            # the loop's tool-free finish: same tools (same cached prefix), none may be called
            tools, choice = self.turn_tools, "none"
        if tools and self.tools_allowed is not None and not self.tools_allowed():
            choice = "none"
        max_tokens = kwargs.get("max_completion_tokens") or kwargs.get("max_tokens") or 4096
        max_tokens = int(max_tokens)
        if self.max_output:
            max_tokens = min(max_tokens, int(self.max_output))
        effort = kwargs.get("reasoning_effort")
        effort = effort if effort in _EFFORTS else self.effort
        return ChatRequest(model=self.model, system=system, messages=messages, max_tokens=max_tokens,
                           effort=effort, timeout_s=self.timeout_s, cache_prefix=len(messages),
                           on_usage=self.on_usage, tools=tools, tool_choice=choice)

    async def _create_completion(self, **kwargs: Any) -> Any:
        req = self.request(kwargs)
        self.requests.append(req)
        if kwargs.get("stream", False):
            return ProviderOpenAIStream(self._client, req)
        # one non-streamed answer through the same events (the loop only asks for this when streaming is off)
        stream = ProviderOpenAIStream(self._client, req)
        text, reasoning, finish, usage = [], [], "stop", None
        calls: dict[int, dict[str, str]] = {}
        blocks: list[dict[str, Any]] = []
        async for chunk in stream:
            usage = chunk.usage or usage
            for choice in chunk.choices:
                delta = choice.delta
                text.append(delta.content or "")
                reasoning.append(getattr(delta, "reasoning_content", None) or "")
                for tc in delta.tool_calls or []:
                    part = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    part["id"] = tc.id or part["id"]
                    part["name"] = tc.function.name or part["name"]
                    part["arguments"] += tc.function.arguments or ""
                fields = choice.provider_specific_fields or {}
                blocks = list(fields.get("thinking_blocks") or blocks)
                finish = choice.finish_reason or finish
        tool_calls = [SimpleNamespace(id=p["id"], type="function",
                                      function=SimpleNamespace(name=p["name"], arguments=p["arguments"] or "{}"))
                      for _, p in sorted(calls.items())]
        message = SimpleNamespace(content="".join(text), tool_calls=tool_calls or None,
                                  reasoning_content="".join(reasoning) or None,
                                  provider_specific_fields={"thinking_blocks": blocks} if blocks else None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)], usage=usage)

    async def close(self) -> None:
        return None


__all__ = [
    "LLMClientConfig",
    "ProviderOpenAIAdapter",
    "ProviderOpenAIStream",
    "bind_turn_client",
    "build_completion_kwargs",
    "build_openai_client",
    "can_use_native_tool_calling",
    "chat_messages",
    "openai_stream_chunk",
    "reset_turn_client",
    "set_client_factory",
    "tool_specs",
    "turn_client_factory",
    "usage_frame",
]
