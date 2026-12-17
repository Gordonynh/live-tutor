"""``check_question``: one check question in the chat (docs/V13-ARCH.md §3.3, §6.3; WP13-6).

A terminal tool: posing the question ends the turn (like upstream's ``mastery_quiz``). The card (``AgentQuiz`` of
kind ``check``) never carries the expected answer: it stays in the card message's ``secret_json``. The student's
answer comes back as ``TurnCreate.quiz`` and is graded by ``agentic/judging.CheckGrader`` before any model call:

* ``choice``: 2–4 options, the answer is a letter → graded by letter (or the option said by value);
* ``short``: the answer must read as a value (number, expression, set, interval, point) → ``live/judge.py``; an
  answer key that is not a value is refused here (pose it as ``open``). With ``verify`` (an equation that holds
  exactly when the key is right) the vet layer checks the key first: ``bad`` refuses the question, ``ok`` marks the
  card 「答案已核对」;
* ``open``: graded once by the ``task`` model, shown as 「模型判分」, never scored in the learner profile.

Mounted in chat turns only (guided learning quizzes with ``mastery_quiz``). Nothing here logs the question or the
answer.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

from .start_lesson import current_env

log = logging.getLogger("tutor.agentic")

LETTERS = "ABCD"
ASK_SAY = "先做这道题，做完把答案交上来，我们再接着说。"
PROMPT_MAX = 1500


def _options(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for i, o in enumerate(raw or []):
        if i >= 4:
            break
        if isinstance(o, dict):
            body = str(o.get("body") or o.get("text") or o.get("content") or "").strip()
        else:
            body = str(o or "").strip()
            if len(body) > 2 and body[0].upper() in LETTERS and body[1] in ".．、:：)）":
                body = body[2:].strip()
        if body:
            out.append({"label": LETTERS[len(out)], "body": body[:300]})
    return out


class CheckQuestionTool(BaseTool):
    """Pose one check question to the student; ends the turn."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="check_question",
            description=(
                "Pose ONE short check question to see whether the student understood, then END the turn (the "
                "student answers on the card; the system grades it). question_type: choice (2-4 options, answer = "
                "the right letter), short (the answer is one value: number, expression, set or interval, in LaTeX), "
                "open (an explanation; graded by a model, not scored). Never put the answer in your text."
            ),
            parameters=[
                ToolParameter(name="prompt", type="string", description="the question (Markdown, $...$ maths)"),
                ToolParameter(name="question_type", type="string", enum=["choice", "short", "open"],
                              description="choice / short / open"),
                ToolParameter(name="options", type="array", required=False, nullable=True,
                              items={"type": "string"}, max_items=4,
                              description="choice: the option texts, in order A, B, C, D"),
                ToolParameter(name="answer", type="string", sensitive=True,
                              description="choice: the right letter; short: the value in LaTeX; open: a model answer"),
                ToolParameter(name="explanation", type="string", required=False, nullable=True, sensitive=True,
                              description="one or two sentences shown after grading"),
                ToolParameter(name="verify", type="string", required=False, nullable=True, sensitive=True,
                              description="short: one LaTeX equation that holds exactly when the answer is right, "
                                          "e.g. \\tan\\theta=\\frac{\\sqrt2}{2}; checked before the card is shown"),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from tutor.agentic import judging

        env = current_env()
        prompt = str(kwargs.get("prompt") or "").strip()[:PROMPT_MAX]
        qtype = str(kwargs.get("question_type") or "")
        answer = str(kwargs.get("answer") or "").strip()
        if env is None:
            return ToolResult(content="现在不能出检查题。", success=False, metadata={"summary": "不能出题"})
        if env.mode == "mastery":
            return ToolResult(content="导学里出题用 mastery_quiz。", success=False, metadata={"summary": "不能出题"})
        if not prompt or not answer or qtype not in ("choice", "short", "open"):
            return ToolResult(content="检查题要有题目、题型（choice / short / open）和答案。", success=False,
                              metadata={"summary": "题目不完整"})
        options: list[dict[str, str]] = []
        verified = False
        if qtype == "choice":
            options = _options(kwargs.get("options"))
            letter = answer[:1].upper()
            if len(options) < 2 or letter not in LETTERS[:len(options)]:
                return ToolResult(content="选择题要 2–4 个选项，answer 写对的那个字母。", success=False,
                                  metadata={"summary": "选项不对"})
            answer = letter
        elif qtype == "short":
            if judging.read_value(answer) is None:
                return ToolResult(content="简答题的答案要能读成一个值（数、式、集合或区间，LaTeX）；说理题请用 open。",
                                  success=False, metadata={"summary": "答案读不成值"})
        check = judging.verify(str(kwargs.get("verify") or ""), prompt) if kwargs.get("verify") else ""
        if check == "bad":
            return ToolResult(content="verify 的等式不成立，说明这个答案是错的。重新算一遍，改好答案再出题。", success=False,
                              metadata={"summary": "答案没通过核对"})
        verified = check == "ok"
        qid = "c" + uuid.uuid4().hex[:10]
        card: dict[str, Any] = {"kind": "check", "question_id": qid, "prompt": prompt, "question_type": qtype,
                                "options": options, "grader": {"choice": "choice", "short": "judge"}.get(qtype, "model"),
                                "verified": verified}
        secret: dict[str, Any] = {"answer": answer[:500], "question_type": qtype}
        if isinstance(kwargs.get("explanation"), str) and kwargs["explanation"].strip():
            secret["explanation"] = kwargs["explanation"].strip()[:600]
        log.info("check %s posed (%s%s)", qid, qtype, ", key checked" if verified else "")
        return ToolResult(content=ASK_SAY, terminate_turn=True,
                          metadata={"card": card, "secret": secret, "summary": "答案已核对" if verified else "检查题"})


__all__ = ["CheckQuestionTool"]
