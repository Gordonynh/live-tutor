# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/volcengine.py (VolcengineTTSAdapter: headers, SSE loop,
# completion code), DeepTutor 1.6.15. Added word timestamps (enable_timestamp / enable_subtitle and
# the ``sentence.words`` events), ProviderError failures and the TtsPort result; dropped the legacy
# app-id console, ASR and the extra wav/pcm formats.
"""Doubao Speech (豆包语音) V3 synthesis over SSE, with word timestamps.

Reference: https://docs.volcengine.com/docs/6561/1598757 (checked 2026-12-10):
``POST https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse``, headers ``X-Api-Key`` and
``X-Api-Resource-Id`` (e.g. ``seed-tts-2.0``); ``req_params.audio_params.enable_timestamp`` (TTS 1.0
voices, words in the TTSSentenceEnd event) and ``enable_subtitle`` (TTS 2.0 voices, TTSSubtitle
events). Timestamp events carry ``sentence: {text, words: [{word, startTime, endTime, confidence}]}``.
The page does not state the time unit; its example values look like seconds, so values are read as
seconds unless one is above 1000 [未验证]. Audio arrives base64 in ``data``; code 20000000 ends the
stream (as in DeepTutor's adapter).

v0.8 streaming (docs/V05-ARCH.md §6.7, WP8-A): ``VolcengineTts.stream`` is a ``StreamTtsPort``: the same request with
``audio_params.format: "pcm"`` and ``sample_rate: 24000``; each event's base64 ``data`` is yielded as PCM as it
arrives (the odd byte carried), each timestamp event's words as a chunk of their own (sentence-relative times shifted
as in ``synthesize``). ``tutor.testing.mock_volcengine`` replays this wire format [未验证 with a real key].

Doubao Speech is a different service from Ark (火山方舟, the chat preset ``volcengine``) with its own
key: a connection whose base URL is an Ark host is sent to the speech host instead.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from contracts.ports import TtsChunk, TtsResult, TtsWord
from contracts.session import STREAM_RATE

from ..providers.base import ResolvedConnection
from .base import PcmTo24k, TtsError, typed_stream
from .openai_compat import tts_name
from .speech_http import join_audio_path, speech_error, status_error, transport_error, tts_call
from .wav import audio_ms

SPEECH_BASE = "https://openspeech.bytedance.com/api/v3"
_DONE = 20000000


def is_volcengine_tts(conn: ResolvedConnection, model: str) -> bool:
    host = (urlsplit(conn.base_url).hostname or "").lower()
    m = model.lower()
    return host == "openspeech.bytedance.com" or (
        conn.preset == "volcengine" and m.startswith(("seed-tts", "seed-icl", "volc.")))


def speech_base(conn: ResolvedConnection) -> str:
    host = (urlsplit(conn.base_url).hostname or "").lower()
    return SPEECH_BASE if (host.endswith("volces.com") and "ark" in host) or not conn.base_url else conn.base_url


def _words(sentence: Any, offset: int) -> list[TtsWord]:
    rows = sentence.get("words") if isinstance(sentence, dict) else None
    if not isinstance(rows, list):
        return []
    vals: list[tuple[str, float, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            vals.append((str(row.get("word") or ""), float(row["startTime"]), float(row["endTime"])))
        except (KeyError, TypeError, ValueError):
            continue
    scale = 1 if any(t1 > 1000 for _, _, t1 in vals) else 1000
    return [TtsWord(text=w, t0=offset + round(t0 * scale), t1=offset + round(t1 * scale))
            for w, t0, t1 in vals if w.strip() and math.isfinite(t0) and math.isfinite(t1)]


class VolcengineTts:
    def __init__(self, conn: ResolvedConnection, model: str, voice: str | None, *, speed: float | None = None,
                 timeout_s: float = 60.0) -> None:
        if not voice:
            raise speech_error("bad_request", public="豆包语音要先选一个音色（speaker）")
        if speed is not None and (not math.isfinite(speed) or not 0.5 <= speed <= 2):
            raise speech_error("bad_request", public="豆包语音的语速要在 0.5 到 2 之间")
        self.conn, self.model, self.voice, self.speed = conn, model, voice, speed
        self.timeout_s = timeout_s
        self.name = tts_name(conn.id, model, voice, speed)

    async def synthesize(self, say: str) -> TtsResult:
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        return await tts_call(lambda: self._synthesize(say), self.timeout_s)

    async def _synthesize(self, say: str) -> TtsResult:
        params: dict[str, Any] = {"format": "mp3", "sample_rate": 24000, "enable_timestamp": True,
                                  "enable_subtitle": True}
        if self.speed is not None:
            params["speech_rate"] = round((self.speed - 1) * 100)
        body = {"user": {"uid": "live-tutor"}, "req_params": {"text": say, "speaker": self.voice, "audio_params": params}}
        headers = {**(self.conn.headers or {}), "Content-Type": "application/json",
                   "X-Api-Key": self.conn.api_key, "X-Api-Resource-Id": self.model, "X-Api-Request-Id": str(uuid4())}
        url = join_audio_path(speech_base(self.conn), "tts/unidirectional/sse")
        chunks: list[bytes] = []
        words: list[TtsWord] = []
        done = False
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise status_error(resp)
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        event = json.loads(line[5:].strip())
                        if not isinstance(event, dict):
                            raise speech_error("invalid_response", detail="event not an object")
                        code = event.get("code")
                        if code not in (0, _DONE):
                            # the business codes are not mapped one by one [未验证]; the body is not echoed
                            raise speech_error("server", detail=f"volcengine code {code}"[:60])
                        if event.get("data"):
                            chunks.append(base64.b64decode(event["data"], validate=True))
                        if event.get("sentence"):
                            got = _words(event["sentence"], 0)
                            if got and words and got[0].t0 < words[-1].t0:  # sentence-relative times
                                got = _words(event["sentence"], words[-1].t1)
                            words.extend(got)
                        if code == _DONE:
                            done = True
                            break
        except httpx.HTTPError as exc:
            raise transport_error(exc) from None
        except (ValueError, TypeError, binascii.Error):
            raise speech_error("invalid_response", detail="bad event") from None
        audio = b"".join(chunks)
        if not done or not audio:
            raise speech_error("invalid_response", detail="stream ended early" if not done else "empty audio")
        dur = audio_ms(audio, "audio/mpeg")
        if dur <= 0:
            raise speech_error("invalid_response", detail="unreadable audio")
        for i in range(1, len(words)):  # keep the list monotonic
            words[i].t0 = max(words[i].t0, words[i - 1].t0)
            words[i - 1].t1 = min(words[i - 1].t1, words[i].t0)
        words = [TtsWord(text=w.text, t0=min(w.t0, dur), t1=min(max(w.t1, w.t0), dur)) for w in words]
        return TtsResult(audio=audio, mime="audio/mpeg", dur=dur, words=words)

    # ------------------------------------------------------------ v0.8 streaming (StreamTtsPort)

    def stream(self, say: str) -> AsyncIterator[TtsChunk]:
        """``say`` voiced as 24 kHz PCM chunks with the engine's words (see the module docstring). ``say`` must be the
        ``Utt.say`` of a compiled, vetted sentence; ``tutor.live.answerer`` is the only caller."""
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        return typed_stream(self._stream(say), total_s=self.timeout_s)

    async def _stream(self, say: str) -> AsyncIterator[TtsChunk]:
        params: dict[str, Any] = {"format": "pcm", "sample_rate": STREAM_RATE, "enable_timestamp": True,
                                  "enable_subtitle": True}
        if self.speed is not None:
            params["speech_rate"] = round((self.speed - 1) * 100)
        body = {"user": {"uid": "live-tutor"}, "req_params": {"text": say, "speaker": self.voice, "audio_params": params}}
        headers = {**(self.conn.headers or {}), "Content-Type": "application/json",
                   "X-Api-Key": self.conn.api_key, "X-Api-Resource-Id": self.model, "X-Api-Request-Id": str(uuid4())}
        url = join_audio_path(speech_base(self.conn), "tts/unidirectional/sse")
        pcm = PcmTo24k()
        last: TtsWord | None = None
        got = 0
        done = False
        timeout = httpx.Timeout(self.timeout_s, connect=min(self.timeout_s, 10.0))
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise status_error(resp)
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        event = json.loads(line[5:].strip())
                        if not isinstance(event, dict):
                            raise speech_error("invalid_response", detail="event not an object")
                        code = event.get("code")
                        if code not in (0, _DONE):
                            raise speech_error("server", detail=f"volcengine code {code}"[:60])
                        if event.get("data"):
                            out = pcm.push(base64.b64decode(event["data"], validate=True))
                            if out:
                                got += len(out)
                                yield TtsChunk(pcm=out)
                        if event.get("sentence"):
                            new = _words(event["sentence"], 0)
                            if new and last is not None and new[0].t0 < last.t0:  # sentence-relative times
                                new = _words(event["sentence"], last.t1)
                            fixed: list[TtsWord] = []
                            for w in new:
                                t0 = max(w.t0, last.t0) if last is not None else w.t0
                                last = TtsWord(text=w.text, t0=t0, t1=max(w.t1, t0))
                                fixed.append(last)
                            if fixed:
                                yield TtsChunk(words=fixed)
                        if code == _DONE:
                            done = True
                            break
        except httpx.HTTPError as exc:
            raise transport_error(exc) from None
        except (ValueError, TypeError, binascii.Error):
            raise speech_error("invalid_response", detail="bad event") from None
        if not done or not got:
            raise speech_error("invalid_response", detail="stream ended early" if not done else "empty audio")
