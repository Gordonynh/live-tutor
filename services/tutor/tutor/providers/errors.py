# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/error_mapping.py (_class_named, parse_retry_after_seconds,
# retry_after_seconds, status-first rules) and provider_core/base.py (_call_with_retry, transient
# markers), DeepTutor 1.6.15. One ProviderError with a code instead of a class tree; retries raise.
"""SDK exceptions and HTTP statuses → ``ProviderError`` (docs/V04-ARCH.md §2.7), and the retry loop
both chat clients share (§2.6).

``ProviderError.public`` only ever holds the Chinese sentences below: an upstream body or exception
text can echo the key, a header or the student's question, so it never reaches ``public``. ``detail``
carries the exception class, the status and the vendor's error type identifier, nothing else.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

from contracts import ProviderErrorCode

from .base import RETRY_DELAYS_S, ProviderError

log = logging.getLogger("tutor.providers")

T = TypeVar("T")

# What the page and the logs may show for each code (docs/V04-ARCH.md §2.7).
PUBLIC: dict[str, str] = {
    "auth": "密钥无效或已过期",
    "forbidden": "这个密钥没有用这个模型或这个地区的权限",
    "rate_limited": "请求太多，请稍后再试",
    "quota": "账户额度用完了",
    "timeout": "模型响应超时",
    "unreachable": "连不上这个地址",
    "invalid_url": "地址格式不对（要以 http:// 或 https:// 开头）",
    "not_found": "连接上没有这个模型",
    "bad_request": "请求被拒绝（参数不被接受）",
    "context_too_long": "题目材料太长",
    "server": "服务暂时不可用",
    "unsupported": "这个接口不提供这项功能",
    "refused": "模型拒绝回答",
    "invalid_response": "返回的内容格式不对",
    "not_configured": "还没接上大模型",
    "truncated": "模型的输出到了长度上限，被截断了",
}

# Anthropic error types (https://platform.claude.com/docs/en/api/errors) and the OpenAI error codes
# that matter here. Used for statusless failures: an SSE ``error`` event arrives on a 200 response.
_TYPE_CODES: dict[str, ProviderErrorCode] = {
    "authentication_error": "auth",
    "invalid_api_key": "auth",
    "permission_error": "forbidden",
    "not_found_error": "not_found",
    "model_not_found": "not_found",
    "rate_limit_error": "rate_limited",
    "rate_limit_exceeded": "rate_limited",
    "insufficient_quota": "quota",
    "billing_error": "quota",
    "overloaded_error": "server",
    "api_error": "server",
    "server_error": "server",
    "timeout_error": "timeout",
    "request_too_large": "context_too_long",
    "context_length_exceeded": "context_too_long",
    "invalid_request_error": "bad_request",
}

_QUOTA_MARKERS = ("insufficient_quota", "arrearage", "quota", "billing", "余额", "欠费")
_CONTEXT_MARKERS = ("context length", "context_length", "maximum context", "prompt is too long",
                    "too many tokens", "context window", "input is too long", "exceeds the context")
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{0,47}$")


def public(code: ProviderErrorCode) -> str:
    return PUBLIC.get(code, PUBLIC["server"])


def error(code: ProviderErrorCode, *, status: int | None = None, retry_after: float | None = None,
          detail: str = "", final: bool = False) -> ProviderError:
    return ProviderError(code, public(code), status=status, retry_after=retry_after, detail=detail, final=final)


def _class_named(exc: BaseException, *names: str) -> bool:
    """Match SDK exceptions without importing the SDK (DeepTutor ``_class_named``)."""
    expected = set(names)
    return any(cls.__name__ in expected for cls in type(exc).__mro__)


def parse_retry_after(value: object, *, now: datetime | None = None) -> float | None:
    """Numeric or HTTP-date ``Retry-After`` → seconds (DeepTutor ``parse_retry_after_seconds``)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            seconds = float(text)
        except ValueError:
            try:
                at = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                return None
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            current = now or datetime.now(timezone.utc)
            return max(0.0, (at - current).total_seconds())
    else:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _status(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    for value in (getattr(exc, "status_code", None), getattr(response, "status_code", None)):
        if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599:
            return value
    return None


def _retry_after(exc: BaseException) -> float | None:
    value = getattr(exc, "retry_after", None)
    if value is None:
        headers = getattr(getattr(exc, "response", None), "headers", None)
        get = getattr(headers, "get", None)
        if callable(get):
            value = get("retry-after")
    return parse_retry_after(value)


def _body(exc: BaseException) -> Any:
    body = getattr(exc, "body", None)
    if body is None:
        response = getattr(exc, "response", None)
        try:
            body = response.json() if response is not None else None
        except Exception:  # noqa: BLE001 - not JSON, or a streamed response that cannot be read
            body = None
    return body


def _error_type(body: Any) -> str | None:
    """The vendor's error identifier (``rate_limit_error``, ``insufficient_quota``…), if it looks like one."""
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        for key in ("type", "code"):
            value = err.get(key) if isinstance(err, dict) else None
            if isinstance(value, str) and _IDENT.match(value) and value != "error":
                return value
    return None


def _text(body: Any, exc: BaseException) -> str:
    """Lower-cased text used only for keyword classification, never stored or shown."""
    if isinstance(body, (dict, list)):
        try:
            return json.dumps(body, ensure_ascii=False).lower()
        except (TypeError, ValueError):
            pass
    if isinstance(body, str):
        return body.lower()
    return str(exc).lower()


def from_status(status: int | None, text: str = "", etype: str | None = None, *,
                retry_after: float | None = None, detail: str = "") -> ProviderError:
    """Classify an HTTP failure. ``text`` is the lower-cased body, used for keywords only."""
    text = (text or "").lower()
    code: ProviderErrorCode
    if status == 401:
        code = "auth"
    elif status == 403:
        code = "forbidden"
    elif status == 404:
        code = "not_found"
    elif status == 408:
        code = "timeout"
    elif status == 402:
        code = "quota"
    elif status == 413:
        code = "context_too_long"
    elif status == 429:
        code = "quota" if etype in ("insufficient_quota", "billing_error") or any(
            m in text for m in _QUOTA_MARKERS) else "rate_limited"
    elif status is not None and (status >= 500 or status == 529):
        code = "server"
    elif status in (400, 422) or (status is not None and 400 <= status < 500):
        code = "context_too_long" if any(m in text for m in _CONTEXT_MARKERS) else "bad_request"
    elif etype and etype in _TYPE_CODES:  # no status: an error event inside a 200 stream
        code = _TYPE_CODES[etype]
        if code == "bad_request" and any(m in text for m in _CONTEXT_MARKERS):
            code = "context_too_long"
    else:
        code = "server"
    return error(code, status=status, retry_after=retry_after, detail=detail)


def map_exception(exc: BaseException) -> ProviderError:
    """Any exception of an SDK call or an httpx request → ProviderError. Order follows DeepTutor's
    ``map_error``: timeouts, connection failures, then the HTTP status, then the error type."""
    if isinstance(exc, ProviderError):
        return exc
    name = type(exc).__name__
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or _class_named(
            exc, "APITimeoutError", "TimeoutException", "ReadTimeout", "ConnectTimeout"):
        return error("timeout", detail=name)
    if _class_named(exc, "APIConnectionError", "ConnectError", "RemoteProtocolError", "NetworkError",
                    "ReadError", "WriteError") or isinstance(exc, (ConnectionError, OSError)):
        return error("unreachable", detail=name)
    if _class_named(exc, "InvalidURL", "UnsupportedProtocol", "LocalProtocolError"):
        return error("invalid_url", detail=name)
    status = _status(exc)
    body = _body(exc)
    etype = _error_type(body)
    detail = f"{name} status={status} type={etype}"
    if status is not None and 200 <= status < 300:
        status = None  # the SDKs raise stream error events with the 200 response attached
    if status is None and etype is None and not _class_named(exc, "APIStatusError", "APIError"):
        if _class_named(exc, "APIResponseValidationError", "ValidationError", "JSONDecodeError") or isinstance(
                exc, (ValueError, KeyError, TypeError, AttributeError)):
            return error("invalid_response", detail=name)
    return from_status(status, _text(body, exc), etype, retry_after=_retry_after(exc), detail=detail)


async def call_with_retry(fn: Callable[[], Awaitable[T]], *, delays: Sequence[float] = RETRY_DELAYS_S,
                          max_wait_s: float = 10.0) -> T:
    """Run ``fn`` and retry transient failures (408 / 429 / 5xx / 529, timeouts, connection errors):
    wait 1, 2, 4 s, or the server's ``retry-after`` when it is at most ``max_wait_s`` (a longer
    ``retry-after`` ends the attempts: the caller falls back instead of hanging). 401, 403, 400…
    are raised at once. Every failure leaves as ProviderError."""
    attempt = 0
    while True:
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure is mapped
            err = map_exception(exc)
        if not err.transient or attempt >= len(delays):
            raise err
        if err.retry_after is not None and err.retry_after > max_wait_s:
            raise err
        wait = err.retry_after if err.retry_after is not None else delays[attempt]
        attempt += 1
        log.info("provider call failed (%s, status %s); retry %d/%d in %.1fs", err.code, err.status,
                 attempt, len(delays), wait)
        await asyncio.sleep(wait)


async def next_streamed(it: Any, *, idle_s: float, quiet_until: float | None) -> Any:
    """The next item of a provider stream. Until text starts (``quiet_until`` set, a loop time) the
    stream may stay quiet up to the request's own deadline: a reasoning model can think silently for
    minutes, with no ``ping`` from some Anthropic-compatible gateways. Once text flows (``quiet_until``
    None), ``idle_s`` between items. A timeout before the first text is final (``ProviderError.final``),
    never retried: every attempt would pay for the same long think again."""
    wait = idle_s if quiet_until is None else max(0.0, quiet_until - asyncio.get_running_loop().time())
    try:
        return await asyncio.wait_for(it.__anext__(), timeout=wait)
    except (StopAsyncIteration, asyncio.CancelledError):
        raise
    except asyncio.TimeoutError:
        if quiet_until is None:
            raise error("timeout", detail=f"stream idle > {idle_s:.0f}s") from None
        raise error("timeout", detail="no text before the request deadline", final=True) from None
    except Exception as exc:  # noqa: BLE001 - only the SDK's own read timeout is changed
        if quiet_until is not None:
            err = map_exception(exc)
            if err.code == "timeout":
                raise error("timeout", status=err.status, detail=err.detail, final=True) from None
        raise


__all__ = ["PUBLIC", "call_with_retry", "error", "from_status", "map_exception", "next_streamed", "parse_retry_after",
           "public"]
