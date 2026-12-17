"""Learners and their evidence (docs/V10-ARCH.md §3.3, §4.5, §7.4; WP10-A): the service behind ``/api/learners``
and the evidence sink.

``LearnerService(db, lookup)``: learners (list, create, patch, delete with their chat sessions moved to the default
learner or deleted), evidence (page, self rating, delete one / by question / by time, forget a chat session's words),
reset, export / import (``export.py``) and the retention period (``retention_policy.py``).

Hooks other packages plug in (set by ``app.py``; each runs after the change is committed, and a failing hook is
logged by its error type and never fails the request or the sink):

* ``on_change(change: EvidenceChange)``: evidence was added or deleted (WP10-B updates the topic stats of
  ``change.topics``; WP10-C marks entries whose only evidence went away ``orphan``).
* ``fold(conn, learner_id, before)``: inside the retention transaction, before the rows with ``ts < before`` are
  deleted (WP10-B's ``stats.fold`` folds them into ``topic_stats.base_json``). None = deleted without folding.

Logs carry ids, kinds, counts and reason codes only: never a learner's name, profile text, words or question text.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from contracts import (EvidenceDelete, EvidenceSelf, Learner, LearnerCreate, LearnerPatch, LearnerPrefs,
                       LearnerProfile, LearnerSettings, SelfReport)

from . import evidence as ev
from .db import LearnerDB, insert_learner
from .evidence import QuestionLookup
from .ids import new_evidence_id

log = logging.getLogger("tutor.learner")


class LearnerError(Exception):
    """A request the service refuses: ``status`` and a reason code (``detail = {reason, message}``)."""

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(reason)
        self.status, self.reason, self.message = status, reason, message


@dataclass(frozen=True)
class EvidenceChange:
    learner_id: str
    added: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    topics: frozenset[str] = frozenset()
    graded: bool = False  # a check or self row was among them
    reason: str = "write"  # write | delete | retention | reset | import


FoldHook = Callable[[sqlite3.Connection, str, float], Any]


@dataclass
class LearnerService:
    db: LearnerDB
    lookup: QuestionLookup = field(default_factory=QuestionLookup)
    sessions: Any = None  # SessionStore: learner_id of chat sessions
    on_change: list[Callable[[EvidenceChange], None]] = field(default_factory=list)
    fold: FoldHook | None = None

    # ------------------------------------------------------------------ hooks

    def changed(self, change: EvidenceChange) -> None:
        if not (change.added or change.deleted):
            return
        for hook in list(self.on_change):
            try:
                hook(change)
            except Exception as e:  # noqa: BLE001 - stats and entries are extras; evidence stands without them
                log.warning("learner %s: change hook failed (%s)", change.learner_id, type(e).__name__)

    # ------------------------------------------------------------------ learners

    def default_id(self) -> str:
        return self.db.default_learner_id()

    def resolve(self, lid: str | None) -> str:
        return self.db.resolve(lid)

    def _learner(self, row: sqlite3.Row, default: str) -> Learner:
        return Learner(id=row["id"], name=row["name"], default=row["id"] == default,
                       profile=LearnerProfile.model_validate_json(row["profile_json"] or "{}"),
                       prefs=LearnerPrefs.model_validate_json(row["prefs_json"] or "{}"),
                       settings=LearnerSettings.model_validate_json(row["settings_json"] or "{}"),
                       created_at=row["created_at"], updated_at=row["updated_at"])

    def list(self) -> list[Learner]:
        default = self.default_id()
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM learners ORDER BY created_at, id").fetchall()
        return [self._learner(r, default) for r in rows]

    def get(self, lid: str) -> Learner:
        default = self.default_id()
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM learners WHERE id = ?", (lid,)).fetchone()
        if row is None:
            raise LearnerError(404, "not_found", "没有这个学习者")
        return self._learner(row, default)

    def settings(self, lid: str) -> LearnerSettings:
        with self.db.connect() as conn:
            row = conn.execute("SELECT settings_json FROM learners WHERE id = ?", (lid,)).fetchone()
        return LearnerSettings.model_validate_json(row[0] or "{}") if row is not None else LearnerSettings()

    def create(self, body: LearnerCreate) -> Learner:
        with self.db.connect() as conn:
            lid = insert_learner(conn, body.name.strip() or body.name)
        log.info("learner %s created", lid)
        return self.get(lid)

    def patch(self, lid: str, body: LearnerPatch) -> Learner:
        self.get(lid)
        sets: dict[str, Any] = {}
        if body.name is not None:
            sets["name"] = body.name.strip() or body.name
        for part in ("profile", "prefs", "settings"):
            value = getattr(body, part)
            if value is not None:
                sets[f"{part}_json"] = value.model_dump_json()  # None is meaningful (retention_days)
        if sets:
            sets["updated_at"] = time.time()
            with self.db.connect() as conn:
                conn.execute(f"UPDATE learners SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                             (*sets.values(), lid))
            log.info("learner %s patched (%s)", lid, ",".join(k for k in sets if k != "updated_at"))
        return self.get(lid)

    def delete(self, lid: str, sessions: str = "move") -> None:
        """Delete a learner and everything of it (cascade); its chat sessions go to the default learner (``move``)
        or are deleted (``delete``). The default learner cannot be deleted."""
        self.get(lid)
        if lid == self.default_id():
            raise LearnerError(409, "default", "缺省学习者不能删除")
        if sessions not in ("move", "delete"):
            raise LearnerError(422, "bad_sessions", "sessions 只能是 move 或 delete")
        if self.sessions is not None:
            self.sessions.reassign_learner(lid, None, delete=sessions == "delete")
        with self.db.connect() as conn:
            conn.execute("DELETE FROM learners WHERE id = ?", (lid,))
        self._unlink_practice(lid)
        log.info("learner %s deleted (sessions %s)", lid, sessions)

    def _unlink_practice(self, lid: str) -> None:
        """v1.4 (V14-ARCH §4.5): the learner's generated practice batches lose ``learner_id``; the questions stay."""
        library = getattr(self.lookup, "library", None)
        if library is None:
            return
        try:
            from ..library.generated import forget_learner

            forget_learner(library, lid)
        except Exception as e:  # noqa: BLE001 - the learner is gone either way
            log.warning("learner %s: practice batches not unlinked (%s)", lid, type(e).__name__)

    # ------------------------------------------------------------------ evidence

    def evidence_page(self, lid: str, *, kind: str | None = None, topic: str | None = None,
                      question: int | None = None, cursor: str | None = None, limit: int = 50) -> tuple[list, str | None]:
        self.get(lid)
        try:
            cur = int(cursor) if cursor else None
        except ValueError:
            raise LearnerError(422, "bad_cursor", "cursor 不对") from None
        with self.db.connect() as conn:
            items, nxt = ev.page(conn, lid, kind=kind, topic=topic, question=question, cursor=cur,
                                 limit=max(1, min(limit, 200)))
        return items, str(nxt) if nxt is not None else None

    def write(self, items: list[Any]) -> list[str]:
        """Insert evidence objects in one transaction (play rows under a taken key are merged); hooks run after.
        Returns the ids that went in."""
        added: list[Any] = []
        with self.db.connect() as conn:
            for item in items:
                if ev.insert(conn, item):
                    added.append(item)
                elif item.kind == "play":
                    ev.merge_play(conn, item)
        by_learner: dict[str, list[Any]] = {}
        for item in added:
            by_learner.setdefault(item.learner_id, []).append(item)
        for lid, rows in by_learner.items():
            self.changed(EvidenceChange(lid, added=tuple(r.id for r in rows),
                                        topics=frozenset(t for r in rows for t in ev.topic_ids(r)),
                                        graded=any(r.kind in ev.GRADED for r in rows)))
        return [r.id for r in added]

    def add_self(self, lid: str, body: SelfReport) -> EvidenceSelf:
        if self.settings(self.get(lid).id).paused:
            raise LearnerError(409, "paused", "记录已暂停")
        info = self.lookup.find(question_id=body.question_id, lesson_id=body.lesson_id)
        if info.question_id is None and body.question_id is None and body.lesson_id:
            qid = self._session_question(lid, body.lesson_id)
            if qid is not None:
                info = self.lookup.find(question_id=qid)
        eid = new_evidence_id()
        item = EvidenceSelf(kind="self", id=eid, learner_id=lid, ts=time.time(), ref=eid, lesson_id=body.lesson_id,
                            question_id=info.question_id if info.question_id is not None else body.question_id,
                            subject=info.subject, topics=list(info.topics), quality=ev.SELF_QUALITY[body.value],
                            value=body.value)
        self.write([item])
        log.info("learner %s: self evidence (%s)", lid, body.value)
        return item

    def _session_question(self, lid: str, lesson_id: str) -> int | None:
        """The question of this learner's newest chat session on ``lesson_id`` (v1.0 integration): a lesson shared by
        several questions (a replay lesson opened from a paper and from the chat's 「零散题目」) names no single question,
        but the session the rating comes from does. None without sessions or such a session."""
        if self.sessions is None:
            return None
        try:
            rows = self.sessions.list(learner=lid, default=lid == self.default_id())
        except Exception:  # noqa: BLE001 - the rating is kept without a question
            return None
        hits = [r for r in rows if r.get("lesson_id") == lesson_id and r.get("question_id") is not None]
        return max(hits, key=lambda r: r.get("updated_at") or 0)["question_id"] if hits else None

    def _delete(self, lid: str, where: str, args: tuple, reason: str = "delete") -> int:
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT id, kind FROM evidence WHERE learner_id = ? AND {where}",
                                (lid, *args)).fetchall()
            ids = [r["id"] for r in rows]
            topics = ev.topics_of(conn, ids)
            for k in range(0, len(ids), 500):
                chunk = ids[k:k + 500]
                conn.execute(f"DELETE FROM evidence WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        self.changed(EvidenceChange(lid, deleted=tuple(ids), topics=frozenset(topics),
                                    graded=any(r["kind"] in ev.GRADED for r in rows), reason=reason))
        return len(ids)

    def delete_evidence(self, lid: str, eid: str) -> None:
        self.get(lid)
        if not self._delete(lid, "id = ?", (eid,)):
            raise LearnerError(404, "not_found", "没有这条记录")
        log.info("learner %s: evidence deleted (1)", lid)

    def delete_where(self, lid: str, body: EvidenceDelete) -> int:
        self.get(lid)
        where, args = [], []
        if body.question_id is not None:
            where.append("question_id = ?")
            args.append(body.question_id)
        if body.before is not None:
            where.append("ts < ?")
            args.append(body.before)
        if body.after is not None:
            where.append("ts >= ?")
            args.append(body.after)
        n = self._delete(lid, " AND ".join(where), tuple(args))
        log.info("learner %s: evidence deleted (%d)", lid, n)
        return n

    def forget_words(self, session_id: str) -> int:
        """A chat session was deleted: its ask evidence keeps no words (§7.3); graded rows stay."""
        with self.db.connect() as conn:
            cur = conn.execute("UPDATE evidence SET words = NULL WHERE session_id = ? AND kind = 'ask' "
                               "AND words IS NOT NULL", (session_id,))
        return cur.rowcount

    # ------------------------------------------------------------------ reset

    def reset(self, lid: str, keep_profile: bool = True) -> Learner:
        """「清空记忆」: evidence, stats, entries and runs go (and the profile unless kept); then ``VACUUM``. v1.3
        (WP13-7): the guided-learning paths go too (their rows cascade from ``mastery_paths``)."""
        self.get(lid)
        with self.db.connect() as conn:
            gone = [r[0] for r in conn.execute("SELECT id FROM evidence WHERE learner_id = ?", (lid,))]
            for table in ("evidence", "topic_stats", "entries", "runs", "mastery_paths"):
                conn.execute(f"DELETE FROM {table} WHERE learner_id = ?", (lid,))
            if not keep_profile:
                conn.execute("UPDATE learners SET profile_json = '{}', updated_at = ? WHERE id = ?",
                             (time.time(), lid))
        self.db.vacuum()
        log.info("learner %s reset (%d evidence, profile %s)", lid, len(gone), "kept" if keep_profile else "cleared")
        self.changed(EvidenceChange(lid, deleted=tuple(gone), reason="reset"))
        return self.get(lid)

    def row_counts(self, lid: str) -> dict[str, int]:
        with self.db.connect() as conn:
            return {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE learner_id = ?", (lid,)).fetchone()[0]
                    for t in ("evidence", "topic_stats", "entries", "runs")}
