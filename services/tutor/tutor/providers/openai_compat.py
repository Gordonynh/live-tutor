# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/openai_compat_provider.py (OpenAICompatProvider:
# client construction with sdk_max_retries=0 and "no-key", message sanitising, _supports_temperature,
# max_tokens / max_completion_tokens, stream_options include_usage, chunk parsing that drops
# reasoning_content), services/provider_registry.py (Kimi temperature override), DeepTutor 1.6.15.
# No Responses API, key pool or circuit breaker; failures raise ProviderError. v1.3 (WP13-1): tool calls
# restored from the same file (tools / tool_choice kwargs, _normalize_tool_call_id, assistant tool_calls with
# None content, reasoning_content replay, _accumulate_streamed_tool_call, forced tool_choice → "required"
# fallback from request_compat.is_forced_tool_choice_unsupported) plus a stream_events method.
"""OpenAI-compatible chat client (docs/V04-ARCH.md §2.6): ``chat.completions`` at any base URL
(OpenAI, DeepSeek, DashScope compatible mode, SiliconFlow, Moonshot, Zhipu, Ark, MiniMax, vLLM, Ollama…).

* ``AsyncOpenAI(api_key or "no-key", base_url, default_headers, max_retries=0)``.
* ``system`` is the first message; images are ``image_url`` data URLs.
* ``temperature`` 0.3, except for models that reject it (``gpt-5*``, ``o1/o3/o4*``, Kimi).
* Endpoints differ, so three parameters fall back once and the client remembers it per model:
  a 400 asking for ``max_completion_tokens`` swaps ``max_tokens`` for it; a 400 about
  ``stream_options`` drops it; a 400 about ``temperature`` drops it.
* Stream: ``delta.content`` out; ``reasoning_content`` / ``reasoning`` dropped;
  ``finish_reason == "content_filter"`` → ProviderError(refused); ``"length"`` → ProviderError(truncated).
* ``reasoning_effort`` for reasoning families (``o1/o3/o4``, ``gpt-5*`` except ``-chat``, ``gpt-6*``)
  or when the listing says the model takes effort; dropped once if the endpoint rejects it.
* A 400 that names a ``max_tokens`` range (DeepSeek: ``[1, 8192]``) lowers the budget to that
  maximum and retries once; remembered per model.
* Prompt caching. Every endpoint gets the same stable prefix (system prompt first, the problem in the user turn),
  which is all the implicit caches (OpenAI, DeepSeek, DashScope) need. DashScope compatible mode also documents
  explicit caching (https://help.aliyun.com/zh/model-studio/context-cache, checked 2026-12-12): content as an
  array with ``cache_control: {"type": "ephemeral"}`` on a block, ≤ 4 markers, ≥ 1024 tokens, 5 min TTL, writes
  1.25× and hits 0.1× the input price, for the models in ``DASHSCOPE_EXPLICIT_CACHE``; those get the same two
  breakpoints as the Anthropic client (system, and the n-th message when ``ChatRequest.cache_prefix`` is n). A
  400 about ``cache_control`` drops the markers for that model. Other models there use the implicit cache (hits
  at about 0.2×). Usage: ``usage.prompt_tokens_details.cached_tokens`` (hits, part of ``prompt_tokens``) and,
  on DashScope, ``usage.prompt_tokens_details.cache_creation_input_tokens`` go to ``ChatRequest.on_usage``.
* Tool calls (v1.3): ``tools`` as ``{"type": "function", "function": {...}}`` and ``tool_choice`` ("auto" when
  the request names none, as DeepTutor sends); a tool turn is ``{"role": "tool", "tool_call_id", "content"}``, an
  assistant turn with calls has ``tool_calls`` and ``content: null`` when it wrote no text, plus
  ``reasoning_content`` when it carries reasoning (thinking models that want it back). Call ids are mapped to
  nine alphanumerics, the same id the same way on both sides (DeepTutor ``_normalize_tool_call_id``; Mistral's
  rule). A 400 refusing a named tool choice retries with "required" and remembers it for the model.
  ``stream_events`` reads ``delta.tool_calls`` (``index``, ``id`` / ``function.name`` once, ``function.arguments``
  in pieces), ``reasoning_content`` / ``reasoning``, the usage chunk and ``finish_reason`` (``content_filter`` →
  refusal; ``stop`` after calls counts as tool_calls). A second call reusing an index with a new id gets an index
  of its own. Models of local servers (Ollama, vLLM) get no tools (``discovery.takes_tools``). A request without
  tools is sent exactly as before.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from contracts import ModelInfo

from .base import (
    RETRY_DELAYS_S, ChatEvent, ChatMsg, ChatRequest, ChatResult, FinishReason, ProviderError, ResolvedConnection,
    ToolCall, ToolSpec, tool_choice_kind,
)
from .discovery import normalize_base_url, takes_tools, valid_url
from .errors import call_with_retry, error, map_exception, next_streamed

IDLE_TIMEOUT_S = 90.0
NO_KEY = "no-key"
DEFAULT_TEMPERATURE = 0.3
_NO_TEMPERATURE = re.compile(r"^(?:gpt-5|o[134](?:$|-)|kimi|k3)")
# Reasoning families that take ``reasoning_effort`` on chat completions (FIX4 #7). ``gpt-5-chat`` does not.
_REASONING = re.compile(r"^(?:o[134](?:$|-)|gpt-5(?!.*-chat)|gpt-6)")
_TOKEN_PARAM = re.compile(r"max_(?:completion_)?tokens")
MIN_TOKENS = 1024
EPHEMERAL = {"type": "ephemeral"}
# DashScope models whose compatible mode documents explicit ``cache_control`` (Beijing region, context-cache page,
# 2026-12-12). Exact names only: an unlisted model keeps the implicit cache.
DASHSCOPE_EXPLICIT_CACHE = frozenset({
    "qwen4-max", "qwen3.8-max", "qwen3.7-plus", "qwen-plus", "qwen3.8-flash", "qwen-flash", "qwen3-coder-flash",
    "qwen3-vl-plus", "kimi-k3.1-pro", "kimi-k3", "glm-5.1",
})


def tool_call_id(value: str) -> str:
    """DeepTutor ``_normalize_tool_call_id``: nine alphanumerics pass, anything else is hashed to nine hex digits."""
    if len(value) == 9 and value.isalnum():
        return value
    return hashlib.sha256(value.encode()).hexdigest()[:9]


def _tool_turn(m: ChatMsg) -> dict[str, Any] | None:
    """A tool result or an assistant turn with calls / reasoning (v1.3); None for an ordinary turn."""
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": tool_call_id(m.tool_call_id or ""), "content": m.text or "(empty)"}
    if m.role == "assistant" and (m.tool_calls or m.reasoning):
        turn: dict[str, Any] = {"role": "assistant", "content": m.text or (None if m.tool_calls else "(empty)")}
        if m.tool_calls:
            turn["tool_calls"] = [{"id": tool_call_id(c.id), "type": "function",
                                   "function": {"name": c.name, "arguments": c.arguments or "{}"}}
                                  for c in m.tool_calls]
        if m.reasoning:
            turn["reasoning_content"] = m.reasoning
        return turn
    return None


def convert_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tools:
        fn: dict[str, Any] = {"name": t.name}
        if t.description:
            fn["description"] = t.description
        fn["parameters"] = t.parameters or {"type": "object", "properties": {}}
        out.append({"type": "function", "function": fn})
    return out


def convert_tool_choice(choice: str | None, forced_ok: bool = True) -> str | dict[str, Any]:
    """DeepTutor sends "auto" when tools go without a choice; a named tool where the model refused one becomes
    "required" (``_effective_tool_choice``)."""
    kind = tool_choice_kind(choice)
    if kind == "default":
        return "auto"
    if kind == "named":
        return {"type": "function", "function": {"name": choice}} if forced_ok else "required"
    return kind


def _forced_rejected(err: ProviderError, exc: BaseException | None) -> bool:
    """DeepTutor ``is_forced_tool_choice_unsupported``: the endpoint takes tools but will not be told which one."""
    if err.code != "bad_request" or exc is None:
        return False
    text = f"{getattr(exc, 'body', None)} {exc}".lower()
    if "tool_choice" not in text and "tool choice" not in text:
        return False
    if "missing field" in text or "failed to deserialize" in text:
        return False
    return any(w in text for w in ("does not support", "not supported", "unsupported", "not allowed", "invalid"))


def convert_messages(system: str, messages: Sequence[ChatMsg], cache_through: int | None = None) -> list[dict[str, Any]]:
    """``cache_through`` (explicit caching only): None = no markers; 0 = mark the system prompt; n > 0 = also the
    last block of the n-th message."""
    mark = cache_through is not None
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": [{"type": "text", "text": system, "cache_control": dict(EPHEMERAL)}]
                    if mark else system})
    for i, m in enumerate(messages):
        marked = mark and i == (cache_through or 0) - 1
        special = _tool_turn(m)
        if special is not None:
            if marked and isinstance(special.get("content"), str):
                special["content"] = [{"type": "text", "text": special["content"], "cache_control": dict(EPHEMERAL)}]
            out.append(special)
            continue
        if m.images or marked:
            content: Any = [{"type": "image_url", "image_url": {"url": f"data:{img.mime};base64,{img.data_b64}"}}
                            for img in m.images]
            content.append({"type": "text", "text": m.text or "(empty)"})
            if marked:
                content[-1]["cache_control"] = dict(EPHEMERAL)
        else:
            content = m.text or "(empty)"  # empty content is a 400 on several endpoints (DeepTutor)
        out.append({"role": m.role, "content": content})
    return out


def usage_of(u: Any) -> dict[str, int]:
    """Chat-completions usage → ``USAGE_KEYS`` counts (``input_tokens`` is the uncached part of the prompt)."""
    def num(obj: Any, name: str) -> int:
        value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    if u is None:
        return {}
    details = u.get("prompt_tokens_details") if isinstance(u, dict) else getattr(u, "prompt_tokens_details", None)
    read = num(details, "cached_tokens") if details is not None else 0
    write = num(details, "cache_creation_input_tokens") if details is not None else 0
    prompt = num(u, "prompt_tokens")
    return {"input_tokens": max(0, prompt - read - write), "cache_read_tokens": read, "cache_write_tokens": write,
            "output_tokens": num(u, "completion_tokens")}


def takes_temperature(model: str) -> bool:
    return not _NO_TEMPERATURE.search(model.lower().rsplit("/", 1)[-1])


def takes_reasoning_effort(model: str) -> bool:
    return bool(_REASONING.search(model.lower().rsplit("/", 1)[-1]))


def token_limit_from(exc: BaseException | None, current: int) -> int | None:
    """The largest token count below ``current`` that a 400 about the output-token parameter names
    (``the valid range of max_tokens is [1, 8192]``), else half of ``current``; None when the error
    is not about that parameter or the budget is already small."""
    if exc is None or current <= MIN_TOKENS:
        return None
    text = f"{getattr(exc, 'body', None)} {exc}"
    if not _TOKEN_PARAM.search(text):
        return None
    nums = [int(n) for n in re.findall(r"(?<![\d.])\d{3,7}(?![\d.])", text)]
    below = [n for n in nums if MIN_TOKENS <= n < current]
    return max(below) if below else max(MIN_TOKENS, current // 2)


def _rejects(err: ProviderError, exc: BaseException | None, word: str) -> bool:
    if err.code != "bad_request" or exc is None:
        return False
    body = getattr(exc, "body", None)
    text = f"{body} {exc}".lower()
    return word in text


class OpenAICompatChat:
    name = "openai"

    def __init__(self, conn: ResolvedConnection, *, model_info: Callable[[str], ModelInfo | None] | None = None,
                 retry_delays: Sequence[float] = RETRY_DELAYS_S, idle_timeout_s: float = IDLE_TIMEOUT_S) -> None:
        from openai import AsyncOpenAI

        self.conn = conn
        self._model_info = model_info or (lambda _m: None)
        self._delays = tuple(retry_delays)
        self._idle = idle_timeout_s
        self._valid = valid_url(conn.base_url)
        self._client = AsyncOpenAI(
            api_key=conn.api_key or NO_KEY,
            base_url=normalize_base_url("openai", conn.base_url) if self._valid else "http://invalid.invalid",
            default_headers=dict(conn.headers) or None, max_retries=0,
        )
        # learned per model: endpoints that want max_completion_tokens, reject stream_options / temperature
        self._mct: set[str] = set()
        self._no_stream_options: set[str] = set()
        self._no_temperature: set[str] = set()
        self._no_effort: set[str] = set()
        self._token_cap: dict[str, int] = {}
        self._dashscope = conn.preset == "dashscope" or "dashscope" in conn.base_url
        self._no_cache_control: set[str] = set()
        self._no_forced: set[str] = set()  # models that refused a named tool choice

    def __repr__(self) -> str:
        return f"OpenAICompatChat({self.conn.id})"

    def explicit_cache(self, model: str) -> bool:
        return self._dashscope and model in DASHSCOPE_EXPLICIT_CACHE and model not in self._no_cache_control

    def _kwargs(self, req: ChatRequest) -> dict[str, Any]:
        through = min(req.cache_prefix, len(req.messages)) if self.explicit_cache(req.model) else None
        kw: dict[str, Any] = {"model": req.model, "messages": convert_messages(req.system, req.messages, through),
                              "timeout": req.timeout_s}
        tokens = max(1, min(req.max_tokens, self._token_cap.get(req.model, req.max_tokens)))
        if req.model in self._mct:
            kw["max_completion_tokens"] = tokens
        else:
            kw["max_tokens"] = tokens
        if takes_temperature(req.model) and req.model not in self._no_temperature:
            kw["temperature"] = DEFAULT_TEMPERATURE
        if req.stop:
            kw["stop"] = list(req.stop)
        info = self._model_info(req.model)
        if req.effort and req.model not in self._no_effort and (
                (info is not None and info.effort is True) or takes_reasoning_effort(req.model)):
            kw["reasoning_effort"] = req.effort
        if req.tools and self.takes_tools(req.model):
            kw["tools"] = convert_tools(req.tools)
            kw["tool_choice"] = convert_tool_choice(req.tool_choice, req.model not in self._no_forced)
        return kw

    def takes_tools(self, model: str) -> bool:
        return takes_tools("openai", self.conn.preset, model, self._model_info(model))

    def _learn(self, model: str, err: ProviderError, exc: BaseException | None, kw: dict[str, Any],
               req: ChatRequest | None = None) -> bool:
        """Adjust ``kw`` after a parameter rejection; True when a retry with the new ``kw`` makes sense."""
        if isinstance(kw.get("tool_choice"), dict) and _forced_rejected(err, exc):
            self._no_forced.add(model)
            kw["tool_choice"] = "required"
            return True
        if req is not None and self.explicit_cache(model) and _rejects(err, exc, "cache_control"):
            self._no_cache_control.add(model)
            kw["messages"] = convert_messages(req.system, req.messages)
            return True
        if "max_tokens" in kw and _rejects(err, exc, "max_completion_tokens"):
            self._mct.add(model)
            kw["max_completion_tokens"] = kw.pop("max_tokens")
            return True
        if "stream_options" in kw and _rejects(err, exc, "stream_options"):
            self._no_stream_options.add(model)
            kw.pop("stream_options")
            return True
        if "temperature" in kw and _rejects(err, exc, "temperature"):
            self._no_temperature.add(model)
            kw.pop("temperature")
            return True
        if "reasoning_effort" in kw and _rejects(err, exc, "reasoning_effort"):
            self._no_effort.add(model)
            kw.pop("reasoning_effort")
            return True
        key = "max_completion_tokens" if "max_completion_tokens" in kw else "max_tokens"
        if err.code == "bad_request" and key in kw:
            cap = token_limit_from(exc, int(kw[key]))
            if cap is not None:
                self._token_cap[model] = cap
                kw[key] = cap
                return True
        return False

    def _check(self) -> None:
        if not self._valid:
            raise error("invalid_url")

    # ------------------------------------------------------------------ plain

    async def chat(self, req: ChatRequest) -> ChatResult:
        self._check()
        kw = self._kwargs(req)
        for _ in range(8):  # a few fallbacks per parameter at most
            last: list[BaseException] = []

            async def call() -> Any:
                try:
                    return await self._client.chat.completions.create(**kw)
                except Exception as exc:
                    last[:] = [exc]
                    raise

            try:
                response = await call_with_retry(call, delays=self._delays)
            except ProviderError as err:
                if self._learn(req.model, err, last[0] if last else None, kw, req):
                    continue
                raise
            if req.on_usage is not None and getattr(response, "usage", None) is not None:
                req.on_usage(usage_of(response.usage))
            return self._parse(response, req.model)
        raise error("bad_request", detail="parameter fallbacks exhausted")

    @staticmethod
    def _parse(response: Any, model: str) -> ChatResult:
        choices = getattr(response, "choices", None)
        if not choices:
            raise error("invalid_response", detail="no choices")
        choice = choices[0]
        finish = getattr(choice, "finish_reason", None)
        if finish == "content_filter":
            raise error("refused", detail="finish_reason=content_filter")
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        if isinstance(content, list):  # a few gateways return content parts
            content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        usage: dict[str, int] = {}
        u = getattr(response, "usage", None)
        if u is not None:
            usage = {k: int(getattr(u, k, 0) or 0) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
        calls: list[ToolCall] = []
        for i, tc in enumerate(getattr(message, "tool_calls", None) or []):
            fn = _get(tc, "function")
            calls.append(ToolCall(id=str(_get(tc, "id") or f"call_{i}"), name=str(_get(fn, "name") or ""),
                                  arguments=str(_get(fn, "arguments") or "{}")))
        reason: FinishReason = "length" if finish == "length" else "tool_calls" if calls else "stop"
        return ChatResult(text=str(content or ""), finish=reason, model=str(getattr(response, "model", "") or model),
                          usage=usage, tool_calls=tuple(calls))

    # ------------------------------------------------------------------ stream

    async def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        self._check()
        kw = self._kwargs(req)
        kw["stream"] = True
        if req.model not in self._no_stream_options:
            kw["stream_options"] = {"include_usage": True}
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
                if yielded:
                    raise err from None
                if self._learn(req.model, err, exc, kw, req):
                    continue
                if not err.transient or attempt >= len(self._delays) or (
                        err.retry_after is not None and err.retry_after > 10):
                    raise err from None
                wait = err.retry_after if err.retry_after is not None else self._delays[attempt]
                attempt += 1
                await asyncio.sleep(wait)

    async def _stream_once(self, kw: dict[str, Any], quiet_s: float,
                           on_usage: Callable[[dict[str, int]], None] | None = None) -> AsyncIterator[str]:
        # Before the first content text a reasoning model may think silently up to the request's budget.
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        usage: dict[str, int] = {}
        chunks = await self._client.chat.completions.create(**kw)
        it = chunks.__aiter__()
        try:
            while True:
                try:
                    chunk = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    if on_usage is not None and usage:
                        on_usage(usage)
                    return
                if getattr(chunk, "usage", None) is not None:  # the usage chunk (stream_options.include_usage)
                    usage = usage_of(chunk.usage)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                text = getattr(delta, "content", None) if delta is not None else None
                if text:
                    quiet_until = None
                    yield str(text)
                finish = getattr(choice, "finish_reason", None)
                if finish == "content_filter":
                    raise error("refused", detail="finish_reason=content_filter")
                if finish == "length":  # reasoning tokens count toward the limit too (FIX4 #2)
                    raise error("truncated", detail="finish_reason=length")
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                await close()

    # ------------------------------------------------------------------ events (v1.3, tool calls)

    async def stream_events(self, req: ChatRequest) -> AsyncIterator[ChatEvent]:
        self._check()
        kw = self._kwargs(req)
        kw["stream"] = True
        if req.model not in self._no_stream_options:
            kw["stream_options"] = {"include_usage": True}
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
                if self._learn(req.model, err, exc, kw, req):
                    continue
                if not err.transient or attempt >= len(self._delays) or (
                        err.retry_after is not None and err.retry_after > 10):
                    raise err from None
                wait = err.retry_after if err.retry_after is not None else self._delays[attempt]
                attempt += 1
                await asyncio.sleep(wait)

    async def _events_once(self, kw: dict[str, Any], quiet_s: float,
                           on_usage: Callable[[dict[str, int]], None] | None = None) -> AsyncIterator[ChatEvent]:
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        usage: dict[str, int] = {}
        reason: str | None = None
        calls = _CallIndex()
        chunks = await self._client.chat.completions.create(**kw)
        it = chunks.__aiter__()
        try:
            while True:
                try:
                    chunk = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    if on_usage is not None and usage:
                        on_usage(usage)
                    yield ChatEvent(kind="usage", usage=dict(usage))
                    yield ChatEvent(kind="finish", reason=_finish(reason, calls.seen))
                    return
                u = getattr(chunk, "usage", None)
                if u is not None:
                    found = usage_of(u)
                    if any(found.values()) or not usage:  # a zero-filled usage on every delta keeps real counts
                        usage = found
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                if delta is not None:
                    thought = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                    if isinstance(thought, str) and thought:
                        yield ChatEvent(kind="reasoning", text=thought)
                    text = getattr(delta, "content", None)
                    if text:
                        quiet_until = None
                        yield ChatEvent(kind="text", text=str(text))
                    for tc in getattr(delta, "tool_calls", None) or []:
                        quiet_until = None
                        yield calls.event(tc)
                finish = getattr(choice, "finish_reason", None)
                if finish:
                    reason = str(finish)
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                await close()

    async def aclose(self) -> None:
        await self._client.close()


def _get(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _finish(reason: str | None, calls_seen: bool) -> FinishReason:
    if reason == "content_filter":
        return "refusal"
    if reason == "length":
        return "length"
    if reason in ("tool_calls", "function_call") or calls_seen:
        return "tool_calls"
    return "stop"


class _CallIndex:
    """``delta.tool_calls`` entries → ``tool_call_delta`` events (DeepTutor ``_accumulate_streamed_tool_call``: id and
    name assigned, arguments appended). Our index is dense 0, 1, …; an entry that reuses a stream index with a new
    id (gateways that send every parallel call at index 0) starts a call of its own."""

    def __init__(self) -> None:
        self._by_stream: dict[int, tuple[int, str]] = {}  # stream index -> (our index, id)
        self._count = 0

    @property
    def seen(self) -> bool:
        return self._count > 0

    def event(self, tc: Any) -> ChatEvent:
        raw = _get(tc, "index")
        stream_index = int(raw) if isinstance(raw, int) else 0
        tc_id = _get(tc, "id")
        tc_id = str(tc_id) if tc_id else None
        current = self._by_stream.get(stream_index)
        if current is None or (tc_id is not None and current[1] and tc_id != current[1]):
            current = (self._count, tc_id or "")
            self._count += 1
        elif tc_id is not None and not current[1]:
            current = (current[0], tc_id)
        self._by_stream[stream_index] = current
        fn = _get(tc, "function")
        name = _get(fn, "name") if fn is not None else None
        args = _get(fn, "arguments") if fn is not None else None
        return ChatEvent(kind="tool_call_delta", index=current[0], id=tc_id, name=str(name) if name else None,
                         args_delta=str(args) if args else "")


__all__ = ["OpenAICompatChat", "convert_messages", "convert_tool_choice", "convert_tools", "takes_temperature",
           "tool_call_id", "usage_of"]
