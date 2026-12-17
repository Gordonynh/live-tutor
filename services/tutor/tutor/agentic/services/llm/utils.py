# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/utils.py, DeepTutor 1.6.15. Only clean_thinking_tags is kept (copied unchanged).
"""Text helpers for model output."""

from __future__ import annotations

import re


def clean_thinking_tags(
    content: str,
    binding: str | None = None,
    model: str | None = None,
) -> str:
    """Remove <think> tags from model output."""
    if not content:
        return ""

    closed_pattern = re.compile(
        r"`?<\s*(?P<tag>think(?:ing)?)\b[^>]*>`?.*?`?<\s*/\s*(?P=tag)\s*>`?",
        re.DOTALL | re.IGNORECASE,
    )
    cleaned = re.sub(closed_pattern, "", content)
    # Streaming providers can surface a final partial block if the request is
    # interrupted after reasoning has started. Never expose that scratchpad.
    unclosed_pattern = re.compile(
        r"`?<\s*think(?:ing)?\b[^>]*>`?.*$",
        re.DOTALL | re.IGNORECASE,
    )
    cleaned = re.sub(unclosed_pattern, "", cleaned)
    cleaned = re.sub(r"`?<\s*/\s*think(?:ing)?\s*>`?", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


__all__ = ["clean_thinking_tags"]
