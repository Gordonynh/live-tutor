# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/audio.py (pcm_to_wav, _parse_pcm_content_type), DeepTutor 1.6.15.
# Kept the PCM → WAV wrapper and the PCM content-type parser; dropped the ffmpeg normalisation (we
# only accept WAV from the page); added duration helpers.
"""Audio containers for speech adapters: PCM → WAV, and the length of a clip (WAV or MP3)."""

from __future__ import annotations

import io
import wave

from .mp3 import mp3_duration_ms


def pcm_to_wav(audio: bytes, sample_rate: int = 24000, channels: int = 1) -> bytes:
    """Wrap 16-bit little-endian PCM in a WAV container a browser can play."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(audio)
    return out.getvalue()


def parse_pcm_type(content_type: str) -> tuple[int, int] | None:
    """``(sample_rate, channels)`` when ``content_type`` is raw PCM (``audio/pcm;rate=24000``), else None."""
    media, *params = (content_type or "").split(";")
    if media.strip().lower() not in {"audio/pcm", "audio/x-pcm", "audio/l16"}:
        return None
    rate, channels = 24000, 1
    for item in params:
        key, sep, value = item.strip().partition("=")
        if not sep:
            continue
        try:
            n = int(value.strip().strip('"'))
        except ValueError:
            continue
        if key.strip().lower() in {"rate", "sample-rate", "samplerate"} and n > 0:
            rate = n
        elif key.strip().lower() in {"channels", "channel"} and n > 0:
            channels = n
    return rate, channels


def wav_info(data: bytes) -> tuple[int, int, int, int] | None:
    """``(ms, sample_rate, channels, sample_width)`` of a WAV clip, or None when it is not one."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            rate = w.getframerate()
            return round(w.getnframes() * 1000 / rate), rate, w.getnchannels(), w.getsampwidth()
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def audio_ms(data: bytes, mime: str) -> int:
    """Length of a clip in ms from its container; 0 when unknown."""
    if not data:
        return 0
    media = (mime or "").split(";", 1)[0].strip().lower()
    if media in {"audio/wav", "audio/x-wav", "audio/wave"} or data[:4] == b"RIFF":
        info = wav_info(data)
        if info:
            return info[0]
    if media in {"audio/mpeg", "audio/mp3"} or data[:3] == b"ID3" or data[:1] == b"\xff":
        return mp3_duration_ms(data)
    return 0


def normalize_audio(data: bytes, content_type: str, fallback_mime: str) -> tuple[bytes, str]:
    """Raw PCM becomes WAV; JSON-labelled audio (some gateways) takes the requested format's type."""
    pcm = parse_pcm_type(content_type)
    if pcm:
        return pcm_to_wav(data, pcm[0], pcm[1]), "audio/wav"
    media = (content_type or "").split(";", 1)[0].strip().lower()
    if not media.startswith("audio/"):
        media = fallback_mime
    if media in {"audio/x-wav", "audio/wave"}:
        media = "audio/wav"
    if media == "audio/mp3":
        media = "audio/mpeg"
    return data, media
