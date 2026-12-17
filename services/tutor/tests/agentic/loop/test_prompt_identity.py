# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/agents/chat/test_prompt_identity.py, DeepTutor 1.6.15. The partner-identity cases removed (cut feature);
# a fixed-phrase case for live-tutor's pack added.
"""The general block carries the product identity; partner identities are not ported."""

from __future__ import annotations

from tutor.agentic.agents.loop.prompt_blocks import ChatPromptAssembler
from tutor.agentic.core.context import UnifiedContext

PROMPTS = {
    "general": "You are DeepTutor, an interactive tutor.",
    "general_partner": 'You are a companion created by the user. The name the user gave you is "{name}".',
    "general_partner_description": "The user's description of you: {description}",
    "partner_turn_policy": "Partner tutoring policy.",
    "runtime_policy": "policy",
    "loop": {"system": "loop"},
}


def _general_block(context: UnifiedContext) -> str:
    assembler = ChatPromptAssembler(prompts=PROMPTS, language="en")
    blocks = assembler.blocks(context=context, tool_manifest="- none")
    return next(b.content for b in blocks if b.name == "general")


def test_chat_turn_keeps_product_identity():
    content = _general_block(UnifiedContext(user_message="hi"))
    assert content == "You are DeepTutor, an interactive tutor."


def test_partner_turn_policy_not_added_for_plain_chat():
    assembler = ChatPromptAssembler(prompts=PROMPTS, language="en")
    blocks = assembler.blocks(context=UnifiedContext(user_message="hi"), tool_manifest="- none")
    assert all(b.name != "partner_turn_policy" for b in blocks)


def test_blank_identity_falls_back_to_product():
    context = UnifiedContext(
        user_message="hi",
        metadata={"agent_identity": {"name": "  "}},
    )
    assert _general_block(context) == "You are DeepTutor, an interactive tutor."


def test_shipped_pack_carries_the_fixed_phrase():
    """The chat pack opens with the phrase the scripted mock recognises (docs/V13-ARCH.md §4.6)."""
    from tutor.agentic.services.prompt import get_prompt_manager

    data = get_prompt_manager().load_prompts("chat", "agentic_chat", "zh")
    assert data["general"].startswith("这一步是代理辅导")
