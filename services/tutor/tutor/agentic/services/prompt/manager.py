# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/prompt/manager.py, DeepTutor 1.6.15. Reads only tutor/agentic/prompts/zh/ with
# versioned file names (<agent>.v<N>.yaml, highest N wins) and reports each pack's sha256 prefix.
"""Prompt manager of the agent loop (docs/V13-ARCH.md §4.6).

Packs keep upstream's YAML key structure, so the assemblers read them unchanged. live-tutor ships one
language (``zh``); a pack is found by its agent name alone (``agentic_chat`` → ``agentic_chat.v1.yaml``),
whatever module and language the caller names. :meth:`PromptManager.digest` gives the file name and the
first 16 hex digits of its sha256 for turn records and evaluations.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
from typing import Any

import yaml

from tutor.agentic.services.config import parse_language

logger = logging.getLogger(__name__)

#: tutor/agentic/prompts
PROMPTS_ROOT = Path(__file__).resolve().parents[2] / "prompts"
PROMPT_LANGUAGE = "zh"
_VERSIONED = re.compile(r"^(?P<agent>[a-z0-9_]+)\.v(?P<version>\d+)\.yaml$")


class PromptManager:
    """Prompt manager with singleton pattern and global caching."""

    _instance: "PromptManager | None" = None
    _cache: dict[str, dict[str, Any]] = {}

    def __new__(cls, root: Path | None = None) -> "PromptManager":
        if root is not None:
            # An explicit root is a separate manager (tests, tools), never the shared singleton.
            return super().__new__(cls)
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, root: Path | None = None) -> None:
        if root is not None:
            self.root = Path(root)
        elif not hasattr(self, "root"):
            self.root = PROMPTS_ROOT

    def load_prompts(
        self,
        module_name: str,
        agent_name: str,
        language: str = "zh",
        subdirectory: str | None = None,
    ) -> dict[str, Any]:
        """Load the newest version of *agent_name*'s pack ({} when there is none).

        ``module_name``, ``language`` and ``subdirectory`` are accepted for upstream call sites; the pack
        is located by agent name in the single ``zh`` directory.
        """
        _ = module_name, subdirectory
        parse_language(language)
        path = self.resolve(agent_name)
        if path is None:
            logger.warning("no prompt pack named %s", agent_name)
            return {}
        cache_key = str(path)
        if cache_key in self._cache:
            return self._cache[cache_key]
        try:
            prompts = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:
            logger.warning("failed to load prompt pack %s", path.name, exc_info=True)
            return {}
        if prompts:
            self._cache[cache_key] = prompts
        return prompts

    def resolve(self, agent_name: str) -> Path | None:
        """Path of the highest ``<agent_name>.v<N>.yaml`` under ``prompts/zh``."""
        lang_dir = self.root / PROMPT_LANGUAGE
        if not lang_dir.is_dir():
            return None
        best: tuple[int, Path] | None = None
        for path in lang_dir.iterdir():
            match = _VERSIONED.match(path.name)
            if match is None or match.group("agent") != agent_name:
                continue
            version = int(match.group("version"))
            if best is None or version > best[0]:
                best = (version, path)
        return best[1] if best else None

    def digest(self, agent_name: str) -> tuple[str, str] | None:
        """``(file name, sha256 prefix of 16 hex digits)`` of the pack in use, or ``None``."""
        path = self.resolve(agent_name)
        if path is None:
            return None
        return path.name, hashlib.sha256(path.read_bytes()).hexdigest()[:16]

    def get_prompt(
        self,
        prompts: dict[str, Any],
        section: str,
        field: str | None = None,
        fallback: str = "",
    ) -> str:
        """Safely get a prompt string from a loaded pack."""
        if section not in prompts:
            return fallback

        value = prompts[section]

        if field is None:
            return value if isinstance(value, str) else fallback

        if isinstance(value, dict) and field in value:
            result = value[field]
            return result if isinstance(result, str) else fallback

        return fallback

    def clear_cache(self, module_name: str | None = None) -> None:
        """Clear cached packs (all of them; packs are keyed by path, not module)."""
        _ = module_name
        self._cache.clear()

    def reload_prompts(
        self,
        module_name: str,
        agent_name: str,
        language: str = "zh",
        subdirectory: str | None = None,
    ) -> dict[str, Any]:
        """Force reload prompts, bypassing cache."""
        path = self.resolve(agent_name)
        if path is not None:
            self._cache.pop(str(path), None)
        return self.load_prompts(module_name, agent_name, language, subdirectory)


# Global singleton instance
_prompt_manager: PromptManager | None = None


def get_prompt_manager() -> PromptManager:
    """Get the global PromptManager instance."""
    global _prompt_manager
    if _prompt_manager is None:
        _prompt_manager = PromptManager()
    return _prompt_manager
