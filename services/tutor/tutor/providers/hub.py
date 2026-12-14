"""ProviderHub: the one object the rest of the tutor asks for models (docs/V04-ARCH.md §2.5).

    hub = ProviderHub.from_settings(settings)
    r = hub.resolve("answerer")              # ResolvedRole | None (settings > env > auto)
    client = hub.chat_client(r.connection)   # ChatClient, cached per connection
    tts = hub.tts()                          # TtsPort | None (None: keep LT_TTS / edge-tts)
    stt = hub.stt()                          # SttPort | None (None: browser recognition only)

With no connection anywhere every role resolves to None, so the service behaves exactly like v0.3
(ReplayModel, qa branches, edge-tts, browser speech recognition). Nothing is sent at start-up; a
connection that was never detected is detected once in the background on the first ``resolve``.

Secrets: keys live in the settings file (600) and in ``ResolvedConnection`` (whose repr hides them);
every view is keyless, header values are ``"***"``, and every key is registered with the log
redaction filter (``redact.py``).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import struct
import time
import zlib
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from contracts import (
    ConnectionIn, ConnectionView, DetectResult, ModelInfo, ModelOverride, ProviderSettings, Role, RoleAssign,
    RoleBinding, RoleState, SttPort, TrialRequest, TrialResult, TtsPort,
)

from . import redact, store
from .base import ROLE_CAPS, ChatClient, ChatMsg, ChatRequest, ImagePart, ProviderError, ResolvedConnection, ResolvedRole
from .discovery import merge_models, probe
from .errors import error, public
from .prefs import Candidate, best_chat, first_with, task_model
from .presets import PRESETS

if TYPE_CHECKING:
    from contracts.settings import ModelPrice
    from ..prep.config import Settings

log = logging.getLogger("tutor.providers")

ROLES: tuple[Role, ...] = ("lesson_writer", "task", "answerer", "vision", "tts", "stt", "align")
BACKGROUND_DETECT_TIMEOUT_S = 10.0
# Presets whose native speech adapters may give word timings themselves (docs/V04-ARCH.md §5.1).
_TIMED_TTS_PRESETS = frozenset({"dashscope", "volcengine", "minimax"})
TRIAL_PROMPT = "请只回答一个字：好"
# FIX4 #13: reasoning models (DeepSeek-R, o-series, Opus 5.5) spend tokens thinking before the
# one-character answer; 16 left them nothing. An empty reply is reported, not passed as fine.
TRIAL_MAX_TOKENS = 256
TRIAL_EMPTY = "连接正常，但模型在 {n} 个词元内没有写出回答（推理模型的思考也算在上限里），正式使用时上限会大得多"
TRIAL_SPEECH = "你好，我们开始上课。"


class ProviderHub:
    def __init__(self, path: Path, env: dict[str, str] | None = None) -> None:
        """``path``: the settings file (``Settings.providers_file``), created with mode 600 on the
        first write. ``env``: the environment to read keys and role overrides from (tests pass a dict;
        None reads ``os.environ`` on every call)."""
        self.path = Path(path)
        self.env = dict(env) if env is not None else None
        self._file = store.SettingsFile(self.path)
        self._data: dict[str, Any] | None = None
        self._clients: dict[str, tuple[tuple[Any, ...], ChatClient]] = {}
        self._ports: dict[tuple[Any, ...], Any] = {}
        self._background: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        redact.install()

    @classmethod
    def from_settings(cls, settings: "Settings") -> "ProviderHub":
        return cls(settings.providers_file)

    # ---------------------------------------------------------------- state

    def _environ(self) -> Mapping[str, str]:
        if self.env is not None:
            return self.env
        import os

        return os.environ

    @property
    def data(self) -> dict[str, Any]:
        if self._data is None:
            self._data = self._file.load()
            for rec in self._data["connections"]:
                for s in store.secrets_of(rec):
                    redact.add_secret(s)
        return self._data

    def _save(self) -> None:
        self._file.save(self.data)

    def _records(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        """Settings connections first (file order), then the environment's."""
        env = self._environ()
        recs = [dict(r, origin="settings") for r in self.data["connections"]]
        for rec in store.env_records(env):
            for s in store.secrets_of(rec):
                redact.add_secret(s)
            recs.append(rec)
        return [r for r in recs if r.get("enabled", True)] if enabled_only else recs

    def _record(self, conn_id: str) -> dict[str, Any] | None:
        return next((r for r in self._records() if r["id"] == conn_id), None)

    def _models(self, rec: Mapping[str, Any]) -> list[ModelInfo]:
        det = self.data["detected"].get(rec["id"]) or {}
        detected = [ModelInfo.model_validate(m) for m in det.get("models") or [] if isinstance(m, dict)]
        overrides = [ModelOverride.model_validate(m) for m in rec.get("models") or [] if isinstance(m, dict)]
        return merge_models(detected, overrides)

    def model_info(self, conn_id: str, model: str) -> ModelInfo | None:
        rec = self._record(conn_id)
        if rec is None:
            return None
        return next((m for m in self._models(rec) if m.id == model), None)

    def model_price(self, conn_id: str, model: str) -> "ModelPrice | None":
        """The user's price for a model (``ModelOverride.price``, v0.9b); None when none was entered."""
        from contracts.settings import ModelPrice

        rec = self._record(conn_id)
        for m in (rec.get("models") or []) if rec else []:
            if isinstance(m, dict) and m.get("id") == model and isinstance(m.get("price"), dict):
                try:
                    return ModelPrice.model_validate(m["price"])
                except ValueError:
                    return None
        return None

    def writer_price(self) -> "ModelPrice | None":
        """The price of the model bound to ``lesson_writer`` right now (None: no model or no price)."""
        role = self.resolve("lesson_writer")
        return None if role is None else self.model_price(role.connection.id, role.binding.model)

    def connection(self, conn_id: str) -> ResolvedConnection | None:
        rec = self._record(conn_id)
        return store.resolve_record(rec, self._environ()) if rec else None

    # ---------------------------------------------------------------- resolution (model-use, voice)

    def _candidates(self) -> list[Candidate]:
        out: list[Candidate] = []
        env = self._environ()
        for ci, rec in enumerate(self._records(enabled_only=True)):
            conn = store.resolve_record(rec, env)
            for mi, m in enumerate(self._models(rec)):
                out.append(Candidate(conn=conn, model=m, conn_index=ci, model_index=mi))
        return out

    def _check_binding(self, role: Role, b: RoleBinding) -> str | None:
        """Why this binding cannot serve the role (Chinese), or None."""
        rec = self._record(b.connection)
        if rec is None:
            return f"连接 {b.connection} 已不存在"
        if not rec.get("enabled", True):
            return f"连接 {rec.get('name') or b.connection} 已停用"
        if role in ("tts", "stt", "align") and rec.get("kind") == "anthropic":
            return "Anthropic 接口没有语音模型"
        info = next((m for m in self._models(rec) if m.id == b.model), None)
        cap = ROLE_CAPS[role]
        if info is not None and cap not in info.caps:
            return f"模型 {b.model} 没有「{cap}」能力"
        return None

    def _env_binding(self, role: Role) -> RoleBinding | None:
        raw = (self._environ().get(f"LT_ROLE_{role.upper()}") or "").strip()
        conn, sep, rest = raw.partition(":")
        if not sep or not conn or not rest:
            return None
        voice = None
        if role == "tts" and ":" in rest:
            rest, voice = rest.rsplit(":", 1)
        return RoleBinding(connection=conn, model=rest, voice=voice or None)

    def _auto(self, role: Role, cands: list[Candidate]) -> tuple[RoleBinding | None, str]:
        if role in ("lesson_writer", "answerer"):
            best = best_chat(cands, live=role == "answerer")
            if best is None:
                if any("chat" in c.model.caps for c in cands):
                    return None, "没有认得出的对话模型，不按列表顺序猜：请在下面手动选一个"
                return None, "没有可用的对话模型：添加连接并探测模型"
            c, why = best
            if role == "answerer":
                writer = best_chat(cands)
                same = writer is not None and writer[0] == c
                return RoleBinding(connection=c.conn.id, model=c.model.id, effort="low"), \
                    why + ("；与备课同一个模型，调低思考档" if same else "；现场回答优先用不先长篇推理的模型，调低思考档")
            return RoleBinding(connection=c.conn.id, model=c.model.id), why
        if role == "task":  # docs/PREP-HARNESS.md §4.1, like DeepTutor's task_model_agent → main model
            found = task_model(cands)
            if found is not None:
                c, why = found
                return RoleBinding(connection=c.conn.id, model=c.model.id), why
            writer = self._state("lesson_writer", cands)
            if writer.binding is not None:
                return writer.binding, "自动：没有认得出的小模型（Anthropic 兼容接口上的 Haiku 一类、百炼的 qwen flash / turbo），用备课模型"
            return None, "没有可用的对话模型：添加连接并探测模型"
        if role == "vision":
            writer = self._state("lesson_writer", cands)
            if writer.binding is not None:
                info = self.model_info(writer.binding.connection, writer.binding.model)
                if info is not None and "vision" in info.caps:
                    return writer.binding.model_copy(update={"effort": None}), "自动：备课模型能读图，直接用它"
            c = first_with(cands, "vision")
            if c is None:
                return None, "没有能读图的模型（可选）"
            return RoleBinding(connection=c.conn.id, model=c.model.id), f"自动：{c.conn.name} 上第一个能读图的模型"
        if role == "tts":
            return None, "不自动选择付费语音；未设置时用 edge-tts"
        if role == "stt":
            c = first_with([x for x in cands if x.conn.kind == "openai"], "stt")
            if c is None:
                return None, "没有语音识别模型；用浏览器自带的识别"
            return RoleBinding(connection=c.conn.id, model=c.model.id, language="zh"), \
                f"自动：{c.conn.name} 上第一个语音识别模型"
        # align: only when a tts engine without word timings is in use
        tts = self._state("tts", cands)
        if tts.binding is None:
            return None, "只有设置了语音合成模型时才需要对时间"
        rec = self._record(tts.binding.connection)
        if rec is not None and rec.get("preset") in _TIMED_TTS_PRESETS:
            return None, "这个语音引擎自带字级时间，不需要对齐"
        c = first_with([x for x in cands if x.conn.kind == "openai"], "stt_words")
        if c is None:
            return None, "没有带字级时间戳的识别模型（如 whisper-1）；按字数插值"
        return RoleBinding(connection=c.conn.id, model=c.model.id, language="zh"), \
            f"自动：{c.conn.name} 上第一个带字级时间戳的识别模型"

    def _state(self, role: Role, cands: list[Candidate] | None = None) -> RoleState:
        cands = self._candidates() if cands is None else cands
        voided: list[str] = []
        stored = self.data["roles"].get(role)
        if stored:
            try:
                b = RoleBinding.model_validate(stored)
            except ValueError:
                b = None
                voided.append("设置文件里的选择读不懂，已忽略")
            if b is not None:
                why = self._check_binding(role, b)
                if why is None:
                    return RoleState(role=role, binding=b, source="settings", reason="设置页里选的",
                                     candidates=self._role_candidates(role, cands))
                voided.append(f"设置里的选择作废：{why}")
        eb = self._env_binding(role)
        if eb is not None:
            why = self._check_binding(role, eb)
            if why is None:
                return RoleState(role=role, binding=eb, source="env",
                                 reason="；".join([*voided, f"环境变量 LT_ROLE_{role.upper()}"]),
                                 candidates=self._role_candidates(role, cands))
            voided.append(f"环境变量 LT_ROLE_{role.upper()} 作废：{why}")
        b, why = self._auto(role, cands)
        return RoleState(role=role, binding=b, source="auto" if b else "none", reason="；".join([*voided, why]),
                         candidates=self._role_candidates(role, cands))

    @staticmethod
    def _role_candidates(role: Role, cands: list[Candidate]) -> list[RoleBinding]:
        cap = ROLE_CAPS[role]
        out = []
        for c in cands:
            if cap in c.model.caps and not (role in ("tts", "stt", "align") and c.conn.kind == "anthropic"):
                out.append(RoleBinding(connection=c.conn.id, model=c.model.id))
        return out

    def resolve(self, role: Role) -> ResolvedRole | None:
        """Effective model of a role: settings file > environment > auto-detected default. None:
        no model can serve it (callers fall back: ReplayModel / _fallback / edge-tts / browser)."""
        self._detect_in_background()
        st = self._state(role)
        if st.binding is None:
            return None
        conn = self.connection(st.binding.connection)
        if conn is None:
            return None
        return ResolvedRole(role=role, connection=conn, binding=st.binding, source=st.source)

    def _detect_in_background(self) -> None:
        """Connections never detected: one background detection each (10 s), results saved."""
        pending = [r["id"] for r in self._records(enabled_only=True)
                   if r["id"] not in self.data["detected"] and r["id"] not in self._background]
        if not pending:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        for cid in pending:
            self._background.add(cid)

            async def run(cid: str = cid) -> None:
                try:
                    await asyncio.wait_for(self.detect(cid), BACKGROUND_DETECT_TIMEOUT_S)
                except Exception as exc:  # noqa: BLE001 - background, logged by code only
                    log.info("background detection of %s did not finish (%s)", cid, type(exc).__name__)

            task = loop.create_task(run())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def chat_client(self, conn: ResolvedConnection) -> ChatClient:
        """One client per connection; rebuilt (the old one closed) when the connection changes."""
        fp = (conn.kind, conn.base_url, hashlib.sha256(conn.api_key.encode()).hexdigest(),
              tuple(sorted(conn.headers.items())), conn.api_version)
        cached = self._clients.get(conn.id)
        if cached is not None and cached[0] == fp:
            return cached[1]
        if cached is not None:
            self._close_later(cached[1])

        def info(model: str, cid: str = conn.id) -> ModelInfo | None:
            return self.model_info(cid, model)

        client: ChatClient
        if conn.kind == "anthropic":
            from .anthropic import AnthropicChat

            client = AnthropicChat(conn, model_info=info)
        else:
            from .openai_compat import OpenAICompatChat

            client = OpenAICompatChat(conn, model_info=info)
        self._clients[conn.id] = (fp, client)
        return client

    def _close_later(self, client: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop: the SDK's transport is released with the object
        task = loop.create_task(client.aclose())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _port(self, role: Role) -> Any:
        """The voice port of a role, built by the voice package's factories and cached per binding."""
        r = self.resolve(role)
        if r is None:
            return None
        key = (role, r.connection.id, r.connection.base_url, hashlib.sha256(r.connection.api_key.encode()).hexdigest(),
               r.binding.model_dump_json())
        if key in self._ports:
            return self._ports[key]
        try:
            if role == "tts":
                from ..tts.factory import make_tts

                port = make_tts(r.connection, r.binding)
            else:
                from ..voice.stt import make_stt

                port = make_stt(r.connection, r.binding)
        except NotImplementedError:
            log.warning("%s role is set but the voice adapters are not implemented yet; keeping the v0.3 path", role)
            port = None
        except ProviderError as exc:
            log.warning("%s role %s unusable: %s", role, r.label, exc.code)
            port = None
        self._ports = {k: v for k, v in self._ports.items() if k[0] != role}
        self._ports[key] = port
        return port

    def tts(self) -> TtsPort | None:
        """The ``tts`` role as a TtsPort (built by ``tutor.tts.factory.make_tts``), wrapped for timing
        alignment when the ``align`` role is set (``tutor.tts.timing.AlignedTts``)."""
        port = self._port("tts")
        if port is None:
            return None
        aligner = self.aligner()
        if aligner is None:
            return port
        from ..tts.timing import AlignedTts

        return AlignedTts(port, aligner)

    def stt(self) -> SttPort | None:
        """The ``stt`` role as an SttPort (``tutor.voice.stt.make_stt``)."""
        return self._port("stt")

    def aligner(self) -> SttPort | None:
        """The ``align`` role (an STT model with word timestamps), or None."""
        return self._port("align")

    # ---------------------------------------------------------------- settings (REST)

    def _view(self, rec: Mapping[str, Any]) -> ConnectionView:
        env = self._environ()
        det = self.data["detected"].get(rec["id"]) or {}
        return ConnectionView(
            id=rec["id"], origin=rec.get("origin", "settings"), name=rec.get("name") or rec["id"],
            kind=rec.get("kind", "openai"), base_url=rec.get("base_url", ""),
            key_set=store.key_source(rec, env) != "none", key_source=store.key_source(rec, env),
            key_env=rec.get("key_env"), headers={k: store.SECRET_MASK for k in (rec.get("headers") or {})},
            api_version=rec.get("api_version"), preset=rec.get("preset"), enabled=rec.get("enabled", True),
            models=self._models(rec), detected_at=det.get("at"), last_error=det.get("error"),
            overrides=[ModelOverride.model_validate(m) for m in rec.get("models") or [] if isinstance(m, dict)],
        )

    def view(self) -> ProviderSettings:
        cands = self._candidates()
        return ProviderSettings(connections=[self._view(r) for r in self._records()],
                                roles=[self._state(role, cands) for role in ROLES], presets=list(PRESETS))

    def upsert(self, conn_id: str | None, body: ConnectionIn) -> ConnectionView:
        """Create (``conn_id`` None) or update a settings connection. ``KeyError``: no such connection;
        ``PermissionError``: an environment connection (read-only)."""
        if conn_id is not None and conn_id.startswith("env-"):
            raise PermissionError("环境变量里的连接只读，请改环境变量")
        conns = self.data["connections"]
        if conn_id is None:
            idx, current = None, None
            conn_id = store.new_conn_id({c["id"] for c in conns} | set(store.ENV_IDS))
        else:
            idx = next((i for i, c in enumerate(conns) if c["id"] == conn_id), None)
            if idx is None:
                raise KeyError(conn_id)
            current = conns[idx]
        rec = store.record_from_input(body, current, conn_id)
        for s in store.secrets_of(rec):
            redact.add_secret(s)
        if idx is None:
            conns.append(rec)
        else:
            conns[idx] = rec
        self._save()
        self._forget(conn_id)
        return self._view(dict(rec, origin="settings"))

    def delete(self, conn_id: str) -> None:
        if conn_id.startswith("env-"):
            raise PermissionError("环境变量里的连接只读，请改环境变量")
        conns = self.data["connections"]
        if not any(c["id"] == conn_id for c in conns):
            raise KeyError(conn_id)
        self.data["connections"] = [c for c in conns if c["id"] != conn_id]
        self.data["detected"].pop(conn_id, None)
        self._save()  # role entries pointing at it stay and are voided with a reason (§2.3)
        self._forget(conn_id)

    def _forget(self, conn_id: str) -> None:
        cached = self._clients.pop(conn_id, None)
        if cached is not None:
            self._close_later(cached[1])
        self._ports = {k: v for k, v in self._ports.items() if k[1] != conn_id}
        self._background.discard(conn_id)

    async def detect(self, conn_id: str) -> DetectResult:
        """``GET …/models`` of a stored or environment connection; the result is saved (models on
        success, the error code otherwise; earlier models are kept on failure)."""
        conn = self.connection(conn_id)
        if conn is None:
            raise KeyError(conn_id)
        res = await probe(conn)
        entry = dict(self.data["detected"].get(conn_id) or {})
        if res.status == "ok":
            entry.update(at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         models=[m.model_dump(mode="json", exclude_none=True) for m in res.models], error=None,
                         http_status=res.http_status)
        else:
            entry.update(error=res.status, http_status=res.http_status)
            entry.setdefault("models", [])
        self.data["detected"][conn_id] = entry
        self._save()
        self._ports = {k: v for k, v in self._ports.items() if k[1] != conn_id}
        log.info("detected %s: %s, %d models", conn_id, res.status, len(res.models))
        return res

    async def probe(self, body: ConnectionIn, conn_id: str | None = None) -> DetectResult:
        """Detect with an unsaved form. ``conn_id``: the connection being edited, whose stored key and
        header values replace ``"***"`` in the form. Nothing is stored."""
        current = None
        if conn_id is not None:
            current = next((c for c in self.data["connections"] if c["id"] == conn_id), None)
            if current is None and conn_id.startswith("env-"):
                current = self._record(conn_id)
        rec = store.record_from_input(body, current, conn_id or "probe")
        return await probe(store.resolve_record(rec, self._environ()))

    def assign(self, assign: list[RoleAssign]) -> ProviderSettings:
        """Set or clear (``binding=None``) the settings choice of roles. ``ValueError`` (Chinese) when a
        binding names an unknown connection or a model without the capability the role needs."""
        roles = dict(self.data["roles"])
        for a in assign:
            if a.binding is None:
                roles.pop(a.role, None)
                continue
            b = a.binding
            if b.speed is not None and not 0.5 <= b.speed <= 2.0:
                raise ValueError("语速要在 0.5 到 2 之间")
            why = self._check_binding(a.role, b)
            if why is not None:
                raise ValueError(why)
            roles[a.role] = b.model_dump(mode="json", exclude_none=True)
        self.data["roles"] = roles
        self._save()
        self._ports.clear()
        return self.view()

    # ---------------------------------------------------------------- test connection

    async def trial(self, conn_id: str, req: TrialRequest) -> TrialResult:
        """One small billable call, only on a click (docs/V04-ARCH.md §2.8)."""
        conn = self.connection(conn_id)
        if conn is None:
            raise KeyError(conn_id)
        t0 = time.monotonic()

        def ms() -> int:
            return round((time.monotonic() - t0) * 1000)

        try:
            if req.role in ("lesson_writer", "task", "answerer", "vision"):
                images: tuple[ImagePart, ...] = ()
                prompt = TRIAL_PROMPT
                if req.role == "vision":
                    images = (ImagePart(mime="image/png", data_b64=solid_png_b64()),)
                    prompt = "这张图是什么颜色？只回答颜色。"
                res = await self.chat_client(conn).chat(ChatRequest(
                    model=req.model, system="", messages=(ChatMsg(role="user", text=prompt, images=images),),
                    max_tokens=TRIAL_MAX_TOKENS, effort="low", timeout_s=30.0))
                if not res.text.strip():
                    return TrialResult(ok=True, latency_ms=ms(), message=TRIAL_EMPTY.format(n=TRIAL_MAX_TOKENS))
                return TrialResult(ok=True, latency_ms=ms(), message="连接正常", sample=res.text[:40] or None)
            if conn.kind == "anthropic":
                return TrialResult(ok=False, code="unsupported", message="Anthropic 接口没有语音模型")
            binding = RoleBinding(connection=conn.id, model=req.model, voice=req.voice, language="zh")
            if req.role == "tts":
                from ..tts.factory import make_tts

                out = await make_tts(conn, binding).synthesize("你好")
                return TrialResult(ok=True, latency_ms=ms(), message="合成正常", sample=f"{out.dur} ms")
            from ..voice.stt import make_stt

            audio, mime = await self._trial_audio(conn)
            t0 = time.monotonic()
            got = await make_stt(conn, binding).transcribe(audio, mime, language="zh", words=req.role == "align")
            if req.role == "align" and not got.words:
                return TrialResult(ok=False, code="unsupported", latency_ms=ms(),
                                   message="这个模型没有返回字级时间戳，不能用来对齐")
            return TrialResult(ok=True, latency_ms=ms(), message="识别正常", sample=got.text[:40] or None)
        except ProviderError as exc:
            return TrialResult(ok=False, code=exc.code, http_status=exc.status, latency_ms=ms(), message=exc.public)
        except NotImplementedError:
            return TrialResult(ok=False, code="unsupported", message="语音功能还没有接上（voice 包未完成）")
        except Exception as exc:  # noqa: BLE001 - a TTS engine failure, say; never echo its text
            log.info("trial of %s/%s failed: %s", conn_id, req.role, type(exc).__name__)
            return TrialResult(ok=False, code="server", latency_ms=ms(), message=public("server"))

    async def _trial_audio(self, conn: ResolvedConnection) -> tuple[bytes, str]:
        """A known sentence to transcribe: this connection's own TTS model if it has one, else edge-tts."""
        from ..tts.factory import make_tts

        rec = self._record(conn.id) or {}
        tts_model = next((m.id for m in self._models(rec) if "tts" in m.caps), None)
        if tts_model is not None:
            try:
                out = await make_tts(conn, RoleBinding(connection=conn.id, model=tts_model)).synthesize(TRIAL_SPEECH)
                return out.audio, out.mime
            except (ProviderError, NotImplementedError):
                pass
        try:
            from ..tts.edge import EdgeTts

            out = await EdgeTts().synthesize(TRIAL_SPEECH)
            return out.audio, out.mime
        except Exception as exc:  # noqa: BLE001
            raise error("unsupported", detail=f"no audio for the trial ({type(exc).__name__})") from None

    async def aclose(self) -> None:
        clients = [c for _, c in self._clients.values()]
        self._clients.clear()
        for c in clients:
            try:
                await c.aclose()
            except Exception:  # noqa: BLE001
                pass
        for t in list(self._tasks):
            t.cancel()


def solid_png_b64(size: int = 8, rgb: tuple[int, int, int] = (220, 30, 30)) -> str:
    """An ``size``×``size`` single-colour PNG (the vision trial asks for its colour)."""
    raw = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return base64.b64encode(png).decode()


__all__ = ["ROLES", "ProviderHub", "solid_png_b64"]
