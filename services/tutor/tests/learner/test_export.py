"""WP10-A: export → reset → import gives the same rows; reset empties and vacuums; the retention period (V10-ARCH
§4.5, §7.2, §9.2 item 7)."""

from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import EvidenceCheck, EvidenceStudy, EvidenceTopic, LearnerCreate, LearnerPatch, LearnerSettings
from tutor.learner.api import build_learner_router
from tutor.learner.db import LearnerDB
from tutor.learner.export import export_learner, import_learner, to_markdown
from tutor.learner.ids import new_evidence_id
from tutor.learner.learners import LearnerService
from tutor.learner.retention_policy import RetentionClock, expire

T = [EvidenceTopic(topic_id="math.solid.dihedral", weight=1.0)]
TABLES = ("evidence", "topic_stats", "entries", "runs")


@pytest.fixture
def service(tmp_path) -> LearnerService:
    return LearnerService(LearnerDB(tmp_path / "learner.db"))


def fill(service: LearnerService, lid: str, now: float = 1_700_000_000.0) -> list[str]:
    ids = [new_evidence_id() for _ in range(3)]
    service.write([
        EvidenceStudy(kind="study", id=ids[0], learner_id=lid, ts=now, conn="c1", ref="study", question_id=3, topics=T),
        EvidenceCheck(kind="check", id=ids[1], learner_id=lid, ts=now + 1, conn="c1", ref="k1", poll_id="k1",
                      poll_kind="open", outcome="right", tries=1, quality=1.0, question_id=3, topics=T),
        EvidenceCheck(kind="check", id=ids[2], learner_id=lid, ts=now + 2, conn="c1", ref="k2", poll_id="k2",
                      poll_kind="open", outcome="reveal", tries=2, quality=0.0, question_id=3, topics=T)])
    with service.db.connect() as conn:
        conn.execute("INSERT INTO topic_stats (learner_id, topic_id, studied, graded, mastery, due_at, base_json) "
                     "VALUES (?, 'math.solid.dihedral', 1, 2, 0.55, ?, '{\"graded\": 4}')", (lid, now + 86400))
        conn.execute("INSERT INTO runs (id, learner_id, started_at, finished_at, status, seq_from, seq_to, ops_json) "
                     "VALUES (?, ?, ?, ?, 'done', 0, 3, ?)",
                     (f"run_{lid}", lid, now, now + 5, json.dumps([{"op": "add", "section": "stuck", "text": "二面角常卡",
                                                       "refs": [f"ev:{ids[1]}"]}])))
        conn.execute("INSERT INTO entries (id, learner_id, section, text, source, rule_key, refs_json, status, run_id, "
                     "created_at, updated_at) VALUES (?, ?, 'stuck', '二面角常卡', 'model', NULL, ?, 'active', "
                     "?, ?, ?)", (f"m_1{lid}", lid, json.dumps([f"ev:{ids[1]}", "topic:math.solid.dihedral"]), f"run_{lid}", now, now))
        conn.execute("INSERT INTO entries (id, learner_id, section, text, source, rule_key, refs_json, status, "
                     "created_at, updated_at) VALUES (?, ?, 'style', '想先听思路', 'user', NULL, '[\"user\"]', "
                     "'active', ?, ?)", (f"m_2{lid}", lid, now, now))
    service.patch(lid, LearnerPatch(settings=LearnerSettings(retention_days=90)))
    return ids


def dump(service: LearnerService, lid: str) -> dict[str, list[dict]]:
    out = {}
    with service.db.connect() as conn:
        for t in TABLES:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {t} WHERE learner_id = ? ORDER BY 1, 2", (lid,))]
            for r in rows:
                r.pop("seq", None)
                for k in [k for k in r if k.endswith("_json")]:  # the same JSON, not the same spelling
                    r[k] = json.loads(r[k]) if r[k] else r[k]
            out[t] = rows
    return out


def test_export_reset_import_gives_the_same_rows(service):
    lid = service.default_id()
    fill(service, lid)
    before = dump(service, lid)
    data = export_learner(service, lid)
    assert [e.kind for e in data.evidence] == ["study", "check", "check"] and data.topics[0].base == {"graded": 4}
    service.reset(lid, keep_profile=False)
    assert service.row_counts(lid) == {t: 0 for t in TABLES}
    with service.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM evidence_topic").fetchone()[0] == 0
    learner = import_learner(service, data.model_validate_json(data.model_dump_json()), lid)
    assert dump(service, lid) == before and learner.settings.retention_days == 90


def test_import_as_a_new_learner_mints_new_ids(service):
    lid = service.default_id()
    ids = fill(service, lid)
    data = export_learner(service, lid)
    new = import_learner(service, data, None, "new")
    assert new.id != lid and service.row_counts(new.id) == service.row_counts(lid)
    other = dump(service, new.id)
    assert not {r["id"] for r in other["evidence"]} & set(ids)
    refs = next(r for r in other["entries"] if r["source"] == "model")["refs_json"]
    assert refs[0].startswith("ev:") and refs[0][3:] in {r["id"] for r in other["evidence"]}
    assert refs[1] == "topic:math.solid.dihedral"
    assert dump(service, lid)["evidence"][0]["id"] in ids  # the original is untouched


def test_markdown_lists_entries_with_footnotes(service):
    lid = service.default_id()
    fill(service, lid)
    md = to_markdown(export_learner(service, lid))
    assert "## 常见卡点" in md and "- 二面角常卡[^2][^3]" in md and "[^1]: user" in md


def test_export_and_import_routes(service):
    app = FastAPI()
    app.include_router(build_learner_router(service))
    client = TestClient(app)
    lid = service.default_id()
    fill(service, lid)
    before = dump(service, lid)
    r = client.get(f"/api/learners/{lid}/export")
    assert r.headers["content-disposition"].startswith("attachment")
    data = r.json()
    assert client.post(f"/api/learners/{lid}/reset", json={"keep_profile": True}).status_code == 200
    assert client.post(f"/api/learners/{lid}/import", json=data).status_code == 200
    assert dump(service, lid) == before
    assert client.post(f"/api/learners/{lid}/import", json={**data, "v": 2}).status_code == 422
    assert "常见卡点" in client.get(f"/api/learners/{lid}/export?format=md").text


def test_retention_folds_then_deletes(service):
    lid = service.default_id()
    keep = service.create(LearnerCreate(name="乙")).id
    old = time.time() - 100 * 86400
    fill(service, lid, now=old)  # retention 90 days
    fill(service, keep, now=old)
    service.patch(keep, LearnerPatch(settings=LearnerSettings(retention_days=None)))
    folded, changes = [], []
    service.fold = lambda conn, l, before: folded.append((l, [r[0] for r in conn.execute(
        "SELECT id FROM evidence WHERE learner_id = ? AND ts < ?", (l, before))]))
    service.on_change.append(changes.append)
    assert expire(service) == 3
    assert folded and folded[0][0] == lid and len(folded[0][1]) == 3
    assert changes[-1].reason == "retention" and changes[-1].topics == {"math.solid.dihedral"}
    assert service.row_counts(lid)["evidence"] == 0 and service.row_counts(keep)["evidence"] == 3
    assert service.row_counts(lid)["topic_stats"] == 1  # stats and entries never expire
    clock = RetentionClock(service, every=3600)
    clock()
    assert clock.last > 0
