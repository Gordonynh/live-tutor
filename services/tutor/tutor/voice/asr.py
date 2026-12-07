"""ASR seam (§9.3). v0.1 recognises speech in the browser (Web Speech API, zh-CN) and sends the
final text as ``ask {via: "speech"}``, so the server has no ASR implementation. A server-side
engine (sherpa-onnx + SenseVoice) would implement ``AsrPort`` and emit ``asr.final``; it is not
written and no model is downloaded.
"""

from __future__ import annotations

from typing import Protocol

BROWSER_ASR = "web-speech"


class AsrPort(Protocol):
    name: str

    async def transcribe(self, pcm16: bytes, sample_rate: int) -> str:
        """Final transcript of one utterance of 16-bit mono PCM."""
        ...
