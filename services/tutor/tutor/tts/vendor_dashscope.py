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

Endpoint: ``wss://<host>/api-ws/v1/inference`` derived from the connection's host (the
compatible-mode base of the 百炼 preset works); ``Authorization: Bearer <key>``.
"""

from __future__ import annotations

import asyncio
import json
import math
import uuid
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from contracts.ports import SttResult, TtsResult, TtsWord

from ..providers.base import ProviderError, ResolvedConnection
from .base import TtsError
from .openai_compat import tts_name
from .speech_http import speech_error, tts_call
from .wav import audio_ms, wav_info

_FRAME = 12800
_FAIL_CODES = {"InvalidApiKey": "auth", "AccessDenied": "forbidden", "Throttling": "rate_limited",
               "Arrearage": "quota", "InvalidParameter": "bad_request", "ModelNotFound": "not_found"}


def _is_dashscope(conn: ResolvedConnection) -> bool:
    host = (urlsplit(conn.base_url).hostname or "").lower()
    return conn.preset == "dashscope" or host.endswith("aliyuncs.com")


def is_dashscope_tts(conn: ResolvedConnection, model: str) -> bool:
    return _is_dashscope(conn) and model.lower().startswith("cosyvoice-")


def is_dashscope_asr(conn: ResolvedConnection, model: str) -> bool:
    return _is_dashscope(conn) and model.lower().startswith(("paraformer-realtime", "fun-asr-realtime"))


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
        ordered = [found[k] for k in sorted(found, key=lambda k: (found[k].get("begin_time") or 0))]
        text = "".join(s["text"] for s in ordered).strip()
        res = SttResult(text=text, dur=ms, language=language)
        if want_words:
            res.words = _monotonic([w for s in ordered for w in _sentence_words(s)], ms)
            if text and not res.words:
                raise speech_error("unsupported", public="识别服务没有返回字级时间戳")
        return res
