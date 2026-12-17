"""A local mock of the two provider protocols (v0.4, docs/V04-ARCH.md §8). No keys, no network.

One server, two prefixes:

* ``/anthropic`` — Anthropic Messages API: ``GET /v1/models`` (cursor pagination, ``capabilities``),
  ``POST /v1/messages`` (plain and ``stream: true`` server-sent events), error bodies.
  Base URL for a connection: ``http://127.0.0.1:<port>/anthropic`` (the SDK appends ``/v1/...``).
* ``/openai/v1`` — OpenAI-compatible API: ``GET /models``, ``POST /chat/completions`` (plain and
  streamed chunks ending in ``data: [DONE]``), ``POST /audio/speech``, ``POST /audio/transcriptions``
  (``json`` / ``text`` / ``verbose_json`` with ``timestamp_granularities[]=word``).
  Base URL: ``http://127.0.0.1:<port>/openai/v1``.
* v0.7: ``WS /openai/v1/realtime?intent=transcription`` — the realtime transcription session
  (``tutor.voice.stream_stt.OpenAIRealtimeStt``): ``session.created`` → ``session.update`` →
  ``session.updated``; ``input_audio_buffer.append`` (base64 PCM16 at the configured rate);
  ``input_audio_buffer.commit``; ``input_audio_buffer.committed``,
  ``conversation.item.input_audio_transcription.delta`` / ``.completed`` / ``.failed``, ``error`` events.
  With server VAD, ``cfg.rt_segments`` replays partial transcripts by audio received (a scripted pause after
  that many ms commits a segment: ``speech_stopped`` → ``committed`` → deltas → ``completed``); the final
  ``commit`` transcribes the rest of ``cfg.transcript`` / ``cfg.heard``. Failures: handshake refused
  (``rt_status``, or a bad key → 401), an ``error`` event or a dropped socket after N audio bytes
  (``rt_error_after`` / ``rt_drop_after``), a ``.failed`` item (``rt_fail_item``). Written from the realtime
  reference as remembered, not re-fetched (the pages were unreachable from this machine on 2026-12-11).
* v0.8 (WP8-A): ``POST /openai/v1/audio/speech`` with ``response_format: "pcm"`` answers with chunked transfer
  (``cfg.speech_chunk_bytes`` a chunk, optional ``speech_first_delay_s`` / ``speech_chunk_delay_s``), so a streaming
  client gets the first audio before the last; ``speech_drop_after`` breaks the connection after that many bytes,
  ``speech_pcm_rate`` / ``speech_pcm_type`` serve another rate or label, ``speech_tone`` a 220 Hz tone instead of
  silence (to check that chunks are put back together in order). ``POST /openai/v1/images/generations`` (for the
  optional generated pictures, WP8-G): ``{model, prompt, n, size, response_format?, quality?}`` →
  ``{created, data: [{b64_json | url, revised_prompt}]}``; the PNG is **deterministic** (colours and bands from
  ``sha256(model, prompt, size, i)``), ``url`` answers point at ``GET /_mock/images/<name>.png`` on the mock.
  Failures: ``cfg.fail["/images/generations"]`` statuses, ``image_refuse`` (400 ``content_policy_violation``),
  ``image_delay_s`` (for a client timeout). Models: ``cfg.image_models`` (not in ``GET /models``, so nothing picks
  an image model by itself; a test adds one to ``openai_models`` when it wants it discovered).

Wire shapes follow the official references (checked 2026-12-10):
https://platform.claude.com/docs/en/api/models-list, https://platform.claude.com/docs/en/build-with-claude/streaming,
https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create,
https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create.
The image endpoint follows https://developers.openai.com/api/reference/resources/images/methods/generate as remembered
(not re-fetched): sizes ``WxH`` (any up to 2048 on the mock, ``auto`` = 1024x1024), ``n`` 1–4, base64 by default.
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
runs every browser flow test (``pnpm test:e2e`` expects ``cube,series``; v1.1's ``v11-draw.spec.ts`` also wants
``live_draw``, ``tutor.testing.scenarios_v11``, so ``cube,series,live_draw`` serves them all).
v0.9c adds ``paper_split``, ``paper_split_bad`` and ``paper_tag`` (``tutor.testing.scenarios_v09``: the model pass over
a paper page and topic tagging), routed by their prompts' fixed phrases.
v1.3 adds ``agent`` (``tutor.testing.scenarios_v13``): scripted tool-call rounds for the chat loop, chosen by fixed
trigger phrases in the student's message (``apps/web/e2e/v13-agent.spec.ts`` wants ``cube,series,live_draw,agent``).
v1.4 adds ``practice`` (``tutor.testing.scenarios_v14``): the question pipeline's requests by their fixed phrases, served
together with ``agent`` (``apps/web/e2e/v14-practice.spec.ts`` wants ``cube,series,live_draw,agent,practice``).

v1.3 (WP13-1) tool calls on both protocols. ``cfg.agent`` (a ``tutor.testing.agent_script.AgentScript``, or
``POST /_mock/agent {"rounds": [...]}``; ``{}`` clears it) answers chat requests with scripted rounds: text, tool
calls, a finish reason and usage with cache counts. Anthropic: ``tool_use`` blocks whose input streams as
``input_json_delta`` pieces, ``stop_reason: "tool_use"``, ``cache_read_input_tokens`` /
``cache_creation_input_tokens``; a thinking model's round starts with a signed thinking block. OpenAI:
``delta.tool_calls`` pieces (optionally interleaved between parallel calls), ``finish_reason: "tool_calls"``,
``prompt_tokens_details.cached_tokens``. A script function may return ``None`` for the ordinary reply. Requests are
checked the way the APIs check them (written from the tool-use references as remembered, not re-fetched):
Anthropic — tool definitions need a name and an object ``input_schema``; a thinking model refuses a forced
``tool_choice`` (any / tool); every ``tool_use`` must be answered by ``tool_result`` blocks at the start of the next
user turn and every ``tool_result`` must answer one; with thinking, the last assistant turn that called tools must
start with a thinking block whose signature the mock issued. OpenAI — tools need ``type: function`` and a name;
``cfg.no_forced_tool_choice`` models (deepseek-reasoner) refuse a named ``tool_choice``; every ``tool_calls`` id must
be answered by a following ``tool`` message and every ``tool`` message must answer one; deepseek-reasoner wants
``reasoning_content`` back on assistant turns with calls.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import hashlib
import io
import json
import math
import re
import struct
import threading
import time
import uuid
import wave
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse

from .agent_script import AgentScript, anthropic_events, anthropic_message, openai_chunks, openai_message, script_from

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
REALTIME_STT = {"whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe"}  # transcription models of a realtime session
EMPTY_COMMIT = "input_audio_buffer_commit_empty"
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
    # v0.7 realtime transcription (WS /openai/v1/realtime)
    rt_segments: list[tuple[int, str]] = field(default_factory=list)  # (ms of audio received, text) server-VAD segments
    rt_rates: tuple[int, ...] = (24000,)  # audio/pcm rates the session accepts
    rt_status: int | None = None  # refuse the handshake with this status
    rt_error_after: int | None = None  # an error event once this many audio bytes arrived
    rt_drop_after: int | None = None  # close the socket without an event once this many audio bytes arrived
    rt_fail_item: bool = False  # the final item's transcription fails (.failed instead of .completed)
    rt_delay_s: float = 0.0  # before a committed item's deltas
    rt_log: list[dict[str, Any]] = field(default_factory=list)  # realtime events in / out: type and byte counts only
    # v0.8 streamed speech (response_format "pcm")
    speech_chunk_bytes: int = 4800  # 100 ms of 24 kHz PCM16 per chunk of the body
    speech_first_delay_s: float = 0.0  # before the first chunk
    speech_chunk_delay_s: float = 0.0  # between chunks
    speech_drop_after: int | None = None  # break the connection once this many PCM bytes went out
    speech_pcm_rate: int = 24000  # serve PCM at this rate (labelled ``audio/pcm;rate=…`` when not 24000)
    speech_pcm_type: str | None = None  # force this Content-Type on a pcm answer (e.g. "audio/mpeg")
    speech_tone: bool = False  # a 220 Hz tone instead of silence
    # v0.8 images (POST /openai/v1/images/generations)
    image_models: list[str] = field(default_factory=lambda: ["gpt-image-1", "dall-e-3"])
    image_delay_s: float = 0.0
    image_refuse: bool = False  # 400 content_policy_violation
    images: dict[str, bytes] = field(default_factory=dict)  # served by GET /_mock/images/<name>.png (url answers)
    # v1.3 tool calls (tutor.testing.agent_script)
    agent: AgentScript | None = None  # scripted rounds for chat requests
    agent_scenario: AgentScript | None = None  # v1.3 ``--scenario agent``: what ``POST /_mock/agent {}`` puts back
    no_forced_tool_choice: set[str] = field(default_factory=lambda: {"deepseek-reasoner"})  # refuse a named choice
    signatures: set[str] = field(default_factory=set)  # thinking signatures handed out (a replay must use one)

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


def pcm_audio(ms: int, rate: int = 24000, tone: bool = False) -> bytes:
    """PCM16LE mono: silence, or a 220 Hz tone at a quarter of full scale (deterministic)."""
    n = rate * ms // 1000
    if not tone:
        return b"\x00\x00" * n
    return struct.pack(f"<{n}h", *(round(8000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n)))


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def mock_png(seed: str, w: int, h: int) -> bytes:
    """A deterministic RGB PNG: a background colour and four horizontal bands, all taken from ``sha256(seed)``.
    Same seed and size → the same bytes."""
    d = hashlib.sha256(seed.encode("utf-8")).digest()
    bg = bytes(d[0:3])
    bands = [bytes(d[3 + 3 * k:6 + 3 * k]) for k in range(4)]
    rows = bytearray()
    for y in range(h):
        k = y * 9 // max(1, h)  # bands at the odd ninths
        rgb = bands[k // 2] if k % 2 == 1 and k // 2 < 4 else bg
        rows += b"\x00" + rgb * w
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(rows), 6))
            + _png_chunk(b"IEND", b""))


def word_times(text: str, total_ms: int) -> list[dict[str, Any]]:
    tokens = re.findall(r"[A-Za-z0-9]+|[^\sA-Za-z0-9，。、！？；：,.!?;:]", text)
    if not tokens:
        return []
    step = total_ms / len(tokens)
    return [{"word": t, "start": round(i * step / 1000, 3), "end": round((i + 1) * step / 1000, 3)}
            for i, t in enumerate(tokens)]


_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def anthropic_tool_problem(body: dict[str, Any], thinks: bool, signatures: set[str]) -> str | None:
    """The first thing the Messages API would refuse about tools in this request, else None."""
    tools = body.get("tools")
    if tools is not None:
        if not isinstance(tools, list):
            return "tools: Input should be a valid list"
        for i, t in enumerate(tools):
            if not isinstance(t, dict) or not _TOOL_NAME.match(str(t.get("name", ""))):
                return f"tools.{i}.name: String should match pattern '^[a-zA-Z0-9_-]{{1,64}}$'"
            schema = t.get("input_schema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                return f"tools.{i}.input_schema: input_schema must be a JSON Schema object of type 'object'"
    choice = body.get("tool_choice")
    if choice is not None:
        if not tools:
            return "tool_choice: tool_choice may only be specified while providing tools"
        if thinks and choice.get("type") in ("any", "tool"):
            return "Thinking may not be enabled when tool_choice forces tool use."
    messages = body.get("messages") or []
    last_caller = max((i for i, m in enumerate(messages) if m.get("role") == "assistant" and any(
        isinstance(b, dict) and b.get("type") == "tool_use" for b in m.get("content") or [])), default=None)
    # WP13-10: the thinking block is required only while the tool loop goes on. A later user message without
    # tool_result blocks starts a new turn, and thinking blocks of earlier turns may be left out (the API strips them).
    # V13-FIX1: so does a user message that carries the learner's words after the results of a terminal tool
    # (mastery_quiz ends the turn; its result travels with the reply). The real API accepted those requests with the
    # quiz call's thinking dropped (docs/handoff/V13-EVAL.md, question 1); only a message of tool results alone
    # continues the loop.
    turn_start = max((i for i, m in enumerate(messages) if m.get("role") == "user" and (
        not isinstance(m.get("content"), list)
        or any(isinstance(b, dict) and b.get("type") != "tool_result" for b in m["content"]))), default=-1)
    if last_caller is not None and last_caller < turn_start:
        last_caller = None
    for i, m in enumerate(messages):
        content = m.get("content") if isinstance(m.get("content"), list) else []
        if m.get("role") == "assistant":
            ids = [b.get("id") for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if not ids:
                continue
            if thinks and i == last_caller:
                first = content[0] if content else {}
                if first.get("type") not in ("thinking", "redacted_thinking"):
                    return (f"messages.{i}.content.0.type: Expected `thinking` or `redacted_thinking`, but found "
                            f"`{first.get('type')}`. When `thinking` is enabled, a final `assistant` message must start "
                            "with a thinking block")
                if first.get("type") == "thinking" and first.get("signature") not in signatures:
                    return f"messages.{i}.content.0: Invalid `signature` in `thinking` block"
            nxt = messages[i + 1] if i + 1 < len(messages) else None
            answered: list[Any] = []
            for b in (nxt.get("content") if nxt and isinstance(nxt.get("content"), list) else []):
                if not isinstance(b, dict) or b.get("type") != "tool_result":
                    break
                answered.append(b.get("tool_use_id"))
            if nxt is not None and (nxt.get("role") != "user" or set(ids) - set(answered)):
                return (f"messages.{i + 1}: `tool_use` ids were found without `tool_result` blocks immediately after: "
                        f"{', '.join(str(x) for x in ids if x not in answered)}")
        elif m.get("role") == "user":
            results = [b.get("tool_use_id") for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
            if not results:
                continue
            prev = messages[i - 1] if i > 0 else {}
            offered = {b.get("id") for b in (prev.get("content") if isinstance(prev.get("content"), list) else [])
                       if isinstance(b, dict) and b.get("type") == "tool_use"} if prev.get("role") == "assistant" else set()
            extra = [r for r in results if r not in offered]
            if extra:
                return f"messages.{i}.content: unexpected `tool_use_id` found in `tool_result` blocks: {extra[0]}"
    return None


def openai_tool_problem(body: dict[str, Any], forced_refused: bool) -> str | None:
    """The first thing a chat-completions endpoint would refuse about tools in this request, else None."""
    tools = body.get("tools")
    if tools is not None:
        if not isinstance(tools, list):
            return "Invalid type for 'tools': expected an array"
        for i, t in enumerate(tools):
            fn = t.get("function") if isinstance(t, dict) else None
            if not isinstance(t, dict) or t.get("type") != "function" or not isinstance(fn, dict) \
                    or not _TOOL_NAME.match(str(fn.get("name", ""))):
                return f"Invalid 'tools[{i}]': expected a function tool with a valid name"
    choice = body.get("tool_choice")
    if choice is not None and not tools:
        return "Invalid value for 'tool_choice': 'tool_choice' is only allowed when 'tools' are specified."
    if isinstance(choice, dict) and forced_refused:
        return "Thinking mode does not support this tool_choice"
    messages = body.get("messages") or []
    for i, m in enumerate(messages):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            ids = [c.get("id") for c in m["tool_calls"]]
            after = []
            for n in messages[i + 1:]:
                if n.get("role") != "tool":
                    break
                after.append(n.get("tool_call_id"))
            missing = [x for x in ids if x not in after]
            if missing:
                return ("An assistant message with 'tool_calls' must be followed by tool messages responding to each "
                        f"'tool_call_id'. The following tool_call_ids did not have response messages: {missing[0]}")
            if body.get("model") == "deepseek-reasoner" and not m.get("reasoning_content"):
                return "Missing `reasoning_content` field in the assistant message at message index " + str(i)
        if m.get("role") == "tool":
            j = i - 1
            while j >= 0 and messages[j].get("role") == "tool":
                j -= 1
            prev = messages[j] if j >= 0 else {}
            offered = {c.get("id") for c in prev.get("tool_calls") or []} if prev.get("role") == "assistant" else set()
            if m.get("tool_call_id") not in offered:
                return "Invalid parameter: messages with role 'tool' must be a response to a preceeding message with 'tool_calls'."
    return None


# V13-FIX1: the prep step of a request, by the sentence its prompt opens with (services/tutor/tutor/prep/prompts).
# Checked in this order: qa@v6 carries the stanza prompt, review@v1 quotes a stanza, the scheme prompt follows fig.
PREP_STEPS: tuple[tuple[str, str], ...] = (
    ("analyze", "这一步只读题"),
    ("review", "这一步只审稿"),
    ("qa", "这一步只写问答分支"),
    ("dual", "第二次独立读题"),
    ("stanza", "这一步只写一段讲稿"),
    ("scheme", "这一步只写课纲"),
    ("fig", "这一步只做一件事"),
    ("script", "这一步写**呈现层**"),
)


def prep_step(text: str) -> str | None:
    """``PREP_STEPS``' name for a request's JSON text, or None (a live answer, the agent loop, …)."""
    return next((name for name, marker in PREP_STEPS if marker in text), None)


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

    @app.post("/_mock/rt")
    async def rt_script(request: Request):
        """v0.7 browser tests script the realtime transcription mock: server-VAD segments, the transcript and
        injected failures (``error_after`` / ``drop_after`` bytes, ``fail_item``, handshake ``status``).
        Unknown keys are refused; ``{}`` resets the realtime fields and clears ``rt_log``."""
        body = await request.json()
        allowed = {"segments", "transcript", "error_after", "drop_after", "fail_item", "status", "delay_s"}
        if not isinstance(body, dict) or set(body) - allowed:
            return JSONResponse({"error": f"keys: {sorted(allowed)}"}, status_code=400)
        cfg.rt_segments = [(int(ms), str(text)) for ms, text in body.get("segments") or []]
        cfg.transcript = body.get("transcript")
        cfg.rt_error_after = body.get("error_after")
        cfg.rt_drop_after = body.get("drop_after")
        cfg.rt_fail_item = bool(body.get("fail_item", False))
        cfg.rt_status = body.get("status")
        cfg.rt_delay_s = float(body.get("delay_s", 0.0))
        cfg.rt_log.clear()
        return {"ok": True}

    @app.get("/_mock/rt")
    async def rt_events():
        """Realtime events in / out so far: type and audio byte counts only (no audio, no text)."""
        return cfg.rt_log[-2000:]

    @app.post("/_mock/speech")
    async def speech_script(request: Request):
        """v0.8 browser tests pace the streamed speech (``response_format: "pcm"``): ``first_delay_s`` before the
        first chunk, ``chunk_delay_s`` between chunks, ``chunk_bytes``, ``tone`` (a 220 Hz tone instead of silence,
        so the page has audible samples to measure). Unknown keys are refused; ``{}`` resets them."""
        body = await request.json()
        allowed = {"first_delay_s", "chunk_delay_s", "chunk_bytes", "tone"}
        if not isinstance(body, dict) or set(body) - allowed:
            return JSONResponse({"error": f"keys: {sorted(allowed)}"}, status_code=400)
        cfg.speech_first_delay_s = float(body.get("first_delay_s", 0.0))
        cfg.speech_chunk_delay_s = float(body.get("chunk_delay_s", 0.0))
        cfg.speech_chunk_bytes = int(body.get("chunk_bytes", 4800))
        cfg.speech_tone = bool(body.get("tone", False))
        return {"ok": True}

    scripted: dict[str, Any] = {}

    @app.post("/_mock/reply")
    async def reply_script(request: Request):
        """v0.8 browser tests: ``{"text": "..."}`` answers every chat request with this text (both protocols) until
        ``{}`` puts back the reply the mock started with (``--scenario``). Lets a test get a model answer for a
        prepared lesson (a live answer of p01) without a scenario of its own."""
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {"text"} or not isinstance(body.get("text", ""), str):
            return JSONResponse({"error": "keys: ['text']"}, status_code=400)
        if "text" in body:
            scripted.setdefault("reply", cfg.reply)
            cfg.reply = body["text"]
        elif "reply" in scripted:
            cfg.reply = scripted.pop("reply")
        return {"ok": True}

    @app.post("/_mock/agent")
    async def agent_script(request: Request):
        """v1.3: ``{"rounds": [{"text", "calls": [{"name", "args", "id"}], "finish", "usage", "reasoning", "pieces",
        "interleave"}, ...]}`` answers chat requests with these rounds in order (the last repeats); ``{}`` clears the
        script (back to the ``agent`` scenario's rounds when it is served). Answers ``{"ok": true, "served": n}`` with the number of rounds the previous script served."""
        body = await request.json()
        if not isinstance(body, dict) or set(body) - {"rounds"}:
            return JSONResponse({"error": "keys: ['rounds']"}, status_code=400)
        served = cfg.agent.served if cfg.agent is not None else 0
        try:
            cfg.agent = script_from(body["rounds"]) if body.get("rounds") else cfg.agent_scenario
        except (KeyError, TypeError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return {"ok": True, "served": served}

    @app.post("/_mock/images")
    async def images_script(request: Request):
        """v0.8 tests of generated pictures: ``listed`` puts the image models into ``GET /models`` (so the settings
        page can find one), ``delay_s`` delays each answer (a client timeout), ``refuse`` answers with a content-
        policy refusal. Unknown keys are refused; ``{}`` resets them (not listed, no delay, no refusal)."""
        body = await request.json()
        allowed = {"listed", "delay_s", "refuse"}
        if not isinstance(body, dict) or set(body) - allowed:
            return JSONResponse({"error": f"keys: {sorted(allowed)}"}, status_code=400)
        base = [m for m in cfg.openai_models if m not in cfg.image_models]
        cfg.openai_models = base + (list(cfg.image_models) if body.get("listed") else [])
        cfg.image_delay_s = float(body.get("delay_s", 0.0))
        cfg.image_refuse = bool(body.get("refuse", False))
        return {"ok": True}

    @app.get("/_mock/log")
    async def calls():
        """Method and path of every request so far (a browser test asserts which APIs were used)."""
        return [{"method": e["method"], "path": e["path"], "auth_ok": e["auth_ok"]} for e in cfg.log]

    @app.get("/_mock/prompts")
    async def prompts():
        """v1.1: the chat requests so far, each with the prompt it was rendered from when the system text names one in
        full-width brackets (``（live@v4）`` → ``live@v4``) and its message count; no text (the browser test of
        drawing in live answers asserts that a page without ``caps.draw`` is still asked with live@v3).
        V13-FIX1: also ``model`` and ``step``, the prep step a request belongs to (``prep_step``: analyze, fig, scheme,
        dual, stanza, qa, review, script; None for anything else), so a browser test can count a lesson's calls per
        step instead of hard-coding a total.
        V14-5: also ``practice``, the question pipeline's stage of the request (``scenarios_v14.practice_info``:
        explore, plan, question, repair, followup with whether the card's key was in it; None otherwise)."""
        from .scenarios_v11 import messages
        from .scenarios_v14 import practice_info

        out = []
        for e in cfg.log:
            if not (e["path"].endswith("/v1/messages") or e["path"].endswith("/chat/completions")):
                continue
            body = e["body"] if isinstance(e["body"], dict) else {}
            system, turns = messages(body)
            m = re.search(r"（([a-z_]+@v\d+)）", system)
            out.append({"path": e["path"], "prompt": m.group(1) if m else None, "messages": len(turns),
                        "model": body.get("model"), "step": prep_step(json.dumps(body, ensure_ascii=False)),
                        "practice": practice_info(body)})
        return out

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
        problem = anthropic_tool_problem(body, thinks, cfg.signatures)
        if problem:
            return a_error(400, "invalid_request_error", problem)
        scripted_round = cfg.agent.next(body) if cfg.agent is not None else None
        if scripted_round is not None:
            mid = f"msg_{uuid.uuid4().hex[:24]}"
            signature = hashlib.sha256(mid.encode()).hexdigest() if thinks else None
            if signature:
                cfg.signatures.add(signature)
            if not body.get("stream"):
                await asyncio.sleep(cfg.delay_s)
                return anthropic_message(scripted_round, model=model, mid=mid, signature=signature, script=cfg.agent)
            script_events = anthropic_events(scripted_round, model=model, mid=mid, signature=signature,
                                             chunk=cfg.chunk_chars, script=cfg.agent)

            async def scripted():
                await asyncio.sleep(cfg.delay_s)
                for name, data in script_events:
                    yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()

            return StreamingResponse(scripted(), media_type="text/event-stream")
        text = "" if cfg.refuse else _reply(cfg, body)
        stop = "refusal" if cfg.refuse else "end_turn"
        think = min(cfg.thinking_for((body.get("output_config") or {}).get("effort")), max_tokens) if thinks else 0
        if think + len(text) > max_tokens:  # thinking counts toward max_tokens: the text is cut
            text, stop = text[:max(0, max_tokens - think)], "max_tokens"
        mid = f"msg_{uuid.uuid4().hex[:24]}"
        usage = {"input_tokens": 25, "output_tokens": max(1, think + len(text))}
        signature = hashlib.sha256(mid.encode()).hexdigest()
        if thinks:
            cfg.signatures.add(signature)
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
        problem = openai_tool_problem(body, model in cfg.no_forced_tool_choice)
        if problem:
            return o_error(400, problem)
        scripted_round = cfg.agent.next(body) if cfg.agent is not None else None
        if scripted_round is not None:
            cid, created = f"chatcmpl-{uuid.uuid4().hex[:20]}", int(time.time())
            field_name = "reasoning_content" if model == "deepseek-reasoner" else None
            if field_name and not scripted_round.reasoning:  # the chain of thought a thinking model always writes
                scripted_round = replace(scripted_round, reasoning="嗯" * cfg.thinking_for(body.get("reasoning_effort")))
            if not body.get("stream"):
                await asyncio.sleep(cfg.delay_s)
                return openai_message(scripted_round, model=model, cid=cid, created=created,
                                      reasoning_field=field_name, script=cfg.agent)
            payloads = openai_chunks(scripted_round, model=model, cid=cid, created=created,
                                     include_usage=bool((body.get("stream_options") or {}).get("include_usage")),
                                     reasoning_field=field_name, chunk=cfg.chunk_chars, script=cfg.agent)

            async def scripted_chunks():
                await asyncio.sleep(cfg.delay_s)
                for data in payloads:
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
                yield b"data: [DONE]\n\n"

            return StreamingResponse(scripted_chunks(), media_type="text/event-stream")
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
        elif fmt == "pcm":  # v0.8: chunked, so a streaming client hears the start before the end
            rate = cfg.speech_pcm_rate
            audio = pcm_audio(ms, rate, cfg.speech_tone)
            mime = cfg.speech_pcm_type or ("audio/pcm" if rate == 24000 else f"audio/pcm;rate={rate}")
            cfg.spoken[hashlib.sha256(audio).hexdigest()] = text
            step = max(2, cfg.speech_chunk_bytes - cfg.speech_chunk_bytes % 2)

            async def body():
                if cfg.speech_first_delay_s:
                    await asyncio.sleep(cfg.speech_first_delay_s)
                for off in range(0, len(audio), step):
                    if off and cfg.speech_chunk_delay_s:
                        await asyncio.sleep(cfg.speech_chunk_delay_s)
                    if cfg.speech_drop_after is not None and off >= cfg.speech_drop_after:
                        raise ConnectionResetError("injected drop")  # the server aborts the chunked body
                    yield audio[off:off + step]

            return StreamingResponse(body(), media_type=mime)
        else:
            return o_error(400, f"response_format {fmt} not supported by the mock")
        cfg.spoken[hashlib.sha256(audio).hexdigest()] = text
        return Response(audio, media_type=mime)

    @app.post("/openai/v1/images/generations")
    async def o_images(request: Request):
        body = await request.json()
        ok = o_auth(request)
        record(request, body, ok)
        if not ok:
            return o_error(401, "Incorrect API key provided.", "invalid_api_key")
        status = cfg.take_failure("/images/generations")
        if status:
            return o_error(status, "injected failure")
        model = str(body.get("model") or "")
        if model not in cfg.image_models:
            return o_error(404, f"The model `{model}` does not exist.", "model_not_found")
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
            return o_error(400, "prompt must be 1..32000 characters")
        n = body.get("n", 1)
        if not isinstance(n, int) or not 1 <= n <= 4:
            return o_error(400, "n must be 1..4")
        size = str(body.get("size") or "auto")
        m = re.fullmatch(r"(\d{2,4})x(\d{2,4})", size)
        if size == "auto":
            w, h = 1024, 1024
        elif m and 64 <= int(m.group(1)) <= 2048 and 64 <= int(m.group(2)) <= 2048:
            w, h = int(m.group(1)), int(m.group(2))
        else:
            return o_error(400, f"Invalid size {size!r}")
        fmt = body.get("response_format") or "b64_json"
        if fmt not in ("b64_json", "url"):
            return o_error(400, f"response_format {fmt!r} is not supported")
        if cfg.image_refuse:
            return o_error(400, "Your request was rejected by the safety system.", "content_policy_violation")
        if cfg.image_delay_s:
            await asyncio.sleep(cfg.image_delay_s)
        data = []
        for i in range(n):
            png = mock_png(f"{model}|{prompt}|{w}x{h}|{i}", w, h)
            if fmt == "url":
                name = hashlib.sha256(png).hexdigest()[:24]
                cfg.images[name] = png
                data.append({"url": f"{request.base_url}_mock/images/{name}.png", "revised_prompt": prompt})
            else:
                data.append({"b64_json": base64.b64encode(png).decode("ascii"), "revised_prompt": prompt})
        return {"created": int(time.time()), "data": data,
                "usage": {"input_tokens": len(prompt), "output_tokens": 1056 * n, "total_tokens": len(prompt) + 1056 * n}}

    @app.get("/_mock/images/{name}.png")
    async def mock_image(name: str):
        png = cfg.images.get(name)
        if png is None:
            return PlainTextResponse("not found", status_code=404)
        return Response(png, media_type="image/png")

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

    # ------------------------------------------------------------------ OpenAI-compatible realtime transcription (v0.7)

    @app.websocket("/openai/v1/realtime")
    async def o_realtime(ws: WebSocket):
        ok = ws.headers.get("authorization") == f"Bearer {KEY}"
        row: dict[str, Any] = {"method": "WS", "path": "/openai/v1/realtime", "auth_ok": ok,
                               "query": dict(ws.query_params), "body": None,
                               "headers": {k: v for k, v in ws.headers.items()
                                           if k.lower() not in ("authorization", "x-api-key", "api-key")}}
        cfg.log.append(row)  # one row per connection; its body becomes the configured session
        status = cfg.rt_status or (None if ok else 401)
        if status:
            try:
                await ws.send_denial_response(JSONResponse(
                    {"error": {"message": "refused", "type": "invalid_request_error", "code": "invalid_api_key"
                               if status == 401 else None}}, status_code=status))
            except Exception:  # noqa: BLE001 - server without the denial extension: a plain 403
                await ws.close()
            return
        await ws.accept()

        def eid() -> str:
            return f"event_{uuid.uuid4().hex[:16]}"

        async def send(kind: str, **body: Any) -> None:
            await ws.send_text(json.dumps({"event_id": eid(), "type": kind, **body}, ensure_ascii=False))
            cfg.rt_log.append({"dir": "out", "type": kind})

        async def error(code: str, message: str, etype: str = "invalid_request_error") -> None:
            await send("error", error={"type": etype, "code": code, "message": message, "param": None,
                                       "event_id": None})

        session: dict[str, Any] = {"id": f"sess_{uuid.uuid4().hex[:16]}", "object": "realtime.transcription_session",
                                   "type": "transcription"}
        st = {"configured": False, "rate": 24000, "vad": None, "got": 0, "pending": 0, "said": "", "items": 0,
              "seg": 0, "speaking": False, "item": None}

        def heard_text() -> str:
            return cfg.transcript if cfg.transcript is not None else (cfg.heard or "")

        def ms(nbytes: int) -> int:
            return nbytes * 1000 // (int(st["rate"]) * 2)

        async def transcribe(text: str, *, fail: bool = False) -> None:
            item = st["item"] or f"item_{st['items'] + 1:04d}"
            st["items"] += 1
            st["item"] = None
            await send("input_audio_buffer.committed", previous_item_id=None, item_id=item)
            if cfg.rt_delay_s:
                await asyncio.sleep(cfg.rt_delay_s)
            if fail:
                await send("conversation.item.input_audio_transcription.failed", item_id=item, content_index=0,
                           error={"type": "transcription_error", "code": "audio_unintelligible",
                                  "message": "injected failure", "param": None})
                return
            for part in _chunks(text, cfg.chunk_chars):
                if part:
                    await send("conversation.item.input_audio_transcription.delta", item_id=item, content_index=0,
                               delta=part)
            await send("conversation.item.input_audio_transcription.completed", item_id=item, content_index=0,
                       transcript=text)
            st["said"] += text
            st["pending"] = 0

        await send("session.created", session=session)
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    await error("invalid_event", "binary frames are not accepted; send input_audio_buffer.append")
                    continue
                try:
                    ev = json.loads(msg.get("text") or "")
                except ValueError:
                    await error("invalid_json", "event is not JSON")
                    continue
                kind = ev.get("type") if isinstance(ev, dict) else None
                if kind != "input_audio_buffer.append":
                    cfg.rt_log.append({"dir": "in", "type": kind})
                if kind == "session.update":
                    want = ev.get("session") or {}
                    audio_in = ((want.get("audio") or {}).get("input")) or {}
                    fmt = audio_in.get("format") or {}
                    model = (audio_in.get("transcription") or {}).get("model")
                    row["body"] = {"session": want}  # what was configured (no audio)
                    if want.get("type") != "transcription":
                        await error("invalid_value", "session.type must be transcription for this intent")
                    elif fmt.get("type") != "audio/pcm" or fmt.get("rate") not in cfg.rt_rates:
                        await error("invalid_value", f"audio.input.format: audio/pcm at {cfg.rt_rates} only")
                    elif model not in REALTIME_STT or model not in cfg.openai_models:
                        await error("model_not_found", f"transcription model `{model}` is not available")
                    else:
                        st.update(configured=True, rate=fmt["rate"], vad=audio_in.get("turn_detection"))
                        session.update(want)
                        await send("session.updated", session=session)
                elif kind == "input_audio_buffer.append":
                    if not st["configured"]:
                        await error("session_not_configured", "send session.update first")
                        continue
                    try:
                        chunk = base64.b64decode(str(ev.get("audio") or ""), validate=True)
                    except (binascii.Error, ValueError):
                        await error("invalid_value", "audio is not base64")
                        continue
                    st["got"] += len(chunk)
                    st["pending"] += len(chunk)
                    cfg.rt_log.append({"dir": "in", "type": kind, "bytes": len(chunk)})
                    if cfg.rt_drop_after is not None and st["got"] >= cfg.rt_drop_after:
                        await ws.close(code=1011)
                        return
                    if cfg.rt_error_after is not None and st["got"] >= cfg.rt_error_after:
                        await error("server_error", "injected failure", "server_error")
                        continue
                    if st["vad"] and not st["speaking"] and chunk:
                        st["speaking"] = True
                        st["item"] = f"item_{st['items'] + 1:04d}"
                        await send("input_audio_buffer.speech_started", audio_start_ms=ms(st["got"] - len(chunk)),
                                   item_id=st["item"])
                    while st["vad"] and st["seg"] < len(cfg.rt_segments) and ms(st["got"]) >= cfg.rt_segments[st["seg"]][0]:
                        text = cfg.rt_segments[st["seg"]][1]
                        st["seg"] += 1
                        await send("input_audio_buffer.speech_stopped", audio_end_ms=ms(st["got"]), item_id=st["item"])
                        st["speaking"] = False
                        await transcribe(text)
                elif kind == "input_audio_buffer.commit":
                    if st["pending"] == 0:
                        await error(EMPTY_COMMIT, "buffer too small: no audio since the last commit")
                        continue
                    whole, said = heard_text(), st["said"]
                    rest = whole[len(said):] if whole.startswith(said) else ("" if said else whole)
                    st["speaking"] = False
                    await transcribe(rest, fail=cfg.rt_fail_item)
                elif kind == "input_audio_buffer.clear":
                    st["pending"] = 0
                    await send("input_audio_buffer.cleared")
                else:
                    await error("invalid_event", f"unknown event type {kind!r}")
        except WebSocketDisconnect:
            return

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
    from .scenarios_v09 import register as register_v09
    from .scenarios_v11 import register as register_v11
    from .scenarios_v13 import register as register_v13
    from .scenarios_v14 import chain
    from .scenarios_v14 import register as register_v14

    register_v09(SCENARIOS)  # v0.9c: paper_split, paper_split_bad, paper_tag (split@v1 / tag@v1, library.assist)
    register_v11(SCENARIOS)  # v1.1: live_draw (drawing in live answers on p01, apps/web/e2e/v11-draw.spec.ts)
    register_v13(SCENARIOS)  # v1.3: agent (scripted tool-call rounds of the chat loop, apps/web/e2e/v13-agent.spec.ts)
    register_v14(SCENARIOS)  # v1.4: practice (the question pipeline's requests, apps/web/e2e/v14-practice.spec.ts)

    ap.add_argument("--scenario", metavar="NAME[,NAME…]",
                    help="scripted model answers and STT transcript (tutor.testing.scenarios): one of "
                         f"{', '.join(sorted(SCENARIOS))}, or a comma list served together")
    ap.add_argument("--images", action="store_true",
                    help="v0.8: list the image models in GET /openai/v1/models (generated pictures; off by default)")
    args = ap.parse_args()
    cfg = MockConfig()
    if args.images:
        cfg.openai_models = [*cfg.openai_models, *cfg.image_models]
    if args.scenario:
        names = [n.strip() for n in args.scenario.split(",") if n.strip()]
        bad = [n for n in names if n not in SCENARIOS]
        if not names or bad:
            ap.error(f"unknown scenario {', '.join(bad) or '(empty)'}; choose from {', '.join(sorted(SCENARIOS))}")
        first = SCENARIOS[names[0]]
        cfg.reply = first["reply"] if len(names) == 1 else combined(names)
        cfg.heard, cfg.scenario, cfg.scenarios = first["heard"], names[0], names
        cfg.problems = {n: SCENARIOS[n]["problem"] for n in names if SCENARIOS[n].get("problem")}
        agents = [SCENARIOS[n]["agent"] for n in names if SCENARIOS[n].get("agent") is not None]
        if agents:  # v1.4: agent + practice are served together (scenarios_v14.chain: practice first)
            cfg.agent = cfg.agent_scenario = agents[0].script() if len(agents) == 1 else chain(agents)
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
