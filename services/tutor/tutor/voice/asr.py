"""ASR seam (§9.3). v0.1 recognises speech in the browser (Web Speech API, zh-CN) and sends the
final text as ``ask {via: "speech"}``.

v0.4: server recognition is ``contracts.SttPort`` (``tutor.voice.stt.make_stt``, the ``stt`` role):
the page sends ``utter`` + one binary WAV frame and the session answers ``asr.final``
(``tutor.voice.session``). ``AsrPort`` below is the older, unused seam, kept for reference.
"""

from __future__ import annotations

from typing import Protocol

BROWSER_ASR = "web-speech"


class AsrPort(Protocol):
    name: str

    async def transcribe(self, pcm16: bytes, sample_rate: int) -> str:
        """Final transcript of one utterance of 16-bit mono PCM."""
        ...
