"""``python -m tutor.learner`` — rebuild the topic stats, look at them (docs/V10-ARCH.md §4.2; WP10-B).

    python -m tutor.learner rebuild                 # every learner's topic stats and rule entries, from the evidence
    python -m tutor.learner rebuild --learner ID    # one learner
    python -m tutor.learner stats [--learner ID]    # counts per learner: evidence, topics, graded, states, entries
    python -m tutor.learner reindex [--learner ID]  # §3.4: relabel the evidence with the library's current topic tags
                                                    # (after questions were re-tagged), then rebuild the stats
    python -m tutor.learner consolidate [--learner ID] [--estimate]
                                                    # v1.0 §6: one model consolidation of the memory entries (the
                                                    # ``task`` model of data/settings; billed), or only its estimate

``--data-dir`` points at another data directory (default: the tutor's, ``LT_DATA_DIR`` or ``./data``). Output is
``name value`` lines with ids and numbers only: no topic names, no words, no entry text. ``rebuild`` may run while
tutor is up (one transaction per learner, SQLite's lock and busy timeout); so may ``reindex`` (``reindex.py``: rows
whose question left the library keep their topics; a second run changes nothing). ``consolidate`` prints the
estimate or the run's status, reason code and counts; it does not check for a live lesson in a running tutor (no sink here), and the
tutor's own runs (``/consolidate``) are not seen, so do not run both at once.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import stats
from .db import DB_NAME, LearnerDB


def _learners(db: LearnerDB, lid: str | None) -> list[str]:
    with db.connect() as conn:
        rows = [r[0] for r in conn.execute("SELECT id FROM learners ORDER BY created_at, id")]
    if lid is None:
        return rows
    if lid not in rows:
        raise SystemExit(f"no learner {lid}")
    return [lid]


def rebuild(db: LearnerDB, lid: str | None = None) -> dict[str, float]:
    t0 = time.perf_counter()
    rows = 0
    learners = _learners(db, lid)
    for one in learners:
        with db.connect() as conn:
            rows += stats.rebuild(conn, one)
    return {"learners": len(learners), "topics": rows, "seconds": round(time.perf_counter() - t0, 3)}


def counts(db: LearnerDB, lid: str | None = None) -> list[tuple[str, dict[str, int]]]:
    out = []
    for one in _learners(db, lid):
        with db.connect() as conn:
            states = Counter(s.state for s in stats.topic_stats(conn, one))
            ev = conn.execute("SELECT COUNT(*), SUM(kind IN ('check', 'self') AND quality IS NOT NULL) FROM evidence "
                              "WHERE learner_id = ?", (one,)).fetchone()
            entries = conn.execute("SELECT COUNT(*) FROM entries WHERE learner_id = ? AND status = 'active'",
                                   (one,)).fetchone()[0]
        out.append((one, {"evidence": ev[0] or 0, "graded": ev[1] or 0, "topics": sum(states.values()),
                          **{f"state_{k}": states.get(k, 0) for k in stats.STATE_ORDER}, "entries": entries}))
    return out


def consolidate(cons: Any, lid: str, *, estimate_only: bool = False) -> dict[str, Any]:
    """Estimate, then (unless ``estimate_only`` or not allowed) run one consolidation for ``lid`` and wait for it."""
    est = cons.estimate(lid)
    out: dict[str, Any] = {"new_evidence": est.new_evidence, "allowed": est.allowed, "reason": est.reason,
                           "cost": f"{est.cost.amount} {est.cost.unit}" if est.cost is not None else None}
    if estimate_only or not est.allowed:
        return out
    run = asyncio.run(cons.run(lid))
    out.update(status=run.status, reason=run.reason, ops=len(run.ops or []), run=run.id)
    return out


def _consolidator(db: LearnerDB, data_dir: Path) -> Any:
    from types import SimpleNamespace

    from ..library.db import DB_NAME as LIBRARY_DB, LibraryDB
    from ..prep.config import load_settings
    from ..providers import ProviderHub
    from .api_memory import consolidator

    settings = load_settings(data_dir=data_dir)
    lib = data_dir / LIBRARY_DB
    library = SimpleNamespace(db=LibraryDB(lib)) if lib.is_file() else None
    return consolidator(SimpleNamespace(db=db, hub=ProviderHub.from_settings(settings), settings=settings,
                                        library=library, service=None, sink=None))


def main(argv: Sequence[str] | None = None, *, build: Callable[[LearnerDB, Path], Any] | None = None) -> int:
    """``build``: the ``Consolidator`` for ``consolidate`` (tests pass one on a scripted model)."""
    ap = argparse.ArgumentParser(prog="python -m tutor.learner", description="learner stats maintenance")
    ap.add_argument("--data-dir", help="data directory (default: the tutor's)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rb = sub.add_parser("rebuild", help="recompute topic stats and rule entries from the evidence")
    rb.add_argument("--learner", help="only this learner id")
    st = sub.add_parser("stats", help="counts per learner")
    st.add_argument("--learner", help="only this learner id")
    ri = sub.add_parser("reindex", help="relabel evidence with the library's current topic tags, then rebuild")
    ri.add_argument("--learner", help="only this learner id")
    co = sub.add_parser("consolidate", help="one model consolidation of the memory entries (billed)")
    co.add_argument("--learner", help="this learner id (default: every learner)")
    co.add_argument("--estimate", action="store_true", help="only print what it would cost")
    args = ap.parse_args(argv)

    if args.data_dir:
        data_dir = Path(args.data_dir).resolve()
    else:
        from ..prep.config import load_settings
        data_dir = load_settings().data_dir
    db = LearnerDB(data_dir / DB_NAME)
    if args.cmd == "consolidate":
        cons = (build or _consolidator)(db, data_dir)
        for lid in _learners(db, args.learner):
            print(f"learner {lid}")
            for k, v in consolidate(cons, lid, estimate_only=args.estimate).items():
                print(f"  {k} {v}")
        return 0
    if args.cmd == "reindex":
        from ..library.db import DB_NAME as LIBRARY_DB, LibraryDB
        from .reindex import reindex

        lib = data_dir / LIBRARY_DB
        if not lib.is_file():
            print("library none")
        for k, v in reindex(db, LibraryDB(lib) if lib.is_file() else None, _learners(db, args.learner)).items():
            print(f"{k} {v}")
        return 0
    if args.cmd == "rebuild":
        for k, v in rebuild(db, args.learner).items():
            print(f"{k} {v}")
        return 0
    for lid, c in counts(db, args.learner):
        print(f"learner {lid}")
        for k, v in c.items():
            print(f"  {k} {v}")
    return 0
