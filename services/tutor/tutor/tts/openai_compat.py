# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/openai_compat.py (OpenAICompatTTSAdapter: payload, format
# table, JSON-labelled audio) and deeptutor/services/voice/config.py (TTSConfig fields), DeepTutor
# 1.6.15. Dropped OpenRouter chat audio, Azure auth styles and instructions; added retries, the
# TtsPort result (duration, no words) and ProviderError failures.
"""OpenAI-compatible speech synthesis: ``POST {base}/audio/speech`` (docs/V04-ARCH.md §5.1).

Reference: https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create
(checked 2026-12-10): JSON ``{model, input, voice, response_format, speed}``, input at most 4096
characters, the body is the audio. The endpoint gives no word timings; ``AlignedTts`` or bake's
interpolation supplies them.

v0.8 streaming (docs/V05-ARCH.md §6.7, WP8-A): ``stream(say)`` is ``contracts.ports.StreamTtsPort.stream``. The same
request with ``response_format: "pcm"`` (raw PCM16LE, 24 kHz, mono, per the reference above), read as the body
arrives (chunked transfer) and yielded chunk by chunk, so the first audio leaves before the sentence is synthesized.
A gateway that sends another type is handled by what its ``Content-Type`` (or first bytes) says: ``audio/pcm`` /
``audio/L16`` with a ``rate`` parameter is resampled to 24 kHz, a WAV stream has its header read and dropped, MP3
or anything else compressed cannot be streamed here (``unsupported`` before any chunk: the session then voices the
sentence whole with ``synthesize``). Status failures and connection errors before the first byte are retried like
``synthesize``; after it, the stream fails (the session ends the sentence early). No word timings.
"""

from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator

import httpx

from contracts.ports import TtsChunk, TtsResult

from ..providers.base import RETRYABLE_STATUS, ResolvedConnection
from .base import PcmTo24k, TtsError, typed_stream
from .speech_http import (
    MAX_RETRY_AFTER_S, SPEECH_RETRY_DELAYS_S, as_tts_error, auth_headers, join_audio_path, send_with_retry,
    speech_error, status_error, transport_error, tts_call,
)
from .wav import parse_pcm_type
from .wav import audio_ms, normalize_audio

FORMAT_TYPES = {"mp3": "audio/mpeg", "opus": "audio/opus", "aac": "audio/aac", "flac": "audio/flac",
                "wav": "audio/wav", "pcm": "audio/pcm;rate=24000;channels=1"}
MAX_INPUT_CHARS = 4096
# Voices listed by the speech reference (2026-12-10); offered by /api/settings/voices for api.openai.com only.
OPENAI_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse",
                 "marin", "cedar")
DEFAULT_VOICE = "alloy"


def tts_name(conn_id: str, model: str, voice: str, speed: float | None) -> str:
    """``<connection>:<model>:<voice>``; a non-default speed is appended (``@1.2x``) so the TTS cache
    never mixes clips of different speeds."""
    name = f"{conn_id}:{model}:{voice}"
    return name + f"@{speed:g}x" if speed is not None and abs(speed - 1.0) > 1e-6 else name


class OpenAICompatTts:
    """One connection + model + voice. ``synthesize`` returns MP3 (or what the server sends: WAV and
    raw PCM are accepted, PCM is wrapped in WAV) with ``words=[]``."""

    def __init__(self, conn: ResolvedConnection, model: str, voice: str | None = None, *,
                 speed: float | None = None, response_format: str = "mp3", timeout_s: float = 60.0) -> None:
        self.conn = conn
        self.model = model
        self.voice = voice or DEFAULT_VOICE
        self.speed = speed
        self.response_format = response_format
        self.timeout_s = timeout_s
        self.retry_delays = SPEECH_RETRY_DELAYS_S
        self.name = tts_name(conn.id, model, self.voice, speed)

    async def synthesize(self, say: str) -> TtsResult:
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        if len(say) > MAX_INPUT_CHARS:
            raise as_tts_error(speech_error("bad_request", public="一句话太长，语音接口最多 4096 字"))
        return await tts_call(lambda: self._synthesize(say), self.timeout_s)

    async def _synthesize(self, say: str) -> TtsResult:
        url = join_audio_path(self.conn.base_url, "audio/speech")
        payload: dict[str, object] = {"model": self.model, "input": say, "voice": self.voice,
                                      "response_format": self.response_format}
        if self.speed is not None:
            payload["speed"] = self.speed
        headers = {"Content-Type": "application/json", **auth_headers(self.conn)}
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await send_with_retry(lambda: client.post(url, headers=headers, json=payload),
                                         delays=self.retry_delays)
        if not resp.content:
            raise speech_error("invalid_response", detail="empty audio")
        fallback = FORMAT_TYPES.get(self.response_format, "audio/mpeg").split(";", 1)[0]
        audio, mime = normalize_audio(resp.content, resp.headers.get("content-type", ""), fallback)
        dur = audio_ms(audio, mime)
        if dur <= 0:
            raise speech_error("invalid_response", detail=f"unreadable audio ({mime})")
        return TtsResult(audio=audio, mime=mime, dur=dur, words=[])

    # ------------------------------------------------------------ v0.8 streaming (StreamTtsPort)

    def stream(self, say: str) -> AsyncIterator[TtsChunk]:
        """``say`` voiced as 24 kHz PCM chunks while the server makes it (see the module docstring). ``say`` must be the
        ``Utt.say`` of a compiled, vetted sentence; ``tutor.live.answerer`` is the only caller."""
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        if len(say) > MAX_INPUT_CHARS:
            raise as_tts_error(speech_error("bad_request", public="一句话太长，语音接口最多 4096 字"))
        return typed_stream(self._stream(say), total_s=self.timeout_s)

    async def _stream(self, say: str) -> AsyncIterator[TtsChunk]:
        url = join_audio_path(self.conn.base_url, "audio/speech")
        payload: dict[str, object] = {"model": self.model, "input": say, "voice": self.voice, "response_format": "pcm"}
        if self.speed is not None:
            payload["speed"] = self.speed
        headers = {"Content-Type": "application/json", **auth_headers(self.conn)}
        timeout = httpx.Timeout(self.timeout_s, connect=min(self.timeout_s, 10.0))
        started = False  # a byte of audio went out: no retry from here on
        attempt = 0
        async with httpx.AsyncClient(timeout=timeout) as client:
            while True:
                try:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code >= 400:
                            await resp.aread()
                            err = status_error(resp)
                            if (attempt < len(self.retry_delays) and resp.status_code in RETRYABLE_STATUS
                                    and err.code != "quota"):
                                wait = self.retry_delays[attempt]
                                if err.retry_after is not None and err.retry_after <= MAX_RETRY_AFTER_S:
                                    wait = max(wait, err.retry_after)
                                attempt += 1
                                await asyncio.sleep(wait)
                                continue
                            raise err
                        reader = PcmBody(resp.headers.get("content-type", ""))
                        async for raw in resp.aiter_bytes():
                            pcm = reader.push(raw)
                            if pcm:
                                started = True
                                yield TtsChunk(pcm=pcm)
                        if not started:
                            raise speech_error("invalid_response", detail="empty audio")
                        return
                except httpx.HTTPError as exc:
                    err = transport_error(exc)
                    if not started and attempt < len(self.retry_delays) and err.code in ("timeout", "unreachable"):
                        await asyncio.sleep(self.retry_delays[attempt])
                        attempt += 1
                        continue
                    raise err from None


class PcmBody:
    """The body of a ``response_format: "pcm"`` reply, whatever the server labelled it, as 24 kHz PCM16LE.

    The type is decided on the first bytes: ``audio/pcm`` / ``audio/L16`` (``rate=`` honoured, 24 kHz when absent),
    a WAV stream (``RIFF`` … ``data``: mono 16-bit only; its rate honoured), or an unlabelled body that does not start
    like WAV / MP3 / an error document (raw PCM at 24 kHz, as the reference promises). Anything else raises
    ``unsupported`` before a byte is returned."""

    _WAV_HEAD_MAX = 4096

    def __init__(self, content_type: str) -> None:
        self.content_type = content_type
        self._head = b""
        self._pcm: PcmTo24k | None = None

    def push(self, raw: bytes) -> bytes:
        if self._pcm is not None:
            return self._pcm.push(raw)
        self._head += raw
        pcm = parse_pcm_type(self.content_type)
        media = (self.content_type or "").split(";", 1)[0].strip().lower()
        if pcm is not None:
            rate, channels = pcm
            if channels != 1:
                raise speech_error("unsupported", detail=f"pcm channels {channels}")
            return self._start(rate, self._head)
        if self._head[:4] == b"RIFF" or media in {"audio/wav", "audio/x-wav", "audio/wave"}:
            return self._wav()
        if len(self._head) < 4:
            return b""
        compressed = self._head[:3] == b"ID3" or self._head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
        if compressed or media.startswith(("audio/mpeg", "audio/mp3", "audio/aac", "audio/opus", "audio/flac",
                                           "audio/ogg", "audio/webm", "text/", "application/json")):
            raise speech_error("unsupported", public="这个语音接口不能按 PCM 流式输出", detail=f"type {media or '?'}")
        return self._start(24000, self._head)

    def _start(self, rate: int, data: bytes) -> bytes:
        self._pcm = PcmTo24k(rate)
        self._head = b""
        return self._pcm.push(data)

    def _wav(self) -> bytes:
        """Wait for the ``data`` chunk header, read ``fmt `` on the way; the rest is PCM."""
        head = self._head
        if len(head) < 12:
            return b""
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise speech_error("invalid_response", detail="not a wav stream")
        off, rate, fmt_ok = 12, 0, False
        while off + 8 <= len(head):
            cid, size = head[off:off + 4], struct.unpack_from("<I", head, off + 4)[0]
            body = off + 8
            if cid == b"data":
                if not fmt_ok:
                    raise speech_error("unsupported", detail="wav without fmt")
                return self._start(rate, head[body:])
            if body + size > len(head):
                break
            if cid == b"fmt " and size >= 16:
                tag, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", head, body)
                if tag not in (1, 0xFFFE) or channels != 1 or bits != 16 or rate <= 0:
                    raise speech_error("unsupported", detail=f"wav {channels} ch {bits} bit")
                fmt_ok = True
            off = body + size + (size & 1)
        if len(head) > self._WAV_HEAD_MAX:
            raise speech_error("invalid_response", detail="wav header too long")
        return b""

