"""Scripted model answers for v0.9c (docs/V09-ARCH.md §3.6, §4.4, §10.3; WP9-J): the model pass over a paper page
(``split@v1``) and topic tagging (``tag@v1``), so ``tests/library/test_assist.py`` and a browser test run with no real
model.

Three scenarios, served by the protocol mock next to the others
(``python -m tutor.testing.provider_mock --port 7871 --scenario cube,paper_split,paper_tag``); a request goes to them
by the prompt's fixed phrase (their ``problem`` is that phrase, which ``scenarios.combined`` routes on):

``paper_split``
    Reads the page's line table (``<lines>`` / ``<figures>`` of the request, the format of ``library.assist``) and
    splits it the way a careful reader would: every line starting with a printed number 「n．」 starts a question
    (missing, reversed and repeated numbers are kept as printed; a line starting with 「2.5 m/s」 is not a number),
    【答案】【解析】… lines and their continuation lines are the question's answer, title / header / footer /
    section heading lines are ignored, lines before the first number are the previous page's question
    (``continues``), and each figure goes to the question whose lines are closest above it in its column.
``paper_split_bad``
    The same answer broken twice, as §10.3 item 2 asks: the first question cites a line id that does not exist and the
    second question's first line also in the first question.
``paper_tag``
    The first topic of the request's ``<topics>`` whose name or an alias occurs in the ``<question>``, else the first
    topic; ``{"topics": []}`` when the list is empty.

``answer_split`` / ``answer_tag`` take ``(system, user text)`` and serve in-process fakes
(``FakeChat(lambda req: answer_split(req.system, req.messages[-1].text))``).
"""

from __future__ import annotations

import json
import re
from typing import Any

SPLIT_MARKER = "这一步只切题"  # library.assist.SPLIT_MARKER (split@v1)
TAG_MARKER = "这一步只打考点标签"  # library.assist.TAG_MARKER (tag@v1)

_LINE = re.compile(r"^(p\d+\.L\d+) \(([-\d.,]+)\) (\w+) ?(.*)$")
_FIG = re.compile(r"^(p\d+\.fig\d+) \(([-\d.,]+)\)$")
_QNUM = re.compile(r"^\s*(\d{1,2})\s*[．.、](?!\d)")
_ANSWER = re.compile(r"^【(答案|解析|详解|分析|点睛|点评|解答|答)】|^(答案|解析|详解)[:：]")
_SECTION_ROW = re.compile(r"^(\d+) .*?(?: \((p\d+\.L\d+)\))?$")
_IGNORE_KINDS = {"title", "noise", "section", "answer_head"}


def _block(text: str, name: str) -> list[str]:
    m = re.search(rf"<{name}>\n(.*?)\n?</{name}>", text, re.S)
    return [r for r in (m.group(1).split("\n") if m else []) if r.strip()]


def _rect(s: str) -> list[float]:
    return [float(v) for v in s.split(",")]


def parse_page(user: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[int, str | None]], bool]:
    """``(lines, figures, sections, first_page)`` of a split@v1 request's user message."""
    lines = []
    for row in _block(user, "lines"):
        m = _LINE.match(row)
        if m:
            lines.append({"id": m.group(1), "rect": _rect(m.group(2)), "kind": m.group(3), "text": m.group(4)})
    figs = []
    for row in _block(user, "figures"):
        m = _FIG.match(row.strip())
        if m:
            figs.append({"id": m.group(1), "rect": _rect(m.group(2))})
    sections = []
    for row in _block(user, "sections"):
        m = _SECTION_ROW.match(row)
        if m:
            sections.append((int(m.group(1)), m.group(2)))
    page = re.search(r'<page n="(\d+)"', user)
    return lines, figs, sections, bool(page and page.group(1) == "0")


def good_split(user: str) -> dict[str, Any]:
    lines, figs, sections, first_page = parse_page(user)
    heads = {lid: o for o, lid in sections if lid}
    questions: list[dict[str, Any]] = []
    ignored: list[str] = []
    current: dict[str, Any] | None = None
    in_answer = False
    section: int | None = None
    for ln in lines:
        if ln["id"] in heads:
            section = heads[ln["id"]]
            current, in_answer = None, False
            continue
        if ln["kind"] in _IGNORE_KINDS:
            ignored.append(ln["id"])
            continue
        m = _QNUM.match(ln["text"])
        if m:
            current = {"label": m.group(1), "section": section, "continues": False, "lines": [ln["id"]],
                       "figures": [], "answers": []}
            questions.append(current)
            in_answer = False
            continue
        if _ANSWER.match(ln["text"]):
            in_answer = True
        if current is None:
            if first_page or in_answer:
                ignored.append(ln["id"])
                continue
            current = {"label": "", "section": section, "continues": True, "lines": [ln["id"]], "figures": [],
                       "answers": []}
            questions.append(current)
            continue
        (current["answers"] if in_answer else current["lines"]).append(ln["id"])
    # a figure goes to the question with the last line above its top edge
    for f in figs:
        best, best_y = None, -1.0
        for q in questions:
            for lid in q["lines"]:
                ln = next(x for x in lines if x["id"] == lid)
                if ln["rect"][1] <= f["rect"][1] and ln["rect"][1] >= best_y:
                    best, best_y = q, ln["rect"][1]
        if best is not None:
            best["figures"].append(f["id"])
    return {"questions": questions, "ignored": ignored}


def bad_split(user: str) -> dict[str, Any]:
    out = good_split(user)
    qs = out["questions"]
    if qs:
        page = re.search(r'<page n="(\d+)"', user)
        qs[0]["lines"].append(f"p{page.group(1) if page else 0}.L999")
    if len(qs) > 1:
        qs[0]["lines"].append(qs[1]["lines"][0])
    return out


def tag_answer(user: str) -> dict[str, Any]:
    topics = []
    for row in _block(user, "topics"):
        tid, _, rest = row.partition(" ")
        names = [rest.split("（")[0]] + re.findall(r"[^（）、]+", rest.split("（", 1)[1]) if "（" in rest else [rest]
        topics.append((tid, [n.strip() for n in names if n.strip()]))
    m = re.search(r"<question>\n(.*?)\n</question>", user, re.S)
    question = m.group(1) if m else ""
    hit = next((tid for tid, names in topics if any(n in question for n in names)), None)
    if hit is None and topics:
        hit = topics[0][0]
    return {"topics": [hit] if hit else []}


def answer_split(system: str, user: str, *, bad: bool = False) -> str:
    return json.dumps(bad_split(user) if bad else good_split(user), ensure_ascii=False)


def answer_tag(system: str, user: str) -> str:
    return json.dumps(tag_answer(user), ensure_ascii=False)


def _user(body: dict[str, Any]) -> tuple[str, str]:
    from .scenarios_v11 import messages

    system, turns = messages(body)
    user = next((t for r, t in reversed(turns) if r == "user"), "")
    return system, user


def _fallback(body: dict[str, Any]) -> str:
    from .scenarios import reply

    return reply(body)


def reply_split(body: dict[str, Any]) -> str:
    system, user = _user(body)
    return answer_split(system, user) if SPLIT_MARKER in system else _fallback(body)


def reply_split_bad(body: dict[str, Any]) -> str:
    system, user = _user(body)
    return answer_split(system, user, bad=True) if SPLIT_MARKER in system else _fallback(body)


def reply_tag(body: dict[str, Any]) -> str:
    system, user = _user(body)
    return answer_tag(system, user) if TAG_MARKER in system else _fallback(body)


def register(table: dict[str, dict[str, Any]]) -> None:
    """Add ``paper_split``, ``paper_split_bad`` and ``paper_tag`` to a registry shaped like ``scenarios.SCENARIOS``."""
    from .scenarios import SPOKEN_QUESTION

    table["paper_split"] = {"reply": reply_split, "heard": SPOKEN_QUESTION, "problem": SPLIT_MARKER}
    table["paper_split_bad"] = {"reply": reply_split_bad, "heard": SPOKEN_QUESTION, "problem": SPLIT_MARKER}
    table["paper_tag"] = {"reply": reply_tag, "heard": SPOKEN_QUESTION, "problem": TAG_MARKER}


__all__ = ["SPLIT_MARKER", "TAG_MARKER", "answer_split", "answer_tag", "bad_split", "good_split", "parse_page",
           "register", "reply_split", "reply_split_bad", "reply_tag", "tag_answer"]
