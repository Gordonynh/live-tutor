"""ProviderModel: the real ModelPort adapter (v0.4, docs/V04-ARCH.md §4.1).

    model = ReplayFirst(ReplayModel(...), ProviderModel(hub))   # known fixtures replay, the rest goes to the model

``ProviderModel.complete / stream`` map ``ModelRequest.role`` to a provider role
(``tutor.providers.REQUEST_ROLE``), resolve it with ``hub.resolve``, and call the connection's
``ChatClient``. No model for the role → ``ModelNotConfigured`` (so the prep pipeline reports
``model_not_configured`` exactly as in v0.3). ``ProviderError`` passes through; the pipeline maps
its ``code`` to ``LessonState.reason`` (docs/V04-ARCH.md §2.7). Responses are cached in
``<data>/cache/model/<sha256(label + prompt version + request)>.txt`` (MVP-ARCH §6); live answers
(``role="live"``) are never cached, and neither is anything with an image.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ..providers.base import REQUEST_ROLE, ChatMsg, ChatRequest, ImagePart, ResolvedRole
from . import ModelNotConfigured, ModelPort, ModelRequest
from .replay import _PROBLEM, ReplayModel

log = logging.getLogger("tutor.modelport")

NOT_CONFIGURED = "未配置大模型：请在设置页给「{role}」选一个模型。"
ROLE_ZH = {"lesson_writer": "备课写脚本", "answerer": "临场回答", "vision": "读题图"}


class ProviderModel:
    """``hub`` is a ``tutor.providers.ProviderHub`` (or ``tutor.testing.FakeHub``). Resolution happens
    on every call, so a role changed on the settings page takes effect with the next request."""

    two_step = True  # the prep pipeline writes an unknown problem in two steps with this model (§4.3)

    def __init__(self, hub: Any, cache_dir: Path | None = None) -> None:
        self.hub = hub
        self.cache_dir = Path(cache_dir) if cache_dir else None

    @property
    def name(self) -> str:
        r = self.resolve("script")
        return r.label if r else "provider"

    def resolve(self, role: str) -> ResolvedRole | None:
        prole = REQUEST_ROLE.get(role)
        return self.hub.resolve(prole) if prole and self.hub is not None else None

    def label(self, role: str = "script") -> str | None:
        """``<connection>:<model>`` serving a request role, or None."""
        r = self.resolve(role)
        return r.label if r else None

    def _target(self, req: ModelRequest) -> tuple[ResolvedRole, Any, ChatRequest]:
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
        )
        return r, client, creq

    # ---------------------------------------------------------------- cache

    def _cache_path(self, label: str, req: ModelRequest) -> Path | None:
        if self.cache_dir is None or req.role == "live" or any(m.images for m in req.messages):
            return None
        body = json.dumps({"system": req.system, "messages": [[m.role, m.content] for m in req.messages],
                           "max_tokens": req.max_tokens, "effort": req.effort}, ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(f"{label}\n{req.prompt or ''}\n{body}".encode()).hexdigest()
        return self.cache_dir / f"{key}.txt"

    # ---------------------------------------------------------------- ModelPort

    async def complete(self, req: ModelRequest) -> str:
        r, client, creq = self._target(req)
        path = self._cache_path(r.label, req)
        if path is not None and path.is_file():
            log.info("model %s %s: cached", r.label, req.prompt or req.role)
            return path.read_text(encoding="utf-8")
        # Streamed (FIX4 #2): a lesson is several thousand output tokens plus thinking, too long for one
        # plain HTTP response; the client's idle guard applies, and a reply cut at the output limit
        # raises ProviderError("truncated") instead of handing half a script to the compiler.
        parts = [delta async for delta in client.stream(creq)]
        text = "".join(parts)
        log.info("model %s %s: %d chars", r.label, req.prompt or req.role, len(text))
        if path is not None and text.strip():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)
        return text

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        _, client, creq = self._target(req)
        async for delta in client.stream(creq):
            yield delta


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


__all__ = ["ModelNotConfigured", "ProviderModel", "ReplayFirst"]
