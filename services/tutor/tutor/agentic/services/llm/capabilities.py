# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/capabilities.py, DeepTutor 1.6.15. Replaces the provider capability tables with a
# shim over live-tutor: defaults plus per-(binding, model) overrides set by the turn runtime from model discovery.
"""Model capability flags read by the agent loop.

Upstream keeps a large per-provider table; live-tutor's providers record what a model can do when it is
discovered (docs/V13-ARCH.md §4.1), so here the loop only asks. The turn runtime calls
:func:`set_capability_overrides` for the bound model; unset flags take :data:`DEFAULT_CAPABILITIES`.
"""

from __future__ import annotations

from typing import Any

DEFAULT_CAPABILITIES: dict[str, bool] = {
    "supports_tools": True,
    "supports_streaming": True,
    "supports_vision": False,
    "supports_vision_url": False,
}

_OVERRIDES: dict[tuple[str, str], dict[str, bool]] = {}


def _key(binding: str | None, model: str | None) -> tuple[str, str]:
    return ((binding or "").strip().lower(), (model or "").strip().lower())


def set_capability_overrides(binding: str | None, model: str | None, flags: dict[str, Any]) -> None:
    """Record what the bound model can do (``supports_tools`` …); replaces earlier flags."""
    _OVERRIDES[_key(binding, model)] = {name: bool(value) for name, value in flags.items()}


def clear_capability_overrides() -> None:
    _OVERRIDES.clear()


def get_capability(binding: str | None, name: str, model: str | None = None, default: Any = None) -> Any:
    flags = _OVERRIDES.get(_key(binding, model)) or _OVERRIDES.get(_key(binding, None)) or {}
    if name in flags:
        return flags[name]
    return DEFAULT_CAPABILITIES.get(name, default)


def supports_tools(binding: str, model: str | None = None) -> bool:
    return bool(get_capability(binding, "supports_tools", model, default=False))


def supports_streaming(binding: str, model: str | None = None) -> bool:
    return bool(get_capability(binding, "supports_streaming", model, default=True))


def supports_vision(binding: str, model: str | None = None) -> bool:
    return bool(get_capability(binding, "supports_vision", model, default=False))


def supports_vision_url(binding: str, model: str | None = None) -> bool:
    return bool(get_capability(binding, "supports_vision_url", model, default=False))


__all__ = [
    "DEFAULT_CAPABILITIES",
    "clear_capability_overrides",
    "get_capability",
    "set_capability_overrides",
    "supports_streaming",
    "supports_tools",
    "supports_vision",
    "supports_vision_url",
]
