# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/runtime/registry/__init__.py, DeepTutor 1.6.15. Capability registry export removed (not ported).
"""Runtime tool registry, exported lazily."""

from __future__ import annotations

import importlib

_EXPORTS = {
    "ToolRegistry": (".tool_registry", "ToolRegistry"),
    "get_tool_registry": (".tool_registry", "get_tool_registry"),
}

__all__ = [
    "ToolRegistry",
    "get_tool_registry",
]


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value
