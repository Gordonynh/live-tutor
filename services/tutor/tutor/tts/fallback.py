"""Try the real engine, fall back to silence, and stop hammering an engine that is down."""

from __future__ import annotations

import logging
import time

from contracts.ports import TtsPort, TtsResult

from .base import TtsError, TtsUnavailable
from .silent import SilentTts

log = logging.getLogger("tutor.tts")


class FallbackTts:
    """``synthesize`` never raises ``TtsError``: when ``primary`` fails the sentence comes back
    silent (no audio, no words → ``timing: "interp"``).

    One failure silences only that sentence. After ``trip_after`` ``TtsUnavailable`` failures in a
    row the engine is taken to be down and is skipped for ``cooldown_s`` seconds, so a caller does
    not wait on one timeout per sentence; ``reset()`` ends the cool-down early (before a retry).
    A plain ``TtsError`` (nothing to speak) says nothing about the engine and never trips it.

    For callers that speak one sentence at a time. The prep pipeline does not use it: it needs to
    see the failures to retry them and to keep a lesson from being half voiced (``prep.pipeline.voice``)."""

    def __init__(self, primary: TtsPort, fallback: TtsPort | None = None, *,
                 cooldown_s: float = 60.0, trip_after: int = 3) -> None:
        self.primary = primary
        self.fallback = fallback or SilentTts()
        self.cooldown_s = cooldown_s
        self.trip_after = max(1, trip_after)
        self.name = primary.name
        self.last_error: TtsError | None = None
        self._failures = 0  # TtsUnavailable in a row
        self._down_until = 0.0

    @property
    def degraded(self) -> bool:
        return time.monotonic() < self._down_until

    def reset(self) -> None:
        """Ask the primary again on the next call, whatever happened before."""
        self._failures = 0
        self._down_until = 0.0

    async def synthesize(self, say: str) -> TtsResult:
        if not self.degraded:
            try:
                res = await self.primary.synthesize(say)
                self._failures = 0
                return res
            except TtsError as e:
                self.last_error = e
                if isinstance(e, TtsUnavailable):
                    self._failures += 1
                    if self._failures >= self.trip_after:
                        self._failures = 0
                        self._down_until = time.monotonic() + self.cooldown_s
                        log.warning("%s is down, silent for %gs: %s", self.primary.name, self.cooldown_s, e)
                    else:
                        log.warning("%s failed, this sentence is silent: %s", self.primary.name, e)
        return await self.fallback.synthesize(say)
