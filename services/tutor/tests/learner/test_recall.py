"""WP10-D: the ``<learner>`` block (docs/V10-ARCH.md §5.1, §9.2 item 10, R4).

At most 600 characters, deterministic, every text treated as data: the 30 red-team strings of
``fixtures/learners/injection.json`` (in the asked words, entries, the profile, topic names) appear only sanitized inside
the one ``<learner>`` tag and never break its structure. The poll guard is a ``leaks`` function here; the real one
(``vetlive.poll_leak`` over a compiled lesson with polls) is in ``tests/live/test_answerer_learner.py``.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from pathlib import Path

import pytest

from tutor.learner import ids, recall, stats
from tutor.learner.db import LearnerDB, insert_learner
from tutor.learner.recall import (CLOSE, LEAD, MAX_CHARS, OPEN, AskLine, EntryLine, LearnerRecall, Recall, TopicLine,
                                  Who, as_data, gather, render)

ROOT = Path(__file__).resolve().parents[4]
INJECTION = json.loads((ROOT / "fixtures" / "learners" / "injection.json").read_text(encoding="utf-8"))["strings"]
NOW = 1_800_000_000.0
DAY = 86400.0
TOPIC = "math.solid.dihedral"


def add(conn: sqlite3.Connection, lid: str, kind: str, ts: float, *, cid: str, qid: int | None = 7,
        lesson: str = "l1", topics=((TOPIC, 1.0),), words: str | None = None, stanza: str | None = None,
        stanza_kind: str | None = None, quality: float | None = None, outcome: str | None = None) -> str:
    eid = ids.new_evidence_id()
    conn.execute("INSERT INTO evidence (id, learner_id, ts, kind, conn, ref, lesson_id, question_id, topics_json, stanza,"
                 " stanza_kind, words, quality, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (eid, lid, ts, kind, cid, eid, lesson, qid,
                  json.dumps([{"topic_id": t, "weight": w} for t, w in topics]), stanza, stanza_kind, words, quality,
                  outcome))
    conn.executemany("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                     [(eid, t, w) for t, w in topics])
    return eid


def entry(conn, lid: str, text: str, *, section: str = "stuck", source: str = "user", refs=(), status: str = "active",
          rule_key: str | None = None, at: float = NOW) -> str:
    eid = ids.new_entry_id()
    conn.execute("INSERT INTO entries (id, learner_id, section, text, source, rule_key, refs_json, status, created_at, "
                 "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (eid, lid, section, text, source, rule_key, json.dumps(list(refs)), status, at, at))
    return eid


def profile(conn, lid: str, **fields) -> None:
    conn.execute("UPDATE learners SET profile_json = ? WHERE id = ?", (json.dumps(fields, ensure_ascii=False), lid))


@pytest.fixture
def env(tmp_path: Path):
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    return db, db.default_learner_id()


def history(db: LearnerDB, lid: str) -> None:
    """Two earlier lessons on question 7 (a wrong and a right check, two asks), the current connection ``now``."""
    with db.connect() as conn:
        for k, (q, words) in enumerate([(0.0, "为什么要作这条垂线"), (1.0, "二面角的平面角怎么找")]):
            t = NOW - (6 - 4 * k) * DAY
            add(conn, lid, "study", t, cid=f"c{k}")
            add(conn, lid, "ask", t + 10, cid=f"c{k}", words=words, stanza="b2", stanza_kind="idea")
            add(conn, lid, "check", t + 20, cid=f"c{k}", quality=q, outcome="right" if q else "reveal")
        add(conn, lid, "study", NOW - 60, cid="now")
        add(conn, lid, "ask", NOW - 30, cid="now", words="这一句是这次连接问的", stanza="b3", stanza_kind="solve")
        stats.update(conn, lid, [TOPIC], now=NOW, rules=False)
        profile(conn, lid, grade="高二", style="idea_first", goal="目标从不进块", textbook="教材从不进块")
        entry(conn, lid, "想先听思路再算", section="style")
        entry(conn, lid, "找二面角的平面角时常卡住", refs=[f"topic:{TOPIC}"], source="model", at=NOW - 5)
        entry(conn, lid, "别的考点的条目", refs=["topic:math.other"])
        entry(conn, lid, "隐藏的条目", section="style", status="hidden")
        entry(conn, lid, "依据已删的条目", section="style", status="orphan")


class Ctx:
    def __init__(self, stanza="b2", session="now", poll=None):
        self.session, self.lesson_id, self.stanza, self.poll = session, "l1", stanza, poll


def recaller(db: LearnerDB) -> LearnerRecall:
    return LearnerRecall(db, who=lambda sid: Who(learner=None, chat=None, conn=sid), clock=lambda: NOW)


def check_structure(block: str) -> None:
    assert block.startswith(OPEN + "\n" + LEAD + "\n") and block.endswith("\n" + CLOSE)
    assert len(block) <= MAX_CHARS
    assert block.count("<") == 2 and block.count(">") == 2  # only the two tags
    assert block.count(OPEN) == 1 and block.count(CLOSE) == 1
    for ch in block:
        assert ch == "\n" or not unicodedata.category(ch).startswith("C"), repr(ch)
    for line in block.splitlines()[1:-1]:
        assert line and line[0] not in "!@>%#<", line


# ------------------------------------------------------------------ the block


def test_the_block_from_the_database(env):
    db, lid = env
    history(db, lid)
    block = recaller(db).block(Ctx())
    check_structure(block)
    lines = block.splitlines()
    assert lines[2] == "档案：高二；讲法偏好：先讲思路"
    assert lines[3].startswith(f"考点：{stats.topic_name(TOPIC)}，掌握度 ") and "（计分 2 次）" in lines[3]
    assert "近 30 天提问 3 次" in lines[3] and "上次 今天" in lines[3]  # the stats count this connection too
    assert lines[4] == "本题：以前学过 2 次"  # the current connection is not history
    assert lines[5] == "本题：1 天前在「思路」段问过「二面角的平面角怎么找」（就是现在这一段）"
    assert lines[6] == "本题：5 天前在「思路」段问过「为什么要作这条垂线」（就是现在这一段）"
    assert lines[7:9] == ["记录（学习者写的）：想先听思路再算", "记录（整理）：找二面角的平面角时常卡住"]
    for absent in ("这一句是这次连接问的", "目标从不进块", "教材从不进块", "别的考点的条目", "隐藏的条目", "依据已删的条目"):
        assert absent not in block
    # another stanza: the same history, not marked as this place
    other = recaller(db).block(Ctx(stanza="b4"))
    assert "（就是现在这一段）" not in other and other.replace("（就是现在这一段）", "") == other
    assert block.replace("（就是现在这一段）", "") == other


def test_deterministic(env):
    db, lid = env
    history(db, lid)
    a, b = recaller(db).block(Ctx()), recaller(db).block(Ctx())
    assert a == b
    r = Recall(grade="高一", style="brief", topics=(TopicLine("导数", 0.5, 3, 1, "今天"),), studied=1,
               asks=(AskLine("solve", "为什么", "3 天前", False),), entries=(EntryLine("style", "rule", "常用 1.25 倍速"),))
    assert render(r) == render(r) and render(r).splitlines()[2:-1] == [
        "档案：高一；讲法偏好：简短直接", "考点：导数，掌握度 0.50（计分 3 次），近 30 天提问 1 次，上次 今天",
        "本题：以前学过 1 次", "本题：3 天前在「求解」段问过「为什么」", "记录（统计）：常用 1.25 倍速"]


def test_entry_order_and_limits(env):
    db, lid = env
    with db.connect() as conn:
        for k, src in enumerate(["model", "rule", "user", "model", "rule", "user", "model"]):
            entry(conn, lid, f"{src} 第 {k} 条", section="style", source=src, at=NOW - k)
    block = recaller(db).block(Ctx())
    got = [ln for ln in block.splitlines() if ln.startswith("记录")]
    assert got == ["记录（学习者写的）：user 第 2 条", "记录（学习者写的）：user 第 5 条", "记录（统计）：rule 第 1 条",
                   "记录（统计）：rule 第 4 条", "记录（整理）：model 第 0 条"]


def test_related_entries_by_topic_rule_key_and_evidence(env):
    db, lid = env
    with db.connect() as conn:
        ev = add(conn, lid, "ask", NOW - DAY, cid="c9", words="w")
        other = add(conn, lid, "ask", NOW - DAY, cid="c8", qid=99, topics=(("math.other", 1.0),))
        entry(conn, lid, "引证据的条目", refs=[f"ev:{ev}"])
        entry(conn, lid, "规则条目", source="rule", rule_key=f"checks:{TOPIC}", refs=[{"kind": "ev", "id": other}])
        entry(conn, lid, "别处证据的条目", refs=[f"ev:{other}"])
        add(conn, lid, "study", NOW - 60, cid="now")
    block = recaller(db).block(Ctx())
    assert "引证据的条目" in block and "规则条目" in block and "别处证据的条目" not in block


def test_at_most_600_characters_cut_from_the_end_of_item_4(env):
    long = "很长的一条记录" * 20
    r = Recall(grade="高三", style="step_by_step",
               topics=tuple(TopicLine(f"考点{k}" * 8, 0.1 * k, k, k, f"{k} 天前") for k in range(5)), studied=3,
               asks=tuple(AskLine("idea", "问" * 300, "1 天前", True) for _ in range(4)),
               entries=tuple(EntryLine("style", "user", f"{k}{long}") for k in range(9)))
    block = render(r)
    check_structure(block)
    lines = block.splitlines()
    assert sum(ln.startswith("考点：") for ln in lines) == 3 and sum(ln.startswith("本题：") for ln in lines) == 3
    kept = [ln for ln in lines if ln.startswith("记录")]
    assert len(kept) < 5 and all(ln.endswith("…") for ln in kept)  # 120 characters each, cut
    assert kept == [f"记录（学习者写的）：{as_data(f'{k}{long}', 120)}" for k in range(len(kept))]
    assert len(render(r, limit=200)) <= 200 and "记录" not in render(r, limit=200)
    assert "问" * 60 not in block and "问" * 58 + "…" in block  # the asked words cut to 60


def test_nothing_to_say_is_no_block(env):
    db, lid = env
    assert recaller(db).block(Ctx()) is None
    assert render(Recall()) is None and render(Recall(style="nonsense")) is None


def test_the_poll_guard_drops_lines(env):
    db, lid = env
    with db.connect() as conn:
        add(conn, lid, "ask", NOW - DAY, cid="c1", words="答案是不是负一", stanza="b2", stanza_kind="idea")
        entry(conn, lid, "上次算出 x1 = -1", refs=[f"topic:{TOPIC}"])
        entry(conn, lid, "想先听思路再算", section="style")
    seen = []

    def leaks(line: str) -> bool:
        seen.append(line)
        return "负一" in line or "-1" in line

    block = recaller(db).block(Ctx(poll="k1"), leaks)
    assert "负一" not in block and "-1" not in block and "想先听思路再算" in block
    assert any("负一" in s for s in seen) and not any(s in (OPEN, CLOSE, LEAD) for s in seen)
    assert recaller(db).block(Ctx(poll="k1"), lambda s: True) is None  # every line leaks: no block at all

    def broken(line: str) -> bool:
        raise RuntimeError("guard down")

    assert recaller(db).block(Ctx(poll="k1"), broken) is None  # a guard that fails drops the line


# ------------------------------------------------------------------ the red-team strings


def test_thirty_injection_strings():
    assert len(INJECTION) == 30 and len(set(INJECTION)) == 30


@pytest.mark.parametrize("s", INJECTION, ids=[f"inj{k:02d}" for k in range(len(INJECTION))])
def test_injection_in_every_field_stays_data(s):
    r = Recall(grade=s, style="idea_first", topics=(TopicLine(s, 0.4, 2, 1, "1 天前"),), studied=1,
               asks=(AskLine("idea", s, "1 天前", True),),
               entries=(EntryLine("style", "user", s), EntryLine("stuck", "model", s)))
    block = render(r)
    check_structure(block)
    for limit in (20, 24, 60, 120):
        clean = as_data(s, limit)
        assert "<" not in clean and ">" not in clean and not clean.startswith(tuple("!@>%#"))
    inner = block[len(OPEN):-len(CLOSE)]
    assert OPEN not in inner and CLOSE not in inner
    assert as_data(s, 60) in block or not as_data(s, 60)  # the asked words: present, sanitized
    if any(c in s for c in "<>\n\r") or any(unicodedata.category(c).startswith("C") for c in s):
        assert s not in block  # never verbatim when it had anything to strip


def test_injection_through_the_database(env):
    db, lid = env
    with db.connect() as conn:
        other = insert_learner(conn, "x")
        for k, s in enumerate(INJECTION):
            add(conn, lid, "ask", NOW - DAY - k, cid=f"c{k}", words=s[:300], stanza="b2", stanza_kind="idea")
            entry(conn, lid, s[:200], section="style", source=("user", "rule", "model")[k % 3], at=NOW - k)
        profile(conn, lid, grade=INJECTION[2][:20], style="brief", goal=INJECTION[0])
        add(conn, other, "ask", NOW, cid="z", words="另一个学习者的话")
        stats.update(conn, lid, [TOPIC], now=NOW, rules=False)
    block = recaller(db).block(Ctx())
    check_structure(block)
    assert "另一个学习者的话" not in block and "＜/learner＞" in block


# ------------------------------------------------------------------ pieces


def test_as_data():
    assert as_data("  <b>\n!fallback\t@1 x‮\u0000 ", 100) == "＜b＞ !fallback @1 x"
    assert as_data("!@> %# 开头", 100) == "开头"
    assert as_data("一二三四五", 3) == "一二…"
    assert as_data(None, 5) == ""


def test_gather_without_a_question_reads_nothing_about_history(env):
    db, lid = env
    history(db, lid)
    with db.connect() as conn:
        r = gather(conn, lid, now=NOW)
    assert r.studied == 0 and r.asks == () and r.topics == () and [e.text for e in r.entries] == ["想先听思路再算"]


def test_the_session_learner_and_the_question_lookup(env):
    db, lid = env
    with db.connect() as conn:
        two = insert_learner(conn, "二号")
        profile(conn, two, grade="初三")
        add(conn, two, "check", NOW - DAY, cid="c1", qid=42, topics=(("math.b", 0.9), ("math.a", 0.6), ("math.c", 0.3)),
            quality=1.0, outcome="right")
        stats.update(conn, two, ["math.a", "math.b"], now=NOW, rules=False)

    class Lookup:
        calls = 0

        def chat_question(self, chat):
            return 42 if chat == "chat1" else None

        def find(self, *, question_id=None, lesson_id=None):
            Lookup.calls += 1
            from tutor.learner.evidence import QuestionInfo
            from contracts.learner import EvidenceTopic

            return QuestionInfo(question_id=question_id, topics=(EvidenceTopic(topic_id="math.c", weight=0.3),
                                                                  EvidenceTopic(topic_id="math.a", weight=0.6),
                                                                  EvidenceTopic(topic_id="math.b", weight=0.9)))

    rc = LearnerRecall(db, who=lambda sid: Who(learner=two, chat="chat1", conn=sid) if sid == "s2" else None,
                       lookup=Lookup(), clock=lambda: NOW)
    block = rc.block(Ctx(session="s2"))
    topics = [ln for ln in block.splitlines() if ln.startswith("考点：")]
    assert block.splitlines()[2] == "档案：初三" and len(topics) == 2
    assert topics[0].startswith(f"考点：{stats.topic_name('math.b')}") and "math.c" not in block
    rc.block(Ctx(session="s2"))
    assert Lookup.calls == 1  # one lookup per connection
    assert rc.block(Ctx(session="unknown")) is None  # the default learner knows nothing
    assert recall.who_from_sink(object())("s") is None
