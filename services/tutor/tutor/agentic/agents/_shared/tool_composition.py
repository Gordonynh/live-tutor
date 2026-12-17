# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/_shared/tool_composition.py, DeepTutor 1.6.15. Cut to live-tutor's surface (docs/V13-ARCH.md §3.3):
# memory, check question and mastery hand-off gates plus always-on tools; workspace, knowledge-base, notebook,
# sandbox, partner and plugin composition removed; gates read the turn context instead of global stores.
"""Per-turn tool composition policy shared by the chat and mastery loops.

Owns the rule "given the turn's context flags, what tools should be
enabled?". Lives outside any single pipeline so the loops can't disagree
about which tools the pipeline auto-mounts.

Two pieces:

* :data:`AUTO_MOUNTED_TOOLS` — tools whose mounting is owned by the
  pipeline (auto-on under specific conditions), not by user toggles.
  Membership here hides the tool from the user's composer / settings UI.
* :func:`compose_enabled_tools` — pure function that takes the user's
  toggled list + a :class:`ToolMountFlags` and returns the final, ordered
  enabled-tool list for one turn.

Callers resolve their own flags from the turn context.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from tutor.agentic.tools.builtin import (
    BUILTIN_TOOL_NAMES,
    CONFIGURABLE_BUILTIN_TOOL_NAMES,
    USER_TOGGLEABLE_TOOL_NAMES,
)

# Tools whose mounting is owned by the pipeline (auto-on under specific
# context conditions), not by the user's composer toggles. Derived from
# ``CONFIGURABLE_BUILTIN_TOOL_NAMES`` so the two never drift apart.
AUTO_MOUNTED_TOOLS: frozenset[str] = frozenset(CONFIGURABLE_BUILTIN_TOOL_NAMES)

# Conditional auto-mounts: tool name -> the ``ToolMountFlags`` attribute that
# gates it. Insertion order fixes the default surface's conditional-tool order.
_CONDITIONAL_MOUNT_FLAGS: dict[str, str] = {
    "read_memory": "has_memory",
    # A check question belongs to chat; a mastery turn quizzes with ``mastery_quiz`` (§3.3).
    "check_question": "is_chat_turn",
    # Practice sets come out of chat (docs/V14-ARCH.md §5.2).
    "practice_questions": "is_chat_turn",
    "mastery_open_session": "has_mastery_nav",
    "mastery_new_session": "has_mastery_nav",
}

# Mounted on every turn (docs/V13-ARCH.md §3.3), in this order.
ALWAYS_ON_TOOLS: tuple[str, ...] = ("library_questions", "start_lesson", "ask_user")


def default_optional_tools(excluded: Iterable[str] = ()) -> list[str]:
    """Return the user-toggleable tool list (empty in live-tutor: the surface is fixed by code)."""
    excluded_set = frozenset(excluded)
    return [
        name
        for name in USER_TOGGLEABLE_TOOL_NAMES
        if name in BUILTIN_TOOL_NAMES
        and name not in excluded_set
        and name not in AUTO_MOUNTED_TOOLS
    ]


@dataclass(frozen=True)
class ToolMountFlags:
    """Per-turn flags that drive the auto-mount policy."""

    #: The learner has memory entries the turn runtime can read.
    has_memory: bool = False
    #: The learner has at least one mastery topic to be sent back to.
    has_mastery_nav: bool = False
    #: The turn is a plain chat turn (not a mastery turn).
    is_chat_turn: bool = True


def compose_enabled_tools(
    *,
    registry: Any,
    requested_tools: list[str] | None,
    optional_whitelist: list[str],
    mount_flags: ToolMountFlags,
    capability_owned: Iterable[str] = (),
    exclusive: bool = False,
    builtin_whitelist: set[str] | None = None,
) -> list[str]:
    """Compose the per-turn enabled-tool list.

    Order:

    1. User-toggled tools (filtered through ``get_enabled`` so unknown tools
       never sneak in, intersected with ``optional_whitelist``).
    2. Conditional auto-mounts (:data:`_CONDITIONAL_MOUNT_FLAGS`).
    3. Active loop capabilities' *owned* tools (``capability_owned``).
    4. Always-on tools (:data:`ALWAYS_ON_TOOLS`).

    A loop capability (mastery) reuses the full chat surface and only *adds*
    its owned tools. ``exclusive=True`` (a capability that owns the turn) runs
    on ``capability_owned`` plus the ``ask_user`` floor.

    ``builtin_whitelist`` gates the built-in auto-mounts (steps 2 and 4).
    ``None`` means "no gating"; a set only subtracts. The turn runtime uses it
    to withhold tools (for example when no lesson can be prepared).

    The result is ordered and deduplicated.
    """
    if exclusive:
        owned = [str(name) for name in capability_owned if str(name).strip()]
        return _ordered_unique([*owned, "ask_user"])

    def _builtin_allowed(name: str) -> bool:
        return builtin_whitelist is None or name in builtin_whitelist

    composed: list[str] = [
        tool.name
        for tool in registry.get_enabled(requested_tools or [])
        if tool.name in optional_whitelist
    ]
    for tool_name, flag in _CONDITIONAL_MOUNT_FLAGS.items():
        if getattr(mount_flags, flag) and _builtin_allowed(tool_name):
            composed.append(tool_name)
    composed.extend(str(name) for name in capability_owned if str(name).strip())
    for always_on in ALWAYS_ON_TOOLS:
        if _builtin_allowed(always_on):
            composed.append(always_on)
    return _ordered_unique(composed)


def _ordered_unique(names: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        result.append(name)
    return result


def user_has_memory(context: Any) -> bool:
    """Whether the turn runtime handed over a memory reader that has something to read.

    Drives the auto-mount of ``read_memory``. The reader lives at
    ``context.extension("memory")`` as ``read`` (a callable returning the
    entries as text) with an optional ``has`` (a cheap callable or bool).
    Fails closed (returns ``False``) on any error.
    """
    try:
        memory = context.extension("memory")
        if not callable(memory.get("read")):
            return False
        has = memory.get("has", True)
        return bool(has() if callable(has) else has)
    except Exception:
        return False


def user_has_mastery_topics(context: Any) -> bool:
    """Whether the learner has any mastery topic worth navigating to.

    Auto-mount gate for the ``mastery_*`` navigation tools. The turn runtime
    states it as ``context.metadata["has_mastery_topics"]``; absent means no.
    """
    try:
        return bool((context.metadata or {}).get("has_mastery_topics"))
    except Exception:
        return False


__all__ = [
    "ALWAYS_ON_TOOLS",
    "AUTO_MOUNTED_TOOLS",
    "ToolMountFlags",
    "compose_enabled_tools",
    "default_optional_tools",
    "user_has_mastery_topics",
    "user_has_memory",
]
