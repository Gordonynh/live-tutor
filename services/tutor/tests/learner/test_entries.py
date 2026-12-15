"""WP10-C: memory entries — write, edit, hide, delete, orphans, labels, the routes (docs/V10-ARCH.md §4.3, §4.5, §8.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import EntryCreate, EntryPatch
from contracts.learner import EvidenceCheck, EvidenceTopic
from tutor.learner import entries, evidence, ids, rules
from tutor.learner.api import LearnerMount, mount_extras
from tutor.learner.api_memory import memory_router
from tutor.learner.consolidate import Consolidator
from tutor.learner.db import LearnerDB
from tutor.learner.learners import LearnerError, LearnerService

NOW = 1_800_000_000.0


@pytest.fixture
def env(tmp_path: Path):
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    return db, db.default_learner_id()


def check(conn, lid, *, outcome="reveal", ts=NOW - 3600, topic="math.a") -> str:
    ev = EvidenceCheck(id=ids.new_evidence_id(), learner_id=lid, ts=ts, conn=ids.new_ulid(), ref="p1", kind="check",
                       question_id=7, topics=[EvidenceTopic(topic_id=topic, weight=1)], poll_id="p1",
                       poll_kind="choice", outcome=outcome, tries=2, stanza_kind="idea",
                       quality=0.0 if outcome == "reveal" else 1.0)
    evidence.insert(conn, ev)
    return ev.id


def model_entry(conn, lid, refs, text="近 2 次检查题看了答案") -> str:
    mid = ids.new_entry_id()
    conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, created_at, updated_at) "
                 "VALUES (?, ?, 'stuck', ?, 'model', ?, ?, ?)", (mid, lid, text, json.dumps(refs), NOW, NOW))
    return mid


def test_create_edit_hide_delete(env):
    db, lid = env
    with db.connect() as conn:
        mid = entries.create(conn, lid, EntryCreate(section="style", text="我想先听思路<再算>"), now=NOW)
        got = entries.get_entry(conn, lid, mid)
        assert got.source == "user" and got.text == "我想先听思路＜再算＞" and [r.kind for r in got.refs] == ["user"]
        e1, e2 = check(conn, lid), check(conn, lid)
        m = model_entry(conn, lid, [f"ev:{e1}", f"ev:{e2}"])
        entries.patch(conn, lid, m, EntryPatch(status="hidden"), now=NOW)
        row = entries.get_entry(conn, lid, m)
        assert row.status == "hidden" and row.source == "model"  # hiding is not editing
        entries.patch(conn, lid, m, EntryPatch(text="近 2 次检查题第二次才答对", status="active"), now=NOW)
        row = entries.get_entry(conn, lid, m, now=NOW)
        assert row.source == "user" and row.status == "active" and [r.kind for r in row.refs] == ["ev", "ev", "user"]
        assert row.refs[0].days_ago == 0 and "思路段 · 检查题 · 看了答案" in row.refs[0].label
        entries.patch(conn, lid, mid, EntryPatch(section="goals"), now=NOW)
        assert entries.get_entry(conn, lid, mid).section == "goals"
        entries.delete(conn, lid, m)
        with pytest.raises(LearnerError) as e:
            entries.get_entry(conn, lid, m)
        assert e.value.reason == "no_entry"
        with pytest.raises(LearnerError):
            entries.list_entries(conn, "lr000000000000")


def test_an_edited_rule_entry_stays_the_learners(env):
    db, lid = env
    with db.connect() as conn:
        for _ in range(2):
            check(conn, lid)
        rules.refresh(conn, lid, now=NOW)
        rule = conn.execute("SELECT id FROM entries WHERE rule_key = 'checks:math.a'").fetchone()[0]
        entries.patch(conn, lid, rule, EntryPatch(text="二面角我还要多练"), now=NOW)
        check(conn, lid)
        rules.refresh(conn, lid, now=NOW + 1)
        rows = conn.execute("SELECT id, source, text FROM entries WHERE learner_id = ?", (lid,)).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows if r[0] == rule] == [(rule, "user", "二面角我还要多练")]
    assert sum(1 for r in rows if r[2].startswith("『")) == 0  # no second copy of the template


def test_orphans_keep_or_delete(env):
    db, lid = env
    with db.connect() as conn:
        gone, kept = check(conn, lid), check(conn, lid)
        only_gone = model_entry(conn, lid, [f"ev:{gone}", "topic:math.a"])
        mixed = model_entry(conn, lid, [f"ev:{gone}", f"ev:{kept}"])
        conn.execute("DELETE FROM evidence WHERE id = ?", (gone,))
        assert rules.mark_orphans(conn, lid, now=NOW) == [only_gone]
        assert entries.orphans(conn, lid) == 1
        row = entries.get_entry(conn, lid, only_gone)
        assert row.status == "orphan" and row.refs[0].label == "已删除"
        entries.patch(conn, lid, only_gone, EntryPatch(status="active"), now=NOW)  # 「保留」
        row = entries.get_entry(conn, lid, only_gone)
        assert (row.status, row.source) == ("active", "user")
        assert [(r.kind, r.id) for r in row.refs] == [("topic", "math.a"), ("user", None)]
        conn.execute("DELETE FROM evidence WHERE id = ?", (kept,))
        assert rules.mark_orphans(conn, lid, now=NOW) == [mixed]  # the kept one is not marked again
        entries.delete(conn, lid, mixed)  # 「删除」
        assert entries.orphans(conn, lid) == 0


def test_routes_without_a_model(env):
    db, lid = env
    cons = Consolidator(db, model=lambda: None)
    app = FastAPI()
    app.include_router(memory_router(db, cons))
    with TestClient(app) as client:
        r = client.post(f"/api/learners/{lid}/entries", json={"section": "goals", "text": "下个月期中考试"})
        assert r.status_code == 200 and r.json()["source"] == "user"
        mid = r.json()["id"]
        assert client.patch(f"/api/learners/{lid}/entries/{mid}", json={"text": "期中考到 120"}).json()["text"] == \
            "期中考到 120"
        assert [e["id"] for e in client.get(f"/api/learners/{lid}/entries").json()] == [mid]
        with db.connect() as conn:
            check(conn, lid)
        est = client.post(f"/api/learners/{lid}/consolidate/estimate").json()
        assert est == {"new_evidence": 1, "cost": None, "allowed": False, "reason": "no_model"}
        r = client.post(f"/api/learners/{lid}/consolidate")
        assert r.status_code == 409 and r.json()["detail"]["reason"] == "no_model"
        assert "模型" in r.json()["detail"]["message"]
        assert client.get(f"/api/learners/{lid}/runs").json() == []
        assert client.delete(f"/api/learners/{lid}/entries/{mid}").status_code == 204
        assert client.delete(f"/api/learners/{lid}/entries/{mid}").json()["detail"]["reason"] == "no_entry"
        assert client.get("/api/learners/lr000000000000/entries").json()["detail"]["reason"] == "no_learner"


def test_the_factory_mounts_with_its_hook(env):
    db, lid = env
    service = LearnerService(db)
    app = FastAPI()
    assert mount_extras(app, LearnerMount(service=service, db=db),
                        (("tutor.learner.api_memory", "build_memory_router"),)) == ["tutor.learner.api_memory"]
    assert len(service.on_change) == 1
    with TestClient(app) as client:
        est = client.post(f"/api/learners/{lid}/consolidate/estimate").json()
    assert est["reason"] == "no_model" and est["allowed"] is False
