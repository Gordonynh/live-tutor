# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/multimodal.py, DeepTutor 1.6.15. Image injection from attachments removed (no images in
# this version); image detection, stripping and the text-degrade decision copied unchanged.
"""
Multimodal Message Utilities
=============================

Detects, strips and degrades image parts in OpenAI-shaped messages. Upstream also injects image
attachments here; live-tutor's chat loop sends none in this version.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .capabilities import supports_vision


@dataclass
class MultimodalResult:
    """Result of Stage-1 multimodal message preparation.

    Images are injected optimistically for every provider, so there is no
    "stripped because unsupported" outcome here — that decision is deferred
    to the Stage-2 fallback at each call site's retry seam (see
    :func:`should_degrade_to_text`).
    """

    messages: list[dict[str, Any]]
    # Number of url-only images we had to drop because the provider requires
    # base64 and we couldn't resolve the URL locally (external URL or missing
    # file). The caller can surface this to the user.
    url_images_dropped: int = 0


def prepare_multimodal_messages(
    messages: list[dict[str, Any]],
    attachments: list[Any] | None,
    binding: str = "openai",
    model: str | None = None,
) -> MultimodalResult:
    """live-tutor sends no images to the chat loop in this version (docs/V13-ARCH.md §3.1): messages pass
    through unchanged and image attachments are ignored."""
    _ = attachments, binding, model
    return MultimodalResult(messages=messages)


_IMAGE_BLOCK_TYPES = frozenset({"image_url", "image"})


def _block_image_placeholder(block: dict[str, Any]) -> str:
    """Human-readable text placeholder for an image block being stripped."""
    meta = block.get("_meta") or {}
    label = ""
    if isinstance(meta, dict):
        label = str(meta.get("path") or meta.get("filename") or "").strip()
    if not label and block.get("type") == "image_url":
        image_url = block.get("image_url") or {}
        if isinstance(image_url, dict):
            url = str(image_url.get("url") or "").strip()
            if url and not url.startswith("data:"):
                label = url
    return f"[image: {label}]" if label else "[image omitted]"


def has_image_parts(messages: list[dict[str, Any]]) -> bool:
    """Return True when any message content contains image blocks."""
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if isinstance(item, dict) and item.get("type") in _IMAGE_BLOCK_TYPES:
                return True
    return False


def strip_image_parts(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a **new** message list with image blocks replaced by text
    placeholders. Use when the caller must preserve the original (e.g. to
    attempt a text-only retry while keeping the image payload for a possible
    second provider)."""
    stripped: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            stripped.append(dict(msg))
            continue
        new_content: list[dict[str, Any]] = [
            {"type": "text", "text": _block_image_placeholder(item)}
            if isinstance(item, dict) and item.get("type") in _IMAGE_BLOCK_TYPES
            else item
            for item in content
        ]
        stripped.append({**msg, "content": new_content})
    return stripped


def strip_image_parts_inplace(messages: list[dict[str, Any]]) -> bool:
    """Replace image blocks with text placeholders **in place**; return True
    if any were replaced.

    Used by call sites that share one message list across retries / loop
    iterations (the chat agentic loop) so the degrade persists and images are
    not re-sent — and re-rejected — on every subsequent call."""
    found = False
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for idx, block in enumerate(content):
            if isinstance(block, dict) and block.get("type") in _IMAGE_BLOCK_TYPES:
                content[idx] = {"type": "text", "text": _block_image_placeholder(block)}
                found = True
    return found


def should_degrade_to_text(
    binding: str | None,
    model: str | None,
    messages: list[dict[str, Any]],
) -> bool:
    """Stage-2 fallback decision.

    After a request that carried image content fails, return True when we
    should strip the images and retry as text-only — i.e. the payload
    actually had image parts **and** the model is *not* in the known-vision
    allowlist (``supports_vision`` is False). For allowlisted (known
    vision-capable) models we keep the images so a genuine error surfaces
    instead of silently returning a misleading text-only answer.
    """
    if not has_image_parts(messages):
        return False
    return not supports_vision(binding or "openai", model)


__all__ = [
    "MultimodalResult",
    "has_image_parts",
    "prepare_multimodal_messages",
    "should_degrade_to_text",
    "strip_image_parts",
    "strip_image_parts_inplace",
]
