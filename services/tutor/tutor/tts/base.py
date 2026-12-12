"""Typed TTS failures. Callers catch ``TtsError`` and fall back to the silent timeline.

v0.8 (docs/V05-ARCH.md §6.7, WP8-A): the plumbing every ``TtsPort.stream`` shares (``contracts.ports.StreamTtsPort``):

* ``PcmTo24k`` turns whatever PCM16LE mono a provider sends into what a ``TtsChunk`` must carry: 24 kHz
  (``contracts.session.STREAM_RATE``, linear resampling continuous across chunks), an even number of bytes
  (an odd trailing byte waits for the next chunk);
* ``typed_stream`` puts deadlines on a stream (the first audio within ``first_s``, all of it within ``total_s``),
  turns every failure into the typed errors the TTS callers know (``TtsUnavailable`` / ``TtsError`` that are also
  ``ProviderError``), and closes the provider stream whatever happens (``aclose()`` of the caller stops the request).

Nothing here keeps audio beyond the chunk in hand or logs it.
"""

from __future__ import annotations

import array
import asyncio
import sys
from collections.abc import AsyncIterator

from contracts.ports import TtsChunk
from contracts.session import STREAM_RATE


class TtsError(Exception):
    """Synthesis failed. The sentence can still be played silently (``timing: "interp"``)."""


class TtsUnavailable(TtsError):
    """The engine cannot be reached right now: no network, timeout, throttled, no audio returned."""


# ------------------------------------------------------------------ v0.8 streaming

FIRST_CHUNK_S = 4.0  # a stream whose first audio takes longer is a failure (the sentence is voiced whole instead)
STREAM_TOTAL_S = 60.0  # one sentence, start to end


class PcmTo24k:
    """PCM16LE mono at ``rate`` Hz in, PCM16LE mono at 24 kHz out, an even number of bytes per ``push``.

    Equal rates pass through (only the odd byte carries over). Other rates are resampled by linear interpolation,
    continuous across pushes: the read position and the last input sample carry over, so chunk boundaries leave no
    click or gap. A trailing odd byte at the very end of a stream is dropped (it is not a sample)."""

    def __init__(self, rate: int = STREAM_RATE) -> None:
        if rate <= 0:
            raise ValueError(f"sample rate {rate}")
        self.rate = rate
        self._odd = b""  # a trailing byte of the last push
        self._step = rate / STREAM_RATE
        self._pos = 0.0  # position of the next output sample, in input samples from ``_prev``
        self._prev: int | None = None
        self.samples_in = 0

    def push(self, data: bytes) -> bytes:
        data = self._odd + bytes(data)
        cut = len(data) - len(data) % 2
        self._odd = data[cut:]
        data = data[:cut]
        self.samples_in += len(data) // 2
        if self.rate == STREAM_RATE or not data:
            return data
        x = array.array("h")
        x.frombytes(data)
        if sys.byteorder == "big":
            x.byteswap()
        buf = x if self._prev is None else array.array("h", [self._prev]) + x
        n = len(buf)
        out = array.array("h")
        pos, step = self._pos, self._step
        while pos < n - 1:
            i = int(pos)
            v = buf[i] + (buf[i + 1] - buf[i]) * (pos - i)
            out.append(max(-32768, min(32767, round(v))))
            pos += step
        self._pos = pos - (n - 1)
        self._prev = buf[-1]
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes()


async def typed_stream(chunks: AsyncIterator[TtsChunk], *, first_s: float = FIRST_CHUNK_S,
                       total_s: float = STREAM_TOTAL_S) -> AsyncIterator[TtsChunk]:
    """Yield ``chunks`` under two deadlines: the first chunk with audio within ``first_s`` of the start, the end of
    the stream within ``total_s``. Empty chunks (no audio, no words) are skipped. Failures come out typed:
    ``SpeechTtsError`` (transient, a ``TtsUnavailable``) or ``SpeechTtsFatal`` (a ``TtsError``), both
    ``ProviderError`` with a fixed public text; a plain ``TtsError`` passes as it is. ``chunks`` is always closed."""
    from ..providers.base import ProviderError
    from .speech_http import SpeechTtsError, SpeechTtsFatal, as_tts_error, speech_error

    loop = asyncio.get_running_loop()
    start = loop.time()
    audio = False
    try:
        while True:
            left = start + (total_s if audio else min(first_s, total_s)) - loop.time()
            try:
                async with asyncio.timeout(max(left, 0.0)):
                    chunk = await anext(chunks)
            except StopAsyncIteration:
                return
            except TimeoutError:
                raise as_tts_error(speech_error("timeout", detail="deadline" if audio else "first chunk")) from None
            except (SpeechTtsError, SpeechTtsFatal):
                raise
            except ProviderError as err:
                raise as_tts_error(err) from None
            if not chunk.pcm and not chunk.words:
                continue
            audio = audio or bool(chunk.pcm)
            yield chunk
    finally:
        aclose = getattr(chunks, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:  # noqa: BLE001 - the provider stream is being dropped anyway
                pass
