"""ProviderModel: the real ModelPort adapter (v0.4, docs/V04-ARCH.md §4.1).

    model = ReplayFirst(ReplayModel(...), ProviderModel(hub))   # known fixtures replay, the rest goes to the model

``ProviderModel.complete / stream`` map ``ModelRequest.role`` to a provider role
(``tutor.providers.REQUEST_ROLE``), resolve it with ``hub.resolve``, and call the connection's
``ChatClient``. No model for the role → ``ModelNotConfigured`` (so the prep pipeline reports
``model_not_configured`` exactly as in v0.3). ``ProviderError`` passes through; the pipeline maps
its ``code`` to ``LessonState.reason`` (docs/V04-ARCH.md §2.7). Responses are cached in
``<data>/cache/model/<sha256(label + prompt version + request)>.txt`` (MVP-ARCH §6); live answers
(``role="live"``) are never cached. A request with images (``role="vision"``) keys on the sha256 of each image,
never on the image itself, so reading the same photo again gives the same text and the steps after it hit their
cache too. Streamed requests (``script@v2`` while the lesson plays) use the same cache: a hit replays the stored
answer line by line, a miss is stored once the stream has ended normally. ``read_steps`` (docs/V12-ARCH.md §10.3, the
eval's ``--replay-steps``): only requests of these accounting steps (``step_of``) read the cache, every step still writes
it; None (the default) reads every step, as before.

Provider prompt caching: lesson-writing requests (``script`` / ``model`` / ``repair``) ask the client to mark the
system prompt and the first user turn (``ChatRequest.cache_prefix = 1``), so a step's repair rounds and the next
prep of a problem with the same kind read the cached prefix. Each call logs its token counts (uncached input,
cache read, cache write, output; never text), and a prep that sets ``USAGE`` (``prep.pipeline``) gets the totals.

Per-call accounting (docs/PREP-HARNESS.md §8, phase 0; the step idea is DeepSeek Harness's ``llm/token-meter``): a prep
that sets ``CALLS`` gets one row per model request (``call_row``): step, unit, attempt, repair, prompt id, token counts,
ms to the first delta and in all, and the result code (``ok`` / ``cached`` / a ``ProviderError`` code / ``timeout`` /
``cancelled`` / ``error``). A provider that reports no usage gets estimated counts (characters / 1.5, ``est: true``).
A repair row also has ``causes``: the rule ids / categories of the diagnostics it sent back (``prep.causes``).
Counts, ids and codes only, never text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable, Iterable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from ..providers.base import REQUEST_ROLE, USAGE_KEYS, ChatMsg, ChatRequest, ImagePart, ResolvedRole
from . import ModelNotConfigured, ModelPort, ModelRequest
from .replay import _PROBLEM, ReplayModel

log = logging.getLogger("tutor.modelport")

NOT_CONFIGURED = "未配置大模型：请在设置页给「{role}」选一个模型。"
ROLE_ZH = {"lesson_writer": "备课写脚本", "task": "备课小任务", "answerer": "临场回答", "vision": "读题图"}
# Requests whose first user turn is resent by later requests (repair rounds): cache through it too.
PREFIX_ROLES = frozenset({"script", "model", "repair"})
# Per-prep token totals: ``prep.pipeline.prepare`` sets a fresh dict, every model call of that prep adds to it.
USAGE: ContextVar[dict[str, int] | None] = ContextVar("tutor_model_usage", default=None)
# Per-call rows of one prep (``call_row``): ``prep.pipeline.prepare`` sets a fresh list, meta.json gets it as ``calls``.
CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar("tutor_model_calls", default=None)
EST_CHARS_PER_TOKEN = 1.5  # docs/PREP-HARNESS.md §6: mixed Chinese / formula text, when a provider gives no usage


def add_usage(counts: dict[str, int], *, hit: bool = False) -> None:
    totals = USAGE.get()
    if totals is None:
        return
    if hit:
        totals["answer_cache_hits"] = totals.get("answer_cache_hits", 0) + 1
        return
    totals["calls"] = totals.get("calls", 0) + 1
    for k in USAGE_KEYS:
        totals[k] = totals.get(k, 0) + int(counts.get(k, 0))


def step_of(req: ModelRequest) -> str:
    """The accounting step of a request: ``req.step``, else the name of its prompt (a repair counts for the step whose
    prompt it resends: ``repair@v2+script@v4`` → ``script``), else its role."""
    if req.step:
        return req.step
    if req.prompt:
        return req.prompt.rsplit("+", 1)[-1].split("@", 1)[0]
    return req.role


def estimate_tokens(chars: int) -> int:
    return int(round(chars / EST_CHARS_PER_TOKEN))


def request_chars(req: ModelRequest) -> int:
    return len(req.system) + sum(len(m.content) for m in req.messages)


def call_row(req: ModelRequest, *, label: str | None, usage: dict[str, int], result: str, out_chars: int = 0,
             first_ms: float | None = None, ms: float = 0.0) -> dict[str, Any]:
    """One accounting row, appended to ``CALLS`` when a prep set it (and returned). ``attempt`` counts the rows of the
    same step and unit before it."""
    rows = CALLS.get()
    step = step_of(req)
    row: dict[str, Any] = {
        "step": step, "unit": req.unit, "repair": req.role == "repair" or any(m.role == "assistant" for m in req.messages),
        "prompt": req.prompt, "model": label, "result": result,
        "first_ms": None if first_ms is None else round(first_ms, 1), "ms": round(ms, 1),
    }
    if result == "cached":
        row.update({k: 0 for k in USAGE_KEYS})
    elif any(k in usage for k in USAGE_KEYS) or result != "ok":
        row.update({k: int(usage.get(k, 0)) for k in USAGE_KEYS})
    else:  # the provider reported nothing: estimate, flagged
        row.update({"input_tokens": estimate_tokens(request_chars(req)), "cache_read_tokens": 0, "cache_write_tokens": 0,
                    "output_tokens": estimate_tokens(out_chars), "est": True})
    if req.causes:
        row["causes"] = dict(req.causes)
    if rows is not None:
        row["attempt"] = 1 + sum(1 for r in rows if r.get("step") == step and r.get("unit") == req.unit)
        rows.append(row)
    return row


def _failure(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return code
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "timeout"
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    return "error"


def usage_line(counts: dict[str, int]) -> str:
    return " ".join(f"{k.removesuffix('_tokens')}={counts.get(k, 0)}" for k in USAGE_KEYS)


class ProviderModel:
    """``hub`` is a ``tutor.providers.ProviderHub`` (or ``tutor.testing.FakeHub``). Resolution happens
    on every call, so a role changed on the settings page takes effect with the next request."""

    two_step = True  # the prep pipeline writes an unknown problem in two steps with this model (§4.3)

    def __init__(self, hub: Any, cache_dir: Path | None = None, *, read_steps: Iterable[str] | None = None) -> None:
        self.hub = hub
        self.cache_dir = Path(cache_dir) if cache_dir else None
        # None: every step reads the response cache; a set: only these steps (``step_of``) read it, all still write
        self.read_steps: frozenset[str] | None = None if read_steps is None else frozenset(read_steps)
        self.on_call: Callable[[dict[str, Any]], None] | None = None  # every accounting row (eval_run's cost table)

    @property
    def name(self) -> str:
        r = self.resolve("script")
        return r.label if r else "provider"

    def resolve(self, role: str) -> ResolvedRole | None:
        prole = REQUEST_ROLE.get(role)
        if not prole or self.hub is None:
            return None
        r = self.hub.resolve(prole)
        if r is None and prole == "task":  # a hub without the role (older settings, test hubs): the main model
            r = self.hub.resolve("lesson_writer")
        return r

    def label(self, role: str = "script") -> str | None:
        """``<connection>:<model>`` serving a request role, or None."""
        r = self.resolve(role)
        return r.label if r else None

    def _target(self, req: ModelRequest, usage: dict[str, int] | None = None) -> tuple[ResolvedRole, Any, ChatRequest]:
        r = self.resolve(req.role)
        if r is None:
            raise ModelNotConfigured(NOT_CONFIGURED.format(role=ROLE_ZH.get(REQUEST_ROLE.get(req.role, ""), req.role)))
        client = self.hub.chat_client(r.connection)
        max_tokens = req.max_tokens
        model_info = getattr(self.hub, "model_info", None)
        info = model_info(r.connection.id, r.binding.model) if callable(model_info) else None
        if info is not None and info.max_output_tokens:  # the listing's output cap (Anthropic ``max_tokens``)
            max_tokens = min(max_tokens, info.max_output_tokens)
        creq = ChatRequest(
            model=r.binding.model,
            system=req.system,
            messages=tuple(
                ChatMsg(role=m.role, text=m.content, images=tuple(ImagePart(mime=i.mime, data_b64=i.data_b64) for i in m.images))
                for m in req.messages
            ),
            max_tokens=max_tokens,
            effort=req.effort or r.binding.effort,
            timeout_s=req.timeout_s,
            cache_prefix=1 if req.role in PREFIX_ROLES else 0,
            on_usage=usage.update if usage is not None else None,
        )
        return r, client, creq

    # ---------------------------------------------------------------- cache

    def _cache_path(self, label: str, req: ModelRequest) -> Path | None:
        if self.cache_dir is None or req.role == "live":
            return None
        messages = []
        for m in req.messages:
            msg: list[Any] = [m.role, m.content]
            if m.images:  # the digest of each image, never the image
                msg.append([[i.mime, hashlib.sha256(i.data_b64.encode()).hexdigest()] for i in m.images])
            messages.append(msg)
        body = json.dumps({"system": req.system, "messages": messages,
                           "max_tokens": req.max_tokens, "effort": req.effort}, ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(f"{label}\n{req.prompt or ''}\n{body}".encode()).hexdigest()
        return self.cache_dir / f"{key}.txt"

    def _reads(self, req: ModelRequest) -> bool:
        """May this request be answered from the cache (``read_steps``)?"""
        return self.read_steps is None or step_of(req) in self.read_steps

    # ---------------------------------------------------------------- ModelPort

    @staticmethod
    def _store(path: Path | None, text: str) -> None:
        if path is None or not text.strip():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _used(r: ResolvedRole, req: ModelRequest, chars: int, usage: dict[str, int]) -> None:
        log.info("model %s %s: %d chars, tokens %s", r.label, req.prompt or req.role, chars, usage_line(usage))
        add_usage(usage)

    def _row(self, req: ModelRequest, label: str | None, usage: dict[str, int], result: str, t0: float,
             first: float | None = None, out_chars: int = 0) -> None:
        row = call_row(req, label=label, usage=usage, result=result, out_chars=out_chars,
                       first_ms=None if first is None else (first - t0) * 1000, ms=(time.perf_counter() - t0) * 1000)
        if self.on_call is not None:
            self.on_call(row)

    async def complete(self, req: ModelRequest) -> str:
        usage: dict[str, int] = {}
        t0 = time.perf_counter()
        r, client, creq = self._target(req, usage)
        path = self._cache_path(r.label, req)
        if path is not None and self._reads(req) and path.is_file():
            log.info("model %s %s: cached", r.label, req.prompt or req.role)
            add_usage({}, hit=True)
            self._row(req, r.label, usage, "cached", t0)
            return path.read_text(encoding="utf-8")
        # Streamed (FIX4 #2): a lesson is several thousand output tokens plus thinking, too long for one
        # plain HTTP response; the client's idle guard applies, and a reply cut at the output limit
        # raises ProviderError("truncated") instead of handing half a script to the compiler.
        parts: list[str] = []
        first: float | None = None
        try:
            async for delta in client.stream(creq):
                if first is None:
                    first = time.perf_counter()
                parts.append(delta)
        except BaseException as e:
            self._row(req, r.label, usage, _failure(e), t0, first, sum(map(len, parts)))
            raise
        text = "".join(parts)
        self._used(r, req, len(text), usage)
        self._row(req, r.label, usage, "ok", t0, first, len(text))
        self._store(path, text)
        return text

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        usage: dict[str, int] = {}
        t0 = time.perf_counter()
        r, client, creq = self._target(req, usage)
        path = self._cache_path(r.label, req)
        if path is not None and self._reads(req) and path.is_file():
            log.info("model %s %s: cached (streamed)", r.label, req.prompt or req.role)
            add_usage({}, hit=True)
            self._row(req, r.label, usage, "cached", t0)
            for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
                yield line
            return
        parts: list[str] = []
        first: float | None = None
        try:
            async for delta in client.stream(creq):
                if first is None:
                    first = time.perf_counter()
                parts.append(delta)
                yield delta
        except BaseException as e:  # GeneratorExit (the consumer stopped early) counts as cancelled
            self._row(req, r.label, usage, "cancelled" if isinstance(e, GeneratorExit) else _failure(e), t0, first,
                      sum(map(len, parts)))
            raise
        text = "".join(parts)  # only reached when the stream ended normally (an error or a cancel skips it)
        self._used(r, req, len(text), usage)
        self._row(req, r.label, usage, "ok", t0, first, len(text))
        self._store(path, text)


class ReplayFirst:
    """Hand-written lessons first (v0.3 behaviour for the fixtures), the configured model for the rest.

    A problem that is *the same problem* as a fixture with a script is replayed without calling
    any model. Anything else goes to ``provider`` when the ``lesson_writer`` role has a model;
    without one, the replay model answers, so its v0.3 refusals (``model_not_configured``, "很像
    但不是同一道题") come back word for word."""

    def __init__(self, replay: ReplayModel, provider: ProviderModel) -> None:
        self.replay = replay
        self.provider = provider

    @property
    def name(self) -> str:
        label = self.provider.label("script")
        return f"replay+{label}" if label else "replay"

    def _replays(self, text: str, hint: str | None) -> bool:
        fid = self.replay.match(text, hint)
        return fid is not None and (self.replay.scripts_dir / f"{fid}.bs").is_file()

    def pick(self, problem: str, hint: str | None = None) -> ModelPort:
        """The model that writes this problem's lesson."""
        if self._replays(problem, hint) or self.provider.label("script") is None:
            return self.replay
        return self.provider

    def _route(self, req: ModelRequest) -> ModelPort:
        if req.role in ("script", "model"):
            content = req.messages[0].content if req.messages else ""
            m = _PROBLEM.search(content)
            hint, text = (m.group(1), m.group(2)) if m else (None, content)
            return self.pick(text, hint)
        if req.role == "live" or self.provider.resolve(req.role) is not None:
            return self.provider
        return self.replay

    async def complete(self, req: ModelRequest) -> str:
        return await self._route(req).complete(req)

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        async for delta in self._route(req).stream(req):
            yield delta


__all__ = ["CALLS", "USAGE", "ModelNotConfigured", "call_row", "step_of", "ProviderModel", "ReplayFirst", "add_usage"]
