# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/config/model_catalog.py (ModelCatalogService.load/save atomic write,
# CATALOG_SECRET_MASK, restore_catalog_secrets, conn-<hex> ids), DeepTutor 1.6.15. One flat file of
# connections + roles + detected models instead of the multi-service catalog; mode 600 / 700.
"""The provider settings file (docs/V04-ARCH.md §2.3) and the connections that come from the
environment.

File: ``{"version": 1, "connections": [...], "roles": {role: RoleBinding}, "detected": {conn id:
{"at": ISO, "models": [ModelInfo], "error": code | null, "http_status": int | null}}}``. A connection
record holds what the user wrote, including ``api_key`` and header values: the file is the only
place a key lives (directory 700, file 600, written via temp file → fsync → ``os.replace``).

Secrets on the way in follow DeepTutor's mask-and-restore rule: ``"***"`` (or an absent key) keeps
the stored value, ``""`` clears it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from contracts import ConnectionIn

from .base import ResolvedConnection
from .discovery import normalize_base_url

log = logging.getLogger("tutor.providers")

SECRET_MASK = "***"
VERSION = 1
ENV_IDS = ("env-anthropic", "env-openai", "env-llm")
# FIX4 #3: ``key_env`` may only name a variable that holds an API key, never an arbitrary one.
KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,62}_API_KEY$")
KEY_ENV_NAMES = frozenset({"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LT_LLM_API_KEY", "DASHSCOPE_API_KEY",
                           "DEEPSEEK_API_KEY", "MOONSHOT_API_KEY", "SILICONFLOW_API_KEY", "ZHIPUAI_API_KEY",
                           "ARK_API_KEY", "MINIMAX_API_KEY", "VOLCENGINE_API_KEY"})


def valid_key_env(name: str | None) -> bool:
    return bool(name) and (name in KEY_ENV_NAMES or bool(KEY_ENV_RE.match(name or "")))


def origin(url: str | None) -> tuple[str, str, int | None] | None:
    """(scheme, host, port) of a base URL; None when it cannot be read. A stored secret belongs to
    this origin: the key typed for one host is never sent to another (FIX4 #3)."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return None
    if not parts.scheme or not parts.hostname:
        return None
    return parts.scheme.lower(), parts.hostname.lower(), port


def same_origin(a: str | None, b: str | None) -> bool:
    oa = origin(a)
    return oa is not None and oa == origin(b)


def empty() -> dict[str, Any]:
    return {"version": VERSION, "connections": [], "roles": {}, "detected": {}}


def new_conn_id(taken: set[str]) -> str:
    while True:
        cid = f"conn-{uuid.uuid4().hex[:8]}"
        if cid not in taken:
            return cid


class SettingsFile:
    """Load / atomic save of the settings file. Thread-safe; the hub keeps the parsed copy."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.is_file():
                return empty()
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                log.warning("provider settings file is unreadable; starting empty (the file is left as is)")
                return empty()
            if not isinstance(data, dict):
                return empty()
            out = empty()
            out["connections"] = [c for c in data.get("connections") or [] if isinstance(c, dict) and c.get("id")]
            out["roles"] = {k: v for k, v in (data.get("roles") or {}).items() if isinstance(v, dict)}
            out["detected"] = {k: v for k, v in (data.get("detected") or {}).items() if isinstance(v, dict)}
            return out

    def save(self, data: Mapping[str, Any]) -> None:
        with self._lock:
            parent = self.path.parent
            if not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
                os.chmod(parent, 0o700)
            fd, tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=parent)  # mode 600
            tmp_path = Path(tmp)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    json.dump(data, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp_path, 0o600)
                os.replace(tmp_path, self.path)
            finally:
                tmp_path.unlink(missing_ok=True)


# ------------------------------------------------------------------ records


def record_from_input(body: ConnectionIn, current: Mapping[str, Any] | None, conn_id: str) -> dict[str, Any]:
    """The stored record of a connection after a create / update, with secrets restored.

    FIX4 #3: ``"***"`` restores a stored key or header value only while the base URL keeps the
    scheme, host and port it was stored with; pointing the connection elsewhere drops them unless
    new values are typed. ``key_env`` must name an API-key variable (``ValueError`` otherwise)."""
    cur = current or {}
    base_url = normalize_base_url(body.kind, body.base_url)
    keep = bool(cur) and same_origin(base_url, cur.get("base_url"))
    if body.api_key is None or body.api_key == SECRET_MASK:
        api_key = cur.get("api_key", "") if keep else ""
    else:
        api_key = body.api_key.strip()
    old_headers = (cur.get("headers") or {}) if keep else {}
    headers = {k: (old_headers.get(k, "") if v == SECRET_MASK else v) for k, v in body.headers.items()}
    key_env = (body.key_env or "").strip() or None
    if key_env is not None and not valid_key_env(key_env):
        raise ValueError("密钥环境变量名只能是 XXX_API_KEY 这样的名字")
    return {
        "id": conn_id,
        "name": body.name,
        "kind": body.kind,
        "base_url": base_url,
        "api_key": api_key,
        "key_env": key_env,
        "headers": {k: v for k, v in headers.items() if k.strip()},
        "api_version": body.api_version or None,
        "preset": body.preset or None,
        "models": [m.model_dump(mode="json") for m in body.models],
        "enabled": body.enabled,
    }


def resolve_record(rec: Mapping[str, Any], env: Mapping[str, str]) -> ResolvedConnection:
    """A stored or environment record ready to call. ``key_env`` wins over a stored key
    (docs/V04-ARCH.md §2.3), and only an API-key variable is ever read (FIX4 #3)."""
    key_env = rec.get("key_env")
    key = env.get(key_env, "") if key_env and valid_key_env(key_env) else ""
    return ResolvedConnection(
        id=rec["id"], name=rec.get("name") or rec["id"], kind=rec.get("kind", "openai"),
        base_url=rec.get("base_url", ""), api_key=key or rec.get("api_key", "") or "",
        headers=dict(rec.get("headers") or {}), api_version=rec.get("api_version"), preset=rec.get("preset"),
        origin=rec.get("origin", "settings"),
    )


def key_source(rec: Mapping[str, Any], env: Mapping[str, str]) -> str:
    if rec.get("origin") == "env":
        return "env" if rec.get("api_key") else "none"
    key_env = rec.get("key_env")
    if key_env and valid_key_env(key_env) and env.get(key_env):
        return "env"
    return "settings" if rec.get("api_key") else "none"


def env_records(env: Mapping[str, str]) -> list[dict[str, Any]]:
    """Read-only connections from the environment (docs/V04-ARCH.md §2.3 table)."""
    out: list[dict[str, Any]] = []

    def add(cid: str, name: str, kind: str, base: str, key: str, key_env: str | None, preset: str | None) -> None:
        out.append({"id": cid, "name": name, "kind": kind, "base_url": normalize_base_url(kind, base),  # type: ignore[arg-type]
                    "api_key": key, "key_env": key_env, "headers": {}, "api_version": None, "preset": preset,
                    "models": [], "enabled": True, "origin": "env"})

    if env.get("ANTHROPIC_API_KEY"):
        add("env-anthropic", "Anthropic（环境变量）", "anthropic",
            env.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com", env["ANTHROPIC_API_KEY"],
            "ANTHROPIC_API_KEY", "anthropic")
    if env.get("OPENAI_API_KEY"):
        add("env-openai", "OpenAI 兼容（环境变量）", "openai",
            env.get("OPENAI_BASE_URL") or "https://api.openai.com/v1", env["OPENAI_API_KEY"], "OPENAI_API_KEY",
            "openai")
    if env.get("LT_LLM_BASE_URL"):
        kind = env.get("LT_LLM_KIND", "openai").strip().lower()
        add("env-llm", "LT_LLM（环境变量）", kind if kind in ("anthropic", "openai") else "openai",
            env["LT_LLM_BASE_URL"], env.get("LT_LLM_API_KEY", ""), "LT_LLM_API_KEY", None)
    return out


def secrets_of(rec: Mapping[str, Any]) -> list[str]:
    return [v for v in [rec.get("api_key"), *(rec.get("headers") or {}).values()] if isinstance(v, str) and v]


def copy(data: Mapping[str, Any]) -> dict[str, Any]:
    return deepcopy(dict(data))


__all__ = ["ENV_IDS", "KEY_ENV_RE", "SECRET_MASK", "origin", "same_origin", "valid_key_env", "SettingsFile", "copy", "empty", "env_records", "key_source", "new_conn_id",
           "record_from_input", "resolve_record", "secrets_of"]
