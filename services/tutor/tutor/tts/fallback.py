"""Try the real engine, fall back to silence, and stop hammering an engine that is down."""

from __future__ import annotations

import logging
import time

from contracts.ports import TtsPort, TtsResult

from .base import TtsError
from .silent import SilentTts

log = logging.getLogger("tutor.tts")


class FallbackTts:
    """``synthesize`` never raises ``TtsError``: when ``primary`` fails the sentence comes back
    silent (no audio, no words → ``timing: "interp"``). After a failure the primary is skipped
    for ``cooldown_s`` seconds, so a whole lesson does not wait on one timeout per sentence."""

    def __init__(self, primary: TtsPort, fallback: TtsPort | None = None, *, cooldown_s: float = 60.0) -> None:
        self.primary = primary
        self.fallback = fallback or SilentTts()
        self.cooldown_s = cooldown_s
        self.name = primary.name
        self.last_error: TtsError | None = None
        self._down_until = 0.0

    @property
    def degraded(self) -> bool:
        return time.monotonic() < self._down_until

    async def synthesize(self, say: str) -> TtsResult:
        if not self.degraded:
            try:
                return await self.primary.synthesize(say)
            except TtsError as e:
                self.last_error = e
                self._down_until = time.monotonic() + self.cooldown_s
                log.warning("%s unavailable, falling back to %s: %s", self.primary.name, self.fallback.name, e)
        return await self.fallback.synthesize(say)
