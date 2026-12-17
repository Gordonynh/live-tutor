# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/i18n/__init__.py, deeptutor/i18n/status_i18n.py, DeepTutor 1.6.15. Replaces the i18n package with a
# shim: only StatusI18n, reading the ``status`` section of a prompt pack (``question_status.v1.yaml``).
"""Localized status strings of a capability (docs/V14-ARCH.md §2.2).

A pack holds one top-level ``status:`` mapping, key → string; strings may use ``{name}`` placeholders. Missing
keys or packs fall back to the ``default`` argument. live-tutor ships Chinese only, and the keys are the reason
codes of the pipeline's error events (``topic_required``, ``mimic_empty`` …).
"""

from __future__ import annotations

from typing import Any


class StatusI18n:
    """Per-capability localized status-string lookup."""

    __slots__ = ("_strings",)

    def __init__(self, name: str, language: str, *, module: str) -> None:
        # Imported lazily, as upstream: the prompt service pulls in services.config.
        from tutor.agentic.services.prompt import get_prompt_manager

        prompts = get_prompt_manager().load_prompts(module_name=module, agent_name=name, language=language)
        raw = prompts.get("status") if isinstance(prompts, dict) else None
        self._strings: dict[str, Any] = raw if isinstance(raw, dict) else {}

    def t(self, key: str, default: str = "", /, **kwargs: Any) -> str:
        value = self._strings.get(key)
        text = value if isinstance(value, str) and value else default
        if kwargs and text:
            try:
                return text.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return text
        return text


__all__ = ["StatusI18n"]
