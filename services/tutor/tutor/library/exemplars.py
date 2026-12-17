"""The exemplar index of the question library (docs/V12-ARCH.md §4, §9; WP12-3).

Two tables of ``library.db`` (migration 0005):

* ``exemplars``: one derived row per lesson that is linked to a question (``questions.lesson_id``), built with WP12-2's
  ``build_row`` (features, §4 checks, recompile under today's toolchain). Rebuilt whole by ``reindex``; one row is
  written by ``consider`` when the prep queue finishes a lesson (``consider_soon``: on a background thread, so the
  queue never waits for a recompile).
* ``exemplar_marks``: the teacher's ``pin`` / ``ban`` (``set_mark``). Not derived; ``reindex`` never touches it.

Where a lesson comes from (§4 ``source``, §14 decision 2): ``bank`` when every question linked to it belongs to an
imported paper; when any linked question is a chat problem (paper 「零散题目」, ``papers.source = chat``) the lesson is
``photo`` (a photo / PDF sent in chat, the question has a material) or ``chat`` (typed in chat), and its row is
``skip: source`` without its package even being read (no features, no problem text). A bank row's problem is the
question's text (the first linked question, by id, with text).

``depth`` (exemplar chain depth) and ``uses`` (how many lessons used it) come from ``data/lessons/*/meta.json``
(``exemplars.picks`` / ``exemplars.depth``, WP12-5) and nothing else; ``dependents`` lists the lessons whose
meta.json picks name a lesson. A pinned lesson has depth 0.

``LibraryExemplars(db, lessons_dir)`` is the ``ExemplarSource`` prep reads (WP12-5 injects it through
``prep/wiring.py``): ``candidates`` returns the ``ok`` rows after ``freshen`` (a row checked under another toolchain
digest is ``skip: stale`` until ``recheck_stale`` / ``reindex`` checks it again).

Nothing here opens ``learner.db`` or ``sessions.db`` or reads anything a learner did: the library database and the
lesson packages only. Logs carry lesson ids, states, reason codes and counts, never problem or script text.
"""

from __future__ import annotations

import json
import logging
import queue as _queue
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..prep.exemplars import eligible
from ..prep.exemplars.source import ExemplarRow, build_row, freshen, script_sha
from .db import LibraryDB

log = logging.getLogger("tutor.library")

BANK, CHAT, PHOTO = "bank", "chat", "photo"
CHAT_PAPER_SOURCE = "chat"  # papers.source of 「零散题目」
GEN_PAPER_SOURCE = "gen"  # papers.source of a generated practice batch (v1.4)
MARKS = ("pin", "ban")
JSON_COLS = ("kinds", "ops", "topics", "chapters", "methods")
COLS = ("lesson_id", "state", "why", "source", "question_id", "tier", "kind", "kinds", "ops", "topics", "chapters",
        "methods", "qtype", "pkey", "problem", "script_sha", "chars", "depth", "uses", "quality", "toolchain")
TOP = 5  # stats: the share of the picks the TOP most used exemplars take (§12 risk 2)


# ================================================================== where a lesson comes from


@dataclass(frozen=True)
class Origin:
    """What the library knows of a lesson: its ``source`` and, for a bank lesson, the question whose text is its
    problem, the paper's subject and the teacher's topic edits of that question."""

    source: str
    question_id: int | None
    text: str = ""
    subject: str | None = None
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


def origin(conn: Any, lesson_id: str) -> Origin | None:
    """None when no question links to ``lesson_id``."""
    rows = conn.execute("SELECT q.id, q.text, q.material_id, p.source AS psource, p.subject FROM questions q"
                        " JOIN papers p ON p.id = q.paper_id WHERE q.lesson_id = ? ORDER BY q.id",
                        (lesson_id,)).fetchall()
    if not rows:
        return None
    chat = [r for r in rows if r["psource"] == CHAT_PAPER_SOURCE]
    if chat:
        return Origin(PHOTO if any(r["material_id"] for r in chat) else CHAT, int(chat[0]["id"]))
    # v1.4 (V14-ARCH §4.5): a generated practice question is never an exemplar's problem, like a chat one
    bank = [r for r in rows if r["psource"] != GEN_PAPER_SOURCE]
    if not bank:
        return Origin(CHAT, int(rows[0]["id"]))
    rows = bank
    q = sorted(rows, key=lambda r: (not (r["text"] or "").strip(), r["id"]))[0]
    tags = conn.execute("SELECT topic_id, weight FROM tags WHERE question_id = ? AND source = 'user'",
                        (q["id"],)).fetchall()
    return Origin(BANK, int(q["id"]), (q["text"] or "").strip(), q["subject"],
                  tuple(sorted(t["topic_id"] for t in tags if t["weight"] > 0)),
                  tuple(sorted(t["topic_id"] for t in tags if t["weight"] <= 0)))


def linked_lessons(conn: Any) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT lesson_id FROM questions WHERE lesson_id IS NOT NULL"
                                       " AND lesson_id <> '' ORDER BY lesson_id")]


# ================================================================== what the lessons' meta.json say


def lesson_metas(lessons_dir: Path | str) -> dict[str, dict[str, Any]]:
    """``meta.json`` of every lesson folder (the only file read), by lesson id."""
    root = Path(lessons_dir)
    out: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return out
    for folder in sorted(root.iterdir(), key=lambda p: p.name):
        if folder.name.startswith(".") or not folder.is_dir():
            continue
        meta = eligible.read_json(folder / "meta.json")
        if isinstance(meta, dict):
            out[folder.name] = meta
    return out


def uses_of(metas: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """Lesson id → how many lessons used it as an exemplar (any step)."""
    uses: dict[str, int] = {}
    for meta in metas.values():
        for pid in eligible.pick_ids(meta):
            uses[pid] = uses.get(pid, 0) + 1
    return uses


def depth_fn(metas: Mapping[str, Mapping[str, Any]], marks: Mapping[str, str]) -> Callable[[str], int]:
    """§4 depth of a lesson, following the picks chain through ``metas`` (unknown lessons and cycles count 0)."""
    memo: dict[str, int] = {}

    def depth(lid: str, seen: frozenset[str] = frozenset()) -> int:
        if lid in memo:
            return memo[lid]
        meta = metas.get(lid)
        if meta is None or lid in seen:
            return 0
        got = eligible.depth_of(meta, pinned=marks.get(lid) == "pin", lookup=lambda i: depth(i, seen | {lid}))
        memo[lid] = got
        return got

    return depth


def dependents(lessons_dir: Path | str, lesson_id: str) -> list[str]:
    """The lessons whose meta.json picks name ``lesson_id`` (§9.4), by id. Reads meta.json files only."""
    return sorted(lid for lid, meta in lesson_metas(lessons_dir).items() if lesson_id in eligible.pick_ids(meta))


def forget(lessons_dir: Path | str, lesson_ids: Iterable[str]) -> int:
    """Delete the lessons' ``cache.json`` so the next open prepares them again (``dependents --forget``, after the
    teacher confirmed). Returns how many there were."""
    from ..prep.pipeline import LESSON_CACHE_FILE, forget_lesson
    from ..prep.store import LESSON_ID

    n = 0
    for lid in lesson_ids:
        folder = Path(lessons_dir) / lid
        if LESSON_ID.fullmatch(lid) and (folder / LESSON_CACHE_FILE).is_file():
            forget_lesson(folder)
            n += 1
    return n


# ================================================================== rows


def _now_iso(clock: Callable[[], float] = time.time) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))


def describe(lessons_dir: Path | str, lesson_id: str, org: Origin, *, metas: Mapping[str, Mapping[str, Any]],
             marks: Mapping[str, str], digest: str, toolchain: Any = None, recompile: bool = True,
             depth: Callable[[str], int] | None = None, uses: Mapping[str, int] | None = None) -> ExemplarRow:
    """The index row of one linked lesson. A lesson that is not from the bank is ``skip: source`` and its package is
    not read."""
    mark = marks.get(lesson_id)
    n_uses = (uses if uses is not None else uses_of(metas)).get(lesson_id, 0)
    if org.source != BANK:
        return ExemplarRow(lesson_id=lesson_id, state="skip", why=eligible.SOURCE, source=org.source, tier=None,
                           kind=None, kinds=(), ops=(), topics=(), chapters=(), methods=(), qtype="other", pkey="",
                           problem="", script_sha="", chars=0, depth=0, uses=n_uses, quality=0.0,
                           pinned=mark == "pin", toolchain=digest, question_id=org.question_id)
    d = (depth or depth_fn(metas, marks))(lesson_id)
    return build_row(Path(lessons_dir) / lesson_id, problem=org.text, source=BANK, mark=mark, depth=d, uses=n_uses,
                     question_id=org.question_id, toolchain=toolchain, recompile=recompile, digest=digest,
                     subject=org.subject, added=org.added, removed=org.removed)


def _values(row: ExemplarRow) -> tuple[Any, ...]:
    """The stored columns (without ``indexed_at``), JSON columns encoded."""
    d = row.as_dict()
    return tuple(json.dumps(d[c], ensure_ascii=False) if c in JSON_COLS else d[c] for c in COLS)


def _from_db(r: Any, marks: Mapping[str, str]) -> ExemplarRow:
    d = {c: r[c] for c in COLS}
    for c in JSON_COLS:
        d[c] = json.loads(d[c] or "[]")
    d["indexed_at"] = r["indexed_at"]
    d["pinned"] = marks.get(r["lesson_id"]) == "pin"
    return ExemplarRow.from_dict(d)


def read_marks(conn: Any) -> dict[str, str]:
    return {r["lesson_id"]: r["mark"] for r in conn.execute("SELECT lesson_id, mark FROM exemplar_marks")}


def _stored(conn: Any) -> dict[str, tuple[Any, ...]]:
    return {r["lesson_id"]: tuple(r[c] for c in COLS) for r in conn.execute(f"SELECT {', '.join(COLS)} FROM exemplars")}


def _upsert(conn: Any, row: ExemplarRow, at: str) -> None:
    vals = _values(row)
    sets = ", ".join(f"{c} = excluded.{c}" for c in COLS[1:])
    conn.execute(f"INSERT INTO exemplars ({', '.join(COLS)}, indexed_at) VALUES ({', '.join('?' * (len(COLS) + 1))})"
                 f" ON CONFLICT(lesson_id) DO UPDATE SET {sets}, indexed_at = excluded.indexed_at", (*vals, at))


def _sync_uses(conn: Any, uses: Mapping[str, int]) -> None:
    for r in conn.execute("SELECT lesson_id, uses FROM exemplars").fetchall():
        n = uses.get(r["lesson_id"], 0)
        if r["uses"] != n:
            conn.execute("UPDATE exemplars SET uses = ? WHERE lesson_id = ?", (n, r["lesson_id"]))


def _alive(db: LibraryDB, lessons_dir: Path | str) -> bool:
    """The data directory is still there (a background job must not re-create a removed one)."""
    return Path(lessons_dir).is_dir() and Path(db.path).parent.is_dir()


# ================================================================== consider / reindex


def consider(db: LibraryDB, lessons_dir: Path | str, lesson_id: str, *, toolchain: Any = None,
             digest: str | None = None, recompile: bool = True) -> ExemplarRow | None:
    """(Re)write the row of one lesson; the row goes away when no question links to the lesson any more or its folder
    is gone. Returns the row (None: no row). Also brings every row's ``uses`` up to date (the lesson may have used
    exemplars)."""
    if not _alive(db, lessons_dir):
        return None
    digest = digest if digest is not None else eligible.toolchain_digest()
    with db.connect() as conn:
        org = origin(conn, lesson_id)
        marks = read_marks(conn)
    metas = lesson_metas(lessons_dir)
    uses = uses_of(metas)
    row = None
    if org is not None and (Path(lessons_dir) / lesson_id).is_dir():
        row = describe(lessons_dir, lesson_id, org, metas=metas, marks=marks, digest=digest, toolchain=toolchain,
                       recompile=recompile, uses=uses)
    with db.connect() as conn:
        old = _stored(conn).get(lesson_id)
        if row is None:
            conn.execute("DELETE FROM exemplars WHERE lesson_id = ?", (lesson_id,))
        elif old != _values(row):
            _upsert(conn, row, _now_iso())
        _sync_uses(conn, uses)
    if row is not None:
        log.info("exemplars: %s %s%s", lesson_id, row.state, f" ({row.why})" if row.why else "")
    return row


def build_index(db: LibraryDB, lessons_dir: Path | str, *, toolchain: Any = None, digest: str | None = None,
                recompile: bool = True) -> dict[str, ExemplarRow]:
    """Every row the index should hold now, by lesson id (nothing is written)."""
    digest = digest if digest is not None else eligible.toolchain_digest()
    with db.connect() as conn:
        lids = linked_lessons(conn)
        origins = {lid: origin(conn, lid) for lid in lids}
        marks = read_marks(conn)
    metas = lesson_metas(lessons_dir)
    uses = uses_of(metas)
    depth = depth_fn(metas, marks)
    out: dict[str, ExemplarRow] = {}
    for lid in lids:
        org = origins[lid]
        if org is None or not (Path(lessons_dir) / lid).is_dir():
            continue
        out[lid] = describe(lessons_dir, lid, org, metas=metas, marks=marks, digest=digest, toolchain=toolchain,
                            recompile=recompile, depth=depth, uses=uses)
    return out


def reindex(db: LibraryDB, lessons_dir: Path | str, *, check: bool = False, toolchain: Any = None,
            digest: str | None = None, recompile: bool = True) -> dict[str, int]:
    """Rebuild the whole ``exemplars`` table (``check``: only count the differences). Rows that come out the same
    keep their ``indexed_at``, so a second run changes nothing. ``exemplar_marks`` is only read. Returns counts:
    rows, ok, skip_<why> …, added, removed, changed."""
    rows = build_index(db, lessons_dir, toolchain=toolchain, digest=digest, recompile=recompile)
    with db.connect() as conn:
        stored = _stored(conn)
        added = [lid for lid in rows if lid not in stored]
        removed = [lid for lid in stored if lid not in rows]
        changed = [lid for lid in rows if lid in stored and stored[lid] != _values(rows[lid])]
        if not check:
            at = _now_iso()
            for lid in removed:
                conn.execute("DELETE FROM exemplars WHERE lesson_id = ?", (lid,))
            for lid in added + changed:
                _upsert(conn, rows[lid], at)
    out: dict[str, int] = {"rows": len(rows), "ok": sum(r.ok for r in rows.values())}
    for why in eligible.REASONS:
        n = sum(r.why == why for r in rows.values())
        if n:
            out[f"skip_{why}"] = n
    out.update(added=len(added), removed=len(removed), changed=len(changed))
    log.info("exemplars reindex: %d rows, %d ok, %d added, %d removed, %d changed%s", out["rows"], out["ok"],
             out["added"], out["removed"], out["changed"], " (check only)" if check else "")
    return out


def recheck_stale(db: LibraryDB, lessons_dir: Path | str, *, toolchain: Any = None,
                  digest: str | None = None) -> int:
    """Check again every ok row indexed under another toolchain digest than today's (§9.2: after an upgrade of the
    compiler, the kernel or the teaching checks). Returns how many were checked."""
    if not _alive(db, lessons_dir):
        return 0
    digest = digest if digest is not None else eligible.toolchain_digest()
    with db.connect() as conn:
        lids = [r["lesson_id"] for r in conn.execute("SELECT lesson_id, toolchain FROM exemplars WHERE state = 'ok'")
                if r["toolchain"] != digest]
    for lid in lids:
        consider(db, lessons_dir, lid, toolchain=toolchain, digest=digest)
    return len(lids)


# ================================================================== marks


def set_mark(db: LibraryDB, lessons_dir: Path | str, lesson_id: str, mark: str | None, *,
             clock: Callable[[], float] = time.time, toolchain: Any = None, digest: str | None = None,
             recompile: bool = True) -> ExemplarRow | None:
    """The teacher's ``pin`` / ``ban`` (None: remove the mark), then the lesson's row is written again. Returns it."""
    from ..prep.store import LESSON_ID

    if not LESSON_ID.fullmatch(lesson_id or ""):
        raise ValueError("bad lesson id")
    if mark is not None and mark not in MARKS:
        raise ValueError("mark must be pin or ban")
    with db.connect() as conn:
        if mark is None:
            conn.execute("DELETE FROM exemplar_marks WHERE lesson_id = ?", (lesson_id,))
        else:
            conn.execute("INSERT INTO exemplar_marks (lesson_id, mark, at) VALUES (?, ?, ?) ON CONFLICT(lesson_id)"
                         " DO UPDATE SET mark = excluded.mark, at = excluded.at", (lesson_id, mark, clock()))
    log.info("exemplars: %s marked %s", lesson_id, mark or "none")
    return consider(db, lessons_dir, lesson_id, toolchain=toolchain, digest=digest, recompile=recompile)


# ================================================================== stats


def stats(db: LibraryDB, lessons_dir: Path | str, *, digest: str | None = None) -> dict[str, int | float]:
    """Plain numbers: rows by state / reason (stale rows counted as ``skip_stale``), marks, and how the picks spread
    over the exemplars (``uses_<lesson id>``, most used first; ``top5_share``: the share of the 5 most used)."""
    src = LibraryExemplars(db, lessons_dir, digest=digest)
    rows = src.rows()
    with db.connect() as conn:
        marks = read_marks(conn)
    out: dict[str, int | float] = {"rows": len(rows), "ok": sum(r.ok for r in rows)}
    for why in eligible.REASONS:
        n = sum(r.why == why for r in rows)
        if n:
            out[f"skip_{why}"] = n
    out["pinned"] = sum(m == "pin" for m in marks.values())
    out["banned"] = sum(m == "ban" for m in marks.values())
    metas = lesson_metas(lessons_dir)
    uses = uses_of(metas)
    total = sum(uses.values())
    out["lessons_using_exemplars"] = sum(bool(eligible.pick_ids(m)) for m in metas.values())
    out["picks"] = total
    ranked = sorted(uses.items(), key=lambda kv: (-kv[1], kv[0]))
    out[f"top{TOP}_share"] = round(sum(n for _, n in ranked[:TOP]) / total, 3) if total else 0.0
    for lid, n in ranked:
        out[f"uses_{lid}"] = n
    return out


# ================================================================== the ExemplarSource of the app


class LibraryExemplars:
    """``ExemplarSource`` over the ``exemplars`` table (§9.3). Rows are read fresh on every call and pass through
    ``freshen``; ``script`` / ``vet`` read the lesson package and raise KeyError for a lesson that has no bank row, or
    whose ``script.bs`` changed since it was indexed (its row no longer describes it)."""

    source = BANK

    def __init__(self, db: LibraryDB | Path | str, lessons_dir: Path | str, *, digest: str | None = None) -> None:
        self.db = db if isinstance(db, LibraryDB) else LibraryDB(Path(db))
        self.lessons_dir = Path(lessons_dir)
        self.digest = digest

    def rows(self) -> list[ExemplarRow]:
        """Every row, eligible or not, in ``lesson_id`` order."""
        with self.db.connect() as conn:
            marks = read_marks(conn)
            raw = conn.execute(f"SELECT {', '.join(COLS)}, indexed_at FROM exemplars ORDER BY lesson_id").fetchall()
        return [freshen(_from_db(r, marks), self.digest) for r in raw]

    def row(self, lesson_id: str) -> ExemplarRow | None:
        with self.db.connect() as conn:
            marks = read_marks(conn)
            r = conn.execute(f"SELECT {', '.join(COLS)}, indexed_at FROM exemplars WHERE lesson_id = ?",
                             (lesson_id,)).fetchone()
        return freshen(_from_db(r, marks), self.digest) if r is not None else None

    def candidates(self, tier: str | None) -> list[ExemplarRow]:
        return [r for r in self.rows() if r.ok and (tier is None or r.tier == tier)]

    def _package(self, lesson_id: str) -> eligible.Package:
        row = self.row(lesson_id)
        if row is None or row.source != BANK:
            raise KeyError(lesson_id)
        pkg = eligible.read_package(self.lessons_dir / lesson_id)
        if not pkg.script or script_sha(pkg.script) != row.script_sha:
            raise KeyError(lesson_id)
        return pkg

    def script(self, lesson_id: str) -> str:
        return self._package(lesson_id).script

    def vet(self, lesson_id: str) -> dict[str, bool]:
        return eligible.stanza_vet(self._package(lesson_id).lesson)


# ================================================================== background work


class _Worker:
    """One daemon thread that runs index jobs in turn (recompiles never overlap each other), so the prep queue only
    pays for putting a job in a ``SimpleQueue``."""

    def __init__(self) -> None:
        self._jobs: _queue.SimpleQueue[Callable[[], Any]] = _queue.SimpleQueue()
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._pending = 0
        self._thread: threading.Thread | None = None

    def submit(self, job: Callable[[], Any]) -> None:
        with self._lock:
            self._pending += 1
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="exemplar-index", daemon=True)
                self._thread.start()
        self._jobs.put(job)

    def _loop(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception as exc:  # noqa: BLE001 - the index never takes anything down
                log.warning("exemplar index job failed (%s)", type(exc).__name__)
            finally:
                with self._lock:
                    self._pending -= 1
                    self._idle.notify_all()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until every submitted job has run (tests, the command line). False on timeout."""
        with self._lock:
            return self._idle.wait_for(lambda: self._pending == 0, timeout)


_worker = _Worker()


def consider_soon(db: LibraryDB, lessons_dir: Path | str, lesson_id: str) -> None:
    """``consider`` on the background thread. Called by the prep queue when a job ends ready; returns at once and
    never raises."""
    try:
        _worker.submit(lambda: consider(db, lessons_dir, lesson_id))
    except Exception as exc:  # noqa: BLE001
        log.warning("exemplar index job not started (%s)", type(exc).__name__)


def recheck_soon(db: LibraryDB, lessons_dir: Path | str) -> None:
    """``recheck_stale`` on the background thread (at start-up). Never raises."""
    try:
        _worker.submit(lambda: recheck_stale(db, lessons_dir))
    except Exception as exc:  # noqa: BLE001
        log.warning("exemplar index job not started (%s)", type(exc).__name__)


def wait_idle(timeout: float | None = None) -> bool:
    return _worker.wait(timeout)


__all__ = ["BANK", "CHAT", "MARKS", "PHOTO", "LibraryExemplars", "Origin", "build_index", "consider", "consider_soon",
           "dependents", "depth_fn", "describe", "forget", "lesson_metas", "linked_lessons", "origin",
           "recheck_soon", "recheck_stale", "reindex", "set_mark", "stats", "uses_of", "wait_idle"]
