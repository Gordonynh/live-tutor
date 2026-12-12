# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/dashscope.py (DashScopeSTTAdapter: WebSocket URL,
# run-task / finish-task, task-started check, 12800-byte audio frames, sentence parsing), DeepTutor
# 1.6.15. Added CosyVoice synthesis over the same WebSocket with word timestamps; recognition keeps
# the latest result per sentence (partial results are not concatenated) and can return words; no
# ffmpeg (the page sends 16 kHz mono WAV); failures are ProviderError.
"""Alibaba Cloud Bailian (百炼 / DashScope) native speech over WebSocket.

* CosyVoice synthesis with word timestamps. References (checked 2026-12-10):
  https://help.aliyun.com/zh/model-studio/cosyvoice-client-events — ``run-task`` →
  ``continue-task {input.text}`` → ``finish-task``; ``word_timestamp_enabled`` goes in
  ``payload.parameters`` (streaming output only); audio arrives as binary frames.
  https://help.aliyun.com/zh/model-studio/cosyvoice-server-events — ``result-generated`` carries
  ``payload.output.sentence.words[] {text, begin_time, end_time}`` in ms.
  Whether word times are relative to the whole clip or to each sentence is not stated; a sentence
  whose first word starts before the previous one ends is shifted [未验证 with a real key].
* Paraformer / Fun-ASR realtime recognition (DeepTutor's adapter): 16 kHz mono WAV in binary frames;
  ``sentence.words`` (``begin_time`` / ``end_time`` ms) when word timestamps are asked for [未验证].
* v0.7 streaming (docs/V05-ARCH.md §6.7, WP7-F): ``DashScopeStt.open`` is also a ``StreamSttPort``. The same
  ``run-task`` with ``format: "pcm"``, then the page's PCM pushed as it arrives (gathered to 100 ms,
  ``_STREAM_CHUNK``), ``finish-task`` on close. ``result-generated`` events carry the sentence being heard
  (``sentence_end`` false: still changing; true: settled); the partial text is every sentence so far, in
  ``begin_time`` order. ``tutor.testing.mock_dashscope`` replays this wire format. Hotwords are not sent (the
  service takes a ``vocabulary_id`` made beforehand through another API) [未验证 with a real key].
* v0.8 streaming synthesis (docs/V05-ARCH.md §6.7, WP8-A): ``DashScopeTts.stream`` is a ``StreamTtsPort``. The same
  ``run-task`` with ``format: "pcm"`` and ``sample_rate: 24000`` (a rate CosyVoice offers), ``continue-task`` with the
  sentence, ``finish-task``; every binary frame is yielded as it arrives (PCM16LE mono, the odd byte carried), and the
  words of each ``result-generated`` event that were not yielded before come as a chunk of their own. A later result
  of the same sentence repeats and extends the earlier words: only the new tail is yielded. Sentence-relative times
  (a new sentence starting before the last word ended) are shifted as in ``synthesize``.
  ``tutor.testing.mock_dashscope`` replays this wire format [未验证 with a real key].

Endpoint: ``wss://<host>/api-ws/v1/inference`` derived from the connection's host (the
compatible-mode base of the 百炼 preset works); ``Authorization: Bearer <key>``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import base64
import math
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import httpx

from contracts.ports import SttResult, TtsChunk, TtsResult, TtsWord
from contracts.session import STREAM_RATE

from ..providers.base import ProviderError, ResolvedConnection
from .base import PcmTo24k, TtsError, typed_stream
from .openai_compat import tts_name
from .speech_http import auth_headers as http_auth_headers
from .speech_http import send_with_retry, speech_error, transport_error, tts_call
from .wav import audio_ms, wav_info

log = logging.getLogger("tutor.voice")

_FRAME = 12800
_STREAM_CHUNK = 3200  # 100 ms of 16 kHz PCM16, the frame size the service recommends
_FAIL_CODES = {"InvalidApiKey": "auth", "AccessDenied": "forbidden", "Throttling": "rate_limited",
               "Arrearage": "quota", "InvalidParameter": "bad_request", "ModelNotFound": "not_found"}


def _is_dashscope(conn: ResolvedConnection) -> bool:
    host = (urlsplit(conn.base_url).hostname or "").lower()
    return conn.preset == "dashscope" or host.endswith("aliyuncs.com")


# Qwen-Audio TTS (qwen-audio-3.1-tts-plus / -flash / -next) speaks the CosyVoice WebSocket protocol.
_QWEN_AUDIO_TTS = re.compile(r"^qwen-audio-[\d.]+-tts")
# Realtime recognisers on the WebSocket: Paraformer / Fun-ASR realtime, Qwen-Audio ASR "-streaming".
_WS_ASR = re.compile(r"^(paraformer-realtime|fun-asr-realtime|qwen-audio-[\d.]+-asr[\w.-]*-streaming)")
# Short-clip recognisers on the HTTP multimodal-generation endpoint (not -filetrans / -message / -streaming).
_HTTP_ASR = re.compile(r"^(qwen-audio-[\d.]+-asr-flash|fun-asr-flash)(-\d{4}-\d{2}-\d{2})?$")


def is_dashscope_tts(conn: ResolvedConnection, model: str) -> bool:
    m = model.lower()
    return _is_dashscope(conn) and (m.startswith("cosyvoice-") or bool(_QWEN_AUDIO_TTS.match(m)))


def is_dashscope_asr(conn: ResolvedConnection, model: str) -> bool:
    return _is_dashscope(conn) and bool(_WS_ASR.match(model.lower()))


def is_dashscope_http_asr(conn: ResolvedConnection, model: str) -> bool:
    return _is_dashscope(conn) and bool(_HTTP_ASR.match(model.lower()))


def http_asr_url(base_url: str) -> str:
    """``https://dashscope.aliyuncs.com/compatible-mode/v1`` →
    ``https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation``."""
    p = urlsplit((base_url or "").strip())
    if not p.netloc:
        raise speech_error("invalid_url", public="没有填写地址")
    scheme = "http" if p.scheme == "http" else "https"
    return f"{scheme}://{p.netloc}/api/v1/services/aigc/multimodal-generation/generation"


def ws_url(base_url: str) -> str:
    """``https://dashscope.aliyuncs.com/compatible-mode/v1`` → ``wss://dashscope.aliyuncs.com/api-ws/v1/inference``."""
    p = urlsplit((base_url or "").strip())
    if not p.netloc:
        raise speech_error("invalid_url", public="没有填写地址")
    if p.scheme in ("ws", "wss"):
        return base_url
    scheme = "ws" if p.scheme == "http" else "wss"
    if "/api-ws/" in p.path:
        return p._replace(scheme=scheme).geturl()
    return f"{scheme}://{p.netloc}/api-ws/v1/inference"


def _task_failed(header: dict[str, Any]) -> ProviderError:
    code = str(header.get("error_code") or "")
    return speech_error(_FAIL_CODES.get(code, "server"), detail=f"dashscope {code}"[:60])


def _ws_error(exc: BaseException) -> ProviderError:
    if isinstance(exc, aiohttp.WSServerHandshakeError):
        status = exc.status
        code = {401: "auth", 403: "forbidden", 404: "not_found", 429: "rate_limited"}.get(status, "server")
        return speech_error(code, status=status, detail=f"handshake {status}")
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return speech_error("timeout", detail="websocket")
    return speech_error("unreachable", detail=type(exc).__name__)


def _header(action: str, task_id: str) -> dict[str, str]:
    return {"action": action, "task_id": task_id, "streaming": "duplex"}


async def _expect_started(ws: aiohttp.ClientWebSocketResponse, task_id: str) -> None:
    msg = await ws.receive()
    if msg.type != aiohttp.WSMsgType.TEXT:
        raise speech_error("invalid_response", detail="closed before task-started")
    header = (json.loads(msg.data) or {}).get("header") or {}
    if header.get("event") == "task-failed":
        raise _task_failed(header)
    if header.get("event") != "task-started" or header.get("task_id") != task_id:
        raise speech_error("invalid_response", detail="unexpected start event")


def _sentence_words(sentence: dict[str, Any]) -> list[TtsWord]:
    rows = sentence.get("words")
    out: list[TtsWord] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "") + str(row.get("punctuation") or "")
        try:
            t0, t1 = int(row["begin_time"]), int(row["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        if text.strip() and 0 <= t0:
            out.append(TtsWord(text=text.strip(), t0=t0, t1=max(t0, t1)))
    return out


def _monotonic(words: list[TtsWord], limit: int | None) -> list[TtsWord]:
    for i in range(1, len(words)):
        words[i].t0 = max(words[i].t0, words[i - 1].t0)
        words[i - 1].t1 = min(words[i - 1].t1, words[i].t0)
    if limit:
        words = [TtsWord(text=w.text, t0=min(w.t0, limit), t1=min(max(w.t1, w.t0), limit)) for w in words]
    return words


class DashScopeTts:
    """CosyVoice: MP3 plus the words of ``result-generated`` (``timing="engine"``)."""

    def __init__(self, conn: ResolvedConnection, model: str, voice: str | None, *, speed: float | None = None,
                 timeout_s: float = 60.0) -> None:
        if not voice:
            raise speech_error("bad_request", public="百炼 CosyVoice 要先选一个音色")
        if speed is not None and (not math.isfinite(speed) or not 0.5 <= speed <= 2):
            raise speech_error("bad_request", public="百炼语音的语速要在 0.5 到 2 之间")
        self.conn, self.model, self.voice, self.speed = conn, model, voice, speed
        self.timeout_s = timeout_s
        self.name = tts_name(conn.id, model, voice, speed)

    async def synthesize(self, say: str) -> TtsResult:
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        return await tts_call(lambda: self._synthesize(say), self.timeout_s)

    async def _synthesize(self, say: str) -> TtsResult:
        task_id = uuid.uuid4().hex
        params: dict[str, Any] = {"text_type": "PlainText", "voice": self.voice, "format": "mp3",
                                  "sample_rate": 22050, "word_timestamp_enabled": True}
        if self.speed is not None:
            params["rate"] = self.speed
        run = {"header": _header("run-task", task_id),
               "payload": {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
                           "model": self.model, "parameters": params, "input": {}}}
        audio = bytearray()
        sentences: dict[int, list[TtsWord]] = {}
        headers = {**(self.conn.headers or {}), "Authorization": f"Bearer {self.conn.api_key}"}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout_s)) as session:
                async with session.ws_connect(ws_url(self.conn.base_url), headers=headers, heartbeat=30) as ws:
                    await ws.send_str(json.dumps(run, ensure_ascii=False))
                    await _expect_started(ws, task_id)
                    await ws.send_str(json.dumps({"header": _header("continue-task", task_id),
                                                  "payload": {"input": {"text": say}}}, ensure_ascii=False))
                    await ws.send_str(json.dumps({"header": _header("finish-task", task_id), "payload": {"input": {}}}))
                    while True:
                        msg = await ws.receive()
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            audio += msg.data
                            continue
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            raise speech_error("invalid_response", detail="websocket closed early")
                        data = json.loads(msg.data) or {}
                        header = data.get("header") or {}
                        event = header.get("event")
                        if event == "task-failed":
                            raise _task_failed(header)
                        if event == "result-generated":
                            sentence = ((data.get("payload") or {}).get("output") or {}).get("sentence")
                            if isinstance(sentence, dict):
                                got = _sentence_words(sentence)
                                if got:  # the latest result of a sentence replaces the earlier ones
                                    sentences[int(sentence.get("index", 0) or 0)] = got
                        elif event == "task-finished":
                            break
        except ProviderError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise _ws_error(exc) from None
        except (ValueError, TypeError):
            raise speech_error("invalid_response", detail="bad event") from None
        if not audio:
            raise speech_error("invalid_response", detail="empty audio")
        dur = audio_ms(bytes(audio), "audio/mpeg")
        if dur <= 0:
            raise speech_error("invalid_response", detail="unreadable audio")
        words: list[TtsWord] = []
        for idx in sorted(sentences):
            got = sentences[idx]
            if words and got[0].t0 < words[-1].t1:  # sentence-relative times: shift
                shift = words[-1].t1
                got = [TtsWord(text=w.text, t0=w.t0 + shift, t1=w.t1 + shift) for w in got]
            words.extend(got)
        return TtsResult(audio=bytes(audio), mime="audio/mpeg", dur=dur, words=_monotonic(words, dur))


    # ------------------------------------------------------------ v0.8 streaming (StreamTtsPort)

    def stream(self, say: str) -> AsyncIterator[TtsChunk]:
        """``say`` voiced as 24 kHz PCM chunks with the engine's words (see the module docstring). ``say`` must be the
        ``Utt.say`` of a compiled, vetted sentence; ``tutor.live.answerer`` is the only caller."""
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        return typed_stream(self._stream(say), total_s=self.timeout_s)

    async def _stream(self, say: str) -> AsyncIterator[TtsChunk]:
        task_id = uuid.uuid4().hex
        params: dict[str, Any] = {"text_type": "PlainText", "voice": self.voice, "format": "pcm",
                                  "sample_rate": STREAM_RATE, "word_timestamp_enabled": True}
        if self.speed is not None:
            params["rate"] = self.speed
        run = {"header": _header("run-task", task_id),
               "payload": {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
                           "model": self.model, "parameters": params, "input": {}}}
        headers = {**(self.conn.headers or {}), "Authorization": f"Bearer {self.conn.api_key}"}
        pcm = PcmTo24k()
        words = _WordFeed()
        got = 0
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10)) as session:
                async with session.ws_connect(ws_url(self.conn.base_url), headers=headers, heartbeat=30) as ws:
                    await ws.send_str(json.dumps(run, ensure_ascii=False))
                    await _expect_started(ws, task_id)
                    await ws.send_str(json.dumps({"header": _header("continue-task", task_id),
                                                  "payload": {"input": {"text": say}}}, ensure_ascii=False))
                    await ws.send_str(json.dumps({"header": _header("finish-task", task_id), "payload": {"input": {}}}))
                    while True:
                        msg = await ws.receive()
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            out = pcm.push(msg.data)
                            if out:
                                got += len(out)
                                yield TtsChunk(pcm=out)
                            continue
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            raise speech_error("invalid_response", detail="websocket closed early")
                        data = json.loads(msg.data) or {}
                        header = data.get("header") or {}
                        event = header.get("event")
                        if event == "task-failed":
                            raise _task_failed(header)
                        if event == "result-generated":
                            sentence = ((data.get("payload") or {}).get("output") or {}).get("sentence")
                            new = words.offer(sentence) if isinstance(sentence, dict) else []
                            if new:
                                yield TtsChunk(words=new)
                        elif event == "task-finished":
                            break
        except ProviderError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise _ws_error(exc) from None
        except (ValueError, TypeError):
            raise speech_error("invalid_response", detail="bad event") from None
        if not got:
            raise speech_error("invalid_response", detail="empty audio")


class _WordFeed:
    """Words of ``result-generated`` events, each given once: per sentence index, the words beyond those already
    given; a sentence whose times restart (sentence-relative) is shifted to follow the words before it."""

    def __init__(self) -> None:
        self._given: dict[int, int] = {}  # sentence index → words given
        self._shift: dict[int, int] = {}
        self._last: TtsWord | None = None

    def offer(self, sentence: dict[str, Any]) -> list[TtsWord]:
        idx = int(sentence.get("index", 0) or 0)
        got = _sentence_words(sentence)
        if not got:
            return []
        if idx not in self._shift:
            self._shift[idx] = self._last.t1 if self._last is not None and got[0].t0 < self._last.t1 else 0
        shift = self._shift[idx]
        out: list[TtsWord] = []
        for w in got[self._given.get(idx, 0):]:
            t0 = w.t0 + shift
            t1 = max(t0, w.t1 + shift)
            if self._last is not None:
                t0 = max(t0, self._last.t0)
                t1 = max(t1, t0)
            word = TtsWord(text=w.text, t0=t0, t1=t1)
            out.append(word)
            self._last = word
        self._given[idx] = max(self._given.get(idx, 0), len(got))
        return out


class DashScopeStt:
    """Paraformer / Fun-ASR realtime recognition of one WAV clip (16 kHz mono PCM16)."""

    def __init__(self, conn: ResolvedConnection, model: str, *, language: str | None = "zh",
                 timeout_s: float = 30.0) -> None:
        self.conn, self.model, self.language = conn, model, language
        self.timeout_s = timeout_s
        self.name = f"{conn.id}:{model}"

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False) -> SttResult:
        info = wav_info(audio)
        if info is None or info[1:] != (16000, 1, 2):
            raise speech_error("bad_request", public="百炼实时识别只收 16 kHz 单声道 WAV")
        try:
            async with asyncio.timeout(self.timeout_s):
                return await self._recognize(audio, language or self.language, words, info[0])
        except TimeoutError:
            raise speech_error("timeout", detail="deadline") from None

    async def _recognize(self, audio: bytes, language: str | None, want_words: bool, ms: int) -> SttResult:
        task_id = uuid.uuid4().hex
        params: dict[str, Any] = {"format": "wav", "sample_rate": 16000}
        if language:
            params["language_hints"] = [language]
        run = {"header": _header("run-task", task_id),
               "payload": {"model": self.model, "task_group": "audio", "task": "asr", "function": "recognition",
                           "input": {}, "parameters": params}}
        found: dict[Any, dict[str, Any]] = {}
        headers = {**(self.conn.headers or {}), "Authorization": f"Bearer {self.conn.api_key}"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(ws_url(self.conn.base_url), headers=headers, heartbeat=30) as ws:
                    await ws.send_str(json.dumps(run, ensure_ascii=False))
                    await _expect_started(ws, task_id)
                    for off in range(0, len(audio), _FRAME):
                        await ws.send_bytes(audio[off:off + _FRAME])
                    await ws.send_str(json.dumps({"header": _header("finish-task", task_id), "payload": {"input": {}}}))
                    while True:
                        msg = await ws.receive()
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            if msg.type == aiohttp.WSMsgType.BINARY:
                                continue
                            raise speech_error("invalid_response", detail="websocket closed early")
                        data = json.loads(msg.data) or {}
                        header = data.get("header") or {}
                        event = header.get("event")
                        if event == "task-failed":
                            raise _task_failed(header)
                        if event in ("result-generated", "task-finished"):
                            sentence = ((data.get("payload") or {}).get("output") or {}).get("sentence")
                            for s in sentence if isinstance(sentence, list) else [sentence]:
                                if isinstance(s, dict) and isinstance(s.get("text"), str):
                                    found[s.get("sentence_id", s.get("begin_time", 0))] = s
                        if event == "task-finished":
                            break
        except ProviderError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise _ws_error(exc) from None
        except (ValueError, TypeError):
            raise speech_error("invalid_response", detail="bad event") from None
        ordered = _ordered(found)
        text = "".join(s["text"] for s in ordered).strip()
        res = SttResult(text=text, dur=ms, language=language)
        if want_words:
            res.words = _monotonic([w for s in ordered for w in _sentence_words(s)], ms)
            if text and not res.words:
                raise speech_error("unsupported", public="识别服务没有返回字级时间戳")
        return res

    # ---------------------------------------------------------------- v0.7 streaming (StreamSttPort)

    async def open(self, rate: int = 16000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> "DashScopeStream":
        """One streamed utterance: ``run-task`` (PCM), wait for ``task-started``. ``hotwords`` are ignored."""
        if rate != 16000:
            raise speech_error("bad_request", detail=f"rate {rate}")
        lang = language or self.language
        task_id = uuid.uuid4().hex
        params: dict[str, Any] = {"format": "pcm", "sample_rate": rate}
        if lang:
            params["language_hints"] = [lang]
        run = {"header": _header("run-task", task_id),
               "payload": {"model": self.model, "task_group": "audio", "task": "asr", "function": "recognition",
                           "input": {}, "parameters": params}}
        headers = {**(self.conn.headers or {}), "Authorization": f"Bearer {self.conn.api_key}"}
        http = aiohttp.ClientSession()
        ws: aiohttp.ClientWebSocketResponse | None = None
        try:
            async with asyncio.timeout(min(self.timeout_s, 8.0)):
                ws = await http.ws_connect(ws_url(self.conn.base_url), headers=headers, heartbeat=30)
                await ws.send_str(json.dumps(run, ensure_ascii=False))
                await _expect_started(ws, task_id)
        except BaseException as exc:
            if ws is not None:
                with contextlib.suppress(Exception):
                    await ws.close()
            with contextlib.suppress(Exception):
                await http.close()
            if isinstance(exc, ProviderError):
                raise
            if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ConnectionError)):
                raise _ws_error(exc) from None
            if isinstance(exc, (ValueError, TypeError)):
                raise speech_error("invalid_response", detail="bad event") from None
            raise
        return DashScopeStream(http, ws, task_id, language=lang, close_timeout_s=self.timeout_s)


class DashScopeHttpStt:
    """Qwen-Audio ASR Flash / Fun-ASR Flash: one short clip (≤ 5 min) over the HTTP
    ``multimodal-generation`` endpoint, audio as a base64 data URI. Word times always come back."""

    def __init__(self, conn: ResolvedConnection, model: str, *, language: str | None = "zh",
                 timeout_s: float = 30.0) -> None:
        self.conn, self.model, self.language = conn, model, language
        self.timeout_s = timeout_s
        self.name = f"{conn.id}:{model}"

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False) -> SttResult:
        lang = language or self.language
        info = wav_info(audio)
        fmt = "wav" if info is not None else (mime.split("/")[-1].split(";")[0] or "wav")
        media = "audio/wav" if fmt == "wav" else ("audio/mpeg" if fmt in ("mp3", "mpeg") else mime.split(";")[0])
        params: dict[str, Any] = {"format": "mp3" if fmt == "mpeg" else fmt}
        if info is not None:
            params["sample_rate"] = str(info[1])
        if lang:
            params["language_hints"] = [lang]
        body = {"model": self.model,
                "input": {"messages": [{"role": "user", "content": [
                    {"type": "input_audio",
                     "input_audio": {"data": f"data:{media};base64," + base64.b64encode(audio).decode()}}]}]},
                "parameters": params}
        headers = {**http_auth_headers(self.conn), "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await send_with_retry(lambda: client.post(http_asr_url(self.conn.base_url),
                                                                 headers=headers, json=body))
            data = resp.json()
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            raise transport_error(exc) from None
        except ValueError:
            raise speech_error("invalid_response", detail="not json") from None
        out = data.get("output") if isinstance(data, dict) else None
        if isinstance(out, dict) and isinstance(out.get("output"), dict):
            out = out["output"]  # observed: the service nests ``output`` twice
        if not isinstance(out, dict):
            raise speech_error("invalid_response", detail="no output")
        raw = out.get("sentences", out.get("sentence"))
        sentences = [s for s in (raw if isinstance(raw, list) else [raw]) if isinstance(s, dict)]
        text = out.get("text") if isinstance(out.get("text"), str) else "".join(
            str(s.get("text") or "") for s in sentences)
        ms = info[0] if info is not None else None
        res = SttResult(text=text.strip(), dur=ms, language=lang)
        if words:
            res.words = _monotonic([w for s in sentences for w in _sentence_words(s)], ms)
            if res.text and not res.words:
                raise speech_error("unsupported", public="识别服务没有返回字级时间戳")
        return res


def _ordered(found: dict[Any, dict[str, Any]]) -> list[dict[str, Any]]:
    return [found[k] for k in sorted(found, key=lambda k: (found[k].get("begin_time") or 0))]


class DashScopeStream:
    """One utterance on a Paraformer / Fun-ASR realtime task (``contracts.ports.SttStream``). Audio stays in
    memory (at most one 100 ms chunk is held back); nothing is logged but lengths."""

    def __init__(self, http: aiohttp.ClientSession, ws: aiohttp.ClientWebSocketResponse, task_id: str, *,
                 language: str | None, close_timeout_s: float = 15.0) -> None:
        self._http, self._ws, self._task_id = http, ws, task_id
        self._language = language
        self._close_timeout_s = close_timeout_s
        self._held = bytearray()  # PCM not yet sent (under one chunk)
        self._fed = 0
        self._found: dict[Any, dict[str, Any]] = {}
        self._error: ProviderError | None = None
        self._finished = asyncio.Event()
        self._closed = False
        self._q: asyncio.Queue[str | None] = asyncio.Queue()
        self._last = ""
        self._ended = False
        self._reader: asyncio.Task[None] | None = asyncio.create_task(self._read())

    async def feed(self, pcm: bytes) -> None:
        if self._error is not None:
            raise self._error
        if self._closed:
            raise speech_error("bad_request", detail="feed after close")
        self._held += pcm
        self._fed += len(pcm)
        if len(self._held) >= _STREAM_CHUNK:
            await self._flush()

    async def _flush(self) -> None:
        if not self._held:
            return
        chunk, self._held = bytes(self._held), bytearray()
        try:
            await self._ws.send_bytes(chunk)
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as exc:
            self._fail(_ws_error(exc))
        finally:
            del chunk
        if self._error is not None:
            raise self._error

    async def partials(self) -> AsyncIterator[str]:
        while True:
            item = await self._q.get()
            if item is None:
                self._q.put_nowait(None)
                return
            yield item

    async def close(self) -> SttResult:
        if self._error is not None:
            raise self._error
        if self._closed:
            raise speech_error("bad_request", detail="closed twice")
        self._closed = True
        try:
            await self._flush()
            try:
                await self._ws.send_str(json.dumps({"header": _header("finish-task", self._task_id),
                                                    "payload": {"input": {}}}))
            except (aiohttp.ClientError, ConnectionError, RuntimeError) as exc:
                self._fail(_ws_error(exc))
            try:
                async with asyncio.timeout(self._close_timeout_s):
                    await self._finished.wait()
            except TimeoutError:
                self._fail(speech_error("timeout", detail="no task-finished"))
            if self._error is not None:
                raise self._error
            return SttResult(text=self._text(), dur=self._fed * 1000 // 32000, language=self._language)
        finally:
            await self._shutdown()

    async def abort(self) -> None:
        self._closed = True
        self._held = bytearray()
        await self._shutdown()

    def _text(self) -> str:
        return "".join(s["text"] for s in _ordered(self._found)).strip()

    def _put(self, text: str) -> None:
        if not self._ended and text != self._last:
            self._last = text
            self._q.put_nowait(text)

    def _end(self) -> None:
        if not self._ended:
            self._ended = True
            self._q.put_nowait(None)

    def _fail(self, err: ProviderError) -> None:
        if self._error is None:
            self._error = err
            log.info("dashscope stream failed (%s)", err.code)
        self._finished.set()
        self._end()

    async def _read(self) -> None:
        try:
            async for msg in self._ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data) or {}
                header = data.get("header") or {}
                event = header.get("event")
                if event == "task-failed":
                    self._fail(_task_failed(header))
                    return
                if event in ("result-generated", "task-finished"):
                    sentence = ((data.get("payload") or {}).get("output") or {}).get("sentence")
                    for s in sentence if isinstance(sentence, list) else [sentence]:
                        if isinstance(s, dict) and not s.get("heartbeat") and isinstance(s.get("text"), str):
                            self._found[s.get("sentence_id", s.get("begin_time", 0))] = s
                    self._put(self._text())
                if event == "task-finished":
                    self._finished.set()
                    self._end()
                    return
        except asyncio.CancelledError:
            raise
        except (ValueError, TypeError, AttributeError):
            self._fail(speech_error("invalid_response", detail="bad event"))
            return
        except Exception as exc:  # noqa: BLE001 - a dropped connection fails this stream
            self._fail(_ws_error(exc))
            return
        if not self._finished.is_set():
            self._fail(speech_error("unreachable", detail="websocket closed early"))

    async def _shutdown(self) -> None:
        self._end()
        reader, self._reader = self._reader, None
        if reader is not None and reader is not asyncio.current_task():
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        with contextlib.suppress(Exception):
            await self._ws.close()
        with contextlib.suppress(Exception):
            await self._http.close()
