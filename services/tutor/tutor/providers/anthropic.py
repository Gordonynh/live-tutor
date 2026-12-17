# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/anthropic_provider.py (AnthropicProvider: client
# construction, /v1 trimming, message conversion, image blocks, _merge_consecutive, raw event loop
# with idle guard, usage mapping), DeepTutor 1.6.15. No temperature; failures raise ProviderError; retries only
# before the first streamed delta. v1.3 (WP13-1): tool calls restored from the same file (_tool_result_block,
# _assistant_blocks with thinking replay and tool_use, _convert_tools, _convert_tool_choice, tool cache marker,
# _parse_response tool_use) plus a stream_events method that assembles tool_use / input_json_delta events.
"""Anthropic Messages API client (docs/V04-ARCH.md §2.6).

* ``AsyncAnthropic(api_key, base_url, default_headers, max_retries=0)``: our retry loop, not the SDK's.
  The key is always passed explicitly (a placeholder when empty) so the SDK never falls back to
  credentials from the environment or a profile on disk.
* ``system`` is the top-level field; images are base64 blocks; same-role turns are merged.
* Never sent: ``temperature`` (Opus 5.5 and the 2026-10-21 API version reject it), ``thinking``
  (adaptive by default; Opus 5.5 cannot turn it off), an assistant prefill. ``output_config.effort``
  only when the model's listing metadata says it takes it (``ModelInfo.effort``).
* Stream: raw events; ``text_delta`` out, ``thinking_delta`` / ``signature_delta`` dropped; an
  ``error`` event → ProviderError; ``stop_reason == "refusal"`` → ProviderError(refused);
  ``stop_reason == "max_tokens"`` → ProviderError(truncated) after the text so far; once text
  flows, 90 s without an event → ProviderError(timeout); before the first text block (silent
  thinking) the wait is the request's ``timeout_s``, and that timeout is final, not retried. Event order:
  https://platform.claude.com/docs/en/build-with-claude/streaming (checked 2026-12-10).
* Prompt caching (https://platform.claude.com/docs/en/build-with-claude/prompt-caching, checked 2026-12-12):
  ``system`` goes as one text block with ``cache_control: {"type": "ephemeral"}`` (5 min TTL, refreshed on each
  hit), and when ``ChatRequest.cache_prefix`` is n > 0 the last block of the n-th message gets one too (the first
  user turn of a prep step, which its repair rounds resend). Two of the four allowed breakpoints. A prefix shorter
  than the model's minimum (512 tokens on Opus 5.5 / Sonnet 5.5, 1024–4096 on older models) is simply not cached.
  Reads cost 0.1×, writes 1.25× the input price. ``message_start`` / ``message_delta`` usage
  (``input_tokens``, ``cache_read_input_tokens``, ``cache_creation_input_tokens``, ``output_tokens``) goes to
  ``ChatRequest.on_usage``.
* Tool calls (v1.3, https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview, as remembered):
  ``tools`` as ``{name, description, input_schema}`` with a cache breakpoint on the last one (the tools are the
  start of the cached prefix: a third breakpoint, four allowed); ``tool_choice`` auto / any / none / tool. An
  assistant turn replays its signed thinking blocks first, then text, then ``tool_use`` blocks; a ``tool`` turn
  becomes a ``tool_result`` block in a user turn (merged with the results beside it). With thinking on, a forced
  choice (any / tool) is a 400: the client then asks with ``auto`` and remembers that for the model.
  ``stream_events`` yields ``tool_call_delta`` from ``content_block_start`` (id, name) and ``input_json_delta``
  (pieces of the arguments), the finished thinking blocks, ``usage`` and ``finish`` (``tool_use`` → tool_calls,
  ``max_tokens`` → length, ``refusal`` → refusal). A request without tools is sent exactly as before.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from contracts import ModelInfo

from .base import (
    DEFAULT_ANTHROPIC_VERSION, RETRY_DELAYS_S, ChatEvent, ChatMsg, ChatRequest, ChatResult, FinishReason,
    ProviderError, ResolvedConnection, ThinkingBlock, ToolCall, ToolSpec, tool_choice_kind,
)
from .discovery import normalize_base_url, takes_tools, valid_url
from .errors import call_with_retry, error, map_exception, next_streamed

IDLE_TIMEOUT_S = 90.0
NO_KEY = "no-key"
EPHEMERAL = {"type": "ephemeral"}


_STOP: dict[str, FinishReason] = {"end_turn": "stop", "stop_sequence": "stop", "tool_use": "tool_calls",
                                   "max_tokens": "length", "refusal": "refusal", "pause_turn": "stop"}


def tool_input(arguments: str) -> dict[str, Any]:
    """The arguments JSON of a replayed call as the ``input`` object (DeepTutor parses with json_repair; that is
    used when installed, else a broken text becomes ``{}``)."""
    try:
        value = json.loads(arguments or "{}")
    except ValueError:
        try:
            import json_repair  # type: ignore[import-not-found]

            value = json_repair.loads(arguments)
        except Exception:  # noqa: BLE001 - not installed, or beyond repair
            value = {}
    return value if isinstance(value, dict) else {}


def _thinking_block(b: ThinkingBlock) -> dict[str, Any]:
    if b.redacted:
        return {"type": "redacted_thinking", "data": b.data}
    return {"type": "thinking", "thinking": b.thinking, "signature": b.signature}


def _turn(m: ChatMsg) -> tuple[str, list[dict[str, Any]]]:
    """One message → (API role, content blocks). DeepTutor ``_tool_result_block`` / ``_assistant_blocks``."""
    if m.role == "tool":
        return "user", [{"type": "tool_result", "tool_use_id": m.tool_call_id or "", "content": m.text or "(empty)"}]
    if m.role == "assistant" and (m.tool_calls or m.thinking):
        blocks = [_thinking_block(b) for b in m.thinking]
        if m.text:
            blocks.append({"type": "text", "text": m.text})
        blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": tool_input(c.arguments)}
                   for c in m.tool_calls]
        if not m.tool_calls and not m.text:
            blocks.append({"type": "text", "text": "(empty)"})
        return "assistant", blocks
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": img.mime, "data": img.data_b64}}
              for img in m.images]
    blocks.append({"type": "text", "text": m.text or "(empty)"})
    return m.role, blocks


def convert_messages(messages: Sequence[ChatMsg], cache_through: int = 0) -> list[dict[str, Any]]:
    """ChatMsg → Anthropic turns: text and base64 image blocks, consecutive same-role turns merged
    (the API wants user/assistant alternation; DeepTutor ``_merge_consecutive``). ``cache_through`` n > 0 puts a
    cache breakpoint on the last block of the n-th message. v1.3: tool results are user turns, tool calls and
    thinking blocks go into the assistant turn (``_turn``)."""
    merged: list[dict[str, Any]] = []
    for i, m in enumerate(messages):
        role, blocks = _turn(m)
        if i == cache_through - 1:
            blocks[-1]["cache_control"] = dict(EPHEMERAL)
        if merged and merged[-1]["role"] == role:
            merged[-1]["content"].extend(blocks)
        else:
            merged.append({"role": role, "content": blocks})
    return merged


def convert_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """DeepTutor ``_convert_tools``; the last definition carries a cache breakpoint (``_tool_cache_marker_indices``
    for five tools or fewer; one marker is enough here, the system prompt has another)."""
    out: list[dict[str, Any]] = []
    for t in tools:
        entry: dict[str, Any] = {"name": t.name}
        if t.description:
            entry["description"] = t.description
        entry["input_schema"] = t.parameters or {"type": "object", "properties": {}}
        out.append(entry)
    if out:
        out[-1]["cache_control"] = dict(EPHEMERAL)
    return out


def convert_tool_choice(choice: str | None, forced_ok: bool = True) -> dict[str, Any] | None:
    """DeepTutor ``_convert_tool_choice``: None = not sent (auto); a forced choice falls back to auto where the
    model refused one (thinking on)."""
    kind = tool_choice_kind(choice)
    if kind == "default":
        return None
    if kind == "auto" or (kind in ("required", "named") and not forced_ok):
        return {"type": "auto"}
    if kind == "none":
        return {"type": "none"}
    if kind == "required":
        return {"type": "any"}
    return {"type": "tool", "name": choice}


def _forced_rejected(err: ProviderError, exc: BaseException | None) -> bool:
    """A 400 that says a forced tool choice is not allowed (thinking on). DeepTutor
    ``is_forced_tool_choice_unsupported`` reads the same words."""
    if err.code != "bad_request" or exc is None:
        return False
    text = f"{getattr(exc, 'body', None)} {exc}".lower()
    return ("tool_choice" in text or "tool choice" in text) and any(
        w in text for w in ("thinking", "not supported", "does not support", "unsupported", "not allowed", "may not"))


class AnthropicChat:
    name = "anthropic"

    def __init__(self, conn: ResolvedConnection, *, model_info: Callable[[str], ModelInfo | None] | None = None,
                 retry_delays: Sequence[float] = RETRY_DELAYS_S, idle_timeout_s: float = IDLE_TIMEOUT_S) -> None:
        from anthropic import AsyncAnthropic

        self.conn = conn
        self._model_info = model_info or (lambda _m: None)
        self._delays = tuple(retry_delays)
        self._idle = idle_timeout_s
        self._valid = valid_url(conn.base_url)
        headers = {**conn.headers, "anthropic-version": conn.api_version or DEFAULT_ANTHROPIC_VERSION}
        self._client = AsyncAnthropic(
            api_key=conn.api_key or NO_KEY,
            base_url=normalize_base_url("anthropic", conn.base_url) if self._valid else "http://invalid.invalid",
            default_headers=headers, max_retries=0,
        )
        self._no_forced: set[str] = set()  # models that refused a forced tool choice (thinking on)

    def __repr__(self) -> str:
        return f"AnthropicChat({self.conn.id})"

    # ------------------------------------------------------------------ request

    def _kwargs(self, req: ChatRequest) -> dict[str, Any]:
        kw: dict[str, Any] = {
            "model": req.model,
            "messages": convert_messages(req.messages, min(req.cache_prefix, len(req.messages))),
            "max_tokens": max(1, req.max_tokens),
            "timeout": req.timeout_s,
        }
        if req.system:
            kw["system"] = [{"type": "text", "text": req.system, "cache_control": dict(EPHEMERAL)}]
        if req.stop:
            kw["stop_sequences"] = list(req.stop)
        info = self._model_info(req.model)
        if req.effort and info is not None and info.effort is True:
            kw["output_config"] = {"effort": req.effort}
        if req.tools and self.takes_tools(req.model):
            kw["tools"] = convert_tools(req.tools)
            choice = convert_tool_choice(req.tool_choice, req.model not in self._no_forced)
            if choice is not None:
                kw["tool_choice"] = choice
        return kw

    def takes_tools(self, model: str) -> bool:
        return takes_tools("anthropic", self.conn.preset, model, self._model_info(model))

    def _learn(self, model: str, err: ProviderError, exc: BaseException | None, kw: dict[str, Any]) -> bool:
        """After a 400 refusing a forced tool choice: ask with auto, remember it for the model (DeepTutor
        ``disable_forced_tool_choice_at_runtime``). True when a retry with the new ``kw`` makes sense."""
        choice = kw.get("tool_choice") or {}
        if choice.get("type") in ("any", "tool") and _forced_rejected(err, exc):
            self._no_forced.add(model)
            kw["tool_choice"] = {"type": "auto"}
            return True
        return False

    def _check(self) -> None:
        if not self._valid:
            raise error("invalid_url")

    # ------------------------------------------------------------------ plain

    async def chat(self, req: ChatRequest) -> ChatResult:
        self._check()
        kw = self._kwargs(req)
        if not req.tools:
            response = await call_with_retry(lambda: self._client.messages.create(**kw), delays=self._delays)
        else:
            response = await self._create_learning(req.model, kw)
        result = self._parse(response, req.model)
        if req.on_usage is not None and result.usage:
            req.on_usage(usage_of(getattr(response, "usage", None)))
        return result

    async def _create_learning(self, model: str, kw: dict[str, Any]) -> Any:
        for _ in range(3):
            last: list[BaseException] = []

            async def call() -> Any:
                try:
                    return await self._client.messages.create(**kw)
                except Exception as exc:
                    last[:] = [exc]
                    raise

            try:
                return await call_with_retry(call, delays=self._delays)
            except ProviderError as err:
                if self._learn(model, err, last[0] if last else None, kw):
                    continue
                raise
        raise error("bad_request", detail="tool_choice fallback exhausted")

    @staticmethod
    def _parse(response: Any, model: str) -> ChatResult:
        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            raise error("refused", detail="stop_reason=refusal")
        blocks = getattr(response, "content", None)
        if not isinstance(blocks, list):
            raise error("invalid_response", detail="no content list")
        text = "".join(str(getattr(b, "text", "") or "") for b in blocks if getattr(b, "type", "") == "text")
        calls = tuple(ToolCall(id=str(getattr(b, "id", "") or ""), name=str(getattr(b, "name", "") or ""),
                               arguments=json.dumps(getattr(b, "input", None) or {}, ensure_ascii=False))
                      for b in blocks if getattr(b, "type", "") == "tool_use")
        usage: dict[str, int] = {}
        u = getattr(response, "usage", None)
        if u is not None:
            prompt = sum(int(getattr(u, k, 0) or 0) for k in
                         ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            out = int(getattr(u, "output_tokens", 0) or 0)
            usage = {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out, **usage_of(u)}
        finish: FinishReason = "length" if stop == "max_tokens" else "tool_calls" if stop == "tool_use" else "stop"
        return ChatResult(text=text, finish=finish, model=str(getattr(response, "model", "") or model), usage=usage,
                          tool_calls=calls)

    # ------------------------------------------------------------------ stream

    async def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        self._check()
        kw = self._kwargs(req)
        attempt = 0
        while True:
            yielded = False
            try:
                async for text in self._stream_once(kw, req.timeout_s, req.on_usage):
                    yielded = True
                    yield text
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - mapped below
                err = map_exception(exc)
                if yielded or not err.transient or attempt >= len(self._delays) or (
                        err.retry_after is not None and err.retry_after > 10):
                    raise err from None
                wait = err.retry_after if err.retry_after is not None else self._delays[attempt]
                attempt += 1
                await asyncio.sleep(wait)

    async def _stream_once(self, kw: dict[str, Any], quiet_s: float,
                           on_usage: Callable[[dict[str, int]], None] | None = None) -> AsyncIterator[str]:
        # Before the first text block the model may think silently up to the request's budget.
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        usage: dict[str, int] = {}
        events = await self._client.messages.create(**kw, stream=True)
        it = events.__aiter__()
        try:
            while True:
                try:
                    event = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    if on_usage is not None and usage:
                        on_usage(usage)
                    return
                etype = getattr(event, "type", "")
                if etype == "message_start":
                    usage.update(usage_of(getattr(getattr(event, "message", None), "usage", None)))
                if etype == "content_block_start" and getattr(getattr(event, "content_block", None), "type", "") == "text":
                    quiet_until = None
                elif etype == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    if getattr(delta, "type", "") == "text_delta":
                        text = str(getattr(delta, "text", "") or "")
                        if text:
                            quiet_until = None
                            yield text
                elif etype == "message_delta":
                    usage.update(usage_of(getattr(event, "usage", None)))  # cumulative counts
                    stop = getattr(getattr(event, "delta", None), "stop_reason", None)
                    if stop == "refusal":
                        raise error("refused", detail="stop_reason=refusal")
                    if stop == "max_tokens":  # thinking counts toward max_tokens: the text is cut (FIX4 #2)
                        raise error("truncated", detail="stop_reason=max_tokens")
                elif etype == "error":  # an SDK that hands the event over instead of raising
                    err = getattr(event, "error", None)
                    raise map_exception(_EventError(getattr(err, "type", None) or "api_error"))
        finally:
            close = getattr(events, "close", None)
            if close is not None:
                await close()

    # ------------------------------------------------------------------ events (v1.3, tool calls)

    async def stream_events(self, req: ChatRequest) -> AsyncIterator[ChatEvent]:
        self._check()
        kw = self._kwargs(req)
        attempt = 0
        while True:
            yielded = False
            try:
                async for event in self._events_once(kw, req.timeout_s, req.on_usage):
                    yielded = True
                    yield event
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - mapped below
                err = map_exception(exc)
                if yielded:
                    raise err from None
                if self._learn(req.model, err, exc, kw):
                    continue
                if not err.transient or attempt >= len(self._delays) or (
                        err.retry_after is not None and err.retry_after > 10):
                    raise err from None
                wait = err.retry_after if err.retry_after is not None else self._delays[attempt]
                attempt += 1
                await asyncio.sleep(wait)

    async def _events_once(self, kw: dict[str, Any], quiet_s: float,
                           on_usage: Callable[[dict[str, int]], None] | None = None) -> AsyncIterator[ChatEvent]:
        """Raw events → ChatEvents. Content blocks are numbered by the API across text, thinking and tool_use;
        tool calls get their own 0, 1, … in the order their blocks start."""
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        usage: dict[str, int] = {}
        reason: FinishReason = "stop"
        tool_of: dict[int, int] = {}  # content block index -> tool call index
        thinking: dict[int, list[str]] = {}  # content block index -> [thinking text, signature]
        events = await self._client.messages.create(**kw, stream=True)
        it = events.__aiter__()
        try:
            while True:
                try:
                    event = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    if on_usage is not None and usage:
                        on_usage(usage)
                    yield ChatEvent(kind="usage", usage=dict(usage))
                    yield ChatEvent(kind="finish", reason=reason)
                    return
                etype = getattr(event, "type", "")
                idx = int(getattr(event, "index", 0) or 0)
                if etype == "message_start":
                    usage.update(usage_of(getattr(getattr(event, "message", None), "usage", None)))
                elif etype == "content_block_start":
                    block = getattr(event, "content_block", None)
                    btype = getattr(block, "type", "")
                    if btype == "text":
                        quiet_until = None
                    elif btype == "tool_use":
                        quiet_until = None
                        tool_of[idx] = len(tool_of)
                        yield ChatEvent(kind="tool_call_delta", index=tool_of[idx],
                                        id=str(getattr(block, "id", "") or "") or None,
                                        name=str(getattr(block, "name", "") or "") or None)
                    elif btype == "thinking":
                        thinking[idx] = [str(getattr(block, "thinking", "") or ""),
                                         str(getattr(block, "signature", "") or "")]
                    elif btype == "redacted_thinking":
                        yield ChatEvent(kind="thinking", block=ThinkingBlock(
                            redacted=True, data=str(getattr(block, "data", "") or "")))
                elif etype == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    dtype = getattr(delta, "type", "")
                    if dtype == "text_delta":
                        text = str(getattr(delta, "text", "") or "")
                        if text:
                            quiet_until = None
                            yield ChatEvent(kind="text", text=text)
                    elif dtype == "input_json_delta" and idx in tool_of:
                        part = str(getattr(delta, "partial_json", "") or "")
                        if part:
                            yield ChatEvent(kind="tool_call_delta", index=tool_of[idx], args_delta=part)
                    elif dtype == "thinking_delta" and idx in thinking:
                        part = str(getattr(delta, "thinking", "") or "")
                        if part:
                            thinking[idx][0] += part
                            yield ChatEvent(kind="reasoning", text=part)
                    elif dtype == "signature_delta" and idx in thinking:
                        thinking[idx][1] += str(getattr(delta, "signature", "") or "")
                elif etype == "content_block_stop" and idx in thinking:
                    text, signature = thinking.pop(idx)
                    yield ChatEvent(kind="thinking", block=ThinkingBlock(thinking=text, signature=signature))
                elif etype == "message_delta":
                    usage.update(usage_of(getattr(event, "usage", None)))  # cumulative counts
                    stop = getattr(getattr(event, "delta", None), "stop_reason", None)
                    if stop:
                        reason = _STOP.get(str(stop), "stop")
                elif etype == "error":
                    err = getattr(event, "error", None)
                    raise map_exception(_EventError(getattr(err, "type", None) or "api_error"))
        finally:
            close = getattr(events, "close", None)
            if close is not None:
                await close()

    async def aclose(self) -> None:
        await self._client.close()


_USAGE_FIELDS = {"input_tokens": "input_tokens", "cache_read_tokens": "cache_read_input_tokens",
                 "cache_write_tokens": "cache_creation_input_tokens", "output_tokens": "output_tokens"}


def usage_of(u: Any) -> dict[str, int]:
    """Anthropic usage → ``USAGE_KEYS`` counts; fields the object does not carry (or carries as None) are left out."""
    out: dict[str, int] = {}
    if u is None:
        return out
    for key, name in _USAGE_FIELDS.items():
        value = u.get(name) if isinstance(u, dict) else getattr(u, name, None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = int(value)
    return out


class _EventError(Exception):
    def __init__(self, etype: str) -> None:
        super().__init__(etype)
        self.body = {"type": "error", "error": {"type": etype}}


__all__ = ["AnthropicChat", "convert_messages", "convert_tool_choice", "convert_tools", "tool_input", "usage_of"]
