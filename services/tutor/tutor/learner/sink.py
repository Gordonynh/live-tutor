"""The evidence sink of the lesson session (docs/V10-ARCH.md §3.3; WP10-A).

``voice/session.py`` calls ``study`` / ``ask`` / ``check`` / ``play`` (sync, O(1), never raising). The calls go into a
bounded queue that a background thread writes to ``learner.db`` in batches. Recording never touches the lesson: a full
queue drops the oldest event (counted in ``stats``), a failing write logs its reason code and drops the batch. The
session's messages are the same with or without a sink.

Who and what: ``study`` names the learner (``greet.learner``, resolved in the writer: absent or unknown = the default
learner), the chat session (``greet.chat`` → ``sessions.question_id``) and the lesson; the writer looks the question
and its topic snapshot up once per connection (the library question of the chat session, else the only question using
the lesson). The other calls carry only their own fields.

Connection key: ``conn`` of the evidence is the session id, except that a ``study`` for the same (learner, chat,
lesson) within ``REUSE_S`` of the previous connection's end reuses that connection's key, so a page that reconnects
and replays the same messages writes nothing twice (asks are keyed by turn, checks by poll, play rows are merged).

``paused`` (「暂停记录」) is read per event: nothing is written while it is on. ``keep_words`` off writes asks
without words. ``MemorySink`` records the calls for tests.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from contracts import WORDS_MAX, EvidenceAsk, EvidenceCheck, EvidencePlay, EvidenceStudy

from .evidence import QuestionInfo, check_quality
from .ids import new_evidence_id

log = logging.getLogger("tutor.learner")

QUEUE_MAX = 1000
BATCH = 50
REUSE_S = 600.0  # a reconnect within 10 minutes continues the same connection key
CHAT_ID = re.compile(r"s[0-9a-f]{12}")


class LearnerSink(Protocol):
    """What the lesson session calls. Every method returns at once and never raises."""

    def study(self, conn: str, *, lesson_id: str, learner: str | None, chat: str | None, ts: float) -> None: ...
    def ask(self, conn: str, **fields: Any) -> None: ...
    def check(self, conn: str, **fields: Any) -> None: ...
    def play(self, conn: str, **fields: Any) -> None: ...


@dataclass
class MemorySink:
    """Test double: records ``(method, conn, fields)``."""

    calls: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)

    def study(self, conn: str, **fields: Any) -> None:
        self.calls.append(("study", conn, fields))

    def ask(self, conn: str, **fields: Any) -> None:
        self.calls.append(("ask", conn, fields))

    def check(self, conn: str, **fields: Any) -> None:
        self.calls.append(("check", conn, fields))

    def play(self, conn: str, **fields: Any) -> None:
        self.calls.append(("play", conn, fields))


@dataclass
class _Conn:
    key: str  # the evidence conn
    learner: str | None
    chat: str | None
    lesson_id: str
    reuse: tuple[str, str, str]
    closed: bool = False  # play() was called: the socket is gone
    ctx: tuple[str, QuestionInfo] | None = None  # resolved in the writer: learner id, question


@dataclass(frozen=True)
class ConnView:
    """A copy of one lesson connection as the sink saw it at ``greet`` (for readers outside the sink: the live
    answerer's ``<learner>`` block and the consolidation's "lesson open" check)."""

    session: str
    key: str  # the evidence conn (a reconnect within REUSE_S keeps the previous one)
    learner: str | None  # greet.learner as sent, unresolved
    chat: str | None
    lesson_id: str
    closed: bool


@dataclass(frozen=True)
class SinkActivity:
    """``connections``: every connection the sink still tracks; ``ended``: ``(learner as sent, ended at)`` of each
    recently ended connection (within REUSE_S)."""

    connections: tuple[ConnView, ...]
    ended: tuple[tuple[str | None, float], ...]


def _clean_words(text: str | None) -> str | None:
    """``as_data`` of the live answerer when it is there (angle brackets to full width, no control characters, ≤ 300);
    the same rules inline otherwise."""
    if not text:
        return None
    try:
        from ..live.answerer import as_data  # type: ignore[attr-defined]

        out = as_data(text, WORDS_MAX)
    except Exception:  # noqa: BLE001 - keep the rules without the import
        out = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
        out = out.replace("<", "＜").replace(">", "＞")
    out = (out or "").strip()[:WORDS_MAX]
    return out or None


class EvidenceSink:
    """``service``: ``LearnerService`` (resolve, settings, lookup, write). ``start`` is lazy (first call)."""

    def __init__(self, service: Any, *, maxsize: int = QUEUE_MAX, reuse_s: float = REUSE_S,
                 on_idle: Callable[[], None] | None = None) -> None:
        self.service = service
        self.maxsize = maxsize
        self.reuse_s = reuse_s
        self.on_idle = on_idle  # run by the writer when the queue is empty (the retention check)
        self.stats = {"queued": 0, "dropped": 0, "written": 0, "failed": 0, "paused": 0}
        self._q: deque[tuple[str, str, dict[str, Any]]] = deque()
        self._cv = threading.Condition()
        self._conns: dict[str, _Conn] = {}  # session id → connection
        self._ended: dict[tuple[str, str, str], tuple[str, float]] = {}  # reuse key → (conn key, ended at)
        self._busy = False
        self._thread: threading.Thread | None = None
        self._stop = False

    # ------------------------------------------------------------------ the session side (event loop thread)

    def _put(self, method: str, conn: str, fields: dict[str, Any]) -> None:
        try:
            with self._cv:
                if len(self._q) >= self.maxsize:
                    self._q.popleft()
                    self.stats["dropped"] += 1
                self._q.append((method, conn, fields))
                self.stats["queued"] += 1
                if self._thread is None and not self._stop:
                    self._thread = threading.Thread(target=self._loop, name="learner-sink", daemon=True)
                    self._thread.start()
                self._cv.notify()
        except Exception as e:  # noqa: BLE001 - never into the lesson
            log.warning("learner sink: enqueue failed (%s)", type(e).__name__)

    def study(self, conn: str, *, lesson_id: str, learner: str | None = None, chat: str | None = None,
              ts: float | None = None) -> None:
        try:
            now = time.time()
            chat = chat if chat and CHAT_ID.fullmatch(chat) else None
            learner = learner[:40] if learner else None
            reuse = (learner or "", chat or "", lesson_id)
            key = conn
            with self._cv:
                prev = self._ended.get(reuse)
                live = {c.key for c in self._conns.values() if not c.closed}
                if prev is not None and now - prev[1] <= self.reuse_s and prev[0] not in live:
                    key = prev[0]
                self._conns[conn] = _Conn(key, learner, chat, lesson_id, reuse)
                for k in [k for k, v in self._ended.items() if now - v[1] > self.reuse_s]:
                    del self._ended[k]
        except Exception as e:  # noqa: BLE001
            log.warning("learner sink: study failed (%s)", type(e).__name__)
            return
        self._put("study", conn, {"ts": ts or now})

    def ask(self, conn: str, **fields: Any) -> None:
        self._put("ask", conn, fields)

    def check(self, conn: str, **fields: Any) -> None:
        self._put("check", conn, fields)

    def play(self, conn: str, **fields: Any) -> None:
        try:
            with self._cv:
                c = self._conns.get(conn)
                if c is not None:
                    c.closed = True
                    self._ended[c.reuse] = (c.key, time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("learner sink: play failed (%s)", type(e).__name__)
        self._put("play", conn, fields)

    # ------------------------------------------------------------------ read side (any thread)

    def connection(self, session: str) -> ConnView | None:
        """The connection of lesson session ``session``, or None when the sink never saw its ``greet``."""
        with self._cv:
            c = self._conns.get(session)
            return None if c is None else ConnView(session, c.key, c.learner, c.chat, c.lesson_id, c.closed)

    def activity(self) -> SinkActivity:
        """All tracked connections and the recently ended ones, read under one lock."""
        with self._cv:
            conns = tuple(ConnView(s, c.key, c.learner, c.chat, c.lesson_id, c.closed) for s, c in self._conns.items())
            ended = tuple((reuse[0] or None, at) for reuse, (_key, at) in self._ended.items())
        return SinkActivity(conns, ended)

    # ------------------------------------------------------------------ control

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until everything queued so far is written (tests, shutdown)."""
        end = time.monotonic() + timeout
        with self._cv:
            while self._q or self._busy:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(min(left, 0.05))
        return True

    def close(self, timeout: float = 5.0) -> None:
        self.flush(timeout)
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ the writer thread

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._q and not self._stop:
                    self._busy = False
                    self._cv.notify_all()
                    if self.on_idle is not None:
                        self._cv.release()
                        try:
                            self.on_idle()
                        except Exception as e:  # noqa: BLE001
                            log.warning("learner sink: idle task failed (%s)", type(e).__name__)
                        finally:
                            self._cv.acquire()
                        if self._q or self._stop:
                            break
                    self._cv.wait(30.0)
                if self._stop and not self._q:
                    self._busy = False
                    self._cv.notify_all()
                    return
                batch = [self._q.popleft() for _ in range(min(BATCH, len(self._q)))]
                self._busy = True
            try:
                items = [x for x in (self._build(*b) for b in batch) if x is not None]
                if items:
                    self.service.write(items)
                    self.stats["written"] += len(items)
            except Exception as e:  # noqa: BLE001 - logged by reason code only; the lesson never sees it
                self.stats["failed"] += len(batch)
                log.warning("learner sink: write failed (%s), %d event(s) dropped", type(e).__name__, len(batch))

    def _ctx(self, c: _Conn) -> tuple[str, QuestionInfo]:
        if c.ctx is None:
            lid = self.service.resolve(c.learner)
            lookup = self.service.lookup
            info = QuestionInfo()
            try:
                info = lookup.find(question_id=lookup.chat_question(c.chat), lesson_id=c.lesson_id)
            except Exception as e:  # noqa: BLE001 - evidence without a question still counts as studied
                log.warning("learner sink: question lookup failed (%s)", type(e).__name__)
            c.ctx = (lid, info)
        return c.ctx

    def _build(self, method: str, session: str, f: dict[str, Any]) -> Any:
        with self._cv:
            c = self._conns.get(session)
            if method == "play":
                self._conns.pop(session, None)
        if c is None:  # its study was dropped from a full queue: nothing to attach it to
            return None
        lid, q = self._ctx(c)
        settings = self.service.settings(lid)
        if settings.paused:
            self.stats["paused"] += 1
            return None
        base = dict(learner_id=lid, ts=f.get("ts") or time.time(), session_id=c.chat if c.chat else None,
                    conn=c.key, lesson_id=c.lesson_id, question_id=q.question_id, subject=q.subject,
                    topics=list(q.topics))
        if method == "study":
            return EvidenceStudy(kind="study", id=new_evidence_id(), ref="study", paper_id=q.paper_id, loose=q.loose,
                                 **base)
        if method == "ask":
            words = _clean_words(f.get("words")) if settings.keep_words else None
            return EvidenceAsk(kind="ask", id=new_evidence_id(), ref=str(f["turn"]), turn=f["turn"],
                               stanza=f.get("stanza"), stanza_kind=f.get("stanza_kind"),
                               in_poll=bool(f.get("in_poll")), answer_by=f.get("answer_by"), mode=f["mode"],
                               words=words, **base)
        if method == "check":
            outcome, tries = f["outcome"], int(f.get("tries") or 0)
            return EvidenceCheck(kind="check", id=new_evidence_id(), ref=f["poll_id"], poll_id=f["poll_id"],
                                 stanza=f.get("stanza"), stanza_kind=f.get("stanza_kind"), poll_kind=f["poll_kind"],
                                 outcome=outcome, tries=tries, answer_ms=f.get("answer_ms"),
                                 pick=(f.get("pick") or None) and str(f["pick"])[:4],
                                 quality=check_quality(outcome, tries), **base)
        if method == "play":
            summary = {k: f[k] for k in ("seen", "furthest", "finished", "replays", "skipped", "read_skipped",
                                         "rate", "listen_ms") if k in f}
            return EvidencePlay(kind="play", id=new_evidence_id(), ref="play", **summary, **base)
        return None
