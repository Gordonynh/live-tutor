"""``reindex`` (docs/V10-ARCH.md §3.4; v1.0 fix): evidence relabelled with the library's current tags, then the
stats rebuilt — equal to writing the same evidence under the new tags incrementally; idempotent; history of questions
that left the library kept."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from contracts import EvidenceAsk, EvidenceCheck, EvidencePlay, EvidenceSelf, EvidenceStudy
from tutor.learner import ids, stats
from tutor.learner.db import LearnerDB
from tutor.learner.evidence import QuestionLookup
from tutor.learner.learners import LearnerService
from tutor.learner.reindex import Relabel, reindex, reindex_learner
from tutor.learner.retention import DAY
from tutor.library.db import LibraryDB

NOW = 1_800_000_000.0
PAPER, GONE = "pp0000000000aa", "pp0000000000bb"
COLS = ("studied", "lessons", "listen_ms", "graded", "mastery", "stability", "difficulty", "risk", "due_at", "asks_30d",
        "replays_30d", "skips", "last_ts", "base_json")


def library(tmp_path: Path) -> LibraryDB:
    """Questions 1–6 on PAPER (math), 7 on GONE; tags per question."""
    db = LibraryDB(tmp_path / "library.db")
    with db.connect() as conn:
        for pid in (PAPER, GONE):
            conn.execute("INSERT INTO papers (id, title, source, subject, sha, status, created_at, updated_at) "
                         "VALUES (?, '卷', 'upload', 'math', ?, 'ready', ?, ?)", (pid, pid, NOW, NOW))
        for i in range(1, 8):
            conn.execute("INSERT INTO questions (id, paper_id, ord, label, text, lesson_id, prep, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, '题', ?, 'ready', ?, ?)",
                         (i, GONE if i == 7 else PAPER, i, str(i), f"les{i}", NOW, NOW))
        tags = {1: [("math.a", "rule", 0.9)], 2: [("math.a", "rule", 0.6), ("math.b", "rule", 0.9)],
                3: [("math.c", "card", 1.0)], 4: [("math.b", "model", 0.5)], 5: [], 6: [("math.d", "rule", 0.4)],
                7: [("math.a", "rule", 1.0)]}
        conn.executemany("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, ?, ?)",
                         [(q, t, s, w) for q, ts in tags.items() for t, s, w in ts])
    return db


def retag(lib: LibraryDB) -> None:
    """What a learner does in the library: re-tag by hand (user > card > rule > model, weight 0 removes)."""
    with lib.connect() as conn:
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (1, 'math.a', 'user', 0)")
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (1, 'math.e', 'user', 1.0)")
        conn.execute("UPDATE tags SET weight = 0.3 WHERE question_id = 2 AND topic_id = 'math.a'")
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (4, 'math.c', 'user', 0.8)")
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (5, 'math.b', 'rule', 0.7)")
        conn.execute("DELETE FROM tags WHERE question_id = 6")


def service(db: LearnerDB, lib: LibraryDB) -> LearnerService:
    """The tutor's wiring with a fixed clock: written evidence updates the stats incrementally (``on_change``)."""
    s = LearnerService(db, QuestionLookup(lib))
    s.on_change.append(stats.LearnerStats(db, clock=lambda: NOW).on_change)
    return s


def history(lid: str, lookup: QuestionLookup, qids: list[int], seed: int = 3) -> list:
    """Sixty lessons of evidence on ``qids`` (topics snapshotted from ``lookup`` now), plus rows without a question."""
    rnd = random.Random(seed)
    out: list = []
    for k in range(60):
        q = rnd.choice(qids)
        info = lookup.find(question_id=q)
        ts = NOW - (120 - 2 * k) * DAY
        base = dict(learner_id=lid, conn=f"c{k}", lesson_id=f"les{q}", question_id=info.question_id,
                    subject=info.subject, topics=list(info.topics))
        out.append(EvidenceStudy(kind="study", id=ids.new_evidence_id(), ts=ts, ref="study", **base))
        for j in range(rnd.choice([0, 1, 2])):
            out.append(EvidenceAsk(kind="ask", id=ids.new_evidence_id(), ts=ts + 60 + j, ref=f"t{j}", turn=j, stanza="b2",
                                   stanza_kind="solve", answer_by="model", mode="typed", **base))
        for j in range(rnd.choice([0, 1, 2])):
            outcome = rnd.choice(["right", "right", "reveal", "timeout"])
            tries = rnd.choice([1, 2])
            out.append(EvidenceCheck(kind="check", id=ids.new_evidence_id(), ts=ts + 300 + j, ref=f"p{j}",
                                     poll_id=f"p{j}", poll_kind="choice", outcome=outcome, tries=tries,
                                     quality={"right": 1.0 if tries == 1 else 0.6, "reveal": 0.0, "timeout": 0.1}[outcome],
                                     **base))
        if k % 7 == 0:
            out.append(EvidenceSelf(kind="self", id=ids.new_evidence_id(), ts=ts + 900, ref=f"s{k}", value="understood",
                                    quality=0.7, **{**base, "conn": None}))
        out.append(EvidencePlay(kind="play", id=ids.new_evidence_id(), ts=ts + 1200, ref="play", seen=["b0", "b1"],
                                furthest="b1", finished=True, replays=k % 3, listen_ms=120_000, **base))
    out.append(EvidenceStudy(kind="study", id=ids.new_evidence_id(), ts=NOW - DAY, ref="study", learner_id=lid,
                             conn="cx", lesson_id="lesX"))  # no question: no topics, then or now
    return out


def rows(conn, lid) -> dict[str, tuple]:
    return {r["topic_id"]: tuple(r[c] for c in COLS)
            for r in conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? ORDER BY topic_id", (lid,))}


def evidence(conn, lid) -> dict[str, tuple]:
    out = {}
    for r in conn.execute("SELECT id, subject, topics_json FROM evidence WHERE learner_id = ?", (lid,)):
        links = sorted(tuple(x) for x in conn.execute("SELECT topic_id, weight FROM evidence_topic WHERE evidence_id = ?",
                                                     (r["id"],)))
        out[r["id"]] = (r["subject"], r["topics_json"], tuple(links))
    return out


def rule_entries(conn, lid) -> dict[str, tuple]:
    return {r["rule_key"]: (r["text"], r["refs_json"], r["status"])
            for r in conn.execute("SELECT rule_key, text, refs_json, status FROM entries WHERE learner_id = ? AND "
                                  "rule_key IS NOT NULL", (lid,))}


def test_reindex_equals_writing_under_the_new_tags_and_is_idempotent(tmp_path: Path):
    lib = library(tmp_path)
    a = LearnerDB(tmp_path / "a" / "learner.db")
    a.ensure()
    lid = a.default_learner_id()
    items = history(lid, QuestionLookup(lib), [1, 2, 3, 4, 5, 6])
    service(a, lib).write(items)
    with a.connect() as conn:
        before = rows(conn, lid)
    assert set(before) == {"math.a", "math.b", "math.c", "math.d"}

    retag(lib)
    got = reindex(a, lib, [lid], now=NOW)
    assert got["learners"] == 1 and got["rebuilt"] == 1 and got["missing"] == 0
    assert got["evidence"] == len(items) - 1 and 0 < got["changed"] < got["evidence"]  # question 3 kept its tags

    # the same evidence written today, under the new tags, incrementally (the sink's path)
    b = LearnerDB(tmp_path / "b" / "learner.db")
    b.ensure()
    bid = b.default_learner_id()
    look = QuestionLookup(lib)
    fresh = [it.model_copy(update={"learner_id": bid, **({"topics": list(look.find(question_id=it.question_id).topics),
                                                          "subject": look.find(question_id=it.question_id).subject}
                                                         if it.question_id is not None else {})}) for it in items]
    service(b, lib).write(fresh)

    with a.connect() as ca, b.connect() as cb:
        after, incremental = rows(ca, lid), rows(cb, bid)
        assert after == incremental  # field by field, floats exactly
        assert evidence(ca, lid) == evidence(cb, bid)
        assert rule_entries(ca, lid) == rule_entries(cb, bid)
    assert set(after) == {"math.a", "math.b", "math.c", "math.e"}  # math.d's only question lost its tag
    assert after["math.a"][COLS.index("graded")] < before["math.a"][COLS.index("graded")]  # q1 dropped it, q2 at 0.3
    assert after != before

    with a.connect() as conn:
        snap = (rows(conn, lid), evidence(conn, lid), rule_entries(conn, lid))
    again = reindex(a, lib, [lid], now=NOW + DAY)  # a later run: nothing to change, nothing written (not even risk)
    assert again["changed"] == 0 and again["rebuilt"] == 0 and again["topics"] == 0
    with a.connect() as conn:
        assert (rows(conn, lid), evidence(conn, lid), rule_entries(conn, lid)) == snap


def test_a_question_gone_from_the_library_keeps_its_history(tmp_path: Path):
    lib = library(tmp_path)
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    lid = db.default_learner_id()
    items = history(lid, QuestionLookup(lib), [7, 3], seed=5)
    service(db, lib).write(items)
    with lib.connect() as conn:
        conn.execute("DELETE FROM tags WHERE question_id = 7")
        conn.execute("DELETE FROM questions WHERE id = 7")
        conn.execute("DELETE FROM papers WHERE id = ?", (GONE,))
    with db.connect() as conn:
        before = (rows(conn, lid), evidence(conn, lid))
        got = reindex_learner(conn, Relabel(QuestionLookup(lib)), lid, now=NOW)
        assert got["missing"] == sum(it.question_id == 7 for it in items) > 0 and got["changed"] == 0
        assert (rows(conn, lid), evidence(conn, lid)) == before
    assert reindex(db, None, [lid])["changed"] == 0  # no library: nothing can be relabelled


def test_cli_reindex(tmp_path: Path, capsys):
    from tutor.learner.cli import main

    lib = library(tmp_path)
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    lid = db.default_learner_id()
    service(db, lib).write(history(lid, QuestionLookup(lib), [1, 2]))
    retag(lib)
    assert main(["--data-dir", str(tmp_path), "reindex", "--learner", lid]) == 0
    out = dict(line.split(" ", 1) for line in capsys.readouterr().out.strip().splitlines())
    assert out["learners"] == "1" and int(out["changed"]) > 0 and out["rebuilt"] == "1" and out["questions"] == "2"
    assert main(["--data-dir", str(tmp_path), "reindex"]) == 0
    out = dict(line.split(" ", 1) for line in capsys.readouterr().out.strip().splitlines())
    assert out["changed"] == "0" and out["rebuilt"] == "0"
    with db.connect() as conn:
        topics = {t for r in conn.execute("SELECT topics_json FROM evidence") for t in
                  (x["topic_id"] for x in json.loads(r[0]))}
    assert topics == {"math.e", "math.b", "math.a"}  # q1 → math.e; q2 keeps math.a at 0.3 and math.b
    with pytest.raises(SystemExit):
        main(["--data-dir", str(tmp_path), "reindex", "--learner", "lr000000000000"])
