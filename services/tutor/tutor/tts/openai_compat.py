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
"""

from __future__ import annotations

import httpx

from contracts.ports import TtsResult

from ..providers.base import ResolvedConnection
from .base import TtsError
from .speech_http import (
    SPEECH_RETRY_DELAYS_S, as_tts_error, auth_headers, join_audio_path, send_with_retry, speech_error, tts_call,
)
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
