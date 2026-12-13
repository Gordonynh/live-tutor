# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/anthropic_provider.py (AnthropicProvider: client
# construction, /v1 trimming, message conversion, image blocks, _merge_consecutive, raw event loop
# with idle guard, usage mapping), DeepTutor 1.6.15. No tools, thinking replay, cache breakpoints or
# temperature; failures raise ProviderError; retries only before the first streamed delta.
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
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from contracts import ModelInfo

from .base import DEFAULT_ANTHROPIC_VERSION, RETRY_DELAYS_S, ChatMsg, ChatRequest, ChatResult, ResolvedConnection
from .discovery import normalize_base_url, valid_url
from .errors import call_with_retry, error, map_exception, next_streamed

IDLE_TIMEOUT_S = 90.0
NO_KEY = "no-key"


def convert_messages(messages: Sequence[ChatMsg]) -> list[dict[str, Any]]:
    """ChatMsg → Anthropic turns: text and base64 image blocks, consecutive same-role turns merged
    (the API wants user/assistant alternation; DeepTutor ``_merge_consecutive``)."""
    merged: list[dict[str, Any]] = []
    for m in messages:
        blocks: list[dict[str, Any]] = [
            {"type": "image", "source": {"type": "base64", "media_type": img.mime, "data": img.data_b64}}
            for img in m.images
        ]
        blocks.append({"type": "text", "text": m.text or "(empty)"})
        if merged and merged[-1]["role"] == m.role:
            merged[-1]["content"].extend(blocks)
        else:
            merged.append({"role": m.role, "content": blocks})
    return merged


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

    def __repr__(self) -> str:
        return f"AnthropicChat({self.conn.id})"

    # ------------------------------------------------------------------ request

    def _kwargs(self, req: ChatRequest) -> dict[str, Any]:
        kw: dict[str, Any] = {
            "model": req.model,
            "messages": convert_messages(req.messages),
            "max_tokens": max(1, req.max_tokens),
            "timeout": req.timeout_s,
        }
        if req.system:
            kw["system"] = req.system
        if req.stop:
            kw["stop_sequences"] = list(req.stop)
        info = self._model_info(req.model)
        if req.effort and info is not None and info.effort is True:
            kw["output_config"] = {"effort": req.effort}
        return kw

    def _check(self) -> None:
        if not self._valid:
            raise error("invalid_url")

    # ------------------------------------------------------------------ plain

    async def chat(self, req: ChatRequest) -> ChatResult:
        self._check()
        kw = self._kwargs(req)
        response = await call_with_retry(lambda: self._client.messages.create(**kw), delays=self._delays)
        return self._parse(response, req.model)

    @staticmethod
    def _parse(response: Any, model: str) -> ChatResult:
        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            raise error("refused", detail="stop_reason=refusal")
        blocks = getattr(response, "content", None)
        if not isinstance(blocks, list):
            raise error("invalid_response", detail="no content list")
        text = "".join(str(getattr(b, "text", "") or "") for b in blocks if getattr(b, "type", "") == "text")
        usage: dict[str, int] = {}
        u = getattr(response, "usage", None)
        if u is not None:
            prompt = sum(int(getattr(u, k, 0) or 0) for k in
                         ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            out = int(getattr(u, "output_tokens", 0) or 0)
            usage = {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out}
        finish = "length" if stop == "max_tokens" else "stop"
        return ChatResult(text=text, finish=finish, model=str(getattr(response, "model", "") or model), usage=usage)

    # ------------------------------------------------------------------ stream

    async def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        self._check()
        kw = self._kwargs(req)
        attempt = 0
        while True:
            yielded = False
            try:
                async for text in self._stream_once(kw, req.timeout_s):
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

    async def _stream_once(self, kw: dict[str, Any], quiet_s: float) -> AsyncIterator[str]:
        # Before the first text block the model may think silently up to the request's budget.
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        events = await self._client.messages.create(**kw, stream=True)
        it = events.__aiter__()
        try:
            while True:
                try:
                    event = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    return
                etype = getattr(event, "type", "")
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

    async def aclose(self) -> None:
        await self._client.close()


class _EventError(Exception):
    def __init__(self, etype: str) -> None:
        super().__init__(etype)
        self.body = {"type": "error", "error": {"type": etype}}


__all__ = ["AnthropicChat", "convert_messages"]
