# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/base.py (join_audio_path, normalize_stt_content_type, the
# "never echo an upstream body" rule of VoiceProviderError) and deeptutor/services/llm/
# provider_core/base.py (transient-failure retry), DeepTutor 1.6.15. Errors are ProviderError with
# Chinese public text; retry delays are shorter than the chat ones because speech is on the live path.
"""HTTP plumbing shared by the speech adapters (TTS in ``tutor.tts``, STT in ``tutor.voice.stt``).

Every failure becomes ``tutor.providers.ProviderError``. Its ``public`` text is written here, never
taken from the upstream response (a body can echo the key or the student's words); ``detail`` holds
the status and the provider's error code only. Nothing in this module logs audio or text.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence

import httpx

from contracts.ports import TtsResult

from ..providers.base import RETRYABLE_STATUS, ProviderError, ResolvedConnection
from .base import TtsError, TtsUnavailable

log = logging.getLogger("tutor.tts")

# Speech sits on the live path (a student waiting for a transcript), so the waits are short:
# three retries within about two seconds. Tests set an adapter's ``retry_delays`` to zeros.
SPEECH_RETRY_DELAYS_S: tuple[float, ...] = (0.25, 0.5, 1.0)
MAX_RETRY_AFTER_S = 2.0

PUBLIC: dict[str, str] = {
    "auth": "密钥无效或已过期",
    "forbidden": "这个密钥没有用这个模型或这个地区的权限",
    "not_found": "连接上没有这个模型或这个语音接口",
    "rate_limited": "请求太多，请稍后再试",
    "quota": "额度用完了",
    "timeout": "语音服务响应超时",
    "unreachable": "连不上这个地址",
    "bad_request": "请求被拒绝（参数不被接受）",
    "server": "语音服务暂时不可用",
    "unsupported": "这个连接或模型不支持这项语音功能",
    "invalid_response": "语音服务返回的内容格式不对",
    "invalid_url": "地址不对",
    "not_configured": "未配置语音模型",
}


def speech_error(code: str, *, status: int | None = None, detail: str = "", public: str | None = None,
                 retry_after: float | None = None) -> ProviderError:
    return ProviderError(code, public or PUBLIC.get(code, "语音服务出错"), status=status,  # type: ignore[arg-type]
                         retry_after=retry_after, detail=detail)


def join_audio_path(base_url: str, suffix: str) -> str:
    """Append a speech path to a base URL. A full ``…/audio/…`` endpoint pasted by the user is used
    as it is, query string preserved (DeepTutor ``join_audio_path``)."""
    base = (base_url or "").strip()
    if not base:
        raise speech_error("invalid_url", public="没有填写地址")
    head, sep, query = base.partition("?")
    if "/audio/" in head or head.rstrip("/").endswith("/" + suffix.strip("/")):
        return base
    joined = f"{head.rstrip('/')}/{suffix.lstrip('/')}"
    return f"{joined}?{query}" if sep else joined


def content_type_only(content_type: str | None) -> str:
    """``audio/webm;codecs=opus`` → ``audio/webm`` (transcription endpoints reject the parameter)."""
    media = (content_type or "").split(";", 1)[0].strip()
    return media or "application/octet-stream"


def auth_headers(conn: ResolvedConnection) -> dict[str, str]:
    """``Authorization: Bearer`` plus the connection's extra headers (gateways)."""
    headers = dict(conn.headers or {})
    if conn.api_key:
        headers["Authorization"] = f"Bearer {conn.api_key}"
    return headers


def _provider_code(resp: httpx.Response) -> str:
    """The provider's own error code (``invalid_api_key``, ``Arrearage`` …), for ``detail`` only."""
    try:
        data = resp.json()
    except (ValueError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, dict):
        return str(err.get("code") or err.get("type") or "")[:60]
    return str(data.get("code") or "")[:60]


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:
        return None


def status_error(resp: httpx.Response) -> ProviderError:
    """A non-2xx response as a ProviderError (body never copied into the message)."""
    status = resp.status_code
    pcode = _provider_code(resp)
    detail = f"HTTP {status}" + (f" {pcode}" if pcode else "")
    low = pcode.lower()
    if status == 401:
        code = "auth"
    elif status == 403:
        code = "forbidden"
    elif status == 404:
        code = "not_found"
    elif status == 429:
        code = "quota" if ("insufficient_quota" in low or "arrearage" in low) else "rate_limited"
    elif status in (408, 504):
        code = "timeout"
    elif status in (400, 405, 409, 413, 415, 422):
        code = "bad_request"
    else:
        code = "server"
    return speech_error(code, status=status, detail=detail, retry_after=_retry_after(resp))


def transport_error(exc: BaseException) -> ProviderError:
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return speech_error("timeout", detail=type(exc).__name__)
    if isinstance(exc, httpx.UnsupportedProtocol | httpx.InvalidURL):
        return speech_error("invalid_url", detail=type(exc).__name__)
    return speech_error("unreachable", detail=type(exc).__name__)


async def send_with_retry(do: Callable[[], Awaitable[httpx.Response]], *,
                          delays: Sequence[float] = SPEECH_RETRY_DELAYS_S) -> httpx.Response:
    """Call ``do`` until it gives a 2xx response; retry 408 / 429 / 5xx / 529, timeouts and
    connection errors after each of ``delays``; raise ProviderError otherwise."""
    attempt = 0
    while True:
        try:
            resp = await do()
        except httpx.HTTPError as exc:
            err = transport_error(exc)
            if attempt < len(delays) and err.code in ("timeout", "unreachable"):
                await asyncio.sleep(delays[attempt])
                attempt += 1
                continue
            raise err from None
        if resp.status_code < 400:
            return resp
        err = status_error(resp)
        if attempt < len(delays) and resp.status_code in RETRYABLE_STATUS and err.code != "quota":
            wait = delays[attempt]
            if err.retry_after is not None and err.retry_after <= MAX_RETRY_AFTER_S:
                wait = max(wait, err.retry_after)
            log.debug("speech request failed (%s), retry %d", err.detail, attempt + 1)
            await asyncio.sleep(wait)
            attempt += 1
            continue
        raise err


class SpeechTtsError(ProviderError, TtsUnavailable):
    """A transient synthesis failure: a ProviderError the prep pipeline retries (TtsUnavailable)."""


class SpeechTtsFatal(ProviderError, TtsError):
    """A synthesis failure that retrying will not fix (bad key, unknown model)."""


def as_tts_error(err: ProviderError) -> ProviderError:
    """The same ProviderError, also typed as ``TtsUnavailable`` (transient) or ``TtsError``, so
    ``FallbackTts`` and ``prep.pipeline.voice`` treat it like any other engine failure."""
    cls = SpeechTtsError if err.transient else SpeechTtsFatal
    out = cls(err.code, err.public, status=err.status, retry_after=err.retry_after, detail=err.detail)
    return out


async def tts_call(fn: Callable[[], Awaitable[TtsResult]], timeout_s: float) -> TtsResult:
    """Run one synthesis under a deadline; every failure comes out typed for TTS callers."""
    try:
        async with asyncio.timeout(timeout_s):
            return await fn()
    except TimeoutError:
        raise as_tts_error(speech_error("timeout", detail="deadline")) from None
    except (SpeechTtsError, SpeechTtsFatal):
        raise
    except ProviderError as err:
        raise as_tts_error(err) from None
