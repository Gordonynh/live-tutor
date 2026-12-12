"""Literal search in the session history: the query is bounded, the excerpt is a short window around the match.

Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
Source: ``deeptutor/services/session/search.py``. Changes: shorter excerpt (one sidebar line), names.
"""

from __future__ import annotations

import re

MAX_QUERY_CHARS = 200
MAX_EXCERPT_CHARS = 80


def normalize_query(value: str | None) -> str:
    """Trim and bound a user-entered literal query."""
    return str(value or "").strip()[:MAX_QUERY_CHARS]


def bounded_excerpt(content: str, query: str, limit: int = MAX_EXCERPT_CHARS) -> str:
    """A short plain-text window around the first literal (case-insensitive) match."""
    text = " ".join(str(content or "").split())
    if not text:
        return ""
    match = re.search(re.escape(query), text, flags=re.IGNORECASE) if query else None
    if match is None:
        return text[:limit] + ("…" if len(text) > limit else "")
    before = limit // 4
    start = max(0, match.start() - before)
    end = min(len(text), start + limit)
    if end - start < limit:
        start = max(0, end - limit)
    excerpt = text[start:end]
    if start:
        excerpt = f"…{excerpt}"
    if end < len(text):
        excerpt = f"{excerpt}…"
    return excerpt
