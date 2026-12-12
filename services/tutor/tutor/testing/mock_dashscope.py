"""Wire-format mock of the Bailian (百炼 / DashScope) realtime recognition WebSocket (v0.7, docs/V05-ARCH.md §6.7,
WP7-F) and of CosyVoice streaming synthesis on the same endpoint (v0.8, WP8-A). No key, no network: one local
server, ``ws://127.0.0.1:<port>/api-ws/v1/inference``.

Protocol as ``tutor.tts.vendor_dashscope`` speaks it (Paraformer / Fun-ASR realtime, from the public client /
server event pages cited there):

    → (handshake)  Authorization: Bearer <key>          bad key: refused with HTTP 401
    → {"header": {"action": "run-task", "task_id", "streaming": "duplex"},
       "payload": {"model", "task_group": "audio", "task": "asr", "function": "recognition",
                   "parameters": {"format": "pcm" | "wav", "sample_rate": 16000, …}, "input": {}}}
    ← {"header": {"event": "task-started", "task_id"}, "payload": {}}
    → binary audio frames …
    ← {"header": {"event": "result-generated", "task_id"},
       "payload": {"output": {"sentence": {"sentence_id", "begin_time", "end_time", "text", "sentence_end"}}}}
    → {"header": {"action": "finish-task", "task_id"}, "payload": {"input": {}}}
    ← … remaining result-generated …, {"header": {"event": "task-finished", "task_id"}, "payload": {"output": {}}}
    ← {"header": {"event": "task-failed", "task_id", "error_code", "error_message"}, "payload": {}}

Partials are **replayed by bytes received**: ``DashScopeMockConfig.script`` is a list of ``Step(at, text, end)``;
once ``at`` audio bytes have arrived the mock sends ``text`` as the current sentence (``end`` settles it, and the
next step starts a new sentence). On ``finish-task`` every step not sent yet goes out, the open sentence is
settled, then ``task-finished``. Injected failures: refuse the handshake (``status``), ``task-failed`` on
``run-task`` (``fail_run``) or after N bytes (``fail_after``), or drop the socket after N bytes
(``drop_after``). The mock keeps byte counts and event names only (``cfg.log``): never the audio, never the key.

    srv = DashScopeMock(DashScopeMockConfig(script=[Step(3200, "为什么"), Step(9600, "为什么二面角是这个角", True)])).start()

v0.8 synthesis (CosyVoice, as ``tutor.tts.vendor_dashscope.DashScopeTts`` speaks it; client / server event pages cited
there):

    → {"header": {"action": "run-task", …}, "payload": {"task_group": "audio", "task": "tts",
       "function": "SpeechSynthesizer", "model": "cosyvoice-v2",
       "parameters": {"text_type": "PlainText", "voice", "format": "pcm" | "mp3" | "wav", "sample_rate",
                      "word_timestamp_enabled", "rate"?}, "input": {}}}
    ← task-started
    → {"header": {"action": "continue-task", …}, "payload": {"input": {"text": "…"}}}
    ← binary audio frames (``tts_chunk_bytes`` each) interleaved with
      {"header": {"event": "result-generated"}, "payload": {"output": {"sentence": {"index": 0, "begin_time",
       "end_time", "words": [{"text", "begin_time", "end_time"}]}}}}: once half-way (the words so far) and once at
       the end (all words: a later result repeats and extends the earlier one)
    → finish-task  ← task-finished
    ← task-failed after ``tts_fail_after`` audio bytes, or the socket dropped after ``tts_drop_after``

The audio is ``tts_ms_per_char`` ms per letter or digit of the text: silence (or a tone, ``tts_tone``) for pcm / wav,
MPEG frames of silence for mp3. Words: one per letter or digit, evenly spaced. The log keeps lengths, never text.
    conn = ResolvedConnection(id="ds", name="ds", kind="openai", base_url=srv.base_url, api_key=KEY, preset="dashscope")
"""

from __future__ import annotations

import asyncio
import json
import math
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse

from .provider_mock import KEY, mp3_silence, wav_silence


@dataclass
class Step:
    at: int  # audio bytes received before this partial goes out
    text: str  # the current sentence's text so far
    end: bool = False  # sentence_end: the sentence is settled; the next step opens a new one


@dataclass
class DashScopeMockConfig:
    script: list[Step] = field(default_factory=list)
    ms_per_byte: float = 1000 / 32000  # 16 kHz PCM16: begin / end times of sentences
    status: int | None = None  # refuse the handshake with this HTTP status
    fail_run: str | None = None  # task-failed with this error_code right after run-task
    fail_after: int | None = None  # task-failed (InternalError) once this many audio bytes arrived
    drop_after: int | None = None  # close the socket without an event once this many bytes arrived
    finish_delay_s: float = 0.0  # before answering finish-task
    models: tuple[str, ...] = ("paraformer-realtime-v2", "paraformer-realtime-8k-v2", "fun-asr-realtime")
    log: list[dict[str, Any]] = field(default_factory=list)  # {"event"|"action", "bytes", …}; no audio, no key
    # v0.8 CosyVoice synthesis
    tts_models: tuple[str, ...] = ("cosyvoice-v1", "cosyvoice-v2", "cosyvoice-v3")
    tts_ms_per_char: int = 180
    tts_chunk_bytes: int = 9600  # 200 ms of 24 kHz PCM16 per binary frame
    tts_first_delay_s: float = 0.0  # after continue-task, before the first frame
    tts_chunk_delay_s: float = 0.0  # between frames
    tts_fail_after: int | None = None  # task-failed once this many audio bytes went out
    tts_drop_after: int | None = None  # close the socket without an event once this many audio bytes went out
    tts_words: bool = True  # send result-generated with word timestamps
    tts_tone: bool = False


def _event(event: str, task_id: str, payload: dict[str, Any] | None = None, **header: Any) -> str:
    return json.dumps({"header": {"event": event, "task_id": task_id, **header}, "payload": payload or {}},
                      ensure_ascii=False)


def _letters(text: str) -> list[str]:
    return [ch for ch in text if ch.isalnum()]


def _tts_audio(text: str, cfg: DashScopeMockConfig, fmt: str, rate: int) -> bytes:
    ms = max(1, len(_letters(text))) * cfg.tts_ms_per_char
    if fmt == "mp3":
        return mp3_silence(ms)
    n = rate * ms // 1000
    if cfg.tts_tone:
        pcm = struct.pack(f"<{n}h", *(round(6000 * math.sin(2 * math.pi * 330 * i / rate)) for i in range(n)))
    else:
        pcm = b"\x00\x00" * n
    return pcm if fmt == "pcm" else wav_silence(ms, rate)[:44] + pcm


def _tts_words(text: str, cfg: DashScopeMockConfig, upto: int | None = None) -> list[dict[str, Any]]:
    letters = _letters(text)
    step = cfg.tts_ms_per_char
    rows = [{"text": ch, "begin_time": i * step, "end_time": (i + 1) * step} for i, ch in enumerate(letters)]
    return rows if upto is None else rows[:upto]


def make_app(cfg: DashScopeMockConfig) -> FastAPI:
    app = FastAPI(title="lt-dashscope-mock")

    @app.get("/_mock/log")
    async def calls():
        return cfg.log

    @app.get("/")
    async def root():
        return PlainTextResponse("dashscope realtime mock")

    @app.websocket("/api-ws/v1/inference")
    async def inference(ws: WebSocket):
        auth_ok = ws.headers.get("authorization") == f"Bearer {KEY}"
        status = cfg.status or (None if auth_ok else 401)
        cfg.log.append({"action": "connect", "auth_ok": auth_ok})
        if status:
            await _deny(ws, status)
            return
        await ws.accept()
        task_id = ""
        got = 0  # audio bytes received
        sent = 0  # script steps sent
        sentence = 0  # id of the open sentence
        open_text: str | None = None  # text of the open (unsettled) sentence
        start_byte = 0  # where the open sentence began
        tts: dict[str, Any] | None = None  # v0.8: the run-task parameters of a synthesis task
        spoken = 0  # audio bytes sent by a synthesis task

        def sentence_payload(text: str, end: bool) -> dict[str, Any]:
            return {"output": {"sentence": {
                "sentence_id": sentence, "begin_time": round(start_byte * cfg.ms_per_byte),
                "end_time": round(got * cfg.ms_per_byte) if end else None, "text": text, "sentence_end": end,
                "words": []}}, "usage": None}

        async def play(upto: int | None) -> None:
            """Send the steps whose ``at`` is reached (all of them when ``upto`` is None)."""
            nonlocal sent, sentence, open_text, start_byte
            while sent < len(cfg.script) and (upto is None or cfg.script[sent].at <= upto):
                step = cfg.script[sent]
                sent += 1
                await ws.send_text(_event("result-generated", task_id, sentence_payload(step.text, step.end)))
                cfg.log.append({"event": "result-generated", "bytes": got, "end": step.end, "chars": len(step.text)})
                if step.end:
                    sentence += 1
                    open_text = None
                    start_byte = got
                else:
                    open_text = step.text

        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    if not task_id:
                        await ws.send_text(_event("task-failed", "", error_code="InvalidParameter",
                                                  error_message="audio before run-task"))
                        await ws.close()
                        return
                    got += len(msg["bytes"])
                    cfg.log.append({"action": "audio", "bytes": len(msg["bytes"]), "total": got})
                    if cfg.drop_after is not None and got >= cfg.drop_after:
                        cfg.log.append({"event": "drop", "bytes": got})
                        await ws.close(code=1011)
                        return
                    if cfg.fail_after is not None and got >= cfg.fail_after:
                        await ws.send_text(_event("task-failed", task_id, error_code="InternalError",
                                                  error_message="injected failure"))
                        cfg.log.append({"event": "task-failed", "bytes": got})
                        await ws.close()
                        return
                    await play(got)
                    continue
                data = json.loads(msg.get("text") or "{}")
                header = data.get("header") or {}
                action = header.get("action")
                payload = data.get("payload") or {}
                if action == "run-task" and payload.get("task") == "tts":  # v0.8 CosyVoice
                    task_id = str(header.get("task_id") or "")
                    params = payload.get("parameters") or {}
                    cfg.log.append({"action": "run-task", "task": "tts", "model": payload.get("model"),
                                    "parameters": params, "streaming": header.get("streaming")})
                    bad = (cfg.fail_run or ("ModelNotFound" if payload.get("model") not in cfg.tts_models else None)
                           or ("InvalidParameter" if not params.get("voice") or params.get("format") not in
                               ("pcm", "mp3", "wav") or not isinstance(params.get("sample_rate"), int) else None))
                    if bad:
                        await ws.send_text(_event("task-failed", task_id, error_code=bad, error_message="refused"))
                        cfg.log.append({"event": "task-failed", "code": bad})
                        await ws.close()
                        return
                    tts = params
                    await ws.send_text(_event("task-started", task_id))
                    cfg.log.append({"event": "task-started"})
                elif action == "continue-task" and tts is not None:
                    text = str(((payload.get("input") or {}).get("text")) or "")
                    cfg.log.append({"action": "continue-task", "chars": len(text)})
                    audio = _tts_audio(text, cfg, tts["format"], tts["sample_rate"])
                    step = max(2, cfg.tts_chunk_bytes - cfg.tts_chunk_bytes % 2)
                    half = len(audio) // 2
                    told = False
                    if cfg.tts_first_delay_s:
                        await asyncio.sleep(cfg.tts_first_delay_s)
                    for off in range(0, len(audio), step):
                        if off and cfg.tts_chunk_delay_s:
                            await asyncio.sleep(cfg.tts_chunk_delay_s)
                        if cfg.tts_drop_after is not None and spoken >= cfg.tts_drop_after:
                            cfg.log.append({"event": "drop", "bytes": spoken})
                            await ws.close(code=1011)
                            return
                        if cfg.tts_fail_after is not None and spoken >= cfg.tts_fail_after:
                            await ws.send_text(_event("task-failed", task_id, error_code="InternalError",
                                                      error_message="injected failure"))
                            cfg.log.append({"event": "task-failed", "bytes": spoken})
                            await ws.close()
                            return
                        part = audio[off:off + step]
                        await ws.send_bytes(part)
                        spoken += len(part)
                        if cfg.tts_words and not told and off + step >= half and tts.get("word_timestamp_enabled"):
                            told = True
                            n = len(_letters(text)) // 2
                            if n:
                                await ws.send_text(_event("result-generated", task_id, {"output": {"sentence": {
                                    "index": 0, "begin_time": 0, "end_time": None,
                                    "words": _tts_words(text, cfg, n)}}}))
                    if cfg.tts_words and tts.get("word_timestamp_enabled"):
                        words = _tts_words(text, cfg)
                        await ws.send_text(_event("result-generated", task_id, {"output": {"sentence": {
                            "index": 0, "begin_time": 0, "end_time": words[-1]["end_time"] if words else 0,
                            "words": words}}, "usage": {"characters": len(text)}}))
                    cfg.log.append({"event": "audio", "bytes": spoken})
                elif action == "finish-task" and tts is not None:
                    cfg.log.append({"action": "finish-task", "task": "tts", "bytes": spoken})
                    await ws.send_text(_event("task-finished", task_id, {"output": {}, "usage": {"characters": 1}}))
                    cfg.log.append({"event": "task-finished", "bytes": spoken})
                    await ws.close()
                    return
                elif action == "run-task":
                    task_id = str(header.get("task_id") or "")
                    params = payload.get("parameters") or {}
                    cfg.log.append({"action": "run-task", "model": payload.get("model"), "parameters": params,
                                    "streaming": header.get("streaming")})
                    if cfg.fail_run or payload.get("model") not in cfg.models:
                        code = cfg.fail_run or "ModelNotFound"
                        await ws.send_text(_event("task-failed", task_id, error_code=code,
                                                  error_message="injected failure" if cfg.fail_run else "model"))
                        cfg.log.append({"event": "task-failed", "code": code})
                        await ws.close()
                        return
                    if params.get("format") not in ("pcm", "wav") or params.get("sample_rate") != 16000:
                        await ws.send_text(_event("task-failed", task_id, error_code="InvalidParameter",
                                                  error_message="format / sample_rate"))
                        await ws.close()
                        return
                    await ws.send_text(_event("task-started", task_id))
                    cfg.log.append({"event": "task-started"})
                elif action == "finish-task":
                    cfg.log.append({"action": "finish-task", "bytes": got})
                    if cfg.finish_delay_s:
                        await asyncio.sleep(cfg.finish_delay_s)
                    await play(None)
                    if open_text is not None:  # settle the sentence still open
                        await ws.send_text(_event("result-generated", task_id, sentence_payload(open_text, True)))
                    await ws.send_text(_event("task-finished", task_id, {"output": {}, "usage": {"duration": 1}}))
                    cfg.log.append({"event": "task-finished", "bytes": got})
                    await ws.close()
                    return
                else:
                    await ws.send_text(_event("task-failed", task_id, error_code="InvalidParameter",
                                              error_message="unknown action"))
                    await ws.close()
                    return
        except WebSocketDisconnect:
            return

    return app


async def _deny(ws: WebSocket, status: int) -> None:
    """Refuse the handshake with an HTTP status (falls back to a plain close, which is a 403)."""
    try:
        await ws.send_denial_response(PlainTextResponse("refused", status_code=status))
    except Exception:  # noqa: BLE001 - server without the denial extension
        await ws.close()


class DashScopeMock:
    """Runs the mock on 127.0.0.1 with an OS-chosen port in a background thread (like ``MockServer``)."""

    def __init__(self, cfg: DashScopeMockConfig | None = None, port: int = 0) -> None:
        import uvicorn

        self.cfg = cfg or DashScopeMockConfig()
        self._server = uvicorn.Server(uvicorn.Config(make_app(self.cfg), host="127.0.0.1", port=port,
                                                     log_level="warning", lifespan="off"))
        self._thread = threading.Thread(target=self._server.run, name="lt-dashscope-mock", daemon=True)
        self.port = 0

    def start(self) -> "DashScopeMock":
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("dashscope mock did not start")
            time.sleep(0.02)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        return self

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)

    def reset(self) -> None:
        fresh = DashScopeMockConfig()
        for name in fresh.__dataclass_fields__:
            setattr(self.cfg, name, getattr(fresh, name))

    @property
    def base_url(self) -> str:
        """What a 百炼 connection's base URL would be; ``ws_url`` turns it into ``ws://…/api-ws/v1/inference``."""
        return f"http://127.0.0.1:{self.port}/compatible-mode/v1"


__all__ = ["DashScopeMock", "DashScopeMockConfig", "Step", "make_app"]
