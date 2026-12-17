"""From the loop's ``StreamBus`` events to the page's SSE events (docs/V13-ARCH.md §4.4; WP13-5).

The pieces the turn runtime (``agentic/turns.py``) puts together:

* :class:`ParaGate`: the answer text is let through **paragraph by paragraph**. Text is held until a blank line
  (outside a code fence or a ``$$`` block); the rest of a round is released when the round ends. Each paragraph
  passes :func:`clean_text` and the turn's guard (WP13-6's leak check) before it becomes a ``para`` event; a
  paragraph never changes once sent.
* :data:`TOOL_LABELS`, :func:`tool_show`: the folded tool row: name, Chinese label, and only whitelisted display
  fields (the library search words). Never other tool arguments.
* :func:`card_of`: a tool result's metadata as a card (``ask_user`` → ``ask``, ``mastery_question`` → ``quiz``,
  ``mastery_handoff`` → ``handoff``, a tool's own ``card`` → offer / lesson / check …), plus its server-only part.
* :class:`TurnEvents`: one turn's events, numbered from 0, validated against ``contracts.AgentEvent``, kept so a
  page can read on from any ``seq`` (``subscribe``), and :func:`encode` for the wire.

What never becomes an SSE event: the model's thinking (``thinking`` / ``observation``), sources, upstream error
text, tool arguments, expected answers.

v1.4 (docs/V14-ARCH.md §4.3; WP14-3a): the practice turn's pieces. :data:`STAGE_LABELS` (the pipeline's stages in
the page's words), :func:`practice_card` (a question of a set: the pipeline's answer-free ``public_qa_dict`` as an
``AgentQuiz`` of kind practice; the stem and options only), :func:`practice_set_card` (the ``AgentPracticeSet`` that
closes a set), :func:`practice_progress` (「第 i/n 题」). The upstream question Markdown that came with each
question event is dropped; answers, explanations and ``verify`` go to ``secret_json`` only.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from collections.abc import AsyncIterator, Callable
from typing import Any

from contracts import AgentEvent
from pydantic import TypeAdapter

EVENT = TypeAdapter(AgentEvent)

# ---------------------------------------------------------------- cleaning

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_BIDI = {"‎", "‏", "‪", "‫", "‬", "‭", "‮", "⁦", "⁧", "⁨",
         "⁩", "؜", "﻿", "​"}


def clean_text(text: str) -> str:
    """Closed ``<think>…</think>`` removed (an unclosed one is left: upstream ``sanitize_summary``), control and
    direction characters dropped (newlines and tabs kept), surrounding blank lines trimmed."""
    text = _THINK.sub("", text or "")
    out = []
    for ch in text:
        if ch in "\n\t":
            out.append(ch)
        elif ch in _BIDI or unicodedata.category(ch) == "Cc":
            continue
        else:
            out.append(ch)
    return "".join(out).strip("\n").strip()


# ---------------------------------------------------------------- paragraphs

_BLANK = re.compile(r"\n[ \t]*\n")
_FENCE = re.compile(r"^\s*(```|~~~)", re.M)


def _open_block(text: str) -> bool:
    """Whether ``text`` ends inside a code fence or a ``$$`` display block."""
    if len(_FENCE.findall(text)) % 2:
        return True
    unfenced = re.sub(r"```.*?```", "", text, flags=re.S)
    return unfenced.count("$$") % 2 == 1


class ParaGate:
    """Collects streamed text; ``feed`` returns the paragraphs completed so far, ``flush`` the rest."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out: list[str] = []
        start = 0
        while True:
            m = _BLANK.search(self.buf, start)
            if m is None:
                break
            head = self.buf[:m.start()]
            if _open_block(head):
                start = m.end()
                continue
            if head.strip():
                out.append(head)
            self.buf = self.buf[m.end():].lstrip("\n")
            start = 0
        return out

    def flush(self) -> str | None:
        rest, self.buf = self.buf, ""
        return rest if rest.strip() else None


# ---------------------------------------------------------------- tool rows

TOOL_LABELS: dict[str, str] = {
    "ask_user": "问你一个问题",
    "read_memory": "看你的学习记录",
    "library_questions": "查题库",
    "start_lesson": "准备一节课",
    "check_question": "出一道检查题",
    "mastery_open_session": "打开导学",
    "mastery_new_session": "新建导学",
    "mastery_status": "看导学进度",
    "mastery_quiz": "出一道题",
    "mastery_grade": "判分",
    "mastery_mark_explained": "记下讲过的内容",
    "mastery_skip_question": "跳过这道题",
    "mastery_repair_question": "修正题目",
    "mastery_defer_objective": "推迟这个知识点",
    "mastery_assess": "看你讲得对不对",
    "mastery_build": "建大纲",
    "mastery_revise": "改大纲",
    "mastery_mode": "切换模式",
    "mastery_paths": "看我的导学",
    "mastery_switch": "换一个导学",
    "mastery_leave": "离开导学",
    "mastery_profile": "看你的学习记录",
    "practice_questions": "出一组练习题",
}
#: Display fields a tool row may show (§4.4): only the library search words.
SHOW_FIELDS: dict[str, tuple[str, ...]] = {"library_questions": ("query", "keyword", "topic")}
SHOW_MAX = 40


def tool_show(name: str, args: Any) -> dict[str, str] | None:
    if not isinstance(args, dict):
        return None
    shown = {k: str(args[k])[:SHOW_MAX] for k in SHOW_FIELDS.get(name, ()) if isinstance(args.get(k), (str, int))
             and str(args[k]).strip()}
    return shown or None


#: A tool without a Chinese name is never shown by its id (docs/COPY-STYLE.md).
UNNAMED_TOOL = "老师在准备"


def tool_label(name: str, show: dict[str, str] | None = None) -> str:
    label = TOOL_LABELS.get(name, UNNAMED_TOOL)
    if show:
        label = f"{label} · {next(iter(show.values()))}"
    return label


def tool_summary(meta: Any) -> str:
    if isinstance(meta, dict) and isinstance(meta.get("summary"), str):
        return clean_text(meta["summary"])[:80]
    return ""


# ---------------------------------------------------------------- cards


def _ask_card(call_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    questions = []
    for i, q in enumerate(payload.get("questions") or []):
        if not isinstance(q, dict):
            continue
        questions.append({
            "id": str(q.get("id") or f"q{i + 1}"),
            "prompt": str(q.get("prompt") or ""),
            "header": q.get("header") if isinstance(q.get("header"), str) else None,
            "options": [{"label": str(o.get("label") or ""),
                         "description": o.get("description") if isinstance(o.get("description"), str) else None}
                        for o in q.get("options") or [] if isinstance(o, dict) and o.get("label")],
            "multi_select": bool(q.get("multi_select")),
            "allow_free_text": q.get("allow_free_text") is not False,
            "placeholder": q.get("placeholder") if isinstance(q.get("placeholder"), str) else None,
        })
    return {"kind": "ask", "call_id": call_id,
            "intro": payload.get("intro") if isinstance(payload.get("intro"), str) else None,
            "questions": questions[:4]}


def _quiz_card(q: dict[str, Any]) -> dict[str, Any]:
    qtype = str(q.get("question_type") or "")
    qtype = "choice" if qtype in ("choice", "single_choice", "multiple_choice", "mcq") else (
        "open" if qtype in ("open", "open_ended", "explanation", "proof") else "short")
    objective = q.get("objective")
    if isinstance(objective, dict):
        objective = objective.get("name") or objective.get("id")
    grader = q.get("grader") if q.get("grader") in ("choice", "judge", "model") else (
        "choice" if qtype == "choice" else "model" if qtype == "open" else "judge")
    card: dict[str, Any] = {
        "kind": "quiz", "question_id": str(q.get("question_id") or ""), "prompt": str(q.get("prompt") or ""),
        "question_type": qtype,
        "options": [{"label": str(o.get("label") or ""), "body": str(o.get("body") or "")}
                    for o in q.get("options") or [] if isinstance(o, dict)] if qtype == "choice" else [],
        "grader": grader, "verified": bool(q.get("answer_checked") or q.get("verified")),
    }
    if objective:
        card["objective"] = str(objective)
    if q.get("difficulty"):
        card["difficulty"] = str(q["difficulty"])
    if isinstance(q.get("attempt"), int):
        card["attempt"] = q["attempt"]
    lqid = q.get("library_question_id")  # v1.4 (WP14-3b): posed from the library; its answer counts as done there
    if isinstance(lqid, int) and not isinstance(lqid, bool):
        card["library_question_id"] = lqid
    return card


def _handoff_card(h: dict[str, Any]) -> dict[str, Any]:
    card: dict[str, Any] = {
        "kind": "handoff", "handoff": "new" if "new" in str(h.get("kind") or "") else "open",
        "path_id": str(h.get("path_id") or ""), "path_name": str(h.get("path_name") or ""),
        "due_reviews": int(h.get("due_reviews") or 0), "mastered": int(h.get("mastered") or 0),
        "objectives": int(h.get("objectives") or 0),
    }
    for key in ("session_id", "module_name", "opening_message", "reason"):
        if h.get(key):
            card[key] = str(h[key])
    return card


def grade_result(g: dict[str, Any], question_type: str | None = None) -> dict[str, Any]:
    """Upstream's ``mastery_grade`` result as ``QuizResult``. WP13-7: the tool's metadata is its whole payload, with
    the card's grade (``build_grade_result``: grader, learner answer, released key) under ``result``; a short / open
    answer's key is the right answer in words, not an option label. ``question_type``: the card's; upstream's
    ``rule`` grader is the option letter only for a choice question, and for a short answer that matches the stored
    key word for word it is the deterministic ``judge`` (WP13-11: such answers were shown as graded by option)."""
    if isinstance(g.get("result"), dict):
        g = {**g, **g["result"]}
    if g.get("correct_label") and not g.get("correct_body") and len(str(g["correct_label"]).strip()) > 1:
        g = {**g, "correct_body": g["correct_label"], "correct_label": ""}
    verdict = g.get("result")
    if verdict not in ("correct", "partial", "incorrect"):
        verdict = None if g.get("is_correct") is None else ("correct" if g.get("is_correct") else "incorrect")
    outcome = {"correct": "right", "partial": "partial", "incorrect": "wrong"}.get(verdict or "", "unclear")
    if g.get("needs_clarification"):
        outcome = "unclear"
    grader = {"rule": "choice", "kernel": "judge", "model": "model"}.get(str(g.get("grader") or ""), "model")
    if grader == "choice" and question_type not in (None, "choice"):
        grader = "judge"
    out: dict[str, Any] = {"question_id": str(g.get("question_id") or ""), "outcome": outcome, "grader": grader,
                           "learner_answer": str(g.get("learner_answer") or "")}
    for key in ("correct_label", "correct_body", "explanation"):
        if g.get(key):
            out[key] = str(g[key])
    return out


def card_of(tool_name: str, call_id: str, meta: Any) -> tuple[dict[str, Any] | None, Any]:
    """``(card, secret)`` from a tool result's metadata; ``(None, None)`` when the result carries no card.

    A tool of this project puts a ready ``AgentCard`` under ``card`` and its server-only part (expected answers)
    under ``secret``; upstream's tools are mapped from their own keys."""
    if not isinstance(meta, dict):
        return None, None
    if isinstance(meta.get("card"), dict):
        return dict(meta["card"]), meta.get("secret")
    if tool_name == "ask_user" and isinstance(meta.get("ask_user"), dict):
        return _ask_card(call_id, meta["ask_user"]), None
    if isinstance(meta.get("mastery_question"), dict):
        return _quiz_card(meta["mastery_question"]), None
    if isinstance(meta.get("mastery_handoff"), dict):
        return _handoff_card(meta["mastery_handoff"]), None
    return None, None


# ---------------------------------------------------------------- v1.4 practice

#: The question pipeline's stages (``stage`` events) in the page's words.
STAGE_LABELS: dict[str, str] = {"exploring": "看你的情况", "planning": "定题型", "quizzing": "出题",
                                "generation": "老师在想"}
_CARD_TYPES = ("choice", "short", "open")
_GRADERS = ("choice", "judge", "model")


def practice_card(public: dict[str, Any], *, set_id: str, index: int, total: int,
                  question_id: str | None = None, library_question_id: int | None = None) -> dict[str, Any]:
    """An ``AgentQuiz`` of kind ``practice`` from the pipeline's ``public_qa_dict`` (no answer in it). ``index``
    counts from 1. ``question_id``: the card's id in the thread (unique in the session; default
    ``<set_id>-<index>``)."""
    card_type = str(public.get("card_type") or "")
    if card_type not in _CARD_TYPES:
        card_type = "choice" if public.get("question_type") in ("choice", "true_false") else "open"
    grader = str(public.get("grader") or "")
    if grader not in _GRADERS:
        grader = {"choice": "choice", "short": "judge"}.get(card_type, "model")
    options = [{"label": str(o.get("label") or "")[:2], "body": str(o.get("body") or "")}
               for o in public.get("options") or [] if isinstance(o, dict)] if card_type == "choice" else []
    card: dict[str, Any] = {
        "kind": "practice", "question_id": question_id or f"{set_id}-{index}",
        "prompt": clean_text(str(public.get("question") or "")), "question_type": card_type, "options": options,
        "grader": grader, "verified": public.get("verified") is True, "set_id": set_id, "index": max(1, int(index)),
        "total": max(1, int(total)),
    }
    if public.get("difficulty"):
        card["difficulty"] = str(public["difficulty"])[:20]
    if isinstance(library_question_id, int) and not isinstance(library_question_id, bool):
        card["library_question_id"] = library_question_id
    return card


def practice_set_card(*, set_id: str, mode: str, topic: str, requested: int, completed: int, failed: int = 0,
                      skipped: int = 0, question_ids: list[str] | None = None, paper_id: str | None = None,
                      paper_title: str | None = None) -> dict[str, Any]:
    """The ``AgentPracticeSet`` card that closes a set (never an answer)."""
    card: dict[str, Any] = {
        "kind": "practice_set", "set_id": set_id, "mode": mode if mode in ("custom", "mimic") else "custom",
        "topic": clean_text(topic)[:200], "requested": max(0, int(requested)), "completed": max(0, int(completed)),
        "failed": max(0, int(failed)), "skipped": max(0, int(skipped)), "question_ids": list(question_ids or []),
    }
    if paper_id:
        card["paper_id"] = paper_id
    if paper_title:
        card["paper_title"] = paper_title
    return card


def practice_progress(index: int, total: int, *, failed: bool = False) -> dict[str, Any]:
    """The ``progress`` fields before a question card (「第 i/n 题」), or for a question that did not come out."""
    label = f"第 {index}/{total} 题" + ("没有出成，跳过" if failed else "")
    return {"label": label, "done": index, "total": total}


# ---------------------------------------------------------------- the event log of one turn


def encode(event: dict[str, Any]) -> str:
    """One SSE message: named by ``t``, ``id`` = ``seq``, the event as JSON data."""
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event['t']}\nid: {event['seq']}\ndata: {data}\n\n"


class TurnEvents:
    """The events of one turn, in order. ``emit`` validates and numbers them; ``subscribe(n)`` yields every event
    from ``seq`` n on, then waits for more until ``done``. Readers are independent of the turn: a page that goes
    away does not stop it."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.done = False
        self.finished_at: float | None = None
        self._changed = asyncio.Event()

    def emit(self, t: str, **fields: Any) -> dict[str, Any]:
        if self.done:
            raise RuntimeError("the turn is done")
        raw = {"t": t, "seq": len(self.events), **fields}
        event = EVENT.validate_python(raw)
        data = event.model_dump(mode="json")
        self.events.append(data)
        if t == "done":
            self.done = True
            self.finished_at = time.time()
        self._changed.set()
        self._changed = asyncio.Event()
        return data

    async def subscribe(self, start: int = 0) -> AsyncIterator[dict[str, Any]]:
        at = max(0, start)
        while True:
            while at < len(self.events):
                yield self.events[at]
                at += 1
            if self.done:
                return
            await self._changed.wait()


Guard = Callable[[str], str]

__all__ = [
    "EVENT", "Guard", "ParaGate", "SHOW_FIELDS", "STAGE_LABELS", "TOOL_LABELS", "TurnEvents", "card_of", "clean_text",
    "encode", "grade_result", "practice_card", "practice_progress", "practice_set_card", "tool_label", "tool_show",
    "tool_summary",
]
