# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/openai_compat.py (OpenAICompatSTTAdapter: multipart
# upload, text / json / verbose_json parsing) and deeptutor/services/voice/base.py
# (normalize_stt_content_type), DeepTutor 1.6.15. Dropped OpenRouter base64 bodies and segment cues;
# added timestamp_granularities[]=word with word parsing, retries and ProviderError failures.
"""Server speech recognition (v0.4, docs/V04-ARCH.md §5.3).

    stt = make_stt(conn, RoleBinding(connection="c", model="whisper-1"))
    res = await stt.transcribe(wav, "audio/wav", words=True)   # SttResult{text, words[ms], dur}

OpenAI-compatible: ``POST {base}/audio/transcriptions`` multipart (``file``, ``model``,
``language``, ``response_format``). With ``words=True``: ``response_format=verbose_json`` and
``timestamp_granularities[]=word`` (reference, checked 2026-12-10:
https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create —
word timestamps need verbose_json, and ``gpt-4o-transcribe`` / ``gpt-4o-mini-transcribe`` only
answer ``json``/``text``, so they are refused before any request). DashScope Paraformer / Fun-ASR
models go to the native WebSocket recogniser (``tutor.tts.vendor_dashscope``).

Rules: the audio is never written to disk or logged; transcripts are not logged (length only);
failures raise ``tutor.providers.ProviderError``.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from contracts import RoleBinding, SttPort
from contracts.ports import SttResult, TtsWord

from ..providers.base import ProviderError, ResolvedConnection
from ..tts.speech_http import (
    SPEECH_RETRY_DELAYS_S, auth_headers, content_type_only, join_audio_path, send_with_retry, speech_error,
)
from ..tts.wav import audio_ms

log = logging.getLogger("tutor.voice")

MAX_AUDIO_BYTES = 1_000_000  # an utter frame: 16 kHz mono PCM16 is 32 kB/s, so about 30 s
MAX_AUDIO_MS = 20_000

# Transcription models that answer only json / text (no verbose_json, so no word timestamps).
# whisper-1 and both of these shut down 2027-02-26 (https://developers.openai.com/api/docs/deprecations,
# read 2026-12-10); the replacement gpt-transcribe is not listed here, so a word request is tried and
# the settings page's timing preview shows whether it answers words (FIX4 #10).
JSON_ONLY = re.compile(r"gpt-4o(-mini)?-transcribe", re.I)
_EXT = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/webm": "webm", "audio/ogg": "ogg",
        "audio/mp4": "m4a", "audio/flac": "flac"}


def _words(rows: Any) -> list[TtsWord]:
    """``[{word, start, end}]`` in seconds → monotonic ``TtsWord`` in ms."""
    out: list[TtsWord] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("word") or row.get("text") or "").strip()
        try:
            t0 = round(float(row.get("start", 0.0)) * 1000)
            t1 = round(float(row.get("end", row.get("start", 0.0))) * 1000)
        except (TypeError, ValueError):
            continue
        if not text or t0 < 0:
            continue
        if out:  # keep the list monotonic whatever the service sends
            t0 = max(t0, out[-1].t0)
            out[-1].t1 = min(out[-1].t1, t0)
        out.append(TtsWord(text=text, t0=t0, t1=max(t1, t0)))
    return out


class OpenAICompatStt:
    def __init__(self, conn: ResolvedConnection, model: str, *, language: str | None = "zh",
                 timeout_s: float = 30.0) -> None:
        self.conn = conn
        self.model = model
        self.language = language
        self.timeout_s = timeout_s
        self.retry_delays = SPEECH_RETRY_DELAYS_S
        self.name = f"{conn.id}:{model}"

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False) -> SttResult:
        if not audio:
            raise speech_error("bad_request", public="没有录到声音")
        if len(audio) > MAX_AUDIO_BYTES * 25:  # the API's own 25 MB ceiling; utter frames are far smaller
            raise speech_error("bad_request", public="录音太长")
        if words and JSON_ONLY.search(self.model):
            raise speech_error("unsupported", public="这个识别模型不给字级时间戳，请改用 whisper-1 这类模型")
        lang = language if language is not None else self.language
        media = content_type_only(mime)
        fmt = "verbose_json" if words else "json"
        data: dict[str, str] = {"model": self.model, "response_format": fmt}
        if lang:
            data["language"] = lang
        if words:
            data["timestamp_granularities[]"] = "word"
        files = {"file": (f"utterance.{_EXT.get(media, 'wav')}", audio, media)}
        url = join_audio_path(self.conn.base_url, "audio/transcriptions")
        headers = auth_headers(self.conn)
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await send_with_retry(lambda: client.post(url, headers=headers, data=data, files=files),
                                         delays=self.retry_delays)
        res = self._parse(resp, words)
        if res.dur is None:
            res.dur = audio_ms(audio, media) or None
        log.debug("stt %s: %d bytes → %d chars, %d words", self.name, len(audio), len(res.text), len(res.words))
        return res

    @staticmethod
    def _parse(resp: httpx.Response, words: bool) -> SttResult:
        if "json" not in resp.headers.get("content-type", ""):
            return SttResult(text=(resp.text or "").strip())  # response_format=text
        try:
            body = resp.json()
        except ValueError:
            raise speech_error("invalid_response", detail="not json") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise speech_error("invalid_response", detail="no text field")
        dur = body.get("duration")
        res = SttResult(text=body["text"].strip(), language=body.get("language") if isinstance(body.get("language"), str) else None,
                        dur=round(float(dur) * 1000) if isinstance(dur, (int, float)) else None)
        if words:
            res.words = _words(body.get("words"))
            if not res.words and res.text:
                raise speech_error("unsupported", public="识别服务没有返回字级时间戳",
                                   detail="verbose_json without words")
        return res


def make_stt(conn: ResolvedConnection, binding: RoleBinding) -> SttPort:
    """``name`` is ``"<connection id>:<model>"`` (shown in ``ready.stt``)."""
    if conn.kind == "anthropic":
        raise speech_error("unsupported", public="Anthropic 接口没有语音识别")
    language = binding.language or "zh"
    from ..tts import vendor_dashscope

    if vendor_dashscope.is_dashscope_asr(conn, binding.model):
        return vendor_dashscope.DashScopeStt(conn, binding.model, language=language)
    return OpenAICompatStt(conn, binding.model, language=language)


__all__ = ["MAX_AUDIO_BYTES", "MAX_AUDIO_MS", "OpenAICompatStt", "ProviderError", "make_stt"]
