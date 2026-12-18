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
* **A check makes the student use what was taught (V13-UX2, docs/handoff/V13-UX2.md).** :class:`EchoGuard` turns away,
  once per turn, a check question whose answer the same turn's teaching already states (:func:`echoes`): the same
  example or sentence turned into a question, including the open question the call would bring back. A second such
  question goes through and is counted.
* **Questions arrive as cards.** In a learn / review turn an ``ask_user`` call is an answer form that ends the turn
  (``AgentAsk.form``); a numbered list of questions written as prose is taken out of the reply
  (:func:`split_questions`), and a turn that ends on a prose question without a card gets a form instead
  (:func:`last_question`, :func:`prose_form`).

Nothing here logs or stores the student's words beyond the thread itself.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections.abc import Callable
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


# ---------------------------------------------------------------- V13-UX2: checks that echo the teaching

ECHO_REMARK = ("没有发出：这道检查题的答案，刚才讲的话里已经写着了（同一个例子、同一句结论），学生照着上面那句话就能答对，"
               "检查不出他会不会用。换一道要他用上刚讲内容的题：换一个新例子或新数字，比较两种情况，预测会怎样，或者问为什么；"
               "正确选项和答案不要照搬讲解里的原话；干扰项写成学生常有的误解。仍然只考刚讲过的内容，一次一道。")
ECHO_OPEN_REMARK = ("没有发出：还开着的那道题会原样回到卡片上（这次写的新题不会出现），而它的答案你刚才讲解里已经说了。"
                    "先用 `mastery_skip_question` 跳过它（不计分），再出一道要他用上刚讲内容的新题：新例子或新数字，"
                    "正确答案不照搬讲解里的原话。")
MAX_ECHO_NUDGES = 1  # corrective remarks per turn; after that an echo goes through (and is counted)
LONG_KEY = 8  # a key at least this long (flattened) that the teaching contains is an echo on its own
NEAR_KEY = 0.8  # …or whose character pairs the teaching holds this share of (a near-verbatim copy)
STEM_NEAR = 0.5  # a short key: the stem and the teaching around the key share this much
FORM_NEAR = 0.7  # a question with no key (an answer form item): its stem lies this much inside one teaching sentence
FORM_MIN_PAIRS = 4

_LATEX_CMD = re.compile(r"\\[A-Za-z]+")
_DROP = re.compile(r"[^0-9a-z\u3400-\u9fff+\-=<>×÷/^√π%.∠⊥∥°]+")
# question wording, not content: cut out of a stem before it is compared (longest first)
_STEM_WORDS = sorted((
    "用你自己的话", "用自己的话", "说一说", "说说", "解释一下", "解释", "请问", "请", "下列", "以下", "哪一个", "哪一项", "哪一条",
    "哪个", "哪项", "哪条", "哪些", "哪种", "什么", "多少", "怎样", "怎么", "如何", "为什么", "为何", "是否", "还是", "正确",
    "错误", "说法", "选项", "判断", "选出", "选择", "一项", "对吗", "对不对", "是不是", "吗", "呢", "会", "能",
), key=len, reverse=True)
_STEM_CUT = re.compile("|".join(re.escape(w) for w in _STEM_WORDS))
_SENTENCE = re.compile(r"[。！？；!?;\n]+")
_CLAUSE = re.compile(r"[。！？；!?;\n，,、：:]+")
_OPTION_LABEL = re.compile(r"^\s*([A-Ha-h])\s*[.、．:：)）]\s*(.+)$", re.S)


def flat(text: str) -> str:
    """``text`` for comparison: NFKC, lower case, LaTeX commands, spaces, punctuation and markup dropped (CJK,
    letters, digits and maths symbols kept)."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    return _DROP.sub("", _LATEX_CMD.sub("", t).replace("_", ""))


def _pairs(text: str) -> set[str]:
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _share(part: set[str], whole: set[str]) -> float:
    return len(part & whole) / len(part) if part else 0.0


@dataclass(frozen=True)
class CheckItem:
    """One check question as the guard reads it: the stem, the right answers it knows (a choice's right option, a
    short answer; none for an answer form), and every option offered."""

    stem: str
    keys: tuple[str, ...] = ()
    options: tuple[str, ...] = ()


def _option_texts(raw: Any) -> list[tuple[str, str]]:
    """``[(label, text)]`` of a tool's options: ``{label, body}`` (mastery_quiz), ``{label, description}`` (ask_user,
    whose label is the text) or plain strings (``"A. text"`` or bare)."""
    out: list[tuple[str, str]] = []
    for i, o in enumerate(raw if isinstance(raw, list) else []):
        letter = "ABCDEFGH"[i] if i < 8 else ""
        if isinstance(o, dict):
            body = o.get("body")
            if isinstance(body, str) and body.strip():
                out.append((str(o.get("label") or letter).strip().upper(), body))
            elif isinstance(o.get("label"), str) and o["label"].strip():
                out.append((letter, o["label"]))
        elif isinstance(o, str) and o.strip():
            m = _OPTION_LABEL.match(o)
            out.append((m.group(1).upper(), m.group(2)) if m else (letter, o))
    return out


def _quiz_item(q: dict[str, Any]) -> CheckItem | None:
    stem = str(q.get("question") or "")
    if not stem.strip():
        return None
    options = _option_texts(q.get("options"))
    expected = str(q.get("expected_answer") or "").strip()
    keys: list[str] = []
    if options and expected:
        by_label = dict(options)
        if expected.upper().rstrip(".、") in by_label:
            keys.append(by_label[expected.upper().rstrip(".、")])
        else:
            keys.append(next((t for _, t in options if flat(t) == flat(expected)), expected))
    elif expected:
        keys.append(expected)
    return CheckItem(stem, tuple(keys), tuple(t for _, t in options))


def check_items(name: str, args: Any) -> list[CheckItem]:
    """The check questions of a ``mastery_quiz`` call (one, or each of a group) or an ``ask_user`` call (each item).
    A library question (``library_question_id``) and a resumed card bring no text here (see :func:`pending_items`)."""
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            args = {}
    if not isinstance(args, dict):
        return []
    if name == "mastery_quiz":
        if args.get("library_question_id") is not None or args.get("pending_action") == "resume":
            return []
        group = args.get("questions")
        raw = [q for q in group if isinstance(q, dict)] if isinstance(group, list) and group else [args]
        return [item for q in raw if (item := _quiz_item(q)) is not None]
    if name == "ask_user":
        group = args.get("questions")
        raw = group if isinstance(group, list) and group else [{"prompt": args.get("question"),
                                                                 "options": args.get("options")}]
        items = []
        for q in raw:
            if not isinstance(q, dict):
                continue
            stem = str(q.get("prompt") or q.get("question") or "")
            if stem.strip():
                items.append(CheckItem(stem, (), tuple(t for _, t in _option_texts(q.get("options")))))
        return items
    return []


def pending_items(pending: Any) -> list[CheckItem]:
    """The check questions of a stored ``PendingQuestion`` (``learner.db``), for a ``resume`` call."""
    if pending is None:
        return []
    leaves = list(getattr(pending, "questions", None) or []) or [pending]
    items = []
    for q in leaves:
        options = [{"label": o.label, "body": o.body} for o in getattr(q, "options", None) or []]
        item = _quiz_item({"question": getattr(q, "prompt", ""), "options": options,
                           "expected_answer": getattr(q, "expected_answer", "")})
        if item is not None:
            items.append(item)
    return items


def teaching_of(paragraphs: list[str]) -> str:
    """The turn's teaching: its paragraphs without the lead-in to the question (a paragraph that ends in a question
    mark or a colon: 「来试试这道题：」, a question said aloud)."""
    keep = [p for p in paragraphs if p.strip() and p.strip().rstrip("*_ ")[-1:] not in "？?：:"]
    return "\n".join(keep)


def _stem_pairs(item: CheckItem) -> set[str]:
    text = unicodedata.normalize("NFKC", item.stem or "").lower()
    for option in sorted(item.options, key=len, reverse=True):
        o = unicodedata.normalize("NFKC", option or "").lower().strip()
        if len(flat(o)) >= 2:  # a one-character option (对 / 错) is too common to cut out
            text = text.replace(o, "|")
    pairs: set[str] = set()
    for part in _STEM_CUT.split(text):
        pairs |= _pairs(flat(part))
    return pairs


def _windows(teaching: str) -> list[str]:
    """The places a stem is compared with, flattened: each clause (cut at commas too) alone and with its neighbour on
    either side, each sentence alone and with the one before it."""
    out: list[str] = []
    for cut in (_CLAUSE, _SENTENCE):
        parts = [p for p in (flat(x) for x in cut.split(teaching or "")) if p]
        for i, p in enumerate(parts):
            out.append(p)
            if i:
                out.append(parts[i - 1] + p)
            if cut is _CLAUSE and i + 1 < len(parts):
                out.append(p + parts[i + 1])
    return list(dict.fromkeys(out))


def echoes(item: CheckItem, teaching: str) -> bool:
    """Whether the teaching already answers ``item`` (V13-UX2):

    * a long right answer (at least :data:`LONG_KEY` characters, flattened) that the teaching contains, or nearly
      (:data:`NEAR_KEY` of its character pairs): the answer is a sentence of the teaching;
    * a short right answer (「增强」, ``$AC$``, 12) that a teaching sentence contains, where the stem and that sentence
      share :data:`STEM_NEAR` of their character pairs, either way (clause or sentence, with a neighbour; see
      :func:`_windows`): the same example turned into a question;
    * no known answer (an answer form): the stem lies :data:`FORM_NEAR` inside one such window; with options, any
      option stands in for the key as above.
    """
    windows = _windows(teaching)
    if not windows:
        return False
    whole = flat(teaching)
    stem = _stem_pairs(item)

    def near(key: str) -> bool:
        for window in windows:
            if key not in window:
                continue
            around = {p for p in _pairs(window.replace(key, "|")) if "|" not in p}
            back = _share(around, stem) if len(around) >= FORM_MIN_PAIRS else 0.0  # a bare 「酸性增强」 says little
            if stem and max(_share(stem, around), back) >= STEM_NEAR:
                return True
        return False

    keys = [k for k in (flat(k) for k in item.keys) if k]
    for key in keys:
        if len(key) >= LONG_KEY and (key in whole or _share(_pairs(key), _pairs(whole)) >= NEAR_KEY):
            return True
        if near(key):
            return True
    if keys:
        return False
    if any(near(o) for o in (flat(o) for o in item.options) if o):
        return True
    if len(stem) < FORM_MIN_PAIRS:
        return False
    return any(_share(stem, _pairs(window)) >= FORM_NEAR for window in windows)


@dataclass
class EchoGuard:
    """V13-UX2: a check question posted after the turn has taught must not be answered by that teaching.

    :meth:`check` gives the model :data:`ECHO_REMARK` for the first such question of the turn (it rewrites it); the
    next one goes through (``MAX_ECHO_NUDGES``), so a turn never loops on it. ``nudged`` and ``passed`` are counts for
    the record; nothing here keeps a question or an answer."""

    nudged: int = 0
    passed: int = 0

    def check(self, name: str, args: Any, paragraphs: list[str],
              pending: Callable[[], list[CheckItem]] | None = None, skipping: bool = False) -> str | None:
        """The remark for the model when the call echoes the teaching and may not run (yet), else None.

        ``pending`` reads the path's open question. A ``mastery_quiz`` call shows *that* card, not its own arguments,
        when it resumes it, or when it poses a new question while one is open (the engine keeps one open question
        and re-presents it); ``skipping``: the same batch skips the open question first, so the call's own question
        is what the student sees."""
        if name not in ("mastery_quiz", "ask_user"):
            return None
        teaching = teaching_of(paragraphs)
        if len(teaching) < TEACH_MIN_CHARS:
            return None  # the turn did not teach: nothing to echo
        items = check_items(name, args)
        open_card = False
        if name == "mastery_quiz" and pending is not None and not skipping and _action(args) != "replace" \
                and (items or _action(args) == "resume"):
            try:
                stored = pending()
            except Exception:  # noqa: BLE001 - the stored card is an extra input; without it the call goes on
                stored = []
            if stored:
                items, open_card = stored, True
        if not any(echoes(item, teaching) for item in items):
            return None
        if self.nudged < MAX_ECHO_NUDGES:
            self.nudged += 1
            return ECHO_OPEN_REMARK if open_card else ECHO_REMARK
        self.passed += 1
        return None


def _action(args: Any) -> str:
    """A ``mastery_quiz`` call's ``pending_action`` (``retain`` when not given)."""
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            return "retain"
    return str(args.get("pending_action") or "retain") if isinstance(args, dict) else "retain"


__all__ = ["ECHO_OPEN_REMARK", "ECHO_REMARK", "MAX_ECHO_NUDGES", "CheckItem", "EchoGuard", "check_items", "echoes", "flat",
           "pending_items", "teaching_of", "FORM_HEAD", "FORM_SENT_REMARK", "GATED_TOOLS", "INTENTS", "MARK_WORDS", "ONE_AT_A_TIME_REMARK",
           "TEACH_FIRST_REMARK", "TEACH_MIN_CHARS", "TeachGate", "form_items", "form_message", "form_seed", "intent_of",
           "last_question", "lead_of", "next_action", "prose_form", "split_questions", "stored_answers",
           "teach_words"]
