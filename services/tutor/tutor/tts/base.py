"""Typed TTS failures. Callers catch ``TtsError`` and fall back to the silent timeline."""

from __future__ import annotations


class TtsError(Exception):
    """Synthesis failed. The sentence can still be played silently (``timing: "interp"``)."""


class TtsUnavailable(TtsError):
    """The engine cannot be reached right now: no network, timeout, throttled, no audio returned."""
