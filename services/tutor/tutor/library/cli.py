"""``python -m tutor.library`` — rebuild what is derived, look at what is there (docs/V09-ARCH.md §4.7; WP9-F).

    python -m tutor.library reindex            # meta, rule tags, card tags, keys / MinHash / similar, then the search index
    python -m tutor.library reindex --fts      # only the search index (after the normaliser or the cutting rules changed)
    python -m tutor.library reindex --check    # report inconsistencies, change nothing (exit 1 when there are some)
    python -m tutor.library stats              # counts of papers, questions, lessons, tags, similar, queue, spend

``--data-dir`` points at another data directory (default: the tutor's, ``LT_DATA_DIR`` or ``./data``). Every number is
printed as ``name value``; nothing prints a title, a question or a file name. Teacher-made tags (``source = 'user'``,
including removals) and everything not derived are never touched.

``reindex`` may run while tutor is up: it writes in chunks of ``CHUNK`` questions, each in one transaction, and meets
the writer through SQLite's lock and ``busy_timeout``. The search index swap is one transaction (WP9-E's ``reindex``).
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from . import cards, dedup, meta, tags
from .db import DB_NAME, LibraryDB

CHUNK = 200


def _search():
    try:
        from . import search
    except ImportError:  # WP9-E not merged: the rest of reindex still works
        return None
    return search if hasattr(search, "reindex") else None


def _lessons_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "lessons"


def reindex_derived(db: LibraryDB, lessons_dir: Path | None, *, progress: Callable[[int, int], None] | None = None) -> dict[str, int]:
    """Metadata, rule tags, card tags, keys, MinHash and similar rows of every question. Returns counts."""
    with db.connect() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM questions ORDER BY id")]
    carded = 0
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        with db.connect() as conn:
            meta.apply(conn, chunk)
            tags.apply(conn, chunk)
            carded += cards.apply(conn, chunk, lessons_dir)
            dedup.apply(conn, chunk)
        if progress:
            progress(min(i + CHUNK, len(ids)), len(ids))
    with db.connect() as conn:
        near = conn.execute("SELECT COUNT(*) FROM similar WHERE kind = 'near'").fetchone()[0] // 2
        same = conn.execute("SELECT COUNT(*) FROM similar WHERE kind = 'same'").fetchone()[0] // 2
        tagged = conn.execute("SELECT COUNT(DISTINCT question_id) FROM tags WHERE weight > 0").fetchone()[0]
    return {"questions": len(ids), "tagged": tagged, "card_tagged": carded, "same_pairs": same, "near_pairs": near}


def reindex_fts(db: LibraryDB) -> int | None:
    """Rebuild the search index with WP9-E's ``search.reindex``; None when it is not there."""
    search = _search()
    if search is None:
        return None
    with db.connect() as conn:
        return int(search.reindex(conn))


def check(db: LibraryDB, lessons_dir: Path | None) -> dict[str, int]:
    """Inconsistencies, by name (0 = fine): index rows without a question, questions without an index row (the search
    index may simply not have been built), lessons linked but missing on disk, questions with text but no key / MinHash,
    questions of a paper that no longer exists."""
    out: dict[str, int] = {}
    with db.connect() as conn:
        search = _search()
        if search is not None and hasattr(search, "fts_check"):
            fc = search.fts_check(conn)
            out["qfts_stray"], out["qfts_missing"] = fc["stray"], fc["missing"]
        else:
            out["qfts_stray"] = _stray_qfts(conn)
            out["qfts_missing"] = 0
        out["no_key"] = conn.execute("SELECT COUNT(*) FROM questions WHERE trim(text) <> '' AND qkey IS NULL").fetchone()[0]
        out["no_minhash"] = conn.execute("SELECT COUNT(*) FROM questions WHERE length(trim(text)) > 0 AND mh IS NULL"
                                         ).fetchone()[0]
        out["orphan_questions"] = conn.execute("SELECT COUNT(*) FROM questions q WHERE NOT EXISTS "
                                               "(SELECT 1 FROM papers p WHERE p.id = q.paper_id)").fetchone()[0]
        out["asymmetric_similar"] = conn.execute(
            "SELECT COUNT(*) FROM similar a WHERE NOT EXISTS (SELECT 1 FROM similar b WHERE b.question_id = a.other_id"
            " AND b.other_id = a.question_id AND b.kind = a.kind)").fetchone()[0]
        missing = 0
        if lessons_dir is not None and Path(lessons_dir).is_dir():
            for r in conn.execute("SELECT DISTINCT lesson_id FROM questions WHERE lesson_id IS NOT NULL"):
                if not (Path(lessons_dir) / r[0]).is_dir():
                    missing += 1
        out["missing_lessons"] = missing
    return out


def _stray_qfts(conn: sqlite3.Connection) -> int:
    try:
        return conn.execute("SELECT COUNT(*) FROM qfts WHERE rowid NOT IN (SELECT id FROM questions)").fetchone()[0]
    except sqlite3.Error:
        return 0


def stats(db: LibraryDB) -> dict[str, int | float]:
    """Plain numbers only."""
    out: dict[str, int | float] = {}
    with db.connect() as conn:
        one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
        out["papers"] = one("SELECT COUNT(*) FROM papers")
        out["questions"] = one("SELECT COUNT(*) FROM questions")
        out["questions_with_figure"] = one("SELECT COUNT(*) FROM questions WHERE has_figure = 1")
        out["lessons"] = one("SELECT COUNT(DISTINCT lesson_id) FROM questions WHERE lesson_id IS NOT NULL")
        for r in conn.execute("SELECT prep, COUNT(*) FROM questions GROUP BY prep ORDER BY prep"):
            out[f"prep_{r[0]}"] = r[1]
        for r in conn.execute("SELECT source, COUNT(*) FROM tags WHERE weight > 0 GROUP BY source ORDER BY source"):
            out[f"tags_{r[0]}"] = r[1]
        out["tags_removed"] = one("SELECT COUNT(*) FROM tags WHERE source = 'user' AND weight = 0")
        out["tagged_questions"] = one("SELECT COUNT(DISTINCT question_id) FROM tags WHERE weight > 0")
        out["same_pairs"] = one("SELECT COUNT(*) FROM similar WHERE kind = 'same'") // 2
        out["near_pairs"] = one("SELECT COUNT(*) FROM similar WHERE kind = 'near'") // 2
        out["qband_rows"] = one("SELECT COUNT(*) FROM qband")
        for r in conn.execute("SELECT state, COUNT(*) FROM prep_jobs GROUP BY state ORDER BY state"):
            out[f"queue_{r[0]}"] = r[1]
        today = time.strftime("%Y-%m-%d")
        for r in conn.execute("SELECT unit, SUM(amount) FROM spend WHERE day = ? GROUP BY unit ORDER BY unit", (today,)):
            out[f"spend_today_{r[0]}"] = round(r[1], 4)
    return out


def _print(values: dict) -> None:
    for k, v in values.items():
        print(f"{k} {v}")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tutor.library", description="question library maintenance")
    ap.add_argument("--data-dir", help="data directory (default: the tutor's)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ri = sub.add_parser("reindex", help="rebuild derived data")
    ri.add_argument("--fts", action="store_true", help="only the search index")
    ri.add_argument("--check", action="store_true", help="report inconsistencies, change nothing")
    sub.add_parser("stats", help="counts")
    args = ap.parse_args(argv)

    if args.data_dir:
        data_dir = Path(args.data_dir).resolve()
    else:
        from ..prep.config import load_settings
        data_dir = load_settings().data_dir
    db = LibraryDB(data_dir / DB_NAME)
    lessons = _lessons_dir(data_dir)

    if args.cmd == "stats":
        _print(stats(db))
        return 0
    if args.check:
        report = check(db, lessons)
        _print(report)
        return 1 if any(report.values()) else 0
    if args.fts:
        n = reindex_fts(db)
        if n is None:
            print("search index: not available (tutor.library.search is missing)", file=sys.stderr)
            return 2
        print(f"fts_rows {n}")
        return 0
    started = time.time()
    _print(reindex_derived(db, lessons))
    n = reindex_fts(db)
    print(f"fts_rows {n if n is not None else 'skipped'}")
    print(f"seconds {time.time() - started:.1f}")
    return 0
