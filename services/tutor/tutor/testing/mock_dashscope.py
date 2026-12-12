"""Wire-format mock of the Bailian (百炼 / DashScope) realtime recognition WebSocket (v0.7, docs/V05-ARCH.md §6.7,
WP7-F). No key, no network: one local server, ``ws://127.0.0.1:<port>/api-ws/v1/inference``.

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
    conn = ResolvedConnection(id="ds", name="ds", kind="openai", base_url=srv.base_url, api_key=KEY, preset="dashscope")
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse

from .provider_mock import KEY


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


def _event(event: str, task_id: str, payload: dict[str, Any] | None = None, **header: Any) -> str:
    return json.dumps({"header": {"event": event, "task_id": task_id, **header}, "payload": payload or {}},
                      ensure_ascii=False)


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
                if action == "run-task":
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
