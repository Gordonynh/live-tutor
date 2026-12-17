# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/storage.py, DeepTutor 1.6.15. The per-workspace mastery.sqlite3 is replaced by the
# mastery_* tables of data/learner.db (migration 0002_mastery.sql), every row scoped by learner_id; compare-and-swap,
# leases, membership and the evidence projection kept; legacy JSON import, topic sources and reading records removed.
"""Transactional persistence for Mastery Path learning records (docs/V13-ARCH.md §4.5).

Upstream kept one SQLite file per workspace. Here the tables live in ``data/learner.db`` (created by
``tutor.learner.db``'s numbered migration ``0002_mastery.sql``) and every row carries ``learner_id``: a store
reads and writes only its own learner's paths, and the tables are deleted with the learner (``ON DELETE
CASCADE``). The public ``LearningStore`` API and its real compare-and-swap semantics are upstream's:
``mastery_paths.revision`` is the aggregate counter, writers lock with ``BEGIN IMMEDIATE`` and the final update
still carries a revision predicate.

``LearningStore()`` without arguments means the learner of the active
:func:`tutor.agentic.learning.seams.learner_scope` (or the configured default ``learner.db`` and its default
learner). ``LearningStore(root)`` takes a directory (``root/learner.db``) or a ``.db`` file, as upstream tests do.

``LearningProgress.pending_question`` remains synchronized for compatibility while the durable
``mastery_interactions`` table owns the question lifecycle and idempotency record. Nothing here logs question or
answer text.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, TypeVar

from tutor.agentic.learning.models import (
    InteractionStatus,
    LearningEvidence,
    LearningProgress,
    MasteryEvent,
    MasteryInteraction,
    MasteryPathLease,
    MasteryTopic,
    TopicMetadata,
    TopicSource,
)

logger = logging.getLogger(__name__)

_schema_lock = threading.RLock()
_initialized_db_paths: set[Path] = set()
_T = TypeVar("_T")
_DB_FILENAME = "learner.db"
_ACTIVE_INTERACTION_STATES = (
    InteractionStatus.REGISTERED.value,
    InteractionStatus.AWAITING_INPUT.value,
    InteractionStatus.ANSWERED.value,
)
_ALLOWED_INTERACTION_TRANSITIONS: dict[InteractionStatus, frozenset[InteractionStatus]] = {
    InteractionStatus.REGISTERED: frozenset(InteractionStatus),
    InteractionStatus.AWAITING_INPUT: frozenset(
        {
            InteractionStatus.AWAITING_INPUT,
            InteractionStatus.ANSWERED,
            InteractionStatus.GRADED,
            InteractionStatus.ABANDONED,
        }
    ),
    InteractionStatus.ANSWERED: frozenset(
        {
            InteractionStatus.ANSWERED,
            InteractionStatus.GRADED,
            InteractionStatus.ABANDONED,
        }
    ),
    InteractionStatus.GRADED: frozenset({InteractionStatus.GRADED}),
    InteractionStatus.ABANDONED: frozenset({InteractionStatus.ABANDONED}),
}


class LearningStoreError(RuntimeError):
    """Base error for durable mastery state operations."""


class LearningConflictError(LearningStoreError):
    """Raised when a stale aggregate revision attempts to overwrite a path."""

    def __init__(self, path_id: str, expected: int, actual: int) -> None:
        self.path_id = path_id
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Mastery path {path_id!r} changed concurrently "
            f"(expected revision {expected}, current revision {actual})"
        )


class PathLeaseConflictError(LearningStoreError):
    """Raised when another turn already owns a path's mutation lease."""

    def __init__(self, lease: MasteryPathLease) -> None:
        self.lease = lease
        super().__init__(
            f"Mastery path {lease.path_id!r} is active in session {lease.session_id!r} "
            f"(turn {lease.turn_id!r})"
        )


class PathOwnedElsewhereError(LearningStoreError):
    """The path id is taken by another learner of the same ``learner.db`` (live-tutor)."""

    def __init__(self, path_id: str) -> None:
        self.path_id = path_id
        super().__init__(f"Mastery path id {path_id!r} belongs to another learner")


def _default_map_seed(path_id: str) -> int:
    return int.from_bytes(hashlib.sha256(path_id.encode("utf-8")).digest()[:4], "big")


class LearningTransaction:
    """Unit-of-work over one locked ``LearningProgress`` aggregate.

    Domain services mutate :attr:`progress`, call :meth:`touch`, update any
    interaction rows, and enqueue public events.  The store commits all of it
    with one revision bump or rolls everything back.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        progress: LearningProgress,
        *,
        created: bool,
        learner_id: str = "",
    ) -> None:
        self._conn = conn
        self.learner_id = learner_id
        self.progress = progress
        self.base_revision = int(progress.version)
        self.changed = created
        self._events: list[tuple[str, dict[str, Any], str, str]] = []
        if created:
            self.emit("path.created", {})

    def touch(self) -> None:
        self.changed = True

    def emit(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        session_id: str = "",
        turn_id: str = "",
    ) -> None:
        event_name = str(event_type or "").strip()
        if not event_name:
            raise ValueError("event_type must not be empty")
        self.changed = True
        self._events.append(
            (event_name, dict(payload or {}), str(session_id or ""), str(turn_id or ""))
        )

    @property
    def events(self) -> list[tuple[str, dict[str, Any], str, str]]:
        return list(self._events)

    def record_module_preview(self, payload: dict[str, Any], *, session_id: str) -> int:
        """Persist a draft without modifying progress or publishing a new revision."""
        cursor = self._conn.execute(
            """INSERT INTO mastery_events
               (path_id, learner_id, revision, event_type, payload_json, session_id, created_at)
               VALUES (?, ?, ?, 'path.modules_previewed', ?, ?, ?)""",
            (
                self.progress.book_id,
                self.learner_id,
                self.base_revision,
                json.dumps(payload, ensure_ascii=False, allow_nan=False),
                session_id,
                time.time(),
            ),
        )
        return int(cursor.lastrowid)

    def module_preview(self, preview_id: int, *, session_id: str) -> dict[str, Any]:
        if type(preview_id) is not int or preview_id < 1:
            raise ValueError("Use the integer preview_id returned by a successful preview.")
        row = self._conn.execute(
            """SELECT payload_json, created_at FROM mastery_events
               WHERE id = ? AND path_id = ? AND learner_id = ? AND session_id = ?
               AND event_type = 'path.modules_previewed'""",
            (preview_id, self.progress.book_id, self.learner_id, session_id),
        ).fetchone()
        if row is None:
            raise ValueError("Preview is unavailable in this path/session. Create a fresh preview.")
        applied = self._conn.execute(
            """SELECT revision FROM mastery_events WHERE path_id = ? AND learner_id = ?
               AND event_type = 'path.modules_revision_committed'
               AND json_extract(payload_json, '$.preview_id') = ? LIMIT 1""",
            (self.progress.book_id, self.learner_id, preview_id),
        ).fetchone()
        if applied is None and time.time() - float(row["created_at"]) > 3600:
            raise ValueError(
                "Preview expired. Create and review a fresh preview before committing."
            )
        return {
            **json.loads(row["payload_json"]),
            "committed_revision": int(applied["revision"]) if applied else None,
        }

    @staticmethod
    def _interaction_from_row(row: sqlite3.Row | None) -> MasteryInteraction | None:
        if row is None:
            return None
        question = json.loads(row["question_json"])
        grouped = question.get("question_type") == "group"
        return MasteryInteraction(
            interaction_id=row["interaction_id"],
            path_id=row["path_id"],
            question=question,
            status=InteractionStatus(row["status"]),
            session_id=row["session_id"] or "",
            turn_id=row["turn_id"] or "",
            user_answer="" if grouped else row["user_answer"] or "",
            answers=json.loads(row["user_answer"] or "{}") if grouped else {},
            result=json.loads(row["result_json"] or "{}"),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    def get_interaction(self, interaction_id: str) -> MasteryInteraction | None:
        row = self._conn.execute(
            "SELECT * FROM mastery_interactions WHERE interaction_id = ? AND path_id = ? AND learner_id = ?",
            (str(interaction_id), self.progress.book_id, self.learner_id),
        ).fetchone()
        return self._interaction_from_row(row)

    def active_interaction(self) -> MasteryInteraction | None:
        placeholders = ",".join("?" for _ in _ACTIVE_INTERACTION_STATES)
        row = self._conn.execute(
            f"""
            SELECT * FROM mastery_interactions
            WHERE path_id = ? AND learner_id = ? AND status IN ({placeholders})
            ORDER BY created_at DESC LIMIT 1
            """,  # nosec B608 - placeholders is a generated "?,?" list; every value is bound
            (self.progress.book_id, self.learner_id, *_ACTIVE_INTERACTION_STATES),
        ).fetchone()
        return self._interaction_from_row(row)

    def put_interaction(self, interaction: MasteryInteraction) -> None:
        if interaction.path_id != self.progress.book_id:
            raise ValueError("interaction path_id does not match transaction path")
        existing = self._conn.execute(
            "SELECT path_id, learner_id, status FROM mastery_interactions WHERE interaction_id = ?",
            (interaction.interaction_id,),
        ).fetchone()
        if existing is not None and (
            str(existing["path_id"]) != interaction.path_id
            or str(existing["learner_id"]) != self.learner_id
        ):
            raise ValueError(
                f"interaction_id {interaction.interaction_id!r} already belongs to another path"
            )
        if existing is not None:
            current_status = InteractionStatus(existing["status"])
            if interaction.status not in _ALLOWED_INTERACTION_TRANSITIONS[current_status]:
                raise LearningStoreError(
                    f"Invalid mastery interaction transition: "
                    f"{current_status.value} -> {interaction.status.value}"
                )
        now = time.time()
        interaction.updated_at = now
        self._conn.execute(
            """
            INSERT INTO mastery_interactions (
                interaction_id, path_id, learner_id, status, question_json, session_id,
                turn_id, user_answer, result_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(interaction_id) DO UPDATE SET
                status = excluded.status,
                question_json = excluded.question_json,
                session_id = excluded.session_id,
                turn_id = excluded.turn_id,
                user_answer = excluded.user_answer,
                result_json = excluded.result_json,
                updated_at = excluded.updated_at
            """,
            (
                interaction.interaction_id,
                interaction.path_id,
                self.learner_id,
                interaction.status.value,
                json.dumps(interaction.question.model_dump(mode="json"), ensure_ascii=False),
                interaction.session_id,
                interaction.turn_id,
                json.dumps(interaction.answers, ensure_ascii=False)
                if interaction.question.questions
                else interaction.user_answer,
                json.dumps(interaction.result, ensure_ascii=False),
                interaction.created_at,
                now,
            ),
        )
        self.touch()

    def abandon_active_interactions(self) -> int:
        placeholders = ",".join("?" for _ in _ACTIVE_INTERACTION_STATES)
        cursor = self._conn.execute(
            f"""
            UPDATE mastery_interactions
            SET status = ?, updated_at = ?
            WHERE path_id = ? AND learner_id = ? AND status IN ({placeholders})
            """,  # nosec B608 - placeholders is a generated "?,?" list; every value is bound
            (
                InteractionStatus.ABANDONED.value,
                time.time(),
                self.progress.book_id,
                self.learner_id,
                *_ACTIVE_INTERACTION_STATES,
            ),
        )
        if cursor.rowcount:
            self.touch()
        return int(cursor.rowcount)

    def put_topic(self, metadata: TopicMetadata, sources: list[TopicSource]) -> None:
        """Persist product metadata in this unit. live-tutor keeps no topic sources (§4.5): ``sources`` is
        accepted for upstream call sites and counted, not stored."""

        if metadata.path_id != self.progress.book_id:
            raise ValueError("topic metadata path_id does not match transaction path")
        now = time.time()
        metadata.updated_at = now
        self._conn.execute(
            """
            INSERT INTO mastery_topic_meta (
                path_id, learner_id, goal, description, emoji, map_seed, status,
                topic_id, rule_tags_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path_id) DO UPDATE SET
                goal = excluded.goal,
                description = excluded.description,
                emoji = excluded.emoji,
                map_seed = excluded.map_seed,
                status = excluded.status,
                topic_id = excluded.topic_id,
                rule_tags_json = excluded.rule_tags_json,
                updated_at = excluded.updated_at
            """,
            (
                metadata.path_id,
                self.learner_id,
                metadata.goal,
                metadata.description,
                metadata.emoji,
                int(metadata.map_seed),
                metadata.status,
                metadata.topic_id,
                json.dumps(metadata.rule_tags, ensure_ascii=False),
                metadata.created_at,
                now,
            ),
        )
        self.touch()
        self.emit(
            "topic.updated",
            {"source_count": len(sources), "status": metadata.status},
        )

    def topic_sources(self) -> list[TopicSource]:
        """No topic sources in live-tutor (§1.1: no materials)."""

        return []


class LearningStore:
    """Learner-scoped transactional store for Mastery Path state in ``learner.db``."""

    _DB_FILENAME = _DB_FILENAME

    def __init__(self, root: Path | str | None = None, *, learner_id: str | None = None) -> None:
        if root is None:
            from tutor.agentic.learning.seams import current_scope

            scope = current_scope()
            db_path = scope.db_path
            learner_id = learner_id or scope.learner_id
        else:
            root = Path(root)
            db_path = root if root.suffix == ".db" else root / self._DB_FILENAME
        self._db_path = Path(db_path)
        # Upstream code and tests rebuild a store with ``LearningStore(store._root)``; the file itself is a valid
        # root here, so ``_root`` names it.
        self._root = self._db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialized = False
        self._ensure_initialized()
        self._learner_id = self._resolve_learner(learner_id)

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def learner_id(self) -> str:
        return self._learner_id

    @property
    def event_scope(self) -> str:
        """Stable file + learner identity used by the process-local wake-up hub."""

        return f"{self._db_path.resolve()}#{self._learner_id}"

    @staticmethod
    def _validate_id(book_id: str) -> str:
        value = str(book_id or "")
        if not value or "/" in value or "\\" in value or ".." in value or ":" in value:
            raise ValueError(f"Invalid book_id: {book_id!r}")
        return value

    def _ensure_initialized(self) -> None:
        """Migrate ``learner.db`` (tutor.learner.db's numbered migrations, 0002 = these tables) once per file."""
        db_path = self._db_path.resolve()
        if self._initialized or (self._db_path.exists() and db_path in _initialized_db_paths):
            self._initialized = True
            return
        with _schema_lock:
            if not (self._db_path.exists() and db_path in _initialized_db_paths):
                from tutor.learner.db import ensure_default_learner, migrate

                migrate(self._db_path)
                ensure_default_learner(self._db_path)
                _initialized_db_paths.add(db_path)
            self._initialized = True

    def _resolve_learner(self, learner_id: str | None) -> str:
        if learner_id:
            with self._connect() as conn:
                found = conn.execute("SELECT 1 FROM learners WHERE id = ?", (learner_id,)).fetchone()
            if found is None:
                raise ValueError("unknown learner")
            return str(learner_id)
        from tutor.learner.db import ensure_default_learner

        return ensure_default_learner(self._db_path)

    @contextmanager
    def _connect(self, *, initialize: bool = True) -> Iterator[sqlite3.Connection]:
        if initialize:
            self._ensure_initialized()
        conn = sqlite3.connect(self._db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
        finally:
            conn.close()

    def _owned_elsewhere(self, conn: sqlite3.Connection, path_id: str) -> bool:
        row = conn.execute(
            "SELECT learner_id FROM mastery_paths WHERE path_id = ?", (path_id,)
        ).fetchone()
        return row is not None and str(row["learner_id"]) != self._learner_id

    @staticmethod
    def _progress_from_row(row: sqlite3.Row) -> LearningProgress:
        progress = LearningProgress.model_validate(json.loads(row["state_json"]))
        progress.version = int(row["revision"])
        return progress

    @staticmethod
    def _progress_payload(progress: LearningProgress, revision: int, updated_at: float) -> str:
        persisted = progress.model_copy(deep=True)
        persisted.version = revision
        persisted.updated_at = updated_at
        return json.dumps(persisted.model_dump(mode="json"), ensure_ascii=False)

    def _sync_evidence_projection(
        self,
        conn: sqlite3.Connection,
        path_id: str,
        progress: LearningProgress,
        *,
        previous_evidence: list[dict[str, Any]] | None = None,
    ) -> None:
        """Mirror aggregate evidence into the query/index table.

        This helper is always called inside the caller's write transaction, so
        a projection failure rolls back the aggregate and its public events.
        The ordinal is deliberately stable within the aggregate and avoids
        inventing a second evidence identity. Ordinary appends update only
        new rows; shrinking or repairing history removes only the stale tail.
        """
        # Ordinary writes already loaded the previous aggregate. Compare that
        # in-memory snapshot, not a second SELECT of every projection row on
        # every unrelated path edit. Explicit repair passes None and
        # reconciles against the projection itself.
        existing = (
            {
                int(row["ordinal"]): str(row["evidence_json"])
                for row in conn.execute(
                    "SELECT ordinal, evidence_json FROM mastery_learning_evidence "
                    "WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                ).fetchall()
            }
            if previous_evidence is None
            else None
        )
        for ordinal, evidence in enumerate(progress.learning_evidence):
            payload = evidence.model_dump(mode="json")
            if previous_evidence is not None and ordinal < len(previous_evidence):
                if previous_evidence[ordinal] == payload:
                    continue
            encoded = json.dumps(payload, ensure_ascii=False)
            if existing is not None and existing.get(ordinal) == encoded:
                continue
            conn.execute(
                """
                INSERT INTO mastery_learning_evidence (
                    path_id, learner_id, ordinal, knowledge_point_id, timestamp, source,
                    assessment_type, result, quality, session_id, turn_id,
                    evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path_id, ordinal) DO UPDATE SET
                    knowledge_point_id = excluded.knowledge_point_id,
                    timestamp = excluded.timestamp,
                    source = excluded.source,
                    assessment_type = excluded.assessment_type,
                    result = excluded.result,
                    quality = excluded.quality,
                    session_id = excluded.session_id,
                    turn_id = excluded.turn_id,
                    evidence_json = excluded.evidence_json
                """,
                (
                    path_id,
                    self._learner_id,
                    ordinal,
                    evidence.knowledge_point_id,
                    evidence.timestamp,
                    evidence.source,
                    evidence.assessment_type,
                    evidence.result,
                    evidence.quality,
                    evidence.session_id,
                    evidence.turn_id,
                    encoded,
                ),
            )
        previous_length = len(previous_evidence) if previous_evidence is not None else len(existing)
        if previous_length > len(progress.learning_evidence):
            conn.execute(
                "DELETE FROM mastery_learning_evidence WHERE path_id = ? AND learner_id = ? AND ordinal >= ?",
                (path_id, self._learner_id, len(progress.learning_evidence)),
            )

    def rebuild_learning_evidence_projection(self, book_id: str) -> None:
        """Explicitly reconcile a path's query index from its durable aggregate."""
        path_id = self._validate_id(book_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT state_json, revision FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                ).fetchone()
                if row is None:
                    raise KeyError(path_id)
                self._sync_evidence_projection(conn, path_id, self._progress_from_row(row))
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def load(self, book_id: str) -> LearningProgress | None:
        path_id = self._validate_id(book_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                (path_id, self._learner_id),
            ).fetchone()
        return self._progress_from_row(row) if row is not None else None

    def list_learning_evidence(
        self,
        book_id: str,
        knowledge_point_id: str | None = None,
        *,
        limit: int | None = None,
    ) -> list[LearningEvidence]:
        """Read the indexed evidence projection without mutating progress."""
        path_id = self._validate_id(book_id)
        clauses = ["path_id = ?", "learner_id = ?"]
        params: list[Any] = [path_id, self._learner_id]
        if knowledge_point_id:
            clauses.append("knowledge_point_id = ?")
            params.append(str(knowledge_point_id))
        bounded_limit = None if limit is None else max(1, min(int(limit), 1000))
        limit_sql = " LIMIT ?" if bounded_limit is not None else ""
        if bounded_limit is not None:
            params.append(bounded_limit)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT evidence_json FROM mastery_learning_evidence "  # nosec B608 - fixed clauses; values bound
                f"WHERE {' AND '.join(clauses)} ORDER BY ordinal DESC{limit_sql}",
                tuple(params),
            ).fetchall()
        return [LearningEvidence.model_validate(json.loads(row["evidence_json"])) for row in rows]

    def load_with_learning_evidence(
        self,
        book_id: str,
        knowledge_point_id: str,
        *,
        limit: int = 20,
    ) -> tuple[LearningProgress | None, list[LearningEvidence], int]:
        """Read an aggregate and its evidence from one SQLite snapshot."""
        path_id = self._validate_id(book_id)
        bounded_limit = max(1, min(int(limit), 1000))
        with self._connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                (path_id, self._learner_id),
            ).fetchone()
            if row is None:
                return None, [], 0
            evidence_rows = conn.execute(
                """
                SELECT evidence_json FROM mastery_learning_evidence
                WHERE path_id = ? AND learner_id = ? AND knowledge_point_id = ?
                ORDER BY ordinal DESC LIMIT ?
                """,
                (path_id, self._learner_id, str(knowledge_point_id), bounded_limit),
            ).fetchall()
            count_row = conn.execute(
                """
                SELECT COUNT(*) AS count FROM mastery_learning_evidence
                WHERE path_id = ? AND learner_id = ? AND knowledge_point_id = ?
                """,
                (path_id, self._learner_id, str(knowledge_point_id)),
            ).fetchone()
        return (
            self._progress_from_row(row),
            [
                LearningEvidence.model_validate(json.loads(item["evidence_json"]))
                for item in evidence_rows
            ],
            int(count_row["count"] if count_row else 0),
        )

    def count_learning_evidence(self, book_id: str, knowledge_point_id: str | None = None) -> int:
        path_id = self._validate_id(book_id)
        args: tuple[str, ...]
        if knowledge_point_id:
            query = (
                "SELECT COUNT(*) AS count FROM mastery_learning_evidence "
                "WHERE path_id = ? AND learner_id = ? AND knowledge_point_id = ?"
            )
            args = (path_id, self._learner_id, str(knowledge_point_id))
        else:
            query = "SELECT COUNT(*) AS count FROM mastery_learning_evidence WHERE path_id = ? AND learner_id = ?"
            args = (path_id, self._learner_id)
        with self._connect() as conn:
            row = conn.execute(query, args).fetchone()
        return int(row["count"] if row else 0)

    def save(self, progress: LearningProgress) -> None:
        path_id = self._validate_id(progress.book_id)
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._owned_elsewhere(conn, path_id):
                    raise PathOwnedElsewhereError(path_id)
                row = conn.execute(
                    "SELECT revision, created_at, state_json FROM mastery_paths "
                    "WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                ).fetchone()
                if row is None:
                    if int(progress.version) != 0:
                        raise LearningConflictError(path_id, int(progress.version), 0)
                    revision = 1
                    conn.execute(
                        """
                        INSERT INTO mastery_paths (
                            path_id, learner_id, state_json, revision, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            path_id,
                            self._learner_id,
                            self._progress_payload(progress, revision, now),
                            revision,
                            progress.created_at,
                            now,
                        ),
                    )
                    event_type = "path.created"
                else:
                    actual = int(row["revision"])
                    expected = int(progress.version)
                    if actual != expected:
                        raise LearningConflictError(path_id, expected, actual)
                    revision = actual + 1
                    cursor = conn.execute(
                        """
                        UPDATE mastery_paths
                        SET state_json = ?, revision = ?, updated_at = ?
                        WHERE path_id = ? AND learner_id = ? AND revision = ?
                        """,
                        (
                            self._progress_payload(progress, revision, now),
                            revision,
                            now,
                            path_id,
                            self._learner_id,
                            expected,
                        ),
                    )
                    if cursor.rowcount != 1:
                        current = conn.execute(
                            "SELECT revision FROM mastery_paths WHERE path_id = ?", (path_id,)
                        ).fetchone()
                        raise LearningConflictError(
                            path_id, expected, int(current["revision"]) if current else 0
                        )
                    event_type = "path.saved"
                previous_evidence = (
                    json.loads(row["state_json"]).get("learning_evidence", [])
                    if row is not None
                    else []
                )
                self._sync_evidence_projection(
                    conn, path_id, progress, previous_evidence=previous_evidence
                )
                conn.execute(
                    """
                    INSERT INTO mastery_events (
                        path_id, learner_id, revision, event_type, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, '{}', ?)
                    """,
                    (path_id, self._learner_id, revision, event_type, now),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        progress.version = revision
        progress.updated_at = now
        from tutor.agentic.learning.event_hub import publish_topic_signal

        publish_topic_signal(
            path_id,
            revision,
            event_type,
            scope=self.event_scope,
        )

    @contextmanager
    def transaction(
        self,
        book_id: str,
        *,
        create: bool = False,
    ) -> Iterator[LearningTransaction]:
        """Lock one path, run a unit of work, and commit one revision.

        ``BEGIN IMMEDIATE`` serializes writers before state is read.  The final
        update still carries a revision predicate so CAS remains an explicit,
        testable invariant rather than an incidental property of SQLite.
        """
        path_id = self._validate_id(book_id)
        committed_revision: int | None = None
        committed_reason = "topic.changed"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            tx: LearningTransaction | None = None
            try:
                row = conn.execute(
                    "SELECT * FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                ).fetchone()
                created = row is None
                if created:
                    if not create:
                        raise KeyError(path_id)
                    if self._owned_elsewhere(conn, path_id):
                        raise PathOwnedElsewhereError(path_id)
                    progress = LearningProgress(book_id=path_id)
                    conn.execute(
                        """
                        INSERT INTO mastery_paths (
                            path_id, learner_id, state_json, revision, created_at, updated_at
                        ) VALUES (?, ?, ?, 0, ?, ?)
                        """,
                        (
                            path_id,
                            self._learner_id,
                            self._progress_payload(progress, 0, progress.updated_at),
                            progress.created_at,
                            progress.updated_at,
                        ),
                    )
                else:
                    progress = self._progress_from_row(row)
                tx = LearningTransaction(conn, progress, created=created, learner_id=self._learner_id)
                yield tx
                if tx.changed:
                    now = time.time()
                    revision = tx.base_revision + 1
                    cursor = conn.execute(
                        """
                        UPDATE mastery_paths
                        SET state_json = ?, revision = ?, updated_at = ?
                        WHERE path_id = ? AND learner_id = ? AND revision = ?
                        """,
                        (
                            self._progress_payload(tx.progress, revision, now),
                            revision,
                            now,
                            path_id,
                            self._learner_id,
                            tx.base_revision,
                        ),
                    )
                    if cursor.rowcount != 1:
                        current = conn.execute(
                            "SELECT revision FROM mastery_paths WHERE path_id = ?", (path_id,)
                        ).fetchone()
                        raise LearningConflictError(
                            path_id,
                            tx.base_revision,
                            int(current["revision"]) if current else 0,
                        )
                    previous_evidence = (
                        json.loads(row["state_json"]).get("learning_evidence", [])
                        if row is not None
                        else []
                    )
                    self._sync_evidence_projection(
                        conn, path_id, tx.progress, previous_evidence=previous_evidence
                    )
                    for event_type, payload, session_id, turn_id in tx.events:
                        conn.execute(
                            """
                            INSERT INTO mastery_events (
                                path_id, learner_id, revision, event_type, payload_json,
                                session_id, turn_id, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                path_id,
                                self._learner_id,
                                revision,
                                event_type,
                                json.dumps(payload, ensure_ascii=False),
                                session_id,
                                turn_id,
                                now,
                            ),
                        )
                    committed_revision = revision
                    if tx.events:
                        committed_reason = tx.events[-1][0]
                    tx.progress.version = revision
                    tx.progress.updated_at = now
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if committed_revision is not None:
            from tutor.agentic.learning.event_hub import publish_topic_signal

            publish_topic_signal(
                path_id,
                committed_revision,
                committed_reason,
                scope=self.event_scope,
            )

    def mutate(
        self,
        book_id: str,
        mutation: Callable[[LearningTransaction], _T],
        *,
        create: bool = False,
    ) -> tuple[LearningProgress, _T]:
        with self.transaction(book_id, create=create) as tx:
            result = mutation(tx)
        return tx.progress, result

    def delete(self, book_id: str) -> None:
        path_id = self._validate_id(book_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "DELETE FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        from tutor.agentic.learning.event_hub import publish_topic_signal

        publish_topic_signal(
            path_id,
            0,
            "topic.deleted",
            scope=self.event_scope,
        )

    def exists(self, book_id: str) -> bool:
        path_id = self._validate_id(book_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                (path_id, self._learner_id),
            ).fetchone()
        return row is not None

    def list_all(self) -> list[str]:
        with self._connect() as conn:
            stored = {
                str(row["path_id"])
                for row in conn.execute(
                    "SELECT path_id FROM mastery_paths WHERE learner_id = ?", (self._learner_id,)
                ).fetchall()
            }
        return sorted(stored)

    # ---- product topic metadata -----------------------------------------

    @staticmethod
    def _default_map_seed(path_id: str) -> int:
        return _default_map_seed(path_id)

    def put_topic(self, metadata: TopicMetadata, sources: list[TopicSource] | None = None) -> MasteryTopic:
        path_id = self._validate_id(metadata.path_id)
        normalized = metadata.model_copy(deep=True)
        normalized.path_id = path_id
        if normalized.map_seed == 0:
            normalized.map_seed = self._default_map_seed(path_id)
        ordered = [source.model_copy(deep=True) for source in sources or []]

        def apply(tx: LearningTransaction) -> None:
            tx.put_topic(normalized, ordered)

        self.mutate(path_id, apply)
        topic = self.get_topic(path_id)
        if topic is None:  # pragma: no cover - transaction guarantees the row
            raise LearningStoreError(f"Failed to persist topic {path_id!r}")
        return topic

    def get_topic(
        self,
        path_id: str,
        *,
        progress: LearningProgress | None = None,
    ) -> MasteryTopic | None:
        path_id = self._validate_id(path_id)
        if progress is None:
            progress = self.load(path_id)
        elif progress.book_id != path_id:
            raise ValueError("progress does not belong to the requested topic")
        if progress is None:
            return None
        with self._connect() as conn:
            meta_row = conn.execute(
                "SELECT * FROM mastery_topic_meta WHERE path_id = ? AND learner_id = ?",
                (path_id, self._learner_id),
            ).fetchone()
        return self._topic_from_rows(path_id, progress, meta_row)

    def _topic_from_rows(
        self,
        path_id: str,
        progress: LearningProgress,
        meta_row: sqlite3.Row | None,
    ) -> MasteryTopic:
        if meta_row is None:
            metadata = TopicMetadata(
                path_id=path_id,
                map_seed=self._default_map_seed(path_id),
                created_at=progress.created_at,
                updated_at=progress.updated_at,
            )
        else:
            metadata = TopicMetadata(
                path_id=path_id,
                goal=meta_row["goal"] or "",
                description=meta_row["description"] or "",
                emoji=meta_row["emoji"] or "🧭",
                map_seed=int(meta_row["map_seed"] or self._default_map_seed(path_id)),
                status=meta_row["status"] or "active",
                topic_id=meta_row["topic_id"],
                rule_tags=json.loads(meta_row["rule_tags_json"] or "{}"),
                created_at=float(meta_row["created_at"]),
                updated_at=float(meta_row["updated_at"]),
            )
        return MasteryTopic(metadata=metadata, sources=[])

    def list_topic_snapshots(
        self,
        *,
        status: str = "active",
    ) -> list[
        tuple[
            LearningProgress,
            MasteryTopic,
            int,
            MasteryInteraction | None,
        ]
    ]:
        """Read the atlas in a constant number of bounded SQLite queries."""

        with self._connect() as conn:
            conn.execute("BEGIN")
            progress_rows = conn.execute(
                """
                SELECT p.* FROM mastery_paths p
                JOIN mastery_topic_meta m ON m.path_id = p.path_id
                WHERE m.status = ? AND p.learner_id = ?
                ORDER BY p.updated_at DESC
                """,
                (status, self._learner_id),
            ).fetchall()
            meta_rows = {
                str(row["path_id"]): row
                for row in conn.execute(
                    "SELECT * FROM mastery_topic_meta WHERE status = ? AND learner_id = ?",
                    (status, self._learner_id),
                ).fetchall()
            }
            session_counts = {
                str(row["path_id"]): int(row["session_count"])
                for row in conn.execute(
                    """
                    SELECT b.path_id, COUNT(*) AS session_count
                    FROM mastery_path_sessions b
                    JOIN mastery_topic_meta m ON m.path_id = b.path_id
                    WHERE m.status = ? AND b.learner_id = ?
                    GROUP BY b.path_id
                    """,
                    (status, self._learner_id),
                ).fetchall()
            }
            placeholders = ",".join("?" for _ in _ACTIVE_INTERACTION_STATES)
            active_rows = {
                str(row["path_id"]): row
                for row in conn.execute(
                    f"""
                    SELECT i.* FROM mastery_interactions i
                    JOIN mastery_topic_meta m ON m.path_id = i.path_id
                    WHERE m.status = ? AND i.learner_id = ? AND i.status IN ({placeholders})
                    """,  # nosec B608 - generated placeholders; values remain bound
                    (status, self._learner_id, *_ACTIVE_INTERACTION_STATES),
                ).fetchall()
            }

        snapshots = []
        for progress_row in progress_rows:
            path_id = str(progress_row["path_id"])
            progress = self._progress_from_row(progress_row)
            snapshots.append(
                (
                    progress,
                    self._topic_from_rows(path_id, progress, meta_rows.get(path_id)),
                    session_counts.get(path_id, 0),
                    LearningTransaction._interaction_from_row(active_rows.get(path_id)),
                )
            )
        return snapshots

    @staticmethod
    def default_db_path() -> Path:
        """Where the active scope's ``learner.db`` is, creating nothing (upstream probed this before
        constructing a store; here the file always exists once the app has started)."""
        from tutor.agentic.learning.seams import current_scope

        return current_scope().db_path

    def has_active_topics(self) -> bool:
        """Whether this learner has any named, unarchived topic.

        Deliberately not ``len(list_topic_snapshots())``: that walk loads every
        path's state, metadata and open interaction to answer a
        yes/no question a single indexed row settles.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM mastery_topic_meta WHERE status = 'active' AND learner_id = ? LIMIT 1",
                (self._learner_id,),
            ).fetchone()
        return row is not None

    # ---- explicit path/session ownership ---------------------------------

    def bind_session(self, path_id: str, session_id: str, *, owns_path: bool = False) -> None:
        """Make ``path_id`` the one path this conversation is on.

        Membership is exclusive and always current: a conversation that moves
        to another path stops being listed under the one it left, so two
        topics can never both claim it. ``owns_path`` is the separate,
        permanent fact that this conversation *created* the path — recorded on
        the path itself, so deleting the conversation still takes its scratch
        path with it after the conversation has moved on.
        """
        path_id = self._validate_id(path_id)
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ValueError("session_id must not be empty")
        now = time.time()
        current_revision = 0
        released_path_id = ""
        released_revision = 0
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._owned_elsewhere(conn, path_id):
                    raise PathOwnedElsewhereError(path_id)
                previous = conn.execute(
                    "SELECT path_id, learner_id FROM mastery_path_sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if previous is not None and str(previous["learner_id"]) != self._learner_id:
                    raise LearningStoreError("session belongs to another learner")
                if previous is not None and str(previous["path_id"]) != path_id:
                    released_path_id = str(previous["path_id"])
                    conn.execute(
                        "DELETE FROM mastery_path_sessions WHERE session_id = ?",
                        (session_id,),
                    )
                    released_row = conn.execute(
                        "SELECT revision FROM mastery_paths WHERE path_id = ?",
                        (released_path_id,),
                    ).fetchone()
                    released_revision = int(released_row["revision"]) if released_row else 0
                row = conn.execute(
                    "SELECT 1 FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                ).fetchone()
                if row is None:
                    progress = LearningProgress(book_id=path_id)
                    progress.version = 1
                    progress.updated_at = now
                    conn.execute(
                        """
                        INSERT INTO mastery_paths (
                            path_id, learner_id, state_json, revision, created_at, updated_at
                        ) VALUES (?, ?, ?, 1, ?, ?)
                        """,
                        (
                            path_id,
                            self._learner_id,
                            json.dumps(progress.model_dump(mode="json"), ensure_ascii=False),
                            progress.created_at,
                            now,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO mastery_events (
                            path_id, learner_id, revision, event_type, payload_json, created_at
                        ) VALUES (?, ?, 1, 'path.created', '{}', ?)
                        """,
                        (path_id, self._learner_id, now),
                    )
                conn.execute(
                    """
                    INSERT INTO mastery_path_sessions (
                        path_id, learner_id, session_id, created_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(path_id, session_id) DO UPDATE SET
                        last_seen_at = excluded.last_seen_at
                    """,
                    (path_id, self._learner_id, session_id, now, now),
                )
                if owns_path:
                    # Granted once and never transferred: a path has exactly
                    # one creator, whatever conversations pass through later.
                    conn.execute(
                        """
                        UPDATE mastery_paths SET owner_session_id = ?
                        WHERE path_id = ? AND learner_id = ? AND owner_session_id = ''
                        """,
                        (session_id, path_id, self._learner_id),
                    )
                current_revision = int(
                    conn.execute(
                        "SELECT revision FROM mastery_paths WHERE path_id = ?", (path_id,)
                    ).fetchone()["revision"]
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        from tutor.agentic.learning.event_hub import publish_topic_signal

        publish_topic_signal(
            path_id,
            current_revision,
            "session.bound",
            scope=self.event_scope,
        )
        if released_path_id:
            # The path it left lost a conversation from its list; its screen
            # is as stale as the one it joined.
            publish_topic_signal(
                released_path_id,
                released_revision,
                "session.released",
                scope=self.event_scope,
            )

    def list_session_ids(self, path_id: str) -> list[str]:
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id FROM mastery_path_sessions
                WHERE path_id = ? AND learner_id = ? ORDER BY last_seen_at DESC
                """,
                (path_id, self._learner_id),
            ).fetchall()
        return [str(row["session_id"]) for row in rows]

    def path_id_for_session(self, session_id: str) -> str:
        """The one path this conversation is on, or ``""`` when it is on none."""
        session_id = str(session_id or "").strip()
        if not session_id:
            return ""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT path_id FROM mastery_path_sessions WHERE session_id = ? AND learner_id = ?",
                (session_id, self._learner_id),
            ).fetchone()
        return str(row["path_id"]) if row is not None else ""

    @staticmethod
    def _is_scratch_state(state_json: Any) -> bool:
        """Whether a path never got a curriculum, and so is only a scratchpad.

        A conversation that starts tutoring without naming a topic gets a path
        of its own to write into. Until something is built there it is part of
        the conversation and dies with it; once it holds objectives it is a
        course the learner can return to from anywhere, and outlives whichever
        conversation happened to create it.
        """
        try:
            state = json.loads(str(state_json or "{}"))
        except (TypeError, ValueError):
            return False
        modules = state.get("modules") if isinstance(state, dict) else None
        if not isinstance(modules, list):
            return True
        return not any(
            isinstance(module, dict) and module.get("knowledge_points") for module in modules
        )

    def detach_session(self, session_id: str, *, delete_owned_orphans: bool = True) -> list[str]:
        """Forget this conversation, and delete the scratch path it created.

        Deleting a conversation deletes what only it could see. Its membership
        goes unconditionally; the path goes with it only when this conversation
        created it, nothing was ever built there, and no other conversation has
        since moved onto it.
        """
        session_id = str(session_id or "").strip()
        if not session_id:
            return []
        deleted_paths: list[str] = []
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Ownership is a property of the path. The second clause covers
                # an ad-hoc path named after the conversation that opened it.
                owned = conn.execute(
                    """
                    SELECT path_id, state_json FROM mastery_paths
                    WHERE learner_id = ? AND (owner_session_id = ?
                       OR (owner_session_id = '' AND path_id = ?))
                    """,
                    (self._learner_id, session_id, session_id),
                ).fetchall()
                conn.execute(
                    "DELETE FROM mastery_path_leases WHERE session_id = ? AND learner_id = ?",
                    (session_id, self._learner_id),
                )
                conn.execute(
                    "DELETE FROM mastery_path_sessions WHERE session_id = ? AND learner_id = ?",
                    (session_id, self._learner_id),
                )
                if delete_owned_orphans:
                    for row in owned:
                        path_id = str(row["path_id"])
                        if not self._is_scratch_state(row["state_json"]):
                            continue
                        remaining = conn.execute(
                            "SELECT 1 FROM mastery_path_sessions WHERE path_id = ? LIMIT 1",
                            (path_id,),
                        ).fetchone()
                        if remaining is None:
                            conn.execute(
                                "DELETE FROM mastery_paths WHERE path_id = ? AND learner_id = ?",
                                (path_id, self._learner_id),
                            )
                            deleted_paths.append(path_id)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return deleted_paths

    # ---- one active mutating turn per path -------------------------------

    @staticmethod
    def _lease_from_row(row: sqlite3.Row | None) -> MasteryPathLease | None:
        if row is None:
            return None
        return MasteryPathLease(
            path_id=row["path_id"],
            session_id=row["session_id"],
            turn_id=row["turn_id"],
            acquired_at=float(row["acquired_at"]),
        )

    def get_path_lease(self, path_id: str) -> MasteryPathLease | None:
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM mastery_path_leases WHERE path_id = ? AND learner_id = ?",
                (path_id, self._learner_id),
            ).fetchone()
        return self._lease_from_row(row)

    def acquire_path_lease(
        self,
        path_id: str,
        session_id: str,
        turn_id: str,
        *,
        bind_session: bool = True,
    ) -> MasteryPathLease:
        path_id = self._validate_id(path_id)
        session_id = str(session_id or "").strip()
        turn_id = str(turn_id or "").strip()
        if not session_id or not turn_id:
            raise ValueError("session_id and turn_id are required for a path lease")
        if bind_session:
            self.bind_session(path_id, session_id, owns_path=False)
        else:
            # Administrative mutations need exclusion without creating a fake
            # conversation association.
            with self.transaction(path_id, create=True):
                pass
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM mastery_path_leases WHERE path_id = ?", (path_id,)
                ).fetchone()
                existing = self._lease_from_row(row)
                if existing is not None and existing.turn_id != turn_id:
                    raise PathLeaseConflictError(existing)
                conn.execute(
                    """
                    INSERT INTO mastery_path_leases (path_id, learner_id, session_id, turn_id, acquired_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(path_id) DO UPDATE SET
                        session_id = excluded.session_id,
                        turn_id = excluded.turn_id,
                        acquired_at = excluded.acquired_at
                    """,
                    (path_id, self._learner_id, session_id, turn_id, now),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return MasteryPathLease(
            path_id=path_id, session_id=session_id, turn_id=turn_id, acquired_at=now
        )

    def release_leases_for_turn(self, turn_id: str) -> str:
        """Release whatever path *turn_id* currently holds; return that path id.

        ``turn_id`` is unique across the lease table, so a turn holds at most
        one path — which makes this the only release that stays correct when a
        turn changes paths mid-flight. Releasing by the path id the turn *began*
        with would free the wrong one and leak the other.
        """
        turn_id = str(turn_id or "").strip()
        if not turn_id:
            return ""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT path_id FROM mastery_path_leases WHERE turn_id = ? AND learner_id = ?",
                (turn_id, self._learner_id),
            ).fetchone()
            if row is None:
                return ""
            conn.execute(
                "DELETE FROM mastery_path_leases WHERE turn_id = ? AND learner_id = ?",
                (turn_id, self._learner_id),
            )
        return str(row["path_id"])

    def release_path_lease(self, path_id: str, *, turn_id: str | None = None) -> bool:
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            if turn_id:
                cursor = conn.execute(
                    "DELETE FROM mastery_path_leases WHERE path_id = ? AND learner_id = ? AND turn_id = ?",
                    (path_id, self._learner_id, str(turn_id)),
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM mastery_path_leases WHERE path_id = ? AND learner_id = ?",
                    (path_id, self._learner_id),
                )
        return bool(cursor.rowcount)

    # ---- durable interaction/event reads --------------------------------

    def get_interaction(self, path_id: str, interaction_id: str) -> MasteryInteraction | None:
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM mastery_interactions
                WHERE path_id = ? AND learner_id = ? AND interaction_id = ?
                """,
                (path_id, self._learner_id, str(interaction_id)),
            ).fetchone()
        return LearningTransaction._interaction_from_row(row)

    def get_active_interaction(self, path_id: str) -> MasteryInteraction | None:
        path_id = self._validate_id(path_id)
        placeholders = ",".join("?" for _ in _ACTIVE_INTERACTION_STATES)
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT * FROM mastery_interactions
                WHERE path_id = ? AND learner_id = ? AND status IN ({placeholders})
                ORDER BY created_at DESC LIMIT 1
                """,  # nosec B608 - placeholders is a generated "?,?" list; every value is bound
                (path_id, self._learner_id, *_ACTIVE_INTERACTION_STATES),
            ).fetchone()
        return LearningTransaction._interaction_from_row(row)

    def list_interactions(self, path_id: str, *, limit: int = 200) -> list[MasteryInteraction]:
        """Question/answer transactions for a path, most recent first.

        The aggregate keeps only the *current* question; the durable history of
        what was asked lives here, which is what lets a review surface the
        actual prompts behind an objective's attempts.
        """
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM mastery_interactions
                WHERE path_id = ? AND learner_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (path_id, self._learner_id, max(1, int(limit))),
            ).fetchall()
        interactions = (LearningTransaction._interaction_from_row(row) for row in rows)
        return [interaction for interaction in interactions if interaction is not None]

    def list_events(self, path_id: str, *, after_revision: int = 0) -> list[MasteryEvent]:
        path_id = self._validate_id(path_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM mastery_events
                WHERE path_id = ? AND learner_id = ? AND revision > ?
                ORDER BY revision ASC, id ASC
                """,
                (path_id, self._learner_id, max(0, int(after_revision))),
            ).fetchall()
        return [
            MasteryEvent(
                id=int(row["id"]),
                path_id=row["path_id"],
                revision=int(row["revision"]),
                event_type=row["event_type"],
                payload=json.loads(row["payload_json"] or "{}"),
                session_id=row["session_id"] or "",
                turn_id=row["turn_id"] or "",
                created_at=float(row["created_at"]),
            )
            for row in rows
        ]


__all__ = [
    "LearningConflictError",
    "LearningStore",
    "LearningStoreError",
    "LearningTransaction",
    "PathLeaseConflictError",
    "PathOwnedElsewhereError",
]
