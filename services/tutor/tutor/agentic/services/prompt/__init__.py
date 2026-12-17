# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/prompt/__init__.py, DeepTutor 1.6.15. Copied unchanged apart from this header and the docstring.
"""
Prompt Service
==============

Prompt packs of the agent loop (``tutor/agentic/prompts/zh``).

Usage:
    from tutor.agentic.services.prompt import get_prompt_manager, PromptManager

    # Get singleton manager
    pm = get_prompt_manager()

    # Load prompts for an agent
    prompts = pm.load_prompts("chat", "agentic_chat", language="zh")

    # Get specific prompt
    system_prompt = pm.get_prompt(prompts, "system", "base")
"""

from .language import (
    append_language_directive,
    is_chinese,
    language_directive,
    language_label,
    normalize_language,
)
from .lookup import prompt_text
from .manager import PromptManager, get_prompt_manager

__all__ = [
    "PromptManager",
    "append_language_directive",
    "get_prompt_manager",
    "is_chinese",
    "language_directive",
    "language_label",
    "normalize_language",
    "prompt_text",
]
