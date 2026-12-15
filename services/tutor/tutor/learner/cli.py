"""``python -m tutor.learner`` — rebuild the topic stats, look at them (docs/V10-ARCH.md §4.2; WP10-B).

    python -m tutor.learner rebuild                 # every learner's topic stats and rule entries, from the evidence
    python -m tutor.learner rebuild --learner ID    # one learner
    python -m tutor.learner stats [--learner ID]    # counts per learner: evidence, topics, graded, states, entries

``--data-dir`` points at another data directory (default: the tutor's, ``LT_DATA_DIR`` or ``./data``). Output is
``name value`` lines with ids and numbers only: no topic names, no words, no entry text. ``rebuild`` may run while
tutor is up (one transaction per learner, SQLite's lock and busy timeout).
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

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


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tutor.learner", description="learner stats maintenance")
    ap.add_argument("--data-dir", help="data directory (default: the tutor's)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rb = sub.add_parser("rebuild", help="recompute topic stats and rule entries from the evidence")
    rb.add_argument("--learner", help="only this learner id")
    st = sub.add_parser("stats", help="counts per learner")
    st.add_argument("--learner", help="only this learner id")
    args = ap.parse_args(argv)

    if args.data_dir:
        data_dir = Path(args.data_dir).resolve()
    else:
        from ..prep.config import load_settings
        data_dir = load_settings().data_dir
    db = LearnerDB(data_dir / DB_NAME)
    if args.cmd == "rebuild":
        for k, v in rebuild(db, args.learner).items():
            print(f"{k} {v}")
        return 0
    for lid, c in counts(db, args.learner):
        print(f"learner {lid}")
        for k, v in c.items():
            print(f"  {k} {v}")
    return 0
