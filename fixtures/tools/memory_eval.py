"""Replay evaluation of the learner memory (docs/V10-ARCH.md §10.2; WP10-F): does the memory work?

Synthetic learners (``learner_sim.py``) leave evidence in the product's format; this script writes it into a real
``learner.db`` through the product's evidence writer (WP10-A), lets the product's statistics (WP10-B) update the
topic stats, and compares the verdicts with the hidden truth. No model is called; every number is reproducible from
the seed.

    scripts/py python fixtures/tools/memory_eval.py                 # all of M1–M5, 50 learners × 60 lessons, seed 7
    scripts/py python fixtures/tools/memory_eval.py --only M1,M2 --learners 10 --json

Metrics and thresholds (§10.2):

M1  at lesson 30, the topics judged weak (``weak`` or ``maybe_weak``) against the topics whose true θ < 0.5, over
    the topics the learner has studied by then, pooled over learners (restated, §10.2):
    recall ≥ max(0.8 × ``ceiling.recall_reachable``, 0.5); precision on the **evidenced** topics (≥ 3 graded rows,
    where the page stops saying 「还说不准」) ≥ max(0.8 × the ceiling's precision at the product's recall there,
    1.5 × the share of truly weak topics among them). Precision and recall over all studied topics are reported.
M2  Spearman correlation of mastery and θ over the (learner, topic) pairs with ≥ 3 graded evidence at lesson 60:
    ≥ max(0.9 × ``M2.ceiling``, 0.4) (restated; ``M2.ceiling``: the newest-five mean quality on the same pairs).
M3  lessons needed until every topic studied in a shared 20-lesson warm-up has θ ≥ 0.8: the product's recommender
    (top 1, falling back to random when it has nothing) against random questions; the recommender needs ≥ 25 % fewer.
    Two baselines are reported: random within the learner's course (the headline: the stricter one) and random over
    the whole same-subject bank (§10.2 literally). A learner still short after ``M3_CAP`` lessons counts as the cap.
    ``oracle`` (a diagnostic) picks a question on the target topic of lowest true θ: what a perfect memory could do.
M4  M1's recall for the ``asks_only`` population (no check ever, no self rating): ≥ 0.5.
M5  delete a random 10 % of the evidence through the product's delete path, rebuild; the topic stats must equal,
    field by field, those of a database that never had that evidence.

``M1.ceiling`` reads the traces only: the best precision any cut on the mean graded quality could reach on the same
evidence, against the original §10.2 bar (``ORIGINAL``). ``M1.evidenced.ceiling`` and ``M2.ceiling`` are the same
idea on M1's evidenced topics and M2's pairs; the restated M1 and M2 are measured against them.

``--live`` (§10.3, model-judged quality) is manual and billable and is not part of this package.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

HERE = Path(__file__).resolve().parent
THRESHOLDS = {
    # §10.2 as restated after WP10-F's baseline: M1 and M2 are read against what the evidence itself allows (the
    # trace-only ceilings), with absolute floors that hold whatever the ceiling is
    "M1_recall_of_ceiling": 0.8,  # recall >= 0.8 × the share of truly weak topics with >= 2 graded rows ...
    "M1_recall_floor": 0.5,  # ... and >= 0.5
    "M1_precision_of_ceiling": 0.8,  # evidenced topics: precision >= 0.8 × the ceiling's precision at the same recall
    "M1_precision_lift": 1.5,  # ... and >= 1.5 × the share of truly weak topics among them (better than chance)
    "M2_of_ceiling": 0.9,  # Spearman >= 0.9 × the ceiling's Spearman on the same pairs ...
    "M2_floor": 0.4,  # ... and >= 0.4
    "M3": 0.25,
    "M4_recall": 0.5,
}
ORIGINAL = {"M1_precision": 0.85, "M1_recall": 0.7, "M2": 0.6}
"""§10.2 before the restatement; the diagnostics still report against it."""
WEAK_STATES = ("weak", "maybe_weak")
WARMUP = 20
EVIDENCED = 3  # graded rows from which the page stops saying 「还说不准」 (stats.UNSURE_BELOW): M1 precision is read there
M3_CAP = 200  # lessons after the warm-up before a learner counts as "not there" (counted as the cap)


def _sim():
    name = "_lt_learner_sim"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / "learner_sim.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


SIM = _sim()


# ---------------------------------------------------------------- pure metrics


def precision_recall(pred: set, truth: set) -> tuple[float | None, float | None]:
    """``None`` when undefined (nothing predicted / nothing true)."""
    hit = len(pred & truth)
    return (hit / len(pred) if pred else None), (hit / len(truth) if truth else None)


def ranks(xs: Sequence[float]) -> list[float]:
    """1-based ranks, ties get the mean rank."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[order[k]] = r
        i = j + 1
    return out


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    return pearson(ranks(xs), ranks(ys))


def _r(x: float | None, d: int = 3) -> float | None:
    return None if x is None else round(x, d)


# ---------------------------------------------------------------- the synthetic library


def build_library(path: Path, bank: Any) -> None:
    """``library.db`` with the bank: one paper per 20 questions, the tags (source ``card``), difficulty, ready lessons
    and the similar pairs (both directions), written with the library's own migrations."""
    from tutor.library.db import LibraryDB

    db = LibraryDB(path)
    db.ensure()
    now = SIM.EPOCH - 30 * SIM.DAY
    with db.connect() as conn:
        for pid in sorted({q.paper_id for q in bank.questions}):
            conn.execute("INSERT INTO papers (id, title, source, subject, status, split_rev, created_at, updated_at) "
                         "VALUES (?, ?, 'text', 'math', 'ready', 1, ?, ?)", (pid, f"合成卷 {pid[-4:]}", now, now))
        for i, q in enumerate(bank.questions):
            conn.execute("INSERT INTO questions (id, paper_id, ord, label, qtype, text, lesson_id, prep, difficulty_est, "
                         "split_rev, created_at, updated_at) VALUES (?, ?, ?, ?, 'answer', ?, ?, ?, ?, 1, ?, ?)",
                         (q.id, q.paper_id, i % 20 + 1, str(i % 20 + 1), f"合成题 {q.id}", q.lesson_id,
                          "ready" if q.lesson_id else "none", q.difficulty, now, now))
            for t, w in q.tags:
                conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'card', ?)",
                             (q.id, t, w))
        for q in bank.questions:
            for kind, others in (("near", q.near), ("same", q.same)):
                for o in others:
                    for a, b in ((q.id, o), (o, q.id)):
                        conn.execute("INSERT OR IGNORE INTO similar (question_id, other_id, kind, score, diff) "
                                     "VALUES (?, ?, ?, ?, '[]')", (a, b, kind, 1.0 if kind == "same" else 0.8))


# ---------------------------------------------------------------- the product (WP10-A writer, WP10-B statistics)


class Product:
    """The product code path. Every call into ``tutor.learner`` goes through here, so the replay never has its own
    statistics: evidence is written by WP10-A's writer, stats come from WP10-B's incremental update and rebuild, the
    verdicts and recommendations from WP10-B's judgment and recommender."""

    def __init__(self, folder: Path, bank: Any) -> None:
        from tutor.learner.db import LearnerDB

        self.folder = folder
        self.bank = bank
        self.db = LearnerDB(folder / "learner.db")
        self.db.ensure()
        self.library_path = folder / "library.db"
        if not self.library_path.exists():
            build_library(self.library_path, bank)
        self._wire()

    def _wire(self) -> None:
        from pydantic import TypeAdapter

        import contracts
        from tutor.learner import stats
        from tutor.learner.learners import LearnerService
        from tutor.library.db import LibraryDB
        from tutor.library.store import LibraryStore

        self.clock = SIM.EPOCH
        self.hook_error: Exception | None = None
        self.stats = stats
        self.adapter = TypeAdapter(contracts.Evidence)
        self.service = LearnerService(self.db)
        self.service.on_change.append(self._changed)
        self.library = LibraryStore(LibraryDB(self.library_path))

    def _changed(self, change: Any) -> None:
        """What the app's stats hook does on ``EvidenceChange`` (§4.2: incremental update after a write, recompute
        after a delete), at the simulated time instead of the wall clock. ``LearnerService`` swallows hook errors
        (evidence stands without stats); the replay must not, so the error is kept and raised by ``write``."""
        try:
            with self.db.connect() as conn:
                if change.added:
                    self.stats.on_written(conn, change.learner_id, change.added, now=self.clock)
                if change.deleted:
                    self.stats.after_delete(conn, change.learner_id, change.topics, now=self.clock)
        except Exception as e:
            self.hook_error = e
            raise

    def _raise_hook_error(self) -> None:
        e, self.hook_error = self.hook_error, None
        if e is not None:
            raise RuntimeError(f"the stats hook failed: {type(e).__name__}: {e}") from e

    # --- learners and evidence

    def add_learner(self, lid: str) -> None:
        from tutor.learner.db import insert_learner

        with self.db.connect() as conn:
            if conn.execute("SELECT 1 FROM learners WHERE id = ?", (lid,)).fetchone() is None:
                insert_learner(conn, lid, lid=lid, now=SIM.EPOCH)

    def write(self, rows: Iterable[dict[str, Any]], now: float) -> None:
        """Through ``LearnerService.write`` (WP10-A): validated contract objects, one transaction, hooks after."""
        self.clock = now
        self.service.write([self.adapter.validate_python(r) for r in rows])
        self._raise_hook_error()

    def delete(self, lid: str, ids: Sequence[str], now: float) -> None:
        """One ``DELETE …/evidence/{eid}`` per id (``LearnerService.delete_evidence``)."""
        self.clock = now
        for eid in ids:
            self.service.delete_evidence(lid, eid)
            self._raise_hook_error()

    def rebuild(self, lid: str, now: float) -> None:
        with self.db.connect() as conn:
            self.stats.rebuild(conn, lid, now=now)

    def stats_at(self, lid: str, now: float) -> list[Any]:
        """``GET …/topics`` as of ``now``: ``TopicStat`` with ``state``."""
        with self.db.connect() as conn:
            return self.stats.topic_stats(conn, lid, now=now)

    def records(self, lid: str) -> list[dict[str, Any]]:
        """The ``topic_stats`` rows, every column, sorted by topic."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? ORDER BY topic_id", (lid,)).fetchall()
        return [dict(r) for r in rows]

    def recommend(self, lid: str, now: float, limit: int = 3) -> list[int]:
        """``GET …/recommend`` (WP10-B's ``recommend``) → question ids, best first."""
        from tutor.learner.recommend import recommend

        with self.db.connect() as conn:
            return [r.question.id for r in recommend(conn, self.library, lid, now=now, limit=limit)]


def product_missing() -> str | None:
    """Why the replay cannot run (WP10-A's writer or WP10-B's statistics not importable), else None."""
    try:
        from tutor.learner import learners, recommend, stats  # noqa: F401

        for mod, names in ((stats, ("on_written", "after_delete", "rebuild", "topic_stats")),
                           (recommend, ("recommend",)), (learners, ("LearnerService",))):
            for n in names:
                if not hasattr(mod, n):
                    return f"tutor.learner.{mod.__name__.rsplit('.', 1)[-1]}.{n} is missing (WP10-A / WP10-B)"
    except ImportError as e:
        return f"WP10-A / WP10-B not importable yet: {e}"
    return None


# ---------------------------------------------------------------- M1, M2, M4


def _evidence_upto(trace: Any, n: int) -> list[dict[str, Any]]:
    return [e for l in trace.lessons[:n] for e in l.evidence]


def _now_after(trace: Any, n: int) -> float:
    last = trace.lessons[n - 1].evidence[-1]["ts"]
    return last + 60.0


def judge(product: Product, traces: Sequence[Any], *, at: int = 30, end: int | None = None) -> dict[str, Any]:
    """M1 (or M4) at lesson ``at`` and M2 at lesson ``end`` (default: the last)."""
    pred_all: set = set()
    by_state: dict[str, list[int]] = {}  # state → [judged topics, of which truly θ < 0.5]
    truth_all: set = set()
    per_learner = []
    xs: list[float] = []
    ys: list[float] = []
    ev_keys: set = set()
    ev_pred: set = set()
    ev_truth: set = set()
    m2_keys: list = []
    for tr in traces:
        product.add_learner(tr.learner_id)
        product.write(_evidence_upto(tr, at), _now_after(tr, at))
        stats = product.stats_at(tr.learner_id, _now_after(tr, at))
        theta = tr.lessons[at - 1].theta_after
        studied = {s.topic_id for s in stats if s.studied > 0}
        pred = {s.topic_id for s in stats if s.studied > 0 and s.state in WEAK_STATES}
        truth = {t for t in studied if theta.get(t, 1.0) < 0.5}
        evidenced = {s.topic_id for s in stats if s.studied > 0 and s.graded >= EVIDENCED}
        ev_keys |= {(tr.learner_id, t) for t in evidenced}
        ev_pred |= {(tr.learner_id, t) for t in pred & evidenced}
        ev_truth |= {(tr.learner_id, t) for t in truth & evidenced}
        pred_all |= {(tr.learner_id, t) for t in pred}
        for s in stats:
            if s.studied > 0:
                c = by_state.setdefault(s.state, [0, 0])
                c[0] += 1
                c[1] += s.topic_id in truth
        truth_all |= {(tr.learner_id, t) for t in truth}
        p, r = precision_recall(pred, truth)
        per_learner.append({"learner": tr.learner_id, "studied": len(studied), "weak_true": len(truth),
                            "weak_judged": len(pred), "precision": _r(p), "recall": _r(r)})
        e = end or len(tr.lessons)
        if e > at:
            product.write([ev for l in tr.lessons[at:e] for ev in l.evidence], _now_after(tr, e))
        final = product.stats_at(tr.learner_id, _now_after(tr, e))
        theta_end = tr.lessons[e - 1].theta_after
        for s in final:
            if s.graded >= 3 and s.mastery is not None and s.topic_id in theta_end:
                xs.append(s.mastery)
                ys.append(theta_end[s.topic_id])
                m2_keys.append((tr.learner_id, s.topic_id))
    p, r = precision_recall(pred_all, truth_all)
    ep, er = precision_recall(ev_pred, ev_truth)
    return {"precision": _r(p), "recall": _r(r), "pairs_true": len(truth_all), "pairs_judged": len(pred_all),
            "evidenced": {"topics": len(ev_keys), "pairs_true": len(ev_truth), "pairs_judged": len(ev_pred),
                          "precision": _r(ep), "recall": _r(er),
                          "base_rate": _r(len(ev_truth) / len(ev_keys) if ev_keys else None)},
            "_ev_keys": ev_keys, "_m2_keys": m2_keys,
            "by_state": {k: {"topics": v[0], "theta_below_half": v[1]} for k, v in sorted(by_state.items())},
            "spearman": _r(spearman(xs, ys)), "spearman_n": len(xs), "per_learner": per_learner}


def _newest_quality(tr: Any, n: int) -> tuple[set[str], dict[str, list[float]]]:
    """Studied topics and per-topic graded qualities (weight >= 0.5, the rows the product counts) up to lesson ``n``."""
    studied: set[str] = set()
    qual: dict[str, list[float]] = {}
    for e in _evidence_upto(tr, n):
        if e["kind"] == "study":
            studied |= {t["topic_id"] for t in e["topics"]}
        if e.get("quality") is not None:
            for t in e["topics"]:
                if t["weight"] >= 0.5:
                    qual.setdefault(t["topic_id"], []).append(e["quality"])
    return studied, qual


def ceiling(traces: Sequence[Any], *, at: int = 30, only: set | None = None,
            recall: float | None = None) -> dict[str, Any]:
    """A diagnostic, not a metric: how well **any** cut on the graded evidence could do M1. Per studied topic, the
    mean quality of its newest five graded rows (weight >= 0.5, the rows the product counts); topics with fewer than
    two are never judged. Scanning every cut gives the best precision reachable at recall >= the M1 threshold and the
    best precision at any recall. Computed from the traces alone (no product code), so it says whether a miss of M1
    is in the evidence (the simulator) or in the statistics. ``only``: just these (learner, topic) pairs (M1's
    evidenced topics); ``recall``: also the best precision at recall >= this (``precision_at``)."""
    pts: list[tuple[float | None, bool]] = []
    for tr in traces:
        theta = tr.lessons[at - 1].theta_after
        studied, qual = _newest_quality(tr, at)
        for t in studied:
            if only is not None and (tr.learner_id, t) not in only:
                continue
            xs = qual.get(t, [])[-5:]
            pts.append((sum(xs) / len(xs) if len(xs) >= 2 else None, theta.get(t, 1.0) < 0.5))
    n_true = sum(t for _, t in pts)
    scored = sorted((s, t) for s, t in pts if s is not None)
    best = best_at_recall = at_recall = None
    tp = n = 0
    for i, (s, t) in enumerate(scored):
        tp, n = tp + t, n + 1
        if i + 1 < len(scored) and scored[i + 1][0] == s:
            continue
        p, r = tp / n, (tp / n_true if n_true else 0.0)
        best = p if best is None else max(best, p)
        if r >= ORIGINAL["M1_recall"]:
            best_at_recall = p if best_at_recall is None else max(best_at_recall, p)
        if recall is not None and r >= recall - 1e-9:
            at_recall = p if at_recall is None else max(at_recall, p)
    out = {"best_precision": _r(best), "best_precision_at_recall": _r(best_at_recall),
           "recall_reachable": _r(tp / n_true if n_true else None)}
    if recall is not None:
        out["precision_at"] = {"recall": _r(recall), "precision": _r(at_recall)}
    return out


def ceiling_m2(traces: Sequence[Any], keys: Sequence[tuple[str, str]], *, end: int | None = None) -> float | None:
    """M2's trace-only ceiling: Spearman of the mean of the newest five graded qualities (as ``ceiling``) and θ over
    the same (learner, topic) pairs the product's M2 uses."""
    by_lid = {tr.learner_id: tr for tr in traces}
    cache: dict[str, tuple[dict[str, list[float]], dict[str, float]]] = {}
    xs, ys = [], []
    for lid, t in keys:
        if lid not in cache:
            tr = by_lid[lid]
            e = end or len(tr.lessons)
            cache[lid] = (_newest_quality(tr, e)[1], tr.lessons[e - 1].theta_after)
        qual, theta = cache[lid]
        q = qual.get(t, [])[-5:]
        if q:
            xs.append(sum(q) / len(q))
            ys.append(theta[t])
    return spearman(xs, ys)


# ---------------------------------------------------------------- M3


def _done(sim: Any, target: set[str]) -> bool:
    return all(sim.theta[t] >= 0.8 for t in target)


def _arm(sim: Any, target: set[str], pick) -> int:
    n = 0
    while not _done(sim, target) and n < M3_CAP:
        q = pick(sim)
        sim.lesson(q, sim.next_ts())
        n += 1
    return n


def m3(product: Product, profile: Any, *, seed: int, learners: int) -> dict[str, Any]:
    bank = product.bank
    by_id = bank.by_id()
    rec_n, course_n, subject_n, oracle_n, fallbacks, picks = [], [], [], [], 0, 0
    for i in range(learners):
        sim = SIM.SimLearner(profile, bank, seed + 1000, i)
        warm = SIM.run(sim, WARMUP)
        target = {t for l in warm for t, _ in by_id[l.question_id].tags}
        lid = sim.lid
        product.add_learner(lid)
        product.write([e for l in warm for e in l.evidence], sim.ts + 60)

        def rec_pick(s: Any, lid: str = lid) -> Any:
            nonlocal fallbacks, picks
            picks += 1
            ids = product.recommend(lid, s.ts + 60, limit=1)
            if not ids:
                fallbacks += 1
                return s.random_in_course()
            return by_id[ids[0]]

        a = sim.clone()
        n = 0
        while not _done(a, target) and n < M3_CAP:
            l = a.lesson(rec_pick(a), a.next_ts())
            product.write(l.evidence, a.ts + 60)
            n += 1
        rec_n.append(n)
        course_n.append(_arm(sim.clone(), target, SIM.SimLearner.random_in_course))
        subject_n.append(_arm(sim.clone(), target, SIM.SimLearner.random_in_subject))

        def oracle_pick(s: Any, target: set[str] = target) -> Any:
            low = min(sorted(target), key=lambda t: s.theta[t])
            return s.pick_rng.choice([q for q in bank.questions if q.primary == low])

        oracle_n.append(_arm(sim.clone(), target, oracle_pick))
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    return {"recommend": round(mean(rec_n), 2), "random_course": round(mean(course_n), 2),
            "random_subject": round(mean(subject_n), 2),
            "reduction_course": round(1 - mean(rec_n) / mean(course_n), 3),
            "reduction_subject": round(1 - mean(rec_n) / mean(subject_n), 3),
            "oracle": round(mean(oracle_n), 2),
            "capped": {"recommend": rec_n.count(M3_CAP), "random_course": course_n.count(M3_CAP),
                       "random_subject": subject_n.count(M3_CAP), "oracle": oracle_n.count(M3_CAP)},
            "fallback_share": round(fallbacks / picks, 3) if picks else None}


# ---------------------------------------------------------------- M5


def m5(folder: Path, bank: Any, traces: Sequence[Any], *, seed: int, share: float = 0.1) -> dict[str, Any]:
    """Database A: everything, then delete ``share`` of the evidence and rebuild. Database B: only the rest, written
    the normal (incremental) way. Every ``topic_stats`` column must be equal."""
    for name in ("m5a", "m5b"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    a, b = Product(folder / "m5a", bank), Product(folder / "m5b", bank)
    rng = random.Random(f"m5/{seed}")
    rows_checked = mismatches = deleted = 0
    first: list[dict[str, Any]] = []
    for tr in traces:
        ev = tr.evidence
        now = ev[-1]["ts"] + 60
        gone = set(rng.sample([e["id"] for e in ev], max(1, int(len(ev) * share))))
        deleted += len(gone)
        a.add_learner(tr.learner_id)
        a.write(ev, now)
        a.delete(tr.learner_id, sorted(gone), now)
        a.rebuild(tr.learner_id, now)
        b.add_learner(tr.learner_id)
        b.write([e for e in ev if e["id"] not in gone], now)
        ra, rb = a.records(tr.learner_id), b.records(tr.learner_id)
        rows_checked += max(len(ra), len(rb))
        if ra != rb:
            ka = {r["topic_id"]: r for r in ra}
            kb = {r["topic_id"]: r for r in rb}
            for t in sorted(set(ka) | set(kb)):
                if ka.get(t) != kb.get(t):
                    mismatches += 1
                    if len(first) < 3:
                        x, y = ka.get(t) or {}, kb.get(t) or {}
                        first.append({"learner": tr.learner_id, "topic": t,
                                      "fields": {k: [x.get(k), y.get(k)] for k in sorted(set(x) | set(y))
                                                 if x.get(k) != y.get(k)}})
    return {"rows": rows_checked, "deleted": deleted, "mismatched_rows": mismatches, "equal": mismatches == 0,
            "examples": first}


# ---------------------------------------------------------------- the whole run


@dataclass
class Options:
    seed: int = 7
    learners: int = 50
    lessons: int = 60
    at: int = 30
    only: tuple[str, ...] = ("M1", "M2", "M3", "M4", "M5")
    typical: str = "typical"  # profile of M1, M2, M3, M5
    quiet: str = "asks_only"  # profile of M4


def evaluate(opts: Options, folder: Path | None = None) -> dict[str, Any]:
    tmp = None
    if folder is None:
        tmp = tempfile.TemporaryDirectory(prefix="lt-memeval-")
        folder = Path(tmp.name)
    try:
        t0 = time.time()
        bank = SIM.make_bank(opts.seed)
        typical = SIM.load_profile(opts.typical)
        out: dict[str, Any] = {"profiles": [opts.typical, opts.quiet], "seed": opts.seed, "learners": opts.learners,
                               "lessons": opts.lessons, "at": opts.at,
                               "thresholds": THRESHOLDS}
        if {"M1", "M2", "M5"} & set(opts.only):
            _, traces = SIM.generate(typical, seed=opts.seed, learners=opts.learners, lessons=opts.lessons, bank=bank)
        if {"M1", "M2"} & set(opts.only):
            (folder / "m1").mkdir()
            j = judge(Product(folder / "m1", bank), traces, at=opts.at)
            out["M1"] = {k: j[k] for k in ("precision", "recall", "pairs_true", "pairs_judged", "evidenced", "by_state")}
            out["M1"]["ceiling"] = ceiling(traces, at=opts.at)
            out["M1"]["evidenced"]["ceiling"] = ceiling(traces, at=opts.at, only=j["_ev_keys"],
                                                        recall=j["evidenced"]["recall"])
            out["M2"] = {"spearman": j["spearman"], "n": j["spearman_n"],
                         "ceiling": _r(ceiling_m2(traces, j["_m2_keys"]))}
        if "M4" in opts.only:
            _, quiet = SIM.generate(opts.quiet, seed=opts.seed, learners=opts.learners, lessons=opts.lessons,
                                    bank=bank)
            (folder / "m4").mkdir()
            j = judge(Product(folder / "m4", bank), quiet, at=opts.at)
            out["M4"] = {k: j[k] for k in ("precision", "recall", "pairs_true", "pairs_judged", "by_state")}
        if "M3" in opts.only:
            (folder / "m3").mkdir()
            out["M3"] = m3(Product(folder / "m3", bank), typical, seed=opts.seed, learners=opts.learners)
        if "M5" in opts.only:
            out["M5"] = m5(folder, bank, traces, seed=opts.seed)
        out["pass"] = verdict(out)
        out["seconds"] = round(time.time() - t0, 1)
        return out
    finally:
        if tmp is not None:
            tmp.cleanup()


def verdict(out: dict[str, Any]) -> dict[str, bool]:
    v: dict[str, bool] = {}
    ge = lambda x, t: x is not None and x >= t  # noqa: E731
    if "M1" in out:
        m, ev = out["M1"], out["M1"]["evidenced"]
        floor_r = THRESHOLDS["M1_recall_of_ceiling"] * (m["ceiling"]["recall_reachable"] or 0.0)
        at = (ev.get("ceiling") or {}).get("precision_at", {}).get("precision") or 0.0
        floor_p = max(THRESHOLDS["M1_precision_of_ceiling"] * at, THRESHOLDS["M1_precision_lift"] * (ev["base_rate"] or 0))
        v["M1"] = (ge(m["recall"], max(floor_r, THRESHOLDS["M1_recall_floor"])) and ge(ev["precision"], floor_p))
    if "M2" in out:
        floor = THRESHOLDS["M2_of_ceiling"] * (out["M2"].get("ceiling") or 0.0)
        v["M2"] = ge(out["M2"]["spearman"], max(floor, THRESHOLDS["M2_floor"]))
    if "M3" in out:
        v["M3"] = ge(out["M3"]["reduction_course"], THRESHOLDS["M3"])
    if "M4" in out:
        v["M4"] = ge(out["M4"]["recall"], THRESHOLDS["M4_recall"])
    if "M5" in out:
        v["M5"] = bool(out["M5"]["equal"])
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--learners", type=int, default=50)
    ap.add_argument("--lessons", type=int, default=60)
    ap.add_argument("--only", default="M1,M2,M3,M4,M5")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--typical", default="typical", help="profile of M1, M2, M3, M5 (a name or a JSON path)")
    ap.add_argument("--quiet", default="asks_only", help="profile of M4")
    ap.add_argument("--live", action="store_true", help="§10.3: manual, billable, not in this package")
    a = ap.parse_args(argv)
    if a.live:
        print("--live (§10.3) needs a real model and the user's go-ahead; it is not implemented here.", file=sys.stderr)
        return 2
    out = evaluate(Options(a.seed, a.learners, a.lessons, only=tuple(x.strip().upper() for x in a.only.split(",")),
                          typical=a.typical, quiet=a.quiet))
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        for k in ("M1", "M2", "M3", "M4", "M5"):
            if k in out:
                body = {x: y for x, y in out[k].items() if x != "examples"}
                print(f"{k} {'pass' if out['pass'][k] else 'MISS'}  {json.dumps(body, ensure_ascii=False)}")
        print(f"{out['seconds']} s")
    return 0 if all(out["pass"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
