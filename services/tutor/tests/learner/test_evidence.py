"""WP10-A: evidence rows ↔ contracts, idempotent inserts, the playback summary, topic snapshots (V10-ARCH §3, §7.1)."""

from __future__ import annotations

import pytest

from contracts import EvidenceAsk, EvidenceCheck, EvidencePlay, EvidenceSelf, EvidenceStudy, EvidenceTopic, Lesson
from contracts import Stanza, Utt
from tutor.learner import evidence as ev
from tutor.learner.db import LearnerDB
from tutor.learner.ids import new_evidence_id

TOPICS = [EvidenceTopic(topic_id="math.solid.dihedral", weight=1.0), EvidenceTopic(topic_id="math.solid", weight=0.4)]


def samples(lid: str) -> list:
    base = dict(learner_id=lid, ts=100.0, conn="c1", lesson_id="p01", question_id=3, subject="math", topics=TOPICS)
    sid = new_evidence_id()
    return [
        EvidenceStudy(kind="study", id=new_evidence_id(), ref="study", paper_id="pp1", loose=True, **base),
        EvidencePlay(kind="play", id=new_evidence_id(), ref="play", seen=["b1", "b2"], furthest="b2", replays=1,
                     skipped=["b0"], read_skipped=True, rate=1.25, listen_ms=4200, **base),
        EvidenceAsk(kind="ask", id=new_evidence_id(), ref="1", turn=1, stanza="b2", stanza_kind="idea", in_poll=True,
                    answer_by="qa", mode="typed", words="为什么", **base),
        EvidenceCheck(kind="check", id=new_evidence_id(), ref="k1", poll_id="k1", stanza="b2", stanza_kind="solve",
                      poll_kind="choice", outcome="right", tries=2, answer_ms=5300, pick="B", quality=0.6, **base),
        EvidenceSelf(kind="self", id=sid, ref=sid, value="unsure", quality=0.2,
                     **{**base, "conn": None}),
    ]


@pytest.fixture
def ldb(tmp_path) -> LearnerDB:
    return LearnerDB(tmp_path / "learner.db")


def test_every_kind_round_trips_through_its_row(ldb):
    lid = ldb.default_learner_id()
    items = samples(lid)
    with ldb.connect() as conn:
        assert all(ev.insert(conn, x) for x in items)
        got = [ev.from_row(r) for r in conn.execute("SELECT * FROM evidence ORDER BY seq")]
        check = conn.execute("SELECT outcome, ms, quality, data_json FROM evidence WHERE kind = 'check'").fetchone()
    assert got == items
    assert (check["outcome"], check["ms"], check["quality"]) == ("right", 5300, 0.6)
    assert "outcome" not in check["data_json"] and '"tries": 2' in check["data_json"]


def test_the_idempotency_key_and_topics(ldb):
    lid = ldb.default_learner_id()
    a = samples(lid)[3]
    with ldb.connect() as conn:
        assert ev.insert(conn, a)
        assert not ev.insert(conn, a.model_copy(update={"id": new_evidence_id()}))  # same (learner, conn, kind, ref)
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM evidence_topic").fetchone()[0] == 2
        assert ev.topics_of(conn, [a.id]) == {"math.solid.dihedral", "math.solid"}


def test_a_second_play_summary_is_merged(ldb):
    lid = ldb.default_learner_id()
    first = samples(lid)[1]
    second = first.model_copy(update={"id": new_evidence_id(), "seen": ["b2", "b3"], "furthest": "b3",
                                      "replays": 0, "finished": True, "listen_ms": 900, "skipped": ["b1"]})
    with ldb.connect() as conn:
        ev.insert(conn, first)
        assert not ev.insert(conn, second)
        assert ev.merge_play(conn, second) == first.id
        assert ev.merge_play(conn, second) == first.id  # the same again changes nothing
        got = ev.from_row(conn.execute("SELECT * FROM evidence").fetchone())
    assert (got.seen, got.furthest, got.finished, got.replays, got.listen_ms) == (["b1", "b2", "b3"], "b3", True, 1,
                                                                                  4200)
    assert got.skipped == ["b0"]


@pytest.mark.parametrize("outcome,tries,q", [("right", 1, 1.0), ("right", 2, 0.6), ("reveal", 2, 0.0),
                                              ("timeout", 2, 0.1), ("skipped", 0, None)])
def test_check_quality(outcome, tries, q):
    assert ev.check_quality(outcome, tries) == q


def utt(uid, dur=1000):
    return Utt(id=uid, say="x", audio=None, dur=dur, timing="interp", times=[], ops=[])


def mini() -> Lesson:
    stanzas = [Stanza(id=f"b{i}", title=t, utts=[utt(f"b{i}.u1"), utt(f"b{i}.u2")])
               for i, t in enumerate(["读题", "审题", "思路", "第一问", "检验", "小结"])]
    return Lesson(v=1, id="x", title="t", column_w=560, warnings=[], materials={}, figs={}, stanzas=stanzas, qas=[])


def test_stanza_kinds_from_ids_and_titles():
    assert ev.stanza_kinds(mini()) == {"b0": "read", "b1": "read", "b2": "idea", "b3": "solve", "b4": "verify",
                                       "b5": "recap"}


def test_play_tracker_folds_the_pos_stream():
    t = ev.PlayTracker.of(mini())
    t.pos("b1.u1", 0, 1.25)
    t.pos("b1.u1", 1000)
    t.pos("b1.u2", 500)
    t.pos("poll.k1.ask.u1", 900)  # not a lesson sentence
    t.pos("b4.u1", 1000)  # jumps over b2, b3
    t.pos("b2.u1", 1000)  # back: a replay
    t.pos("b5.u2", 1000)  # the end
    s = t.summary()
    assert s["seen"] == ["b1", "b2", "b4", "b5"] and s["furthest"] == "b5" and s["finished"]
    assert s["replays"] == 1 and s["skipped"] == ["b0", "b3"] and s["read_skipped"] is True and s["rate"] == 1.25
    assert s["listen_ms"] == 1000 + 500 + 1000 + 1000 + 1000
    assert EvidencePlay(kind="play", id="x", learner_id="l", ts=1, ref="play", **s).replays == 1


def test_snapshot_takes_the_best_source_and_drops_removals():
    rows = [{"topic_id": "a", "source": "rule", "weight": 0.9}, {"topic_id": "a", "source": "user", "weight": 0.5},
            {"topic_id": "b", "source": "model", "weight": 1.0}, {"topic_id": "b", "source": "user", "weight": 0},
            *({"topic_id": f"c{i}", "source": "card", "weight": 0.1 * i} for i in range(1, 8))]
    got = ev.snapshot(rows)
    assert [t.topic_id for t in got] == ["a", "c7", "c6", "c5", "c4"] and got[0].weight == 0.5


def test_page_filters_and_cursor(ldb):
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        for x in samples(lid):
            ev.insert(conn, x)
        items, nxt = ev.page(conn, lid, limit=2)
        assert [i.kind for i in items] == ["self", "check"] and nxt is not None
        rest, end = ev.page(conn, lid, cursor=nxt, limit=10)
        assert [i.kind for i in rest] == ["ask", "play", "study"] and end is None
        assert len(ev.page(conn, lid, topic="math.solid")[0]) == 5  # the id itself and its subtree
        assert len(ev.page(conn, lid, topic="math.sol")[0]) == 0
        assert [i.kind for i in ev.page(conn, lid, kind="ask", question=3)[0]] == ["ask"]


def test_recap_stanzas_of_the_golden_lessons():
    """The web page reads the recap stanzas off the titles the same way (``recapStanzas`` in
    apps/web/src/lesson/SchemeRail.tsx, same table in its test): the scheme rail's 「已掌握，可跳过」 (v1.0 fix, §5.3)."""
    from pathlib import Path

    golden = Path(__file__).resolve().parents[4] / "fixtures" / "golden"
    want = {"p01": [], "p03": [], "p06": [], "p08": ["b6"], "p09": ["b6"], "p10": ["b5"], "p11": ["b6"], "s08": []}
    for name, ids in want.items():
        lesson = Lesson.model_validate_json((golden / f"{name}.lesson.json").read_text())
        assert sorted(k for k, v in ev.stanza_kinds(lesson).items() if v == "recap") == ids, name
