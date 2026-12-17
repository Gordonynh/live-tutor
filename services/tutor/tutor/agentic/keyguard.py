"""The pending-answer leak check of the agent turns (docs/V14-ARCH.md §6.3; WP14-3a).

The **pending set** of a session is the answer of every question card the student has not finished: ``practice``
(v1.4), ``check`` (v1.3's chat check questions) and ``quiz`` cards that carry a key in ``secret_json`` (none do so
far: guided learning keeps its keys in ``learner.db``). Each paragraph the turn lets through (the explore preface,
a follow-up reply, a chat reply in the same session) is tested against it:

* a **value answer** (``judging.read_value`` reads it): ``judging._poll`` makes a ``Poll`` and the leak guard's own
  test decides (``answerer.learner_leak``, then ``LeakGuard.states_answer``: only a clause that states the value
  *as an answer* counts; V13-FIX2's ``$…$`` and ± readings included);
* a **choice**: the right option named by letter or ordinal (``vetlive.letter_leak``, clause by clause), the right
  option's value as above, and the right option's whole text (at least :data:`BODY_MIN` characters) quoted in the
  paragraph.

V14-FIX1 (the real-model eval replaced 7 method hints out of 10): a paragraph is read **as the student reads it**
before the tests: list markers (「1.」「（2）」「③」 at a line start, 「第 2 步」「第 3 题」 anywhere) are numbering, not
values; a numeric subscript (``$a_3=7$``) is an index; a lower-case ``a``–``d`` inside ``$…$`` (``a_n``,
``(n-1)d``) is a symbol, not an option letter; and a run of option letters (「A、B、C、D」「A 到 D」) names the
options, not the answer. A run that is exactly the other options,
said to be ruled out (「排除 A、C、D」), gives the key away and leaks.

A paragraph that leaks becomes :data:`KEY_LEAK_SAY` (``key_leak``); the next ones go on as usual. :class:`KeyGuard` is
one guard chain: the lesson's ``poll_leak`` guard (``vetmarks.LeakGuard``) first, then this. A test that cannot run
withholds the paragraph (the safe side, as ``LeakGuard``). Nothing here logs a paragraph, a question or an answer.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("tutor.agentic")

KEY_LEAK_SAY = "这道题先自己做，交了答案我们再细说。"
PENDING_KINDS = ("practice", "check", "quiz")
BODY_MIN = 4
MAX_PENDING = 30


@dataclass(frozen=True)
class PendingKey:
    """One unfinished card's answer. ``letter``: a choice's right option; ``body``: its text; ``value``: the
    ``PollValue`` of a value answer (or of the right option)."""

    question_id: str
    kind: str
    letter: str | None
    body: str
    value: Any
    options: tuple[tuple[str, str], ...] = ()


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\s$\\{}]+", "", t)


def pending_keys(store: Any, session_id: str) -> list[PendingKey]:
    """The answers of the session's unfinished question cards (newest first, at most :data:`MAX_PENDING`)."""
    from .judging import read_value

    marks = ",".join("?" for _ in PENDING_KINDS)
    with store.sessions.connection() as conn:
        rows = conn.execute(f"SELECT kind, extra_json, secret_json FROM messages WHERE session_id = ? AND kind IN"
                            f" ({marks}) AND secret_json IS NOT NULL ORDER BY id DESC",
                            (session_id, *PENDING_KINDS)).fetchall()
    out: list[PendingKey] = []
    for row in rows:
        try:
            extra = json.loads(row["extra_json"] or "{}")
            secret = json.loads(row["secret_json"] or "{}")
        except (TypeError, ValueError):
            continue
        card = extra.get("card") if isinstance(extra, dict) else None
        if not isinstance(card, dict) or not isinstance(secret, dict) or card.get("result"):
            continue
        answer = str(secret.get("answer") or "").strip()
        if not answer:
            continue
        options = tuple((str(o.get("label") or ""), str(o.get("body") or "")) for o in card.get("options") or []
                        if isinstance(o, dict))
        if card.get("question_type") == "choice":
            letter = answer[:1].upper()
            body = dict(options).get(letter, "")
            out.append(PendingKey(str(card.get("question_id") or ""), "choice", letter, body,
                                  read_value(body) if body else None, options))
        else:
            out.append(PendingKey(str(card.get("question_id") or ""), "value", None, answer, read_value(answer)))
        if len(out) >= MAX_PENDING:
            break
    return out


def _polls(keys: list[PendingKey]) -> list[tuple[Any, Any, PendingKey]]:
    from tutor.live.answerer import learner_leak

    from .judging import _poll

    out = []
    for key in keys:
        if key.kind == "choice":
            opts = [{"label": lab, "body": body} for lab, body in key.options]
            poll = _poll("choice", key.value, letter=key.letter, options=opts) if key.value is not None else \
                _poll("choice", None, letter=key.letter, options=opts)
        elif key.value is not None:
            poll = _poll("open", key.value)
        else:
            poll = None
        out.append((poll, learner_leak([poll]) if poll is not None and key.value is not None else None, key))
    return out


# V14-FIX1: what a paragraph numbers is not a value it states
_LINE_MARK = re.compile(r"^(\s*(?:[#>*+\-•]+\s*)*(?:\*\*)?)(?:\d{1,2}[.．、)）](?![\d.])|[（(]\d{1,2}[)）]|[\u2460-\u2473])",
                        re.M)
_ORDINAL = re.compile(r"第\s*\$?\s*\d{1,2}\s*\$?\s*(?:小题|小问|题|步|问|条|点|种|个|项|行)")
_MATH = re.compile(r"(?<!\\)\$\$.+?(?<!\\)\$\$|(?<!\\)\$[^$]+?(?<!\\)\$", re.S)
_SYMBOL = re.compile(r"(?<![A-Za-z\\])([a-d])(?![A-Za-z])")
_GREEK = {"a": "α", "b": "β", "c": "γ", "d": "δ"}
_SUBSCRIPT = re.compile(r"_\s*(?:\{\s*\d+\s*\}|\d)")  # ``a_3``, ``S_{10}``: an index, not a value
_LETTER_RUN = re.compile(r"(?<![A-Za-z])[A-D](?:\s*(?:、|，|,|和|与|及|或|/|～|~|-|—|到|至)?\s*[A-D])+(?![A-Za-z])")
_CHOOSE_ONE = re.compile(r"选(?=\s*(?:一|1)\s*(?:个|项|下|种)(?!选项))")  # 「选一个」 is "pick one", not option one
_RULED_OUT = re.compile(r"排除|淘汰|不选|不对|不正确|都错|错误|舍去|不可能")


def readable(paragraph: str, symbols: bool = True) -> str:
    """``paragraph`` as the tests read it (V14-FIX1): list markers and 「第 n 步 / 题」 dropped, 「选一个」 read as "pick
    one", a numeric subscript in ``$…$`` (``a_3``) read as an index ``_{k}``; with ``symbols``, a lower-case
    ``a``–``d`` inside ``$…$`` written as a Greek letter (a symbol, never an option letter: read so for a choice key
    only, as a value key may itself hold ``a``)."""
    text = _LINE_MARK.sub(r"\1", paragraph)
    text = _ORDINAL.sub("第几", text)
    text = _CHOOSE_ONE.sub("挑", text)

    def math(m: re.Match[str]) -> str:
        t = _SUBSCRIPT.sub("_{k}", m.group(0))
        return _SYMBOL.sub(lambda s: _GREEK[s.group(1)], t) if symbols else t

    return _MATH.sub(math, text)


def _letter_runs(text: str, key: PendingKey) -> tuple[str, bool]:
    """``text`` with each run of option letters replaced by 「几项」, and whether one run is exactly the other options,
    ruled out in its clause (that names the key as surely as the letter would)."""
    others = {lab for lab, _ in key.options if lab} - {key.letter}
    gives = False

    def one(m: re.Match[str]) -> str:
        nonlocal gives
        letters = set(re.findall(r"[A-D]", m.group(0)))
        if len(others) >= 2 and letters == others:
            start = max(text.rfind(ch, 0, m.start()) for ch in "。！？；\n")
            end = min([i for i in (text.find(ch, m.end()) for ch in "。！？；\n") if i >= 0] or [len(text)])
            gives = gives or bool(_RULED_OUT.search(text[start + 1:end]))
        return "几项"

    return _LETTER_RUN.sub(one, text), gives


def leaks(paragraph: str, keys: list[PendingKey]) -> bool:
    """Whether ``paragraph`` states one of ``keys`` as an answer (or rules out every other option)."""
    from tutor.live.vetlive import letter_leak

    from .vetmarks import _CLAUSE, LeakGuard, _polarity_readings, _unfence

    if not keys or not paragraph.strip():
        return False
    as_value, as_choice = readable(paragraph, symbols=False), readable(paragraph)
    for poll, test, key in _polls(keys):
        paragraph = as_choice if key.kind == "choice" else as_value
        bare = _unfence(paragraph)
        flat = _norm(bare)
        if key.kind == "choice":
            letters, gives = _letter_runs(bare, key)
            if gives:
                return True
            if poll is not None and any(letter_leak(c.strip(), poll) for c in _CLAUSE.findall(letters) if c.strip()):
                return True
            body = _norm(readable(key.body))
            if len(body) >= BODY_MIN and body in flat:
                return True
        if test is None:
            continue
        stated = _letter_runs(paragraph, key)[0] if key.kind == "choice" else paragraph
        for text in [stated, *_polarity_readings(stated)]:
            plain = _unfence(text)
            lines = [ln for ln in plain.splitlines() if ln.strip()]
            if not (any(test(ln) for ln in lines) or test(plain)):
                continue
            # a value-free choice poll is tested by letter only (its stand-in value would read as 0)
            if LeakGuard.states_answer(text, [(poll, test)], set()):
                return True
    return False


class KeyGuard:
    """The turn runtime's paragraph guard: ``base`` (the lesson's ``LeakGuard``, or None) first, then the session's
    pending answers. ``store``: ``AgentSessionStore``."""

    def __init__(self, store: Any, base: Callable[[str], str] | None = None) -> None:
        self.store, self.base = store, base

    def _base(self, paragraph: str, session: dict[str, Any] | None) -> str:
        if self.base is None:
            return paragraph
        check = getattr(self.base, "check", None)
        if session is not None and callable(check):
            return check(paragraph, session)
        return self.base(paragraph)

    def check(self, paragraph: str, session: dict[str, Any] | None) -> str:
        text = self._base(paragraph, session)
        if not text or text != paragraph or session is None or not session.get("id"):
            return text
        try:
            keys = pending_keys(self.store, str(session["id"]))
            leaked = leaks(text, keys)
        except Exception as exc:  # noqa: BLE001 - when the test cannot run, the paragraph is withheld
            log.info("key guard failed (%s)", type(exc).__name__)
            return ""
        if leaked:
            log.info("session %s: a paragraph stated a pending answer (key_leak)", session.get("id"))
            return KEY_LEAK_SAY
        return text

    def __call__(self, paragraph: str) -> str:
        from .tools.start_lesson import current_env

        env = current_env()
        return self.check(paragraph, env.session if env is not None else None)


__all__ = ["BODY_MIN", "KEY_LEAK_SAY", "KeyGuard", "PendingKey", "leaks", "pending_keys", "readable"]
