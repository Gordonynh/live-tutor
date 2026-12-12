"""Streaming server speech recognition (v0.7, docs/V05-ARCH.md §6.7; contracts docs/handoff/V07-contracts.md §6).

    port = stream_for(stt)                       # the whole-utterance engine of the settings → its streaming twin
    stream = await port.open(16000, "zh", hotwords=hot)
    await stream.feed(pcm)                       # PCM16LE mono 16 kHz, any even number of bytes
    async for text in stream.partials(): ...     # the whole guess so far, each time it changes
    res = await stream.close()                   # SttResult(text, dur = ms fed)
    await stream.abort()                         # idempotent

Implementations (``contracts.ports.StreamSttPort``):

* ``OpenAIRealtimeStt`` (main): the OpenAI-compatible realtime **transcription** session over WebSocket,
  ``wss://<host>/v1/realtime?intent=transcription``. Client events: ``session.update`` with
  ``session{type: "transcription", audio.input{format{type: "audio/pcm", rate}, transcription{model, language,
  prompt}, turn_detection}}``, then ``input_audio_buffer.append{audio: base64}`` and, at the end,
  ``input_audio_buffer.commit``. Server events read: ``session.created`` / ``session.updated``,
  ``input_audio_buffer.speech_stopped``, ``input_audio_buffer.committed{item_id}``,
  ``conversation.item.input_audio_transcription.delta{item_id, delta}`` / ``.completed{item_id, transcript}`` /
  ``.failed{item_id, error}`` and ``error{error{type, code, message}}``. Written from the public realtime
  reference as remembered (the reference pages could not be fetched from this machine on 2026-12-11), **not
  verified against a real service** [未验证]; ``tutor.testing.provider_mock`` serves the same wire format.
  ``audio/pcm`` is 24 kHz in that reference, so the 16 kHz uplink is resampled (linear, stateful across frames);
  a compatible server that takes 16 kHz is configured with ``input_rate=16000`` (no resampling).
  With ``turn_detection`` = server VAD (default) the service commits at the student's pauses, so a long
  question gets partial text while it is still being spoken; the final ``commit`` takes the rest.
* ``DashScopeStt.open`` (optional, ``tutor.tts.vendor_dashscope``): Paraformer / Fun-ASR realtime, PCM pushed
  as it comes; ``tutor.testing.mock_dashscope`` is its wire-format mock.
* ``SherpaOnnxStt`` (stub): a local streaming zipformer would go here (sherpa-onnx, Apache-2.0, model from
  ModelScope / hf-mirror into ``data/models/``); ``open`` refuses until it is built. No new Python dependency.

Rules: the audio only lives in memory on its way to the service; transcripts and audio never reach a log
(lengths and ids only); failures raise ``tutor.providers.ProviderError`` from ``open`` / ``feed`` / ``close``,
never from ``partials``.
"""

from __future__ import annotations

import array
import asyncio
import base64
import contextlib
import importlib.util
import json
import logging
import sys
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import aiohttp

from contracts.ports import SttResult, StreamSttPort

from ..providers.base import ProviderError, ResolvedConnection
from ..tts.speech_http import speech_error
from .stt import OpenAICompatStt, hotword_prompt

log = logging.getLogger("tutor.voice")

OPEN_TIMEOUT_S = 8.0  # handshake + session.updated
CLOSE_TIMEOUT_S = 15.0  # commit → every item completed (the session bounds close() with the same)
REALTIME_RATE = 24_000  # audio/pcm of the realtime reference
SERVER_VAD: dict[str, Any] = {"type": "server_vad", "threshold": 0.5, "prefix_padding_ms": 300,
                              "silence_duration_ms": 500}
EMPTY_COMMIT = "input_audio_buffer_commit_empty"
_ERROR_CODES = {"invalid_api_key": "auth", "authentication_error": "auth", "permission_denied": "forbidden",
                "model_not_found": "not_found", "rate_limit_exceeded": "rate_limited",
                "insufficient_quota": "quota", "invalid_request_error": "bad_request", "server_error": "server"}


# ---------------------------------------------------------------- PCM


class LinearResampler:
    """PCM16LE mono from ``src`` Hz to ``dst`` Hz by linear interpolation, continuous across ``push`` calls
    (the position and the last sample carry over). Good enough for a recogniser; equal rates pass through."""

    def __init__(self, src: int, dst: int) -> None:
        self.src, self.dst = src, dst
        self.step = src / dst
        self.pos = 0.0  # position of the next output sample, in input samples from ``prev`` (or the chunk start)
        self.prev: int | None = None

    def push(self, pcm: bytes) -> bytes:
        if self.src == self.dst:
            return bytes(pcm)
        x = array.array("h")
        x.frombytes(bytes(pcm[: len(pcm) - len(pcm) % 2]))
        if sys.byteorder == "big":
            x.byteswap()
        if not x:
            return b""
        buf = x if self.prev is None else array.array("h", [self.prev]) + x
        n = len(buf)
        out = array.array("h")
        pos, step = self.pos, self.step
        while pos < n - 1:
            i = int(pos)
            f = pos - i
            v = buf[i] + (buf[i + 1] - buf[i]) * f
            out.append(max(-32768, min(32767, round(v))))
            pos += step
        self.pos = pos - (n - 1)
        self.prev = buf[-1]
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes()


def pcm_ms(nbytes: int, rate: int = 16_000) -> int:
    return nbytes * 1000 // (rate * 2)


# ---------------------------------------------------------------- OpenAI-compatible realtime transcription


def realtime_url(base_url: str) -> str:
    """``https://api.openai.com/v1`` → ``wss://api.openai.com/v1/realtime?intent=transcription`` (a pasted
    ``…/realtime`` URL keeps its path and query; ``intent`` is added when missing)."""
    p = urlsplit((base_url or "").strip())
    if not p.netloc:
        raise speech_error("invalid_url", public="没有填写地址")
    scheme = {"http": "ws", "ws": "ws"}.get(p.scheme, "wss")
    path = p.path.rstrip("/")
    if not path.endswith("/realtime"):
        path = f"{path}/realtime"
    query = dict(parse_qsl(p.query))
    query.setdefault("intent", "transcription")
    return p._replace(scheme=scheme, path=path, query=urlencode(query)).geturl()


def _event_error(err: Any) -> ProviderError:
    err = err if isinstance(err, dict) else {}
    code = str(err.get("code") or "")
    etype = str(err.get("type") or "")
    mapped = _ERROR_CODES.get(code) or _ERROR_CODES.get(etype) or "server"
    return speech_error(mapped, detail=f"realtime {code or etype}"[:60])


def _ws_failure(exc: BaseException) -> ProviderError:
    if isinstance(exc, aiohttp.WSServerHandshakeError):
        status = exc.status
        code = {401: "auth", 403: "forbidden", 404: "not_found", 429: "rate_limited"}.get(status, "server")
        return speech_error(code, status=status, detail=f"handshake {status}")
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return speech_error("timeout", detail="websocket")
    return speech_error("unreachable", detail=type(exc).__name__)


class _Partials:
    """The ``partials()`` side of a stream: a queue of whole-text guesses, ended by ``None``."""

    def __init__(self) -> None:
        self._q: asyncio.Queue[str | None] = asyncio.Queue()
        self._last = ""
        self._ended = False

    def put(self, text: str) -> None:
        if self._ended or text == self._last:
            return
        self._last = text
        self._q.put_nowait(text)

    def end(self) -> None:
        if not self._ended:
            self._ended = True
            self._q.put_nowait(None)

    async def iterate(self) -> AsyncIterator[str]:
        while True:
            item = await self._q.get()
            if item is None:
                self._q.put_nowait(None)  # a second reader also ends
                return
            yield item


class RealtimeStream:
    """One utterance on an OpenAI-compatible realtime transcription session (``SttStream``)."""

    def __init__(self, http: aiohttp.ClientSession, ws: aiohttp.ClientWebSocketResponse, *, input_rate: int,
                 language: str | None, close_timeout_s: float = CLOSE_TIMEOUT_S) -> None:
        self._http, self._ws = http, ws
        self._resample = LinearResampler(16_000, input_rate)
        self._language = language
        self._close_timeout_s = close_timeout_s
        self._fed = 0  # bytes of 16 kHz PCM fed
        self._order: list[str] = []  # item ids in commit order
        self._text: dict[str, str] = {}
        self._done: set[str] = set()
        self._vad_stop = False  # the next committed item is the service's own (server VAD), not our commit
        self._commit_sent = False
        self._acked = False  # our final commit was answered (committed, or commit_empty)
        self._error: ProviderError | None = None
        self._finished = asyncio.Event()
        self._partials = _Partials()
        self._closed = False
        self._reader = asyncio.create_task(self._read())

    # -- SttStream

    async def feed(self, pcm: bytes) -> None:
        if self._error is not None:
            raise self._error
        if self._closed:
            raise speech_error("bad_request", detail="feed after close")
        if not pcm:
            return
        out = self._resample.push(pcm)
        self._fed += len(pcm)
        if not out:
            return
        try:
            await self._ws.send_str(json.dumps({"type": "input_audio_buffer.append",
                                                "audio": base64.b64encode(out).decode("ascii")}))
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as exc:
            self._fail(_ws_failure(exc))
            raise self._error from None  # type: ignore[misc]

    def partials(self) -> AsyncIterator[str]:
        return self._partials.iterate()

    async def close(self) -> SttResult:
        if self._error is not None:
            raise self._error
        if self._closed:
            raise speech_error("bad_request", detail="closed twice")
        self._closed = True
        try:
            if self._fed == 0:
                return SttResult(text="", dur=0, language=self._language)
            self._commit_sent = True
            try:
                await self._ws.send_str(json.dumps({"type": "input_audio_buffer.commit"}))
            except (aiohttp.ClientError, ConnectionError, RuntimeError) as exc:
                self._fail(_ws_failure(exc))
            try:
                async with asyncio.timeout(self._close_timeout_s):
                    await self._finished.wait()
            except TimeoutError:
                self._fail(speech_error("timeout", detail="no completed event"))
            if self._error is not None:
                raise self._error
            text = "".join(self._text.get(i, "") for i in self._order).strip()
            return SttResult(text=text, dur=pcm_ms(self._fed), language=self._language)
        finally:
            await self._shutdown()

    async def abort(self) -> None:
        self._closed = True
        await self._shutdown()

    # -- events

    async def _read(self) -> None:
        try:
            async for msg in self._ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                    continue
                try:
                    ev = json.loads(msg.data)
                except ValueError:
                    self._fail(speech_error("invalid_response", detail="not json"))
                    return
                if isinstance(ev, dict):
                    self._event(ev)
                if self._finished.is_set():
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a dropped connection is a failure of this stream
            self._fail(_ws_failure(exc))
            return
        if not self._finished.is_set():
            self._fail(speech_error("unreachable", detail="realtime socket closed"))

    def _event(self, ev: dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind == "input_audio_buffer.speech_stopped":
            self._vad_stop = True
        elif kind == "input_audio_buffer.committed":
            item = str(ev.get("item_id") or "")
            self._see(item)
            if self._commit_sent and not self._vad_stop:
                self._acked = True
            self._vad_stop = False
        elif kind == "conversation.item.input_audio_transcription.delta":
            item = str(ev.get("item_id") or "")
            self._see(item)
            if item not in self._done:
                self._text[item] = self._text.get(item, "") + str(ev.get("delta") or "")
                self._partials.put(self._whole())
        elif kind == "conversation.item.input_audio_transcription.completed":
            item = str(ev.get("item_id") or "")
            self._see(item)
            self._text[item] = str(ev.get("transcript") or "")
            self._done.add(item)
            self._partials.put(self._whole())
        elif kind == "conversation.item.input_audio_transcription.failed":
            self._fail(_event_error(ev.get("error")))
        elif kind == "error":
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            if self._commit_sent and err.get("code") == EMPTY_COMMIT:
                self._acked = True  # the service had already committed everything (server VAD)
            else:
                self._fail(_event_error(err))
                return
        self._check_finished()

    def _see(self, item: str) -> None:
        if item and item not in self._order:
            self._order.append(item)

    def _whole(self) -> str:
        return "".join(self._text.get(i, "") for i in self._order).strip()

    def _check_finished(self) -> None:
        if self._acked and all(i in self._done for i in self._order):
            self._finished.set()
            self._partials.end()

    def _fail(self, err: ProviderError) -> None:
        if self._error is None:
            self._error = err
            log.info("realtime stt failed (%s)", err.code)
        self._finished.set()
        self._partials.end()

    async def _shutdown(self) -> None:
        self._partials.end()
        reader, self._reader = self._reader, None  # type: ignore[assignment]
        if reader is not None and reader is not asyncio.current_task():
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        with contextlib.suppress(Exception):
            await self._ws.close()
        with contextlib.suppress(Exception):
            await self._http.close()


class OpenAIRealtimeStt:
    """``StreamSttPort`` over an OpenAI-compatible connection (the same connection and model as the
    whole-utterance ``OpenAICompatStt``). ``turn_detection``: ``SERVER_VAD`` (default) or None (one item per
    utterance, text only after the final commit)."""

    def __init__(self, conn: ResolvedConnection, model: str, *, language: str | None = "zh",
                 input_rate: int = REALTIME_RATE, turn_detection: dict[str, Any] | None = SERVER_VAD,
                 open_timeout_s: float = OPEN_TIMEOUT_S, close_timeout_s: float = CLOSE_TIMEOUT_S) -> None:
        self.conn, self.model, self.language = conn, model, language
        self.input_rate = input_rate
        self.turn_detection = dict(turn_detection) if turn_detection else None
        self.open_timeout_s, self.close_timeout_s = open_timeout_s, close_timeout_s
        self.name = f"{conn.id}:{model}+realtime"

    def session_update(self, language: str | None, hotwords: Sequence[str] | None) -> dict[str, Any]:
        transcription: dict[str, Any] = {"model": self.model}
        if language:
            transcription["language"] = language
        prompt = hotword_prompt(hotwords or ())
        if prompt:
            transcription["prompt"] = prompt
        return {"type": "session.update", "session": {
            "type": "transcription",
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": self.input_rate},
                                "transcription": transcription,
                                "turn_detection": self.turn_detection}}}}

    async def open(self, rate: int = 16_000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> RealtimeStream:
        if rate != 16_000:
            raise speech_error("bad_request", detail=f"rate {rate}")
        lang = language if language is not None else self.language
        url = realtime_url(self.conn.base_url)
        headers = {**(self.conn.headers or {}), "Authorization": f"Bearer {self.conn.api_key}"}
        http = aiohttp.ClientSession()
        ws: aiohttp.ClientWebSocketResponse | None = None
        try:
            async with asyncio.timeout(self.open_timeout_s):
                ws = await http.ws_connect(url, headers=headers, heartbeat=30)
                await ws.send_str(json.dumps(self.session_update(lang, hotwords), ensure_ascii=False))
                while True:
                    msg = await ws.receive()
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        raise speech_error("invalid_response", detail="closed before session.updated")
                    ev = json.loads(msg.data)
                    kind = ev.get("type") if isinstance(ev, dict) else None
                    if kind == "error":
                        raise _event_error(ev.get("error"))
                    if kind in ("session.updated", "transcription_session.updated"):
                        break
        except ProviderError:
            await _quietly_close(ws, http)
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ConnectionError) as exc:
            await _quietly_close(ws, http)
            raise _ws_failure(exc) from None
        except (ValueError, TypeError):
            await _quietly_close(ws, http)
            raise speech_error("invalid_response", detail="bad event") from None
        except BaseException:
            await _quietly_close(ws, http)
            raise
        log.debug("realtime stt %s: open", self.name)
        return RealtimeStream(http, ws, input_rate=self.input_rate, language=lang,
                              close_timeout_s=self.close_timeout_s)


async def _quietly_close(ws: aiohttp.ClientWebSocketResponse | None, http: aiohttp.ClientSession) -> None:
    if ws is not None:
        with contextlib.suppress(Exception):
            await ws.close()
    with contextlib.suppress(Exception):
        await http.close()


# ---------------------------------------------------------------- sherpa-onnx (stub)


class SherpaOnnxStt:
    """Local streaming recognition (sherpa-onnx streaming zipformer, Apache-2.0): no key, no audio leaves the
    machine. **Stub**: ``open`` refuses with ``ProviderError`` (``unsupported``) until the recogniser is built;
    nothing is imported or downloaded here. ``model_dir`` defaults to ``data/models/sherpa-onnx-zh``."""

    def __init__(self, model_dir: str | Path | None = None) -> None:
        self.model_dir = Path(model_dir) if model_dir else Path("data/models/sherpa-onnx-zh")
        self.name = "sherpa-onnx:local"

    def available(self) -> bool:
        return importlib.util.find_spec("sherpa_onnx") is not None and self.model_dir.is_dir()

    async def open(self, rate: int = 16_000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> Any:
        if importlib.util.find_spec("sherpa_onnx") is None:
            raise speech_error("unsupported", public="本机没有安装 sherpa-onnx", detail="sherpa_onnx missing")
        if not self.model_dir.is_dir():
            raise speech_error("not_configured", public="本机没有 sherpa-onnx 的中文流式模型", detail="no model dir")
        raise speech_error("unsupported", public="本机流式识别还没有接上", detail="sherpa-onnx stub")


# ---------------------------------------------------------------- lookup


def stream_for(engine: object | None) -> StreamSttPort | None:
    """The streaming recogniser that goes with the whole-utterance engine of the settings: the engine itself
    when it streams (``DashScopeStt``), the realtime session of the same connection and model for
    ``OpenAICompatStt``, else None (the page keeps the whole-utterance path)."""
    if engine is None:
        return None
    if isinstance(engine, StreamSttPort):
        return engine
    if isinstance(engine, OpenAICompatStt):
        return OpenAIRealtimeStt(engine.conn, engine.model, language=engine.language)
    return None


__all__ = ["CLOSE_TIMEOUT_S", "LinearResampler", "OPEN_TIMEOUT_S", "OpenAIRealtimeStt", "REALTIME_RATE",
           "RealtimeStream", "SERVER_VAD", "SherpaOnnxStt", "pcm_ms", "realtime_url", "stream_for"]
