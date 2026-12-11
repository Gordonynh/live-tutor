"""A local mock of the two provider protocols (v0.4, docs/V04-ARCH.md §8). No keys, no network.

One server, two prefixes:

* ``/anthropic`` — Anthropic Messages API: ``GET /v1/models`` (cursor pagination, ``capabilities``),
  ``POST /v1/messages`` (plain and ``stream: true`` server-sent events), error bodies.
  Base URL for a connection: ``http://127.0.0.1:<port>/anthropic`` (the SDK appends ``/v1/...``).
* ``/openai/v1`` — OpenAI-compatible API: ``GET /models``, ``POST /chat/completions`` (plain and
  streamed chunks ending in ``data: [DONE]``), ``POST /audio/speech``, ``POST /audio/transcriptions``
  (``json`` / ``text`` / ``verbose_json`` with ``timestamp_granularities[]=word``).
  Base URL: ``http://127.0.0.1:<port>/openai/v1``.

Wire shapes follow the official references (checked 2026-12-10):
https://platform.claude.com/docs/en/api/models-list, https://platform.claude.com/docs/en/build-with-claude/streaming,
https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create,
https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create.
The chat-completions chunk shape is the long-standing one (not re-fetched; DeepTutor's parser reads the same fields).

Behaviour is driven by a mutable ``MockConfig`` (``server.cfg``): the reply text, injected failures,
which models exist. Every request is appended to ``cfg.log`` (method, path, auth header present /
correct, JSON body or form fields — never the key itself), so tests can assert what was sent.

Speech is deterministic: ``/audio/speech`` returns WAV silence (or MP3 frames of silence) 180 ms per
spoken character and remembers ``sha256(audio) → text``; ``/audio/transcriptions`` of that audio
returns the text, one word per character (CJK) or per Latin token, evenly spaced over the clip. So a
TTS → align round trip can be tested without any real model.

Run by hand for the web page (non-default port, nothing else on it):
    scripts/py python -m tutor.testing.provider_mock --port 7871 [--scenario cube[,series,…]]
``--scenario cube`` scripts the chat answers and what the STT "hears" from a microphone
(``tutor.testing.scenarios``) so the browser flow test can prepare and answer a new problem. Any
scenario of ``tutor.testing.scenarios.SCENARIOS`` works (v0.5 adds ``series``, ``ineq``, …); a comma
list serves several at once, each request going to the scenario whose problem it quotes, so one mock
runs every browser flow test (``pnpm test:e2e`` expects ``cube,series``).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import re
import threading
import time
import uuid
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse

KEY = "lt-mock-key"  # the only key the mock accepts; not a real credential

# FIX4 #8: these models always think (Opus 5.5 cannot turn thinking off) and the thinking tokens
# count toward ``max_tokens``; display defaults to "omitted", so the thinking block's text is empty.
ANTHROPIC_MODELS = [
    {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "max_input_tokens": 1_000_000, "max_tokens": 128_000,
     "image_input": True, "effort": True, "thinking": True},
    {"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5", "max_input_tokens": 1_000_000, "max_tokens": 128_000,
     "image_input": True, "effort": True, "thinking": True},
    {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "max_input_tokens": 1_000_000, "max_tokens": 128_000,
     "image_input": True, "effort": True, "thinking": True},
]
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
THINKING_BY_EFFORT = {"low": 40, "medium": 150, "high": 600, "xhigh": 1500, "max": 3000}
REASONING_OPENAI = {"deepseek-reasoner", "o4-mini", "gpt-5", "gpt-5-mini"}  # reasoning_content / hidden reasoning first
OPENAI_OUTPUT_CAPS = {"deepseek-chat": 8192, "deepseek-reasoner": 65536}  # 400 above these (DeepSeek's range error)


def anthropic_capabilities(m: dict[str, Any]) -> dict[str, Any]:
    """The ``capabilities`` tree of the Models API: ``supported`` at every leaf
    (https://platform.claude.com/docs/en/api/models-list, checked 2026-12-10)."""
    def leaf(v: bool) -> dict[str, bool]:
        return {"supported": bool(v)}

    thinking = bool(m.get("thinking"))
    effort = bool(m.get("effort"))
    return {
        "batch": leaf(True), "citations": leaf(True), "code_execution": leaf(True),
        "image_input": leaf(m.get("image_input")), "pdf_input": leaf(m.get("image_input")),
        "structured_outputs": leaf(True),
        "thinking": {"supported": thinking, "types": {"enabled": leaf(False), "adaptive": leaf(thinking)}},
        "effort": {"supported": effort, **{lvl: leaf(effort) for lvl in EFFORT_LEVELS}},
        "context_management": {"supported": True, "clear_thinking_20251015": leaf(True),
                               "clear_tool_uses_20250919": leaf(True), "compact_20260112": leaf(True)},
    }
OPENAI_MODELS = ["deepseek-chat", "qwen-vl-max", "tts-1", "gpt-4o-mini-tts", "whisper-1", "gpt-4o-transcribe",
                 "text-embedding-3-small"]
JSON_ONLY_STT = {"gpt-4o-transcribe", "gpt-4o-mini-transcribe"}  # per the transcription reference
MS_PER_CHAR = 180


@dataclass
class MockConfig:
    reply: str | Callable[[dict[str, Any]], str] = "好。"
    chunk_chars: int = 4  # streamed delta size
    delay_s: float = 0.0  # before the first byte
    # Failures: path suffix ("/v1/messages", "/chat/completions", "/models", "/audio/speech", ...) →
    # list of statuses served in order before succeeding (e.g. [429, 529]).
    fail: dict[str, list[int]] = field(default_factory=dict)
    retry_after: str | None = "0"
    stream_error_after: int | None = None  # anthropic: send an overloaded error event after N deltas
    refuse: bool = False  # anthropic: stop_reason "refusal"; openai: finish_reason "content_filter"
    models_status: int | None = None  # force a status on GET models (404 → "listing not supported")
    page_size: int = 2  # anthropic model pages, to exercise pagination
    anthropic_models: list[dict[str, Any]] = field(default_factory=lambda: [dict(m) for m in ANTHROPIC_MODELS])
    openai_models: list[str] = field(default_factory=lambda: list(OPENAI_MODELS))
    transcript: str | None = None  # when set, every transcription returns this text (overrides `spoken`)
    heard: str | None = None  # transcript of audio the mock did not synthesize (a microphone recording)
    spoken: dict[str, str] = field(default_factory=dict)  # sha256(audio) -> text
    log: list[dict[str, Any]] = field(default_factory=list)
    scenario: str | None = None  # name of the scripted scenario (tutor.testing.scenarios), for /_mock/info
    scenarios: list[str] = field(default_factory=list)  # every scenario served (``--scenario a,b``)
    problems: dict[str, str] = field(default_factory=dict)  # scenario -> its problem text, for /_mock/info
    # FIX4 #8: tokens a thinking / reasoning model spends before its text; they count toward the
    # request's max_tokens. None: by effort (``THINKING_BY_EFFORT``; Opus 5.5's default is medium).
    # Text costs one token per character (a conservative CJK estimate).
    thinking_tokens: int | None = None

    def thinking_for(self, effort: str | None) -> int:
        if self.thinking_tokens is not None:
            return self.thinking_tokens
        return THINKING_BY_EFFORT.get(effort or "medium", THINKING_BY_EFFORT["medium"])

    def take_failure(self, path: str) -> int | None:
        for suffix, codes in self.fail.items():
            if path.endswith(suffix) and codes:
                return codes.pop(0)
        return None


def _reply(cfg: MockConfig, body: dict[str, Any]) -> str:
    return cfg.reply(body) if callable(cfg.reply) else cfg.reply


def _chunks(text: str, n: int) -> list[str]:
    return [text[i:i + n] for i in range(0, len(text), n)] or [""]


def _spoken_chars(text: str) -> int:
    return max(1, sum(1 for ch in text if ch.isalnum()))


def wav_silence(ms: int, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * (rate * ms // 1000))
    return buf.getvalue()


def mp3_silence(ms: int) -> bytes:
    """MPEG-1 Layer III, 128 kbit/s, 44.1 kHz frames with an empty payload: enough for a duration
    read from the frame headers (tutor.tts.mp3), not for a decoder."""
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)  # 417 bytes = 144 * 128000 / 44100
    n = max(1, round(ms / (1152 / 44100 * 1000)))
    return frame * n


def wav_ms(data: bytes) -> int | None:
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            return round(w.getnframes() * 1000 / w.getframerate())
    except (wave.Error, EOFError):
        return None


def word_times(text: str, total_ms: int) -> list[dict[str, Any]]:
    tokens = re.findall(r"[A-Za-z0-9]+|[^\sA-Za-z0-9，。、！？；：,.!?;:]", text)
    if not tokens:
        return []
    step = total_ms / len(tokens)
    return [{"word": t, "start": round(i * step / 1000, 3), "end": round((i + 1) * step / 1000, 3)}
            for i, t in enumerate(tokens)]


def make_app(cfg: MockConfig) -> FastAPI:
    app = FastAPI(title="lt-provider-mock")

    def record(request: Request, body: Any, auth_ok: bool) -> None:
        cfg.log.append({"method": request.method, "path": request.url.path, "auth_ok": auth_ok,
                        "query": dict(request.query_params), "body": body,
                        "headers": {k: v for k, v in request.headers.items()
                                    if k.lower() not in ("authorization", "x-api-key", "api-key")}})

    # ------------------------------------------------------------------ test hooks (not a vendor API)

    @app.get("/_mock/info")
    async def info():
        out: dict[str, Any] = {"scenario": cfg.scenario, "scenarios": cfg.scenarios or ([cfg.scenario] if cfg.scenario else []),
                               "key_hint": "lt-mock-key"}
        if cfg.scenario and cfg.scenario in cfg.problems:
            out["problem"] = cfg.problems[cfg.scenario]
        if cfg.problems:
            out["problems"] = cfg.problems
        return out

    @app.get("/_mock/log")
    async def calls():
        """Method and path of every request so far (a browser test asserts which APIs were used)."""
        return [{"method": e["method"], "path": e["path"], "auth_ok": e["auth_ok"]} for e in cfg.log]

    # ------------------------------------------------------------------ Anthropic

    def a_error(status: int, etype: str, message: str) -> JSONResponse:
        headers = {"retry-after": cfg.retry_after} if status == 429 and cfg.retry_after is not None else {}
        return JSONResponse({"type": "error", "error": {"type": etype, "message": message}},
                            status_code=status, headers=headers)

    _A_TYPES = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
                404: "not_found_error", 413: "request_too_large", 429: "rate_limit_error", 500: "api_error",
                529: "overloaded_error"}

    def a_auth(request: Request) -> bool:
        bearer = request.headers.get("authorization", "")
        return request.headers.get("x-api-key") == KEY or bearer == f"Bearer {KEY}"

    @app.get("/anthropic/v1/models")
    async def a_models(request: Request):
        ok = a_auth(request)
        record(request, None, ok)
        if not ok:
            return a_error(401, "authentication_error", "invalid x-api-key")
        if cfg.models_status:
            return a_error(cfg.models_status, _A_TYPES.get(cfg.models_status, "api_error"), "forced")
        rows = [{"type": "model", "id": m["id"], "display_name": m["display_name"],
                 "created_at": "2026-09-21T00:00:00Z", "max_input_tokens": m["max_input_tokens"],
                 "max_tokens": m["max_tokens"], "capabilities": anthropic_capabilities(m)}
                for m in cfg.anthropic_models]
        after = request.query_params.get("after_id")
        limit = int(request.query_params.get("limit") or cfg.page_size)
        start = next((i + 1 for i, r in enumerate(rows) if r["id"] == after), 0) if after else 0
        page = rows[start:start + min(limit, cfg.page_size)]
        return {"data": page, "has_more": start + len(page) < len(rows),
                "first_id": page[0]["id"] if page else None, "last_id": page[-1]["id"] if page else None}

    @app.post("/anthropic/v1/messages")
    async def a_messages(request: Request):
        body = await request.json()
        ok = a_auth(request)
        record(request, body, ok)
        if not ok:
            return a_error(401, "authentication_error", "invalid x-api-key")
        status = cfg.take_failure("/v1/messages")
        if status:
            return a_error(status, _A_TYPES.get(status, "api_error"), "injected failure")
        if not request.headers.get("anthropic-version"):
            return a_error(400, "invalid_request_error", "anthropic-version header is required")
        model = body.get("model", "")
        spec = next((m for m in cfg.anthropic_models if m["id"] == model), None)
        if spec is None:
            return a_error(404, "not_found_error", f"model: {model}")
        if body.get("temperature") is not None and model.startswith("claude-opus-5"):
            return a_error(400, "invalid_request_error", "temperature is not supported for this model")
        thinks = bool(spec.get("thinking"))
        if thinks and (body.get("thinking") or {}).get("type") in ("disabled", "enabled"):
            return a_error(400, "invalid_request_error", "thinking: only adaptive thinking is supported for this model")
        max_tokens = body.get("max_tokens")
        if not isinstance(max_tokens, int) or max_tokens < 1 or max_tokens > spec["max_tokens"]:
            return a_error(400, "invalid_request_error", f"max_tokens: must be between 1 and {spec['max_tokens']}")
        text = "" if cfg.refuse else _reply(cfg, body)
        stop = "refusal" if cfg.refuse else "end_turn"
        think = min(cfg.thinking_for((body.get("output_config") or {}).get("effort")), max_tokens) if thinks else 0
        if think + len(text) > max_tokens:  # thinking counts toward max_tokens: the text is cut
            text, stop = text[:max(0, max_tokens - think)], "max_tokens"
        mid = f"msg_{uuid.uuid4().hex[:24]}"
        usage = {"input_tokens": 25, "output_tokens": max(1, think + len(text))}
        signature = hashlib.sha256(mid.encode()).hexdigest()
        if not body.get("stream"):
            await asyncio.sleep(cfg.delay_s)
            content = [{"type": "thinking", "thinking": "", "signature": signature}] if thinks else []
            if text:
                content.append({"type": "text", "text": text})
            return {"id": mid, "type": "message", "role": "assistant", "model": model, "content": content,
                    "stop_reason": stop, "stop_sequence": None, "usage": usage}

        async def events():
            def ev(name: str, data: dict[str, Any]) -> bytes:
                return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()

            await asyncio.sleep(cfg.delay_s)
            yield ev("message_start", {"type": "message_start", "message": {
                "id": mid, "type": "message", "role": "assistant", "content": [], "model": model,
                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 25, "output_tokens": 1}}})
            idx = 0
            if thinks:  # display "omitted": an empty thinking block with its signature, then the text
                yield ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {
                    "type": "thinking", "thinking": "", "signature": ""}})
                yield ev("ping", {"type": "ping"})
                yield ev("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                 "delta": {"type": "signature_delta", "signature": signature}})
                yield ev("content_block_stop", {"type": "content_block_stop", "index": 0})
                idx = 1
            yield ev("content_block_start", {"type": "content_block_start", "index": idx,
                                             "content_block": {"type": "text", "text": ""}})
            if not thinks:
                yield ev("ping", {"type": "ping"})
            for i, part in enumerate(_chunks(text, cfg.chunk_chars)):
                if cfg.stream_error_after is not None and i == cfg.stream_error_after:
                    yield ev("error", {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
                    return
                if part:
                    yield ev("content_block_delta", {"type": "content_block_delta", "index": idx,
                                                     "delta": {"type": "text_delta", "text": part}})
            yield ev("content_block_stop", {"type": "content_block_stop", "index": idx})
            yield ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                       "usage": {"output_tokens": usage["output_tokens"]}})
            yield ev("message_stop", {"type": "message_stop"})

        return StreamingResponse(events(), media_type="text/event-stream")

    # ------------------------------------------------------------------ OpenAI-compatible

    def o_error(status: int, message: str, code: str | None = None) -> JSONResponse:
        headers = {"retry-after": cfg.retry_after} if status == 429 and cfg.retry_after is not None else {}
        etype = {401: "invalid_request_error", 429: "rate_limit_exceeded"}.get(status, "invalid_request_error")
        return JSONResponse({"error": {"message": message, "type": etype, "param": None, "code": code}},
                            status_code=status, headers=headers)

    def o_auth(request: Request) -> bool:
        return request.headers.get("authorization") == f"Bearer {KEY}"

    @app.get("/openai/v1/models")
    async def o_models(request: Request):
        ok = o_auth(request)
        record(request, None, ok)
        if not ok:
            return o_error(401, "Incorrect API key provided.", "invalid_api_key")
        if cfg.models_status:
            return o_error(cfg.models_status, "forced")
        return {"object": "list", "data": [{"id": m, "object": "model", "created": 1_760_000_000, "owned_by": "mock"}
                                           for m in cfg.openai_models]}

    @app.post("/openai/v1/chat/completions")
    async def o_chat(request: Request):
        body = await request.json()
        ok = o_auth(request)
        record(request, body, ok)
        if not ok:
            return o_error(401, "Incorrect API key provided.", "invalid_api_key")
        status = cfg.take_failure("/chat/completions")
        if status:
            return o_error(status, "injected failure")
        model = body.get("model", "")
        if model not in cfg.openai_models:
            return o_error(404, f"The model `{model}` does not exist.", "model_not_found")
        limit = body.get("max_completion_tokens") or body.get("max_tokens")
        cap = OPENAI_OUTPUT_CAPS.get(model)
        if cap is not None and isinstance(limit, int) and limit > cap:  # DeepSeek's wording
            return o_error(400, f"Invalid max_tokens value, the valid range of max_tokens is [1, {cap}]")
        reasoning = model in REASONING_OPENAI
        if body.get("reasoning_effort") is not None and not reasoning:
            return o_error(400, "Unrecognized request argument supplied: reasoning_effort")
        text = "" if cfg.refuse else _reply(cfg, body)
        finish = "content_filter" if cfg.refuse else "stop"
        think = cfg.thinking_for(body.get("reasoning_effort")) if reasoning else 0
        if isinstance(limit, int):  # FIX4 #8: reasoning tokens count toward the limit
            think = min(think, limit)
            if think + len(text) > limit:
                text, finish = text[:max(0, limit - think)], "length"
        cid, created = f"chatcmpl-{uuid.uuid4().hex[:20]}", int(time.time())
        n_out = max(1, think + len(text))
        usage = {"prompt_tokens": 25, "completion_tokens": n_out, "total_tokens": 25 + n_out}
        if reasoning:
            usage["completion_tokens_details"] = {"reasoning_tokens": think}
        if not body.get("stream"):
            await asyncio.sleep(cfg.delay_s)
            message: dict[str, Any] = {"role": "assistant", "content": text}
            if model == "deepseek-reasoner":
                message["reasoning_content"] = "嗯" * think
            return {"id": cid, "object": "chat.completion", "created": created, "model": model,
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}], "usage": usage}

        async def chunks():
            def ch(delta: dict[str, Any], finish_reason: str | None) -> bytes:
                data = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
                return f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode()

            await asyncio.sleep(cfg.delay_s)
            yield ch({"role": "assistant", "content": ""}, None)
            if model == "deepseek-reasoner" and think:  # the chain of thought comes first, in its own field
                for part in _chunks("嗯" * think, 64):
                    yield ch({"reasoning_content": part}, None)
            for part in _chunks(text, cfg.chunk_chars):
                if part:
                    yield ch({"content": part}, None)
            yield ch({}, finish)
            if (body.get("stream_options") or {}).get("include_usage"):
                data = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                        "choices": [], "usage": usage}
                yield f"data: {json.dumps(data)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    @app.post("/openai/v1/audio/speech")
    async def o_speech(request: Request):
        body = await request.json()
        ok = o_auth(request)
        record(request, body, ok)
        if not ok:
            return o_error(401, "Incorrect API key provided.", "invalid_api_key")
        status = cfg.take_failure("/audio/speech")
        if status:
            return o_error(status, "injected failure")
        if body.get("model") not in cfg.openai_models or "tts" not in str(body.get("model")):
            return o_error(400, "model does not support speech")
        text = str(body.get("input") or "")
        if not text or len(text) > 4096:
            return o_error(400, "input must be 1..4096 characters")
        ms = _spoken_chars(text) * MS_PER_CHAR
        fmt = body.get("response_format") or "mp3"
        if fmt == "wav":
            audio, mime = wav_silence(ms, 24000), "audio/wav"
        elif fmt == "mp3":
            audio, mime = mp3_silence(ms), "audio/mpeg"
        elif fmt == "pcm":
            audio, mime = wav_silence(ms, 24000)[44:], "audio/pcm"
        else:
            return o_error(400, f"response_format {fmt} not supported by the mock")
        cfg.spoken[hashlib.sha256(audio).hexdigest()] = text
        return Response(audio, media_type=mime)

    @app.post("/openai/v1/audio/transcriptions")
    async def o_transcribe(request: Request):
        form = await request.form()
        upload = form.get("file")
        fields = {k: v for k, v in form.multi_items() if k != "file"}
        ok = o_auth(request)
        record(request, fields, ok)
        if not ok:
            return o_error(401, "Incorrect API key provided.", "invalid_api_key")
        status = cfg.take_failure("/audio/transcriptions")
        if status:
            return o_error(status, "injected failure")
        if upload is None or isinstance(upload, str):
            return o_error(400, "file is required")
        audio = await upload.read()
        model = str(fields.get("model") or "")
        fmt = str(fields.get("response_format") or "json")
        grains = form.getlist("timestamp_granularities[]")
        if model not in cfg.openai_models:
            return o_error(404, f"The model `{model}` does not exist.", "model_not_found")
        if model in JSON_ONLY_STT and fmt != "json":
            return o_error(400, f"response_format '{fmt}' is not compatible with model '{model}'")
        if grains and fmt != "verbose_json":
            return o_error(400, "timestamp_granularities requires response_format=verbose_json")
        text = cfg.transcript if cfg.transcript is not None else (cfg.spoken.get(hashlib.sha256(audio).hexdigest()) or cfg.heard or "")
        ms = wav_ms(audio) or _spoken_chars(text) * MS_PER_CHAR
        if fmt == "text":
            return PlainTextResponse(text)
        if fmt == "json":
            return {"text": text}
        if fmt == "verbose_json":
            out: dict[str, Any] = {"task": "transcribe", "language": "chinese", "duration": ms / 1000, "text": text,
                                   "segments": [{"id": 0, "start": 0.0, "end": ms / 1000, "text": text}]}
            if "word" in grains:
                out["words"] = word_times(text, ms)
            return out
        return o_error(400, f"response_format {fmt} not supported by the mock")

    return app


class MockServer:
    """Runs the mock on 127.0.0.1 with an OS-chosen free port in a background thread."""

    def __init__(self, cfg: MockConfig | None = None, port: int = 0) -> None:
        import uvicorn

        self.cfg = cfg or MockConfig()
        self._server = uvicorn.Server(uvicorn.Config(make_app(self.cfg), host="127.0.0.1", port=port,
                                                     log_level="warning", lifespan="off"))
        self._thread = threading.Thread(target=self._server.run, name="lt-provider-mock", daemon=True)
        self.port = 0

    def start(self) -> "MockServer":
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("provider mock did not start")
            time.sleep(0.02)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        return self

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)

    def reset(self) -> None:
        fresh = MockConfig()
        for name in fresh.__dataclass_fields__:
            setattr(self.cfg, name, getattr(fresh, name))

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def anthropic_base(self) -> str:
        return f"{self.url}/anthropic"

    @property
    def openai_base(self) -> str:
        return f"{self.url}/openai/v1"


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m tutor.testing.provider_mock")
    ap.add_argument("--port", type=int, default=7871)
    from .scenarios import SCENARIOS, combined

    ap.add_argument("--scenario", metavar="NAME[,NAME…]",
                    help="scripted model answers and STT transcript (tutor.testing.scenarios): one of "
                         f"{', '.join(sorted(SCENARIOS))}, or a comma list served together")
    args = ap.parse_args()
    cfg = MockConfig()
    if args.scenario:
        names = [n.strip() for n in args.scenario.split(",") if n.strip()]
        bad = [n for n in names if n not in SCENARIOS]
        if not names or bad:
            ap.error(f"unknown scenario {', '.join(bad) or '(empty)'}; choose from {', '.join(sorted(SCENARIOS))}")
        first = SCENARIOS[names[0]]
        cfg.reply = first["reply"] if len(names) == 1 else combined(names)
        cfg.heard, cfg.scenario, cfg.scenarios = first["heard"], names[0], names
        cfg.problems = {n: SCENARIOS[n]["problem"] for n in names if SCENARIOS[n].get("problem")}
    srv = MockServer(cfg, port=args.port).start()
    print(f"provider mock on {srv.url}  key={KEY}  scenario={args.scenario or '-'}\n"
          f"  anthropic base_url {srv.anthropic_base}\n  openai base_url    {srv.openai_base}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
