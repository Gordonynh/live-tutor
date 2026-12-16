"""``python -m tutor.library`` — rebuild what is derived, look at what is there (docs/V09-ARCH.md §4.7; WP9-F).

    python -m tutor.library reindex            # meta, rule tags, card tags, keys / MinHash / similar, then the search index
    python -m tutor.library reindex --fts      # only the search index (after the normaliser or the cutting rules changed)
    python -m tutor.library reindex --check    # report inconsistencies, change nothing (exit 1 when there are some)
    python -m tutor.library stats              # counts of papers, questions, lessons, tags, similar, queue, spend
    python -m tutor.library export-truth <pid> [-o FILE] [--force]   # a proofread split as split_score.py ground truth
    python -m tutor.library exemplars reindex [--check]              # rebuild the exemplar index (docs/V12-ARCH.md §9)
    python -m tutor.library exemplars pin|ban|unmark <lesson id>    # the teacher's marks (reindex never touches them)
    python -m tutor.library exemplars dependents <lesson id> [--forget --yes]   # lessons that used it as an exemplar
    python -m tutor.library exemplars stats                          # rows by state / reason, marks, how picks spread

``--data-dir`` points at another data directory (default: the tutor's, ``LT_DATA_DIR`` or ``./data``). Every number is
printed as ``name value``; nothing prints a title, a question or a file name. Teacher-made tags (``source = 'user'``,
including removals) and everything not derived are never touched.

``reindex`` may run while tutor is up: it writes in chunks of ``CHUNK`` questions, each in one transaction, and meets
the writer through SQLite's lock and ``busy_timeout``. The search index swap is one transaction (WP9-E's ``reindex``).

``export-truth`` (WP9-K, docs/V09-ARCH.md §4.7, §10.5) writes the paper's current split revision, once a person has
proofread it (the revision is the user's, or every page was confirmed), as ``lt-paper-truth@1`` (the format of
``fixtures/papers/README.md``: ``pages[].lines`` with id / text / rect / quad / column / kind / role / owner from
``data/papers/<pid>/layout/<n>.json``, ``pages[].figures``, and ``plan``) so ``fixtures/tools/split_score.py`` scores
later splits of a real paper against it. Default output ``fixtures/papers/real/<pid>.truth.json``; that folder gets a
``.gitignore`` of ``*``: the file holds the paper's text and never enters the repository. It prints the path and
counts only.
"""

from __future__ import annotations

import argparse
import json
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


TRUTH_FORMAT = "lt-paper-truth@1"


class NotProofread(Exception):
    """The paper's split has not been proofread (or the paper cannot be exported): ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _rect(quad: Sequence[float]) -> list[float]:
    xs, ys = quad[0::2], quad[1::2]
    return [round(min(xs), 5), round(min(ys), 5), round(max(xs), 5), round(max(ys), 5)]


def truth_of(db: LibraryDB, data_dir: Path, pid: str, *, force: bool = False) -> dict:
    """The ground truth of paper ``pid`` (see the module doc). Raises ``NotProofread`` (``no_paper``, ``no_split``,
    ``not_proofread``, ``no_pages`` for pasted text, ``no_layout``)."""
    from contracts.library import PageLayout

    from .store import LibraryStore

    store = LibraryStore(db)
    paper = store.paper_row(pid)
    if paper is None:
        raise NotProofread("no_paper")
    plan = store.split(pid)
    if plan is None:
        raise NotProofread("no_split")
    proofread = plan.author == "user" or (plan.pages and all(p.confidence >= 1.0 for p in plan.pages))
    if not proofread and not force:
        raise NotProofread("not_proofread")
    if not plan.pages:
        raise NotProofread("no_pages")
    layouts: dict[int, PageLayout] = {}
    for p in plan.pages:
        path = Path(data_dir) / "papers" / pid / "layout" / f"{p.n}.json"
        try:
            layouts[p.n] = PageLayout.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise NotProofread("no_layout") from None

    owner: dict[str, str] = {}
    roles: dict[str, str] = {}
    fig_owner: dict[str, str] = {}
    for q in plan.questions:
        answers = set(q.answer_lines)
        for reg in q.regions:
            for lid in reg.lines:
                owner[lid] = q.key
                if lid in answers:
                    roles[lid] = "answer"
        for lid in q.answer_lines:
            owner.setdefault(lid, q.key)
            roles[lid] = "answer"
        for f in q.figures:
            fig_owner.setdefault(f, q.key)
    key_owners: dict[str, list[str]] = {}
    for q in plan.questions:
        if q.answer is not None and q.answer.source == "key_section":
            for lid in q.answer.lines:
                key_owners.setdefault(lid, []).append(q.key)
    zone = {lid for reg in plan.answer_zone for lid in reg.lines} | set(key_owners)
    ignored = set(plan.ignored)

    pages = []
    for n in sorted(layouts):
        lay = layouts[n]
        lines = []
        for ln in lay.lines:
            rect = _rect(ln.quad)
            item: dict = {"id": ln.id, "text": ln.text, "rect": rect, "quad": [round(v, 5) for v in ln.quad],
                          "column": ln.column, "kind": ln.kind}
            if ln.id in zone and ln.id not in owner:
                item["role"] = "key_head" if ln.kind == "answer_head" else "key"
                owners = key_owners.get(ln.id, [])
                item["owner"] = owners[0] if owners else None
                if len(owners) > 1:
                    item["owners"] = owners
            elif ln.id in owner:
                item["role"] = roles.get(ln.id) or {"part": "part", "option": "option"}.get(ln.kind, "stem")
                item["owner"] = owner[ln.id]
            else:
                item["role"] = {"title": "title", "section": "section"}.get(ln.kind) or (
                    ("header" if rect[1] < 0.5 else "footer") if ln.kind == "noise" else "notice")
                item["owner"] = None
            if ln.id in ignored and item["role"] in ("stem", "part", "option"):
                item["role"], item["owner"] = "notice", None
            lines.append(item)
        figures = [{"id": f.id, "rect": list(f.rect), "box": list(f.rect), "column": f.column,
                    "owner": fig_owner.get(f.id), "kind": "figure"} for f in lay.figures]
        pages.append({"n": n, "w": lay.w, "h": lay.h, "columns": [list(c) for c in lay.columns], "lines": lines,
                      "figures": figures, "redact": []})
    text_layer = all(layouts[n].source == "pdf_text" for n in layouts)
    truth_plan = plan.model_copy(update={
        "author": "user", "pages": [p.model_copy(update={"confidence": 1.0, "flags": []}) for p in plan.pages]})
    return {
        "format": TRUTH_FORMAT, "name": pid, "variant": "pdf" if text_layer else "scan", "acceptance": False,
        "covers": ["real"], "text_layer": text_layer, "scan": None, "files": {},
        "paper": {"title": paper.get("title"), "subject": paper.get("subject"), "pages": len(pages),
                  "columns": max((len(p["columns"]) for p in pages), default=1)},
        "names": [],  # header names were dropped at import: there is nothing left to look for
        "pages": pages,
        "plan": json.loads(truth_plan.model_dump_json()),
        "replay": [],
        "proofread": bool(proofread), "rev": plan.rev,
    }


def export_truth(db: LibraryDB, data_dir: Path, pid: str, out: Path | None = None, *, force: bool = False) -> Path:
    """Write ``truth_of`` to ``out`` (default ``fixtures/papers/real/<pid>.truth.json`` with a ``*`` ``.gitignore``
    beside it)."""
    truth = truth_of(db, data_dir, pid, force=force)
    if out is None:
        from ..prep.config import repo_root

        folder = repo_root() / "fixtures" / "papers" / "real"
        folder.mkdir(parents=True, exist_ok=True)
        ignore = folder / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
        out = folder / f"{pid}.truth.json"
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    return out


def _print(values: dict) -> None:
    for k, v in values.items():
        print(f"{k} {v}")


def _exemplars(args: argparse.Namespace, db: LibraryDB, lessons: Path) -> int:
    """``exemplars`` subcommands (WP12-3). Prints ``name value`` lines and lesson ids only."""
    from . import exemplars

    if args.ex_cmd == "reindex":
        started = time.time()
        report = exemplars.reindex(db, lessons, check=args.ex_check)
        _print(report)
        print(f"seconds {time.time() - started:.1f}")
        return 1 if args.ex_check and (report["added"] or report["removed"] or report["changed"]) else 0
    if args.ex_cmd in ("pin", "ban", "unmark"):
        try:
            row = exemplars.set_mark(db, lessons, args.lesson, None if args.ex_cmd == "unmark" else args.ex_cmd)
        except ValueError as e:
            print(f"exemplars: {e}", file=sys.stderr)
            return 2
        _print({"lesson": args.lesson, "mark": "none" if args.ex_cmd == "unmark" else args.ex_cmd,
                "state": row.state if row is not None else "not_indexed", "why": (row.why if row else None) or "-"})
        return 0
    if args.ex_cmd == "dependents":
        ids = exemplars.dependents(lessons, args.lesson)
        for lid in ids:
            print(f"dependent {lid}")
        print(f"dependents {len(ids)}")
        if args.forget:
            if not args.yes:
                print("forget: nothing deleted; add --yes to delete their cache.json", file=sys.stderr)
                return 2
            print(f"forgotten {exemplars.forget(lessons, ids)}")
        return 0
    _print(exemplars.stats(db, lessons))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tutor.library", description="question library maintenance")
    ap.add_argument("--data-dir", help="data directory (default: the tutor's)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ri = sub.add_parser("reindex", help="rebuild derived data")
    ri.add_argument("--fts", action="store_true", help="only the search index")
    ri.add_argument("--check", action="store_true", help="report inconsistencies, change nothing")
    sub.add_parser("stats", help="counts")
    ex = sub.add_parser("export-truth", help="a proofread split as ground truth for split_score.py")
    ex.add_argument("paper", help="paper id (pp…)")
    ex.add_argument("-o", "--out", help="output file (default fixtures/papers/real/<pid>.truth.json)")
    ex.add_argument("--force", action="store_true", help="export although the split was not proofread")
    exm = sub.add_parser("exemplars", help="the exemplar index (docs/V12-ARCH.md §9)")
    exs = exm.add_subparsers(dest="ex_cmd", required=True)
    exr = exs.add_parser("reindex", help="rebuild the exemplars table (marks are kept)")
    exr.add_argument("--check", dest="ex_check", action="store_true", help="count the differences, change nothing")
    for name, text in (("pin", "prefer this lesson as an exemplar (depth 0)"), ("ban", "never use it as an exemplar"),
                       ("unmark", "remove a pin or ban")):
        exs.add_parser(name, help=text).add_argument("lesson", help="lesson id (l…)")
    exd = exs.add_parser("dependents", help="lessons whose meta.json picks name this lesson")
    exd.add_argument("lesson", help="lesson id (l…)")
    exd.add_argument("--forget", action="store_true", help="delete their cache.json: they are prepared again on open")
    exd.add_argument("--yes", action="store_true", help="confirm --forget")
    exs.add_parser("stats", help="counts")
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
    if args.cmd == "exemplars":
        return _exemplars(args, db, lessons)
    if args.cmd == "export-truth":
        try:
            path = export_truth(db, data_dir, args.paper, Path(args.out) if args.out else None, force=args.force)
        except NotProofread as e:
            hint = " (proofread it in the library, or pass --force)" if e.reason == "not_proofread" else ""
            print(f"export-truth: {e.reason}{hint}", file=sys.stderr)
            return 2
        truth = json.loads(path.read_text(encoding="utf-8"))
        print(f"written {path}")
        _print({"pages": len(truth["pages"]), "questions": len(truth["plan"]["questions"]), "rev": truth["rev"]})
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
