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


def leaks(paragraph: str, keys: list[PendingKey]) -> bool:
    """Whether ``paragraph`` states one of ``keys`` as an answer."""
    from tutor.live.vetlive import letter_leak

    from .vetmarks import _CLAUSE, LeakGuard, _polarity_readings, _unfence

    if not keys or not paragraph.strip():
        return False
    bare = _unfence(paragraph)
    flat = _norm(bare)
    for poll, test, key in _polls(keys):
        if key.kind == "choice":
            if poll is not None and any(letter_leak(c.strip(), poll) for c in _CLAUSE.findall(bare) if c.strip()):
                return True
            body = _norm(key.body)
            if len(body) >= BODY_MIN and body in flat:
                return True
        if test is None:
            continue
        for text in [paragraph, *_polarity_readings(paragraph)]:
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


__all__ = ["BODY_MIN", "KEY_LEAK_SAY", "KeyGuard", "PendingKey", "leaks", "pending_keys"]
