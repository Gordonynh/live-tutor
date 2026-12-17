# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/services/llm/test_multimodal.py, DeepTutor 1.6.15. Image-injection cases removed (no images in this
# version); the vision cases declare the capability instead of reading upstream's table.
"""Tests for the multimodal fallback (upstream's stage 2; live-tutor injects no images, so the
stage-1 injection cases are not ported).

Stage 2 (:func:`should_degrade_to_text` + :func:`strip_image_parts*`) is the
post-failure fallback: applied at each call site's retry seam, it strips images
and retries text-only only when the model is *not* in the known-vision
allowlist.
"""

from __future__ import annotations

import pytest

from tutor.agentic.services.llm.multimodal import (
    has_image_parts,
    should_degrade_to_text,
    strip_image_parts,
    strip_image_parts_inplace,
)


def _img_messages() -> list[dict]:
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "what is this"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        }
    ]


def test_should_degrade_only_for_non_vision_model_with_images() -> None:
    from tutor.agentic.services.llm.capabilities import set_capability_overrides

    msgs = _img_messages()
    # Not declared vision-capable → degrade to text on failure.
    assert should_degrade_to_text("moonshot", "moonshot-v1-8k", msgs) is True
    # Declared vision-capable (live-tutor records it at discovery) → keep images, surface the error.
    set_capability_overrides("openai", "gpt-4o", {"supports_vision": True})
    assert should_degrade_to_text("openai", "gpt-4o", msgs) is False


def test_should_degrade_is_false_without_images() -> None:
    text_only = [{"role": "user", "content": "hi"}]
    assert should_degrade_to_text("moonshot", "moonshot-v1-8k", text_only) is False


def test_strip_image_parts_inplace_mutates_and_reports() -> None:
    msgs = _img_messages()
    assert has_image_parts(msgs) is True
    changed = strip_image_parts_inplace(msgs)
    assert changed is True
    assert has_image_parts(msgs) is False
    # The text block survives; the image becomes a placeholder.
    types = [p["type"] for p in msgs[0]["content"]]
    assert types == ["text", "text"]
    # No-op on a message list without images.
    assert strip_image_parts_inplace([{"role": "user", "content": "hi"}]) is False


def test_strip_image_parts_returns_new_list_without_mutating() -> None:
    msgs = _img_messages()
    stripped = strip_image_parts(msgs)
    assert has_image_parts(stripped) is False
    # Original is untouched (new-list variant).
    assert has_image_parts(msgs) is True
