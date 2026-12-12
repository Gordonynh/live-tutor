"""Wire-format mock of Doubao Speech (豆包语音) V3 one-way synthesis over SSE (v0.8, docs/V05-ARCH.md §6.7, WP8-A).
No key, no network: one local server, ``POST http://127.0.0.1:<port>/api/v3/tts/unidirectional/sse``.

Protocol as ``tutor.tts.vendor_volcengine.VolcengineTts`` speaks it (from the public V3 page cited there):

    → headers  X-Api-Key: <key>   X-Api-Resource-Id: seed-tts-1.0 | seed-tts-2.0 | …   X-Api-Request-Id
               bad key → HTTP 401 {"code": 45000010, …}; unknown resource → HTTP 403
    → {"user": {"uid"}, "req_params": {"text", "speaker",
       "audio_params": {"format": "pcm" | "mp3", "sample_rate", "enable_timestamp", "enable_subtitle",
                        "speech_rate"?}}}
    ← text/event-stream, one ``event: <n>`` + ``data: {json}`` record per event:
        352  {"code": 0, "message": "", "data": "<base64 audio>"}              (``chunk_bytes`` of audio each)
        351  {"code": 0, "message": "", "data": null,
              "sentence": {"text", "words": [{"word", "startTime", "endTime", "confidence"}]}}   (times in seconds)
        152  {"code": 20000000, "message": "OK", "data": null}                 (end of the stream)
      a failure mid-stream: {"code": 55000000, "message": "…", "data": null}

The audio is ``ms_per_char`` ms per letter or digit: silence (or a tone, ``tone``) for pcm, MPEG frames of silence
for mp3. The sentence event comes once, after the audio, when ``enable_timestamp`` or ``enable_subtitle`` is set.
Injected failures: ``status`` (refuse the request), ``fail_after`` (an error event once that many audio bytes went
out), ``drop_after`` (end the response without the 152 record). The log keeps lengths and flags, never text or key.

    srv = VolcengineMock().start()
    conn = ResolvedConnection(id="v", name="v", kind="openai", base_url=srv.base_url, api_key=KEY, preset="volcengine")
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from .provider_mock import KEY, mp3_silence

DONE = 20000000


@dataclass
class VolcengineMockConfig:
    resources: tuple[str, ...] = ("seed-tts-1.0", "seed-tts-2.0", "seed-icl-1.0")
    ms_per_char: int = 180
    chunk_bytes: int = 9600  # 200 ms of 24 kHz PCM16 per audio event
    first_delay_s: float = 0.0
    chunk_delay_s: float = 0.0
    status: int | None = None
    fail_after: int | None = None
    drop_after: int | None = None
    words: bool = True
    tone: bool = False
    log: list[dict[str, Any]] = field(default_factory=list)


def _letters(text: str) -> list[str]:
    return [ch for ch in text if ch.isalnum()]


def _audio(text: str, cfg: VolcengineMockConfig, fmt: str, rate: int) -> bytes:
    ms = max(1, len(_letters(text))) * cfg.ms_per_char
    if fmt == "mp3":
        return mp3_silence(ms)
    n = rate * ms // 1000
    if cfg.tone:
        return struct.pack(f"<{n}h", *(round(5000 * math.sin(2 * math.pi * 262 * i / rate)) for i in range(n)))
    return b"\x00\x00" * n


def _record(event: int, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def make_app(cfg: VolcengineMockConfig) -> FastAPI:
    app = FastAPI(title="lt-volcengine-mock")

    @app.get("/_mock/log")
    async def calls():
        return cfg.log

    @app.get("/")
    async def root():
        return PlainTextResponse("volcengine speech mock")

    @app.post("/api/v3/tts/unidirectional/sse")
    async def sse(request: Request):
        auth_ok = request.headers.get("x-api-key") == KEY
        resource = request.headers.get("x-api-resource-id") or ""
        try:
            body = await request.json()
        except ValueError:
            body = None
        req = (body or {}).get("req_params") if isinstance(body, dict) else None
        params = (req or {}).get("audio_params") or {}
        text = str((req or {}).get("text") or "")
        cfg.log.append({"action": "request", "auth_ok": auth_ok, "resource": resource,
                        "request_id": bool(request.headers.get("x-api-request-id")), "chars": len(text),
                        "speaker": bool((req or {}).get("speaker")), "audio_params": params})
        if cfg.status:
            return JSONResponse({"code": 55000000, "message": "injected"}, status_code=cfg.status)
        if not auth_ok:
            return JSONResponse({"code": 45000010, "message": "invalid api key"}, status_code=401)
        if resource not in cfg.resources:
            return JSONResponse({"code": 45000030, "message": "resource not granted"}, status_code=403)
        fmt, rate = params.get("format"), params.get("sample_rate")
        if not req or not text or not req.get("speaker") or fmt not in ("pcm", "mp3") or not isinstance(rate, int):
            return JSONResponse({"code": 40000000, "message": "bad request"}, status_code=400)
        audio = _audio(text, cfg, fmt, rate)
        want_words = cfg.words and (params.get("enable_timestamp") or params.get("enable_subtitle"))

        async def events():
            sent = 0
            step = max(2, cfg.chunk_bytes - cfg.chunk_bytes % 2)
            if cfg.first_delay_s:
                await asyncio.sleep(cfg.first_delay_s)
            for off in range(0, len(audio), step):
                if off and cfg.chunk_delay_s:
                    await asyncio.sleep(cfg.chunk_delay_s)
                if cfg.drop_after is not None and sent >= cfg.drop_after:
                    cfg.log.append({"event": "drop", "bytes": sent})
                    return
                if cfg.fail_after is not None and sent >= cfg.fail_after:
                    cfg.log.append({"event": "error", "bytes": sent})
                    yield _record(153, {"code": 55000000, "message": "injected failure", "data": None})
                    return
                part = audio[off:off + step]
                sent += len(part)
                yield _record(352, {"code": 0, "message": "", "data": base64.b64encode(part).decode("ascii")})
            if want_words:
                step_s = cfg.ms_per_char / 1000
                words = [{"word": ch, "startTime": round(i * step_s, 3), "endTime": round((i + 1) * step_s, 3),
                          "confidence": 0.9} for i, ch in enumerate(_letters(text))]
                yield _record(351, {"code": 0, "message": "", "data": None, "sentence": {"text": text, "words": words}})
            cfg.log.append({"event": "done", "bytes": sent})
            yield _record(152, {"code": DONE, "message": "OK", "data": None})

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


class VolcengineMock:
    """Runs the mock on 127.0.0.1 with an OS-chosen port in a background thread (like ``MockServer``)."""

    def __init__(self, cfg: VolcengineMockConfig | None = None, port: int = 0) -> None:
        import uvicorn

        self.cfg = cfg or VolcengineMockConfig()
        self._server = uvicorn.Server(uvicorn.Config(make_app(self.cfg), host="127.0.0.1", port=port,
                                                     log_level="warning", lifespan="off"))
        self._thread = threading.Thread(target=self._server.run, name="lt-volcengine-mock", daemon=True)
        self.port = 0

    def start(self) -> "VolcengineMock":
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("volcengine mock did not start")
            time.sleep(0.02)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        return self

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)

    def reset(self) -> None:
        fresh = VolcengineMockConfig()
        for name in fresh.__dataclass_fields__:
            setattr(self.cfg, name, getattr(fresh, name))

    @property
    def base_url(self) -> str:
        """A Doubao Speech connection's base URL; the adapter appends ``tts/unidirectional/sse``."""
        return f"http://127.0.0.1:{self.port}/api/v3"


__all__ = ["DONE", "VolcengineMock", "VolcengineMockConfig", "make_app"]
