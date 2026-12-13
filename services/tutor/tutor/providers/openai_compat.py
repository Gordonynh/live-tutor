# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/provider_core/openai_compat_provider.py (OpenAICompatProvider:
# client construction with sdk_max_retries=0 and "no-key", message sanitising, _supports_temperature,
# max_tokens / max_completion_tokens, stream_options include_usage, chunk parsing that drops
# reasoning_content), services/provider_registry.py (Kimi temperature override), DeepTutor 1.6.15.
# No Responses API, key pool, tool calls or circuit breaker; failures raise ProviderError.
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
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from contracts import ModelInfo

from .base import RETRY_DELAYS_S, ChatMsg, ChatRequest, ChatResult, ProviderError, ResolvedConnection
from .discovery import normalize_base_url, valid_url
from .errors import call_with_retry, error, map_exception, next_streamed

IDLE_TIMEOUT_S = 90.0
NO_KEY = "no-key"
DEFAULT_TEMPERATURE = 0.3
_NO_TEMPERATURE = re.compile(r"^(?:gpt-5|o[134](?:$|-)|kimi|k3)")
# Reasoning families that take ``reasoning_effort`` on chat completions (FIX4 #7). ``gpt-5-chat`` does not.
_REASONING = re.compile(r"^(?:o[134](?:$|-)|gpt-5(?!.*-chat)|gpt-6)")
_TOKEN_PARAM = re.compile(r"max_(?:completion_)?tokens")
MIN_TOKENS = 1024


def convert_messages(system: str, messages: Sequence[ChatMsg]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m.images:
            content: Any = [{"type": "image_url", "image_url": {"url": f"data:{img.mime};base64,{img.data_b64}"}}
                            for img in m.images]
            content.append({"type": "text", "text": m.text or "(empty)"})
        else:
            content = m.text or "(empty)"  # empty content is a 400 on several endpoints (DeepTutor)
        out.append({"role": m.role, "content": content})
    return out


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

    def __repr__(self) -> str:
        return f"OpenAICompatChat({self.conn.id})"

    def _kwargs(self, req: ChatRequest) -> dict[str, Any]:
        kw: dict[str, Any] = {"model": req.model, "messages": convert_messages(req.system, req.messages),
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
        return kw

    def _learn(self, model: str, err: ProviderError, exc: BaseException | None, kw: dict[str, Any]) -> bool:
        """Adjust ``kw`` after a parameter rejection; True when a retry with the new ``kw`` makes sense."""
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
                if self._learn(req.model, err, last[0] if last else None, kw):
                    continue
                raise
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
        return ChatResult(text=str(content or ""), finish="length" if finish == "length" else "stop",
                          model=str(getattr(response, "model", "") or model), usage=usage)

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
                async for text in self._stream_once(kw, req.timeout_s):
                    yielded = True
                    yield text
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

    async def _stream_once(self, kw: dict[str, Any], quiet_s: float) -> AsyncIterator[str]:
        # Before the first content text a reasoning model may think silently up to the request's budget.
        quiet_until: float | None = asyncio.get_running_loop().time() + max(self._idle, quiet_s)
        chunks = await self._client.chat.completions.create(**kw)
        it = chunks.__aiter__()
        try:
            while True:
                try:
                    chunk = await next_streamed(it, idle_s=self._idle, quiet_until=quiet_until)
                except StopAsyncIteration:
                    return
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue  # the usage chunk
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

    async def aclose(self) -> None:
        await self._client.close()


__all__ = ["OpenAICompatChat", "convert_messages", "takes_temperature"]
