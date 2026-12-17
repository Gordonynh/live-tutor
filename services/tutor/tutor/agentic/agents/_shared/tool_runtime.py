# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/_shared/tool_runtime.py, DeepTutor 1.6.15. Replaces the workspace tool-runtime binder with a
# shim: arguments are returned unchanged (no workspace, no task directory) and generation tools are always dropped.
"""Per-call tool runtime binding, reduced to what the question pipeline calls (docs/V14-ARCH.md §2.2).

Upstream binds a workspace (output directory, file tools) into tool kwargs and hides image / video generation tools
that have no configured model. live-tutor has neither a workspace nor generation tools: the question pipeline's tool
surface is the read-only ``library_questions``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

#: Tools that need a generation model upstream; live-tutor configures none.
GENERATION_TOOLS: frozenset[str] = frozenset({"imagegen", "videogen"})


def drop_unconfigured_generation_tools(tools: list[str]) -> list[str]:
    """``tools`` without the generation tools (none is ever configured here)."""
    return [name for name in tools if name not in GENERATION_TOOLS]


def bind_workspace_tool_runtime(
    tool_name: str,
    args: dict[str, Any],
    context: Any,
    *,
    fallback_task_dir: Path | None = None,
) -> dict[str, Any]:
    """A copy of ``args``: there is no workspace to bind."""
    _ = tool_name, context, fallback_task_dir
    return dict(args or {})


def fallback_task_dir_from_metadata(context: Any, *, feature: str) -> Path | None:
    """No task directory: the pipeline writes no files."""
    _ = context, feature
    return None


__all__ = [
    "GENERATION_TOOLS",
    "bind_workspace_tool_runtime",
    "drop_unconfigured_generation_tools",
    "fallback_task_dir_from_metadata",
]
