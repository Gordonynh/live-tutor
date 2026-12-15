"""WP10-C: the Markdown export of memory entries (DeepTutor's footnote format; docs/V10-ARCH.md §4.5)."""

from __future__ import annotations

from contracts import EntryRef, Learner, LearnerExport, MemoryEntry
from contracts.learner import EvidenceCheck
from tutor.learner import ids
from tutor.learner.document import Document, Entry, parse, render_markdown, serialize
from tutor.learner.export import to_markdown


def test_round_trip_and_shared_footnotes():
    a, b = ids.new_entry_id(), ids.new_entry_id()
    doc = Document(title="学习记忆：我", sections=[
        ("stuck", [Entry(a, "stuck", "『二面角』：近 30 天检查题 4 次对 1 次", ["ev:01J0000000000000000000000A", "topic:t1"])]),
        ("habits", [Entry(b, "habits", "常用 1.25 倍速", ["topic:t1", "user"])]),
    ])
    md = serialize(doc, {"topic:t1": "二面角", "user": "学习者自述"})
    assert "## 常见卡点" in md and f"<!--{a}-->" in md
    assert md.count("[^2]: topic:t1 二面角") == 1  # one footnote shared by both entries
    assert "- 常用 1.25 倍速[^2][^3] <!--" in md
    assert parse(md.replace("[^2][^3]", "[^2], [^3]")) == doc
    assert parse(md) == doc
    assert parse(serialize(parse(md))) == doc


def test_render_markdown_from_an_export():
    ev = EvidenceCheck(id=ids.new_evidence_id(), learner_id="lr000000000001", ts=1_800_000_000.0, ref="p1",
                       kind="check", poll_id="p1", poll_kind="choice", outcome="right", tries=2, stanza_kind="solve")
    e1 = MemoryEntry(id=ids.new_entry_id(), section="stuck", text="近 3 次检查题有 2 次第二次才答对", source="model",
                     refs=[EntryRef(kind="ev", id=ev.id), EntryRef(kind="ev", id=ids.new_evidence_id())],
                     created_at=1, updated_at=1)
    hidden = MemoryEntry(id=ids.new_entry_id(), section="habits", text="藏起来的", source="rule", status="hidden",
                         created_at=1, updated_at=1)
    data = LearnerExport(v=1, exported_at=2, learner=Learner(id="lr000000000001", name="我", created_at=1,
                                                             updated_at=1), evidence=[ev], entries=[e1, hidden])
    md = to_markdown(data)
    assert md == render_markdown(data)
    assert md.startswith("# 学习记忆：我") and "藏起来的" not in md
    assert f"[^1]: ev:{ev.id} " in md and "求解段 · 检查题 · 第 2 次答对" in md and "已删除" in md
    back = parse(md).all_entries()
    assert [(x.id, x.text, x.refs) for x in back] == [(e1.id, e1.text, [f"ev:{r.id}" for r in e1.refs])]
