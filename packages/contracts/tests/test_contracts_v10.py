"""v1.0 contracts (WP10-0; docs/V10-ARCH.md §8; handoff docs/handoff/V10-0.md): the learner profile and memory types,
and the three optional session fields."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"

CAPS = {"aec": True, "route": "local", "asr": "speech", "vad": "rms"}
EV = TypeAdapter(c.Evidence)
OP = TypeAdapter(c.MemoryOp)


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def common(kind: str, **kw) -> dict:
    return {"id": "01JF0000000000000000000000", "learner_id": "lr0123456789ab", "ts": 1.5e9, "kind": kind,
            "ref": kind, **kw}


# ------------------------------------------------------------------ session: optional fields keep old bytes


def test_greet_and_pos_without_new_fields_keep_their_bytes():
    greet = c.Greet(t="greet", lesson_id="L1", caps=c.ClientCaps(**CAPS))
    assert greet.model_dump_json() == ('{"t":"greet","lesson_id":"L1","caps":{"aec":true,"route":"local",'
                                       '"asr":"speech","vad":"rms"}}')
    pos = c.Pos(t="pos", stanza="s1", utt="s1.u1", ms=120, state="playing")
    assert pos.model_dump_json() == '{"t":"pos","stanza":"s1","utt":"s1.u1","ms":120,"state":"playing"}'


def test_greet_and_pos_carry_the_new_fields():
    up = TypeAdapter(c.UpMsg)
    g = up.validate_python({"t": "greet", "lesson_id": "L1", "caps": CAPS, "learner": "lr0123456789ab",
                            "chat": "s42"})
    assert (g.learner, g.chat) == ("lr0123456789ab", "s42")
    assert json.loads(g.model_dump_json())["chat"] == "s42"
    p = up.validate_python({"t": "pos", "stanza": None, "utt": None, "ms": 0, "state": "paused", "rate": 1.25})
    assert p.rate == 1.25
    with pytest.raises(ValidationError):
        up.validate_python({"t": "pos", "stanza": None, "utt": None, "ms": 0, "state": "paused", "rate": 0})
    jsonschema.validate({"t": "greet", "lesson_id": "L1", "caps": CAPS, "learner": "lr1"}, schema("up-msg"))


# ------------------------------------------------------------------ learner


def test_learner_defaults_and_limits():
    lr = c.Learner(id="lr0123456789ab", name="我", default=True, created_at=1, updated_at=1)
    assert lr.settings.keep_words and not lr.settings.paused
    assert lr.settings.retention_days == 365 and lr.settings.daily_cap is None
    assert lr.profile.subjects == [] and lr.prefs.speed is None
    with pytest.raises(ValidationError):
        c.LearnerProfile(goal="x" * 81)
    with pytest.raises(ValidationError):
        c.LearnerProfile(style="思路先行")
    with pytest.raises(ValidationError):
        c.LearnerSettings(retention_days=60)
    with pytest.raises(ValidationError):
        c.LearnerCreate(name="")
    assert c.LearnerSettings(retention_days=None).retention_days is None
    patch = c.LearnerPatch.model_validate({"prefs": {"speed": 1.25, "poll_wait_scale": 1.5}})
    assert patch.prefs.speed == 1.25 and patch.profile is None
    with pytest.raises(ValidationError):
        c.LearnerProfile.model_validate({"age": 15})  # no age field, unknown keys are errors
    jsonschema.validate(json.loads(lr.model_dump_json()), schema("learner"))


# ------------------------------------------------------------------ evidence


def test_evidence_is_a_union_on_kind():
    rows = [
        common("study", paper_id="pp0123456789ab"),
        common("play", seen=["s1", "s2"], furthest="s2", replays=1, skipped=["s3"], read_skipped=True, rate=1.25,
               listen_ms=90_000),
        common("ask", ref="3", turn=3, stanza="s2", stanza_kind="idea", mode="voice", words="为什么作这条辅助线",
               answer_by="qa", topics=[{"topic_id": "math.solid.dihedral", "weight": 1}]),
        common("check", ref="k1", poll_id="k1", poll_kind="choice", outcome="right", tries=1, quality=1.0, pick="B",
               question_id=17, subject="math"),
        common("self", value="unsure", quality=0.2),
    ]
    parsed = [EV.validate_python(r) for r in rows]
    assert [type(p).__name__ for p in parsed] == ["EvidenceStudy", "EvidencePlay", "EvidenceAsk", "EvidenceCheck",
                                                  "EvidenceSelf"]
    page = c.EvidencePage(items=parsed, next=None)
    jsonschema.validate(json.loads(page.model_dump_json()), schema("evidence-page"))
    assert c.EvidencePage.model_validate_json(page.model_dump_json()) == page


@pytest.mark.parametrize("bad", [
    common("poll"),                                                                  # not a kind
    common("check", poll_id="k1", poll_kind="open", outcome="wrong", tries=1),       # wrong is not an end of a poll
    common("check", poll_id="k1", poll_kind="open", outcome="right", tries=1, quality=1.2),
    common("ask", turn=1, mode="voice", words="字" * (c.WORDS_MAX + 1)),
    common("self", value="understood", answer="x"),                                  # no answer text is ever kept
    common("study", topics=[{"topic_id": f"t{i}", "weight": 0.5} for i in range(6)]),
])
def test_evidence_rejects(bad):
    with pytest.raises(ValidationError):
        EV.validate_python(bad)


def test_self_report_and_evidence_delete_need_a_target():
    assert c.SelfReport(question_id=17, value="known").value == "known"
    assert c.SelfReport(lesson_id="L1", value="understood").question_id is None
    with pytest.raises(ValidationError):
        c.SelfReport(value="unsure")
    assert c.EvidenceDelete(before=10).after is None
    assert c.EvidenceDelete(question_id=3, after=1, before=2).question_id == 3
    with pytest.raises(ValidationError):
        c.EvidenceDelete()


# ------------------------------------------------------------------ stats, entries, ops, runs


def test_topic_stat_and_entries():
    ts = c.TopicStat(topic_id="math.solid.dihedral", name="二面角", graded=4, mastery=0.35, state="weak")
    assert ts.risk is None
    with pytest.raises(ValidationError):
        c.TopicStat(topic_id="t", name="t", state="ready")
    jsonschema.validate([json.loads(ts.model_dump_json())], schema("topic-stat-list"))

    entry = c.MemoryEntry(id="m_01JF0000000000000000000000", section="stuck", text="近 10 节课有 7 次在思路段提问",
                          source="rule", rule_key="ask.idea", created_at=1, updated_at=1,
                          refs=[{"kind": "topic", "id": "math.solid.dihedral", "label": "二面角"},
                                {"kind": "ev", "id": "01JF0000000000000000000000", "days_ago": 6}])
    assert entry.status == "active"
    jsonschema.validate([json.loads(entry.model_dump_json())], schema("memory-entry-list"))
    with pytest.raises(ValidationError):
        c.EntryCreate(section="stuck", text="x" * (c.ENTRY_TEXT_MAX + 1))
    with pytest.raises(ValidationError):
        c.EntryPatch(status="orphan")  # only the tutor makes an entry an orphan
    with pytest.raises(ValidationError):
        c.EntryRef(kind="system")


def test_memory_ops_and_runs():
    ops = [OP.validate_python(o) for o in (
        {"op": "add", "section": "habits", "text": "近 5 节课常用 1.25 倍速", "refs": ["ev:01JF0000000000000000000000"]},
        {"op": "edit", "target_id": "m_01JF0000000000000000000000", "new_text": "…", "new_refs": ["user"]},
        {"op": "delete", "target_id": "m_01JF0000000000000000000000", "reason": "重复"},
    )]
    assert [o.op for o in ops] == ["add", "edit", "delete"]
    with pytest.raises(ValidationError):
        OP.validate_python({"op": "merge", "target_id": "m_1"})
    run = c.ConsolidateRun(id="run_1", status="done", started_at=1, finished_at=2, seq_from=0, seq_to=12, ops=ops,
                           cost=c.Cost(amount=0.01, unit="cny"))
    jsonschema.validate(json.loads(run.model_dump_json()), schema("consolidate-run"))
    with pytest.raises(ValidationError):
        c.ConsolidateRun(id="run_1", status="ready", started_at=1)
    est = c.ConsolidateEstimate(new_evidence=0, allowed=False, reason="no_new_evidence")
    assert est.cost is None


# ------------------------------------------------------------------ uses and export


def test_overview_primer_recommendation():
    ov = c.LearnerOverview()
    assert ov.counts.evidence == 0 and ov.weak == []
    jsonschema.validate(json.loads(ov.model_dump_json()), schema("learner-overview"))
    with pytest.raises(ValidationError):
        c.Primer(lines=[])
    q = {"id": 17, "paper_id": "pp0123456789ab", "ord": 16, "label": "17", "qtype": "answer", "excerpt": "如图",
         "prep": "ready"}
    rec = c.Recommendation.model_validate({"question": q, "score": 1.2, "reasons": ["「二面角」检查题 3 次对 1 次"]})
    jsonschema.validate([json.loads(rec.model_dump_json())], schema("recommendation-list"))
    with pytest.raises(ValidationError):
        c.Recommendation.model_validate({"question": q, "score": 1, "reasons": []})


def test_export_round_trip_and_version():
    lr = {"id": "lr0123456789ab", "name": "我", "default": True, "created_at": 1, "updated_at": 2}
    doc = {"v": 1, "exported_at": 3, "learner": lr,
           "evidence": [common("self", value="known", quality=0.8)],
           "topics": [{"topic_id": "math.seq.sum", "graded": 1, "mastery": 0.5, "base": {"graded": 2}}],
           "entries": [], "runs": []}
    ex = c.LearnerExport.model_validate(doc)
    assert c.LearnerExport.model_validate_json(ex.model_dump_json()) == ex
    jsonschema.validate(json.loads(ex.model_dump_json()), schema("learner-export"))
    with pytest.raises(ValidationError):
        c.LearnerExport.model_validate({**doc, "v": 2})


# ------------------------------------------------------------------ generation


def test_roots_and_ts():
    stems = {"learner", "learner-overview", "topic-stat-list", "evidence-page", "memory-entry-list",
             "consolidate-run", "recommendation-list", "learner-export"}
    assert stems <= set(gen.ROOTS)
    for stem in stems:
        assert (SCHEMA / f"{stem}.schema.json").exists()
    ts = TS.read_text(encoding="utf-8")
    for line in ('export type Evidence = EvidenceStudy | EvidencePlay | EvidenceAsk | EvidenceCheck | EvidenceSelf;',
                 'export type MemoryOp = MemoryAdd | MemoryEdit | MemoryDelete;',
                 'export type TopicState = "weak" | "maybe_weak" | "due" | "ok" | "mastered";',
                 "export interface LearnerExport {", "export const WORDS_MAX = 300;"):
        assert line in ts
    run = ts.split("export interface ConsolidateRun {", 1)[1].split("\n}", 1)[0]
    assert "status: ConsolidateStatus;" in run
    queue_job = ts.split("export interface QueueJob {", 1)[1].split("\n}", 1)[0]
    assert "ConsolidateStatus" not in queue_job
