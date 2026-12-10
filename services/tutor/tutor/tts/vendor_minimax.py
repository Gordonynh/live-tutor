# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/minimax.py (MiniMaxTTSAdapter), DeepTutor 1.6.15.
# Kept the request (hex audio, voice_setting, audio_setting) and the "never echo the body" checks;
# changed failures to ProviderError, added retries and the TtsPort result.
"""MiniMax native speech synthesis: ``POST {base}/t2a_v2`` (base ``https://api.minimaxi.com/v1``).

Reference: https://platform.minimax.cn/docs/api-reference/speech-t2a-http (checked 2026-12-10).
Word timestamps exist only as ``subtitle_type="word"`` on the streaming variant (``data.subtitle`` /
``data.subtitles`` with ``timestamped_words``); the non-streaming call returns a subtitle *file*
link at sentence precision. This adapter uses the non-streaming call and gives no words, so
``AlignedTts`` / interpolation supply them [streaming word subtitles not implemented, see
docs/handoff/V04-voice.md]. The ``base_resp.status_code`` mapping below is not checked against the
docs' error table [未验证].
"""

from __future__ import annotations

import math
from urllib.parse import urlsplit

import httpx

from contracts.ports import TtsResult

from ..providers.base import ResolvedConnection
from .base import TtsError
from .openai_compat import tts_name
from .speech_http import SPEECH_RETRY_DELAYS_S, auth_headers, join_audio_path, send_with_retry, speech_error, tts_call
from .wav import audio_ms

_STATUS = {1001: "timeout", 1002: "rate_limited", 1004: "auth", 2049: "auth", 1008: "quota", 2013: "bad_request",
           1026: "refused", 1027: "refused"}


def is_minimax_tts(conn: ResolvedConnection, model: str) -> bool:
    host = (urlsplit(conn.base_url).hostname or "").lower()
    return (conn.preset == "minimax" or "minimax" in host) and model.lower().startswith("speech-")


class MiniMaxTts:
    def __init__(self, conn: ResolvedConnection, model: str, voice: str | None, *, speed: float | None = None,
                 timeout_s: float = 60.0) -> None:
        if not voice:
            raise speech_error("bad_request", public="MiniMax 语音要先选一个音色 id")
        if speed is not None and (not math.isfinite(speed) or not 0.5 <= speed <= 2):
            raise speech_error("bad_request", public="MiniMax 语速要在 0.5 到 2 之间")
        self.conn, self.model, self.voice, self.speed = conn, model, voice, speed
        self.timeout_s = timeout_s
        self.retry_delays = SPEECH_RETRY_DELAYS_S
        self.name = tts_name(conn.id, model, voice, speed)

    async def synthesize(self, say: str) -> TtsResult:
        if not any(ch.isalnum() for ch in say):
            raise TtsError("nothing to speak")
        return await tts_call(lambda: self._synthesize(say), self.timeout_s)

    async def _synthesize(self, say: str) -> TtsResult:
        voice: dict[str, object] = {"voice_id": self.voice}
        if self.speed is not None:
            voice["speed"] = self.speed
        payload = {"model": self.model, "text": say, "stream": False, "output_format": "hex",
                   "voice_setting": voice,
                   "audio_setting": {"format": "mp3", "sample_rate": 32000, "channel": 1},
                   "language_boost": "Chinese"}
        headers = {"Content-Type": "application/json", **auth_headers(self.conn)}
        url = join_audio_path(self.conn.base_url, "t2a_v2")
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await send_with_retry(lambda: client.post(url, headers=headers, json=payload),
                                         delays=self.retry_delays)
        try:
            result = resp.json()
        except ValueError:
            raise speech_error("invalid_response", detail="not json") from None
        status = result.get("base_resp") if isinstance(result, dict) else None
        code = status.get("status_code") if isinstance(status, dict) else None
        if code != 0:
            raise speech_error(_STATUS.get(code, "server") if isinstance(code, int) else "invalid_response",
                               detail=f"minimax status {code}")
        data = result.get("data")
        encoded = data.get("audio") if isinstance(data, dict) else None
        if not isinstance(encoded, str) or not encoded:
            raise speech_error("invalid_response", detail="no audio")
        try:
            audio = bytes.fromhex(encoded)
        except ValueError:
            raise speech_error("invalid_response", detail="bad hex") from None
        dur = audio_ms(audio, "audio/mpeg")
        extra = result.get("extra_info")
        if not dur and isinstance(extra, dict) and isinstance(extra.get("audio_length"), (int, float)):
            dur = int(extra["audio_length"])
        if dur <= 0:
            raise speech_error("invalid_response", detail="unreadable audio")
        return TtsResult(audio=audio, mime="audio/mpeg", dur=dur, words=[])
