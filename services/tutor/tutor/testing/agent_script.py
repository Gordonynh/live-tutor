"""Scripted model rounds for the agent loop (v1.3, docs/V13-ARCH.md §9.1 WP13-1). No keys, no network.

One script format, three consumers:

* ``FakeChatClient``: an in-process ``ToolChatClient`` (``chat``, ``stream``, ``stream_events``, ``takes_tools``)
  that plays the rounds; the agent loop's adapter and unit tests drive it.
* ``tutor.testing.provider_mock`` (``MockConfig.agent``, ``POST /_mock/agent``): the same rounds on the wire, as
  Anthropic ``tool_use`` blocks with ``input_json_delta`` pieces or OpenAI ``delta.tool_calls`` pieces.
* the wire helpers here (``anthropic_message``, ``anthropic_events``, ``openai_message``, ``openai_chunks``) for a
  test that wants the raw shapes, e.g. an OpenAI-shaped fake client.

A round is what the model does in one call: optional reasoning, text, tool calls, a finish reason and token
counts::

    script = AgentScript([
        Round(text="我先查一下。", calls=(Call("ask_user", {"question": "哪一问？"}),
                                          Call("read_memory", {"query": "数列"})), pieces=5),
        Round(text="好，按第二问讲。"),
    ])
    client = FakeChatClient(script)

Rounds are served in order and the last one repeats (like ``FakeChat``). ``AgentScript(fn)`` asks ``fn`` instead:
it gets the ``ChatRequest`` (``FakeChatClient``) or the JSON request body (the mock) and returns a ``Round``, or
``None`` on the mock to answer with the mock's ordinary reply. ``round_from`` / ``script_from`` read the same
rounds from JSON-like dicts (``{"text", "calls": [{"name", "args", "id"}], "finish", "usage", "reasoning",
"pieces", "interleave"}``).

Ids are deterministic: a call without ``id`` gets ``toolu_<n>`` / ``call_<n>`` from a counter of the script.
"""

from __future__ import annotations

import json
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..providers.base import USAGE_KEYS, ChatEvent, ChatRequest, ChatResult, FinishReason, ToolCall

FINISHES: tuple[str, ...] = ("stop", "tool_calls", "length", "refusal")
_A_STOP = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens", "refusal": "refusal"}
_O_FINISH = {"stop": "stop", "tool_calls": "tool_calls", "length": "length", "refusal": "content_filter"}


@dataclass(frozen=True)
class Call:
    """One tool call. ``args``: a dict (sent as compact JSON, non-ASCII kept) or the exact text to send (to script
    broken JSON from a small model)."""

    name: str
    args: dict[str, Any] | str = field(default_factory=dict, hash=False)
    id: str | None = None

    @property
    def arguments(self) -> str:
        if isinstance(self.args, str):
            return self.args
        return json.dumps(self.args, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class Round:
    """``finish`` None: tool_calls when there are calls, else stop. ``usage``: ``USAGE_KEYS`` counts (missing keys:
    25 uncached input tokens, no cache, one output token per character). ``pieces``: how many pieces each call's
    arguments arrive in. ``interleave`` (OpenAI wire only): the pieces of parallel calls alternate. ``error``: raised
    by ``FakeChatClient`` before the first event."""

    text: str = ""
    calls: tuple[Call, ...] = ()
    finish: FinishReason | None = None
    usage: dict[str, int] = field(default_factory=dict, hash=False)
    reasoning: str = ""
    pieces: int = 1
    interleave: bool = False
    error: Exception | None = field(default=None, compare=False)

    @property
    def reason(self) -> FinishReason:
        return self.finish or ("tool_calls" if self.calls else "stop")

    def counts(self) -> dict[str, int]:
        out = {"input_tokens": 25, "cache_read_tokens": 0, "cache_write_tokens": 0,
               "output_tokens": max(1, len(self.reasoning) + len(self.text) + sum(len(c.arguments) for c in self.calls))}
        out.update({k: int(v) for k, v in self.usage.items() if k in USAGE_KEYS})
        return out


def round_from(obj: Round | dict[str, Any]) -> Round:
    if isinstance(obj, Round):
        return obj
    unknown = set(obj) - {"text", "calls", "finish", "usage", "reasoning", "pieces", "interleave"}
    if unknown:
        raise ValueError(f"unknown round keys: {sorted(unknown)}")
    finish = obj.get("finish")
    if finish is not None and finish not in FINISHES:
        raise ValueError(f"finish must be one of {FINISHES}")
    calls = tuple(Call(name=str(c["name"]), args=c.get("args", {}), id=c.get("id")) for c in obj.get("calls") or [])
    return Round(text=str(obj.get("text", "")), calls=calls, finish=finish, usage=dict(obj.get("usage") or {}),
                 reasoning=str(obj.get("reasoning", "")), pieces=int(obj.get("pieces", 1)),
                 interleave=bool(obj.get("interleave", False)))


class AgentScript:
    """Rounds in order (the last repeats), or a function of the request. Thread-safe: the mock serves from a
    background thread."""

    def __init__(self, rounds: Sequence[Round | dict[str, Any]] | Callable[[Any], Round | None]) -> None:
        if callable(rounds):
            self._fn: Callable[[Any], Round | None] | None = rounds
            self.rounds: list[Round] = []
        else:
            self._fn = None
            self.rounds = [round_from(r) for r in rounds]
            if not self.rounds:
                raise ValueError("a script needs at least one round")
        self.served = 0
        self._ids = 0
        self._lock = threading.Lock()

    def next(self, request: Any) -> Round | None:
        with self._lock:
            self.served += 1
            if self._fn is not None:
                return self._fn(request)
            return self.rounds[min(self.served, len(self.rounds)) - 1]

    def call_id(self, prefix: str) -> str:
        with self._lock:
            self._ids += 1
            return f"{prefix}{self._ids:04d}"


def script_from(rounds: Sequence[dict[str, Any]]) -> AgentScript:
    return AgentScript([round_from(r) for r in rounds])


def split(text: str, pieces: int) -> list[str]:
    """``text`` in ``pieces`` nearly equal parts (never empty parts; fewer when the text is shorter)."""
    n = max(1, min(pieces, len(text)))
    if not text:
        return [""]
    size, extra = divmod(len(text), n)
    out, at = [], 0
    for i in range(n):
        step = size + (1 if i < extra else 0)
        out.append(text[at:at + step])
        at += step
    return out


def _ids(r: Round, script: AgentScript | None, prefix: str) -> list[str]:
    return [c.id or (script.call_id(prefix) if script is not None else f"{prefix}{i:04d}")
            for i, c in enumerate(r.calls)]


# ------------------------------------------------------------------ in-process client


class FakeChatClient:
    """A ``ToolChatClient`` that plays an ``AgentScript``. Every request is kept in ``calls``; ``tools_ok`` is what
    ``takes_tools`` answers. ``chunk``: characters per text delta."""

    name = "fake"

    def __init__(self, script: AgentScript | Sequence[Round | dict[str, Any]], *, chunk: int = 3,
                 tools_ok: bool = True) -> None:
        self.script = script if isinstance(script, AgentScript) else AgentScript(script)
        self.chunk = chunk
        self.tools_ok = tools_ok
        self.calls: list[ChatRequest] = []

    def _round(self, req: ChatRequest) -> Round:
        self.calls.append(req)
        r = self.script.next(req)
        if r is None:
            raise ValueError("the script returned no round")
        if r.error is not None:
            raise r.error
        return r

    def takes_tools(self, model: str) -> bool:
        return self.tools_ok

    async def chat(self, req: ChatRequest) -> ChatResult:
        r = self._round(req)
        ids = _ids(r, self.script, "call_")
        calls = tuple(ToolCall(id=i, name=c.name, arguments=c.arguments) for i, c in zip(ids, r.calls))
        if req.on_usage is not None:
            req.on_usage(r.counts())
        return ChatResult(text=r.text, finish=r.reason, model=req.model, usage=r.counts(), tool_calls=calls)

    async def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        r = self._round(req)
        for i in range(0, len(r.text), self.chunk):
            yield r.text[i:i + self.chunk]
        if req.on_usage is not None:
            req.on_usage(r.counts())

    async def stream_events(self, req: ChatRequest) -> AsyncIterator[ChatEvent]:
        r = self._round(req)
        for event in events(r, self.script, chunk=self.chunk):
            if event.kind == "usage" and req.on_usage is not None:
                # as the real clients do (they read the whole wire stream first): usage is reported before the
                # ``finish`` event, so a consumer that stops reading at ``finish`` still records it (V14-5)
                req.on_usage(r.counts())
            yield event

    async def aclose(self) -> None:
        return None


def events(r: Round, script: AgentScript | None = None, *, chunk: int = 3) -> list[ChatEvent]:
    """The ``ChatEvent`` sequence a real client yields for this round."""
    out: list[ChatEvent] = [ChatEvent(kind="reasoning", text=p) for p in split(r.reasoning, max(1, len(r.reasoning) // chunk))
                            if p]
    out += [ChatEvent(kind="text", text=r.text[i:i + chunk]) for i in range(0, len(r.text), chunk)]
    for index, (cid, c) in enumerate(zip(_ids(r, script, "call_"), r.calls)):
        out.append(ChatEvent(kind="tool_call_delta", index=index, id=cid, name=c.name))
        out += [ChatEvent(kind="tool_call_delta", index=index, args_delta=p) for p in split(c.arguments, r.pieces) if p]
    out.append(ChatEvent(kind="usage", usage=r.counts()))
    out.append(ChatEvent(kind="finish", reason=r.reason))
    return out


# ------------------------------------------------------------------ Anthropic wire


def anthropic_usage(r: Round) -> dict[str, int]:
    u = r.counts()
    return {"input_tokens": u["input_tokens"], "cache_creation_input_tokens": u["cache_write_tokens"],
            "cache_read_input_tokens": u["cache_read_tokens"], "output_tokens": u["output_tokens"]}


def anthropic_message(r: Round, *, model: str, mid: str, signature: str | None = None,
                      script: AgentScript | None = None) -> dict[str, Any]:
    """A non-streamed Messages API answer. ``signature``: the model thinks, so a (display-omitted) thinking block
    with this signature comes first."""
    content: list[dict[str, Any]] = []
    if signature is not None:
        content.append({"type": "thinking", "thinking": r.reasoning, "signature": signature})
    if r.text:
        content.append({"type": "text", "text": r.text})
    for cid, c in zip(_ids(r, script, "toolu_"), r.calls):
        try:
            value = json.loads(c.arguments)
        except ValueError:
            value = {}
        content.append({"type": "tool_use", "id": cid, "name": c.name, "input": value if isinstance(value, dict) else {}})
    return {"id": mid, "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": _A_STOP[r.reason], "stop_sequence": None, "usage": anthropic_usage(r)}


def anthropic_events(r: Round, *, model: str, mid: str, signature: str | None = None, chunk: int = 4,
                     script: AgentScript | None = None) -> list[tuple[str, dict[str, Any]]]:
    """The server-sent events of a streamed answer, ``(event name, data)``: ``message_start`` with the input and
    cache counts, an optional thinking block, the text block, one ``tool_use`` block per call whose input arrives as
    ``input_json_delta`` pieces, ``message_delta`` with the stop reason and output count, ``message_stop``."""
    usage = anthropic_usage(r)
    start_usage = {k: usage[k] for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    out: list[tuple[str, dict[str, Any]]] = [("message_start", {"type": "message_start", "message": {
        "id": mid, "type": "message", "role": "assistant", "content": [], "model": model, "stop_reason": None,
        "stop_sequence": None, "usage": {**start_usage, "output_tokens": 1}}})]
    idx = 0

    def block(content_block: dict[str, Any], deltas: list[dict[str, Any]]) -> None:
        nonlocal idx
        out.append(("content_block_start", {"type": "content_block_start", "index": idx, "content_block": content_block}))
        out.extend(("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": d}) for d in deltas)
        out.append(("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1

    if signature is not None:
        thought = [{"type": "thinking_delta", "thinking": p} for p in split(r.reasoning, 3) if p]
        block({"type": "thinking", "thinking": "", "signature": ""},
              thought + [{"type": "signature_delta", "signature": signature}])
    if r.text:
        block({"type": "text", "text": ""},
              [{"type": "text_delta", "text": r.text[i:i + chunk]} for i in range(0, len(r.text), chunk)])
    for cid, c in zip(_ids(r, script, "toolu_"), r.calls):
        block({"type": "tool_use", "id": cid, "name": c.name, "input": {}},
              [{"type": "input_json_delta", "partial_json": p} for p in split(c.arguments, r.pieces) if p])
    out.append(("message_delta", {"type": "message_delta", "delta": {"stop_reason": _A_STOP[r.reason],
                                                                     "stop_sequence": None},
                                  "usage": {"output_tokens": usage["output_tokens"]}}))
    out.append(("message_stop", {"type": "message_stop"}))
    return out


# ------------------------------------------------------------------ OpenAI-compatible wire


def openai_usage(r: Round) -> dict[str, Any]:
    u = r.counts()
    prompt = u["input_tokens"] + u["cache_read_tokens"] + u["cache_write_tokens"]
    details: dict[str, int] = {"cached_tokens": u["cache_read_tokens"]}
    if u["cache_write_tokens"]:
        details["cache_creation_input_tokens"] = u["cache_write_tokens"]  # DashScope's extra field
    return {"prompt_tokens": prompt, "completion_tokens": u["output_tokens"],
            "total_tokens": prompt + u["output_tokens"], "prompt_tokens_details": details}


def openai_message(r: Round, *, model: str, cid: str, created: int, reasoning_field: str | None = None,
                   script: AgentScript | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": r.text or (None if r.calls else "")}
    if reasoning_field and r.reasoning:
        message[reasoning_field] = r.reasoning
    if r.calls:
        message["tool_calls"] = [{"id": i, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                                 for i, c in zip(_ids(r, script, "call_"), r.calls)]
    return {"id": cid, "object": "chat.completion", "created": created, "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": _O_FINISH[r.reason]}],
            "usage": openai_usage(r)}


def openai_chunks(r: Round, *, model: str, cid: str, created: int, include_usage: bool = True,
                  reasoning_field: str | None = None, chunk: int = 4,
                  script: AgentScript | None = None) -> list[dict[str, Any]]:
    """The ``data:`` payloads of a streamed answer (without ``[DONE]``): role, reasoning, content, tool-call pieces
    (the first piece of a call carries ``id``, ``type`` and ``function.name`` with empty arguments, the rest only
    ``index`` and ``function.arguments``), the finish chunk and, with ``include_usage``, the usage chunk."""
    def ch(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
        return {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    out = [ch({"role": "assistant", "content": ""})]
    if reasoning_field and r.reasoning:
        out += [ch({reasoning_field: p}) for p in split(r.reasoning, max(1, len(r.reasoning) // 64))]
    out += [ch({"content": r.text[i:i + chunk]}) for i in range(0, len(r.text), chunk)]
    per_call: list[list[dict[str, Any]]] = []
    for index, (tid, c) in enumerate(zip(_ids(r, script, "call_"), r.calls)):
        first = {"index": index, "id": tid, "type": "function", "function": {"name": c.name, "arguments": ""}}
        rest = [{"index": index, "function": {"arguments": p}} for p in split(c.arguments, r.pieces) if p]
        per_call.append([first, *rest])
    if r.interleave:
        longest = max((len(p) for p in per_call), default=0)
        ordered = [p[k] for k in range(longest) for p in per_call if k < len(p)]
    else:
        ordered = [d for p in per_call for d in p]
    out += [ch({"tool_calls": [d]}) for d in ordered]
    out.append(ch({}, _O_FINISH[r.reason]))
    if include_usage:
        out.append({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model, "choices": [],
                    "usage": openai_usage(r)})
    return out


__all__ = [
    "AgentScript", "Call", "FakeChatClient", "Round", "anthropic_events", "anthropic_message", "events",
    "openai_chunks", "openai_message", "round_from", "script_from", "split",
]
