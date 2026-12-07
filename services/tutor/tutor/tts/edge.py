"""edge-tts behind ``TtsPort``: MP3 bytes plus word timings from WordBoundary events.

edge-tts is an unofficial online endpoint (dev only). Every failure is raised as ``TtsUnavailable``
so callers can fall back to the silent timeline.
"""

from __future__ import annotations

import asyncio
import os

import aiohttp
import edge_tts
from edge_tts.exceptions import EdgeTTSException

from contracts.ports import TtsResult, TtsWord

from .base import TtsError, TtsUnavailable
from .mp3 import mp3_duration_ms

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
_TICKS_PER_MS = 10_000  # edge reports offsets in 100 ns units


class EdgeTts:
    def __init__(
        self,
        voice: str = DEFAULT_VOICE,
        *,
        rate: str = "+0%",
        timeout_s: float = 30.0,
        proxy: str | None = None,
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.timeout_s = timeout_s
        self.proxy = proxy or os.environ.get("LT_TTS_PROXY") or None
        self.name = f"edge-tts:{voice}"

    async def synthesize(self, say: str) -> TtsResult:
        if not any(ch.isalnum() for ch in say):
            raise TtsError(f"nothing to speak in {say!r}")
        try:
            async with asyncio.timeout(self.timeout_s):
                audio, words = await self._stream(say)
        except TimeoutError as e:
            raise TtsUnavailable(f"edge-tts timed out after {self.timeout_s:g}s") from e
        except (EdgeTTSException, aiohttp.ClientError, OSError) as e:
            raise TtsUnavailable(f"edge-tts failed: {type(e).__name__}: {e}") from e
        if not audio:
            raise TtsUnavailable("edge-tts returned no audio")
        dur = max(mp3_duration_ms(audio), words[-1].t1 if words else 0)
        return TtsResult(audio=audio, mime="audio/mpeg", dur=dur, words=words)

    async def _stream(self, say: str) -> tuple[bytes, list[TtsWord]]:
        comm = edge_tts.Communicate(
            say, self.voice, rate=self.rate, boundary="WordBoundary", proxy=self.proxy,
            connect_timeout=10, receive_timeout=max(1, int(self.timeout_s)), max_retries=1,
        )
        audio = bytearray()
        words: list[TtsWord] = []
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                audio += chunk["data"]
            elif chunk["type"] == "WordBoundary":
                t0 = round(chunk["offset"] / _TICKS_PER_MS)
                t1 = round((chunk["offset"] + chunk["duration"]) / _TICKS_PER_MS)
                if words:  # keep the list monotonic whatever the service sends
                    t0 = max(t0, words[-1].t0)
                    words[-1].t1 = min(words[-1].t1, t0)
                words.append(TtsWord(text=chunk["text"], t0=t0, t1=max(t1, t0)))
        return bytes(audio), words
