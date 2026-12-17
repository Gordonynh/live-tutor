"""Answering tools for guided learning (V13-UX1, docs/handoff/V13-UX1.md).

What a student saw in a learn turn: the tutor asked a three-part open question as prose (a blockquote with a numbered
list), the only way to answer was the chat box, there was no one-tap 「不会」, and after 「不会」 the tutor quizzed again
instead of teaching. This module holds the code side of the fix; the prompt side is ``mastery_loop.v4.yaml``.

* **Quick replies and form answers are structured.** ``TurnCreate.intent`` (teach / hint / example / next) and the
  one-tap marks of a form (``AskAnswer.mark``) reach the loop as metadata, not as words to match. :func:`intent_of`
  turns them into the turn's intent; a short typed 「不会」 / 「讲一下」 is the fallback (:func:`teach_words`).
* **Teach before testing.** :class:`TeachGate` refuses ``mastery_quiz`` / ``ask_user`` / ``mastery_assess`` in a teach
  turn until the turn has said enough to count as teaching, and holds every question of such a turn (and of a probe)
  to one item at a time.
* **Questions arrive as cards.** In a learn / review turn an ``ask_user`` call is an answer form that ends the turn
  (``AgentAsk.form``); a numbered list of questions written as prose is taken out of the reply
  (:func:`split_questions`), and a turn that ends on a prose question without a card gets a form instead
  (:func:`last_question`, :func:`prose_form`).

Nothing here logs or stores the student's words beyond the thread itself.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

INTENTS = ("teach", "hint", "example", "next")
MARK_WORDS = {"dont_know": "不会", "unsure": "不确定"}
FORM_HEAD = "我的回答："

# what the loop's model reads (not shown to the student)
FORM_SENT_REMARK = "[作答单已发出] 题目在学生面前的作答单上，这一回合到此结束；他的回答会作为下一条消息到来。"
TEACH_FIRST_REMARK = ("没有发出：学生要你先讲（或答了「不会」「不确定」）。先用浅白的话把这个知识点讲清楚，带一个小例子；"
                    "讲完之后才可以用一道题检查，一道就好，放在卡片上（mastery_quiz，优先选择题）。")
ONE_AT_A_TIME_REMARK = ("没有发出：这里一次只问一道题（mastery_quiz 只出一题，或 ask_user 作答单只放一问）。"
                      "挑最要紧的一道，再调用一次。")
TEACH_MIN_CHARS = 80
GATED_TOOLS = frozenset({"mastery_quiz", "ask_user", "mastery_assess"})

_TEACH_START = re.compile(r"^(?:我|我还|还|真的|完全|都|好像|有点|其实|嗯|呃|额|这个|这题|这里)*"
                          r"(?:不会|不懂|不知道|不确定|不清楚|没学过|没学|没听过|忘了|看不懂|听不懂|不太会|不太懂|不明白|没想法|不记得)")
_TEACH_ANY = re.compile(r"讲给我听|先讲|讲一下|讲一讲|讲讲|教教我|教我|给我讲|解释一下|从头讲")
_PUNCT = re.compile(r"[\s，。！？!?,.、…~～：:；;“”\"'（）()]+")


def teach_words(text: str) -> bool:
    """A short typed message that says 「I can't, teach me」 (the fallback when no flag came with it)."""
    s = _PUNCT.sub("", text or "")
    if not s or len(s) > 16:
        return False
    return bool(_TEACH_START.search(s) or _TEACH_ANY.search(s))


def intent_of(flag: str | None, text: str, form: list[dict[str, Any]] | None = None) -> str | None:
    """The turn's intent: the quick reply's flag; else a form with any 「不会」 / 「不确定」 / empty item → teach; else a
    short 「不会」-like message → teach."""
    if flag in INTENTS:
        return flag
    if form:
        if any(item.get("mark") for item in form):
            return "teach"
        return None
    return "teach" if teach_words(text) else None


# ---------------------------------------------------------------- forms


def form_items(card: dict[str, Any], answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``[{question_id, prompt, text, mark}]`` in the card's order. An item left empty counts as 「不会」."""
    given = {str(a.get("question_id") or ""): a for a in answers if isinstance(a, dict)}
    items: list[dict[str, Any]] = []
    for q in card.get("questions") or []:
        qid = str(q.get("id") or "")
        a = given.get(qid) or {}
        mark = a.get("mark") if a.get("mark") in MARK_WORDS else None
        text = str(a.get("text") or "").strip()[:2000]
        if not text and mark is None:
            mark = "dont_know"
        if mark is not None and text in ("", *MARK_WORDS.values()):
            text = MARK_WORDS[mark]
        items.append({"question_id": qid, "prompt": str(q.get("prompt") or ""), "text": text, "mark": mark})
    return items


def form_message(items: list[dict[str, Any]]) -> str:
    """The student's message for a submitted form (what the thread shows)."""
    if len(items) == 1:
        return FORM_HEAD + items[0]["text"]
    return FORM_HEAD + "\n" + "\n".join(f"{i}. {item['text']}" for i, item in enumerate(items, 1))


def stored_answers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The answers kept on the card (``AgentAsk.answers``)."""
    out = []
    for item in items:
        a: dict[str, Any] = {"question_id": item["question_id"], "text": item["text"]}
        if item.get("mark"):
            a["mark"] = item["mark"]
        out.append(a)
    return out


def form_seed(items: list[dict[str, Any]]) -> str:
    """The form's questions with the answers, for the loop's model."""
    lines = []
    for item in items:
        tag = f" [{item['mark']}]" if item.get("mark") else ""
        lines.append(f"- {item['prompt']}\n  -> {item['text']}{tag}")
    return "\n".join(lines)


# ---------------------------------------------------------------- prose questions

_ITEM = re.compile(r"^(?:\d{1,2}\s*[.、．)）]|[（(]\d{1,2}[)）]|[①②③④⑤⑥⑦⑧⑨⑩]|[-*•])\s*(.+)$")
_ASKS = re.compile(r"[？?]\s*(?:[（(][^）)]{0,40}[）)])?\s*[*_]*\s*$")
_CHECK_IN = re.compile(r"(?:有(?:什么|没有|哪里|哪儿)?(?:问题|疑问|不懂|不清楚)|明白了?吗|清楚了?吗|懂了?吗|你觉得呢|准备好了?吗|"
                       r"可以吗|好吗|对吧|是不是|行吗|要不要|想(?:先)?(?:学|听|看)|继续吗)")
_QUOTE = re.compile(r"^\s*(?:>\s?)+")


def _asks(text: str) -> bool:
    return bool(_ASKS.search(text.strip()))


def split_questions(paragraph: str) -> tuple[str, list[str]]:
    """``(the paragraph without its question list, the questions)``. A question list is two or more numbered (or
    bulleted) items, quoted or not, every one of which ends in a question mark; anything else gives ``(paragraph,
    [])``. A line under an item that is not an item itself continues that item."""
    lines = paragraph.split("\n")
    bare = [_QUOTE.sub("", line).strip() for line in lines]
    items: list[list[int]] = []  # line indexes of each item
    for i, line in enumerate(bare):
        if _ITEM.match(line):
            items.append([i])
        elif line and items and items[-1][-1] == i - 1 and not _ITEM.match(line):
            items[-1].append(i)
    if len(items) < 2:
        return paragraph, []
    texts = [" ".join(_ITEM.sub(r"\1", bare[g[0]]).strip() if k == 0 else bare[j] for k, j in enumerate(g)).strip()
             for g in items]
    if not all(_asks(t) for t in texts):
        return paragraph, []
    taken = {j for g in items for j in g}
    rest = [lines[i] for i in range(len(lines)) if i not in taken and bare[i]]
    return "\n".join(rest).strip(), texts


def last_question(paragraph: str) -> str | None:
    """The paragraph, when it is one plain question to the student (one line, 6–200 characters, ends in a question
    mark, not a check-in like 「明白了吗？」)."""
    text = _QUOTE.sub("", (paragraph or "").strip()).strip()
    if "\n" in text or not 6 <= len(text) <= 200 or not _asks(text):
        return None
    if len(text) <= 24 and _CHECK_IN.search(text):
        return None
    return text


def prose_form(questions: list[str], intro: str | None = None) -> dict[str, Any]:
    """An answer form (``AgentAsk`` with ``form``) for questions the tutor wrote as prose."""
    qs = [{"id": f"q{i}", "prompt": q[:800], "options": [], "multi_select": False, "allow_free_text": True}
          for i, q in enumerate(questions[:4], 1)]
    card: dict[str, Any] = {"kind": "ask", "call_id": "prose-" + uuid.uuid4().hex[:10], "questions": qs,
                            "form": True}
    if intro:
        card["intro"] = intro[:400]
    return card


def lead_of(rest: str) -> str | None:
    """A short lead-in line left over from a question list (「用自己的话回答：」), as the form's heading."""
    text = _QUOTE.sub("", (rest or "").strip()).strip()
    if text and len(text) <= 40 and "\n" not in text and text[-1:] in "：:":
        return text.rstrip("：:").strip() or None
    return None


# ---------------------------------------------------------------- the gate

_ACTION = re.compile(r'"next"\s*:\s*\{[^{}]*?"action"\s*:\s*"([a-z_]+)"')


def next_action(snapshot: str | None) -> str | None:
    """``mastery_status.next.action`` from the turn's status snapshot (the runtime's JSON), or None."""
    m = _ACTION.search(snapshot or "")
    return m.group(1) if m else None


@dataclass
class TeachGate:
    """Code-side rules for the questions of one mastery turn. ``teach``: teach before any question (a teach intent, or
    the point's plan says teach first); ``probe``: the point is untouched and the plan says test first (one question at
    most, one item). ``refused`` counts the calls turned away (for the record)."""

    teach: bool = False
    probe: bool = False
    refused: dict[str, int] = field(default_factory=dict)

    def check(self, name: str, args: Any, taught_chars: int) -> str | None:
        """The remark for the model when the call may not run, else None."""
        if name not in GATED_TOOLS or not (self.teach or self.probe):
            return None
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                args = {}
        args = args if isinstance(args, dict) else {}
        remark = None
        if self.teach and taught_chars < TEACH_MIN_CHARS:
            remark = TEACH_FIRST_REMARK
        elif name == "mastery_quiz" and isinstance(args.get("questions"), list) and len(args["questions"]) > 1:
            remark = ONE_AT_A_TIME_REMARK
        elif name == "ask_user" and isinstance(args.get("questions"), list) and len(args["questions"]) > 1:
            remark = ONE_AT_A_TIME_REMARK
        if remark is not None:
            self.refused[name] = self.refused.get(name, 0) + 1
        return remark


__all__ = ["FORM_HEAD", "FORM_SENT_REMARK", "GATED_TOOLS", "INTENTS", "MARK_WORDS", "ONE_AT_A_TIME_REMARK",
           "TEACH_FIRST_REMARK", "TEACH_MIN_CHARS", "TeachGate", "form_items", "form_message", "form_seed", "intent_of",
           "last_question", "lead_of", "next_action", "prose_form", "split_questions", "stored_answers",
           "teach_words"]
