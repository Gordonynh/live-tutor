# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/agents/question/test_language_prompts.py, DeepTutor 1.6.15. FollowupAgent no longer subclasses
# BaseAgent: the capture overrides ``stream_llm`` on the ported agent; the before-answering case added (§5.4).
from __future__ import annotations

from typing import Any

import pytest

from tutor.agentic.agents.question.agents.followup_agent import FollowupAgent


class CaptureFollowupAgent(FollowupAgent):
    """``FollowupAgent`` subclass that records every prompt sent to the LLM
    (so the language-directive injection can be asserted), while
    short-circuiting the actual network call."""

    def __init__(self, language: str = "zh") -> None:
        super().__init__(language=language)
        self.prompts = {
            "system": "Followup system",
            "answer_followup": (
                "Question context:\n{question_context}\n\n"
                "Conversation history:\n{history_context}\n\n"
                "User follow-up:\n{user_message}\n"
            ),
        }
        self.captured_system_prompts: list[str] = []
        self.captured_user_prompts: list[str] = []

    async def stream_llm(self, **kwargs):  # type: ignore[override]
        self.captured_system_prompts.append(str(kwargs["system_prompt"]))
        self.captured_user_prompts.append(str(kwargs["user_prompt"]))
        yield "已回答"


_CONTEXT: dict[str, Any] = {
    "question_id": "q_1",
    "question_type": "choice",
    "question": "矩阵乘法什么时候有定义？",
    "correct_answer": "当内维度一致时。",
    "explanation": "矩阵 A 的列数必须等于矩阵 B 的行数。",
}


@pytest.mark.asyncio
async def test_followup_agent_appends_language_directive_to_system_prompt() -> None:
    agent = CaptureFollowupAgent(language="zh")

    reply = await agent.process(
        user_message="为什么这题是这个答案？",
        question_context={**_CONTEXT, "is_correct": False, "user_answer": "B"},
        history_context="",
    )

    assert reply == "已回答"
    assert agent.captured_system_prompts
    assert "Followup system" in agent.captured_system_prompts[0]
    assert "请严格使用中文（简体）" in agent.captured_system_prompts[0]
    # Graded: the reference answer and explanation are in the context.
    assert "当内维度一致时" in agent.captured_user_prompts[0]


@pytest.mark.asyncio
async def test_followup_before_answering_carries_no_answer() -> None:
    """live-tutor (docs/V14-ARCH.md §5.4): before the question is graded the context holds no answer, even when the
    caller passed one in."""
    agent = CaptureFollowupAgent(language="zh")

    await agent.process(user_message="提示一下", question_context=dict(_CONTEXT))

    prompt = agent.captured_user_prompts[0]
    assert "当内维度一致时" not in prompt and "列数必须等于" not in prompt
    assert "withheld" in prompt
