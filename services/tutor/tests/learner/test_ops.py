"""WP10-C: memory ops, validated as a whole batch (docs/V10-ARCH.md §4.3, §6.1; DeepTutor ops.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts.learner import MemoryAdd, MemoryDelete, MemoryEdit
from tutor.learner import ids
from tutor.learner.db import LearnerDB
from tutor.learner.ops import Current, OpError, apply, parse, parse_ref, validate

EV1, EV2, EV3 = (ids.new_evidence_id() for _ in range(3))
POOL = {f"ev:{EV1}", f"ev:{EV2}", "topic:math.solid.dihedral"}
M1, M2, U1, R1 = (ids.new_entry_id() for _ in range(4))
CURRENT = [Current(M1, "model"), Current(M2, "model"), Current(U1, "user"), Current(R1, "rule")]


def add(text="近 3 次检查题有 2 次看了答案", refs=None, section="stuck"):
    return MemoryAdd(op="add", section=section, text=text, refs=refs or [f"ev:{EV1}", "topic:math.solid.dihedral"])


def edit(target=M1, text="近 5 次检查题有 3 次看了答案", refs=None):
    return MemoryEdit(op="edit", target_id=target, new_text=text, new_refs=refs or [f"ev:{EV2}"])


def test_refs():
    assert parse_ref(f"ev:{EV1}") == ("ev", EV1)
    assert parse_ref("topic:math.a-b_c") == ("topic", "math.a-b_c")
    assert parse_ref("user") == ("user", None)
    for bad in ("ev:xyz", "notebook:abc", "chat", "topic:", "ev:", 3, f"ev:{EV1} "):
        assert parse_ref(bad) is None


def test_a_good_batch_passes():
    validate(CURRENT, [add(), edit(), MemoryDelete(op="delete", target_id=M2, reason="被新记录推翻")], POOL)


@pytest.mark.parametrize("ops, reason", [
    ([add(refs=[f"ev:{EV3}"])], "ref_not_in_pool"),
    ([add(refs=["topic:math.solid.dihedral"])], "no_evidence_ref"),
    ([add(refs=["user", f"ev:{EV1}"])], "bad_ref"),
    ([add(refs=["chat:abc"])], "bad_ref"),
    ([edit(target=U1)], "not_model"),
    ([MemoryDelete(op="delete", target_id=R1, reason="")], "not_model"),
    ([edit(target=ids.new_entry_id())], "not_found"),
    ([add(text="他总是在思路段卡住")], "banned"),
    ([add(text="对二面角有天赋")], "banned"),
    ([edit(), MemoryDelete(op="delete", target_id=M1, reason="")], "conflict"),
    ([MemoryDelete(op="delete", target_id=M1, reason=""), edit()], "conflict"),
    ([add()] * 9, "too_many_ops"),
])
def test_bad_batches_are_rejected_whole(ops, reason):
    with pytest.raises(OpError) as e:
        validate(CURRENT, ops, POOL)
    assert e.value.reason == reason


def test_model_entry_budget():
    many = [Current(ids.new_entry_id(), "model") for _ in range(29)]
    validate(many, [add()], POOL)
    with pytest.raises(OpError) as e:
        validate(many, [add(), add()], POOL)
    assert e.value.reason == "too_many_entries"
    validate(many, [add(), add(), MemoryDelete(op="delete", target_id=many[0].id, reason="")], POOL)
    over = many + [Current(ids.new_entry_id(), "model") for _ in range(3)]  # 32: may shrink or stay, not grow
    validate(over, [], POOL)
    validate(over, [add(), MemoryDelete(op="delete", target_id=over[0].id, reason="")], POOL)
    with pytest.raises(OpError):
        validate(over, [add()], POOL)


@pytest.mark.parametrize("text, reason", [
    ("not json", "bad_json"),
    ('{"facts": []}', "bad_json"),
    ('{"ops": [{"op": "merge"}]}', "bad_op"),
    (json.dumps({"ops": [{"op": "add", "section": "stuck", "text": "长" * 121, "refs": []}]}), "too_long"),
    (json.dumps({"ops": [{"op": "add", "section": "other", "text": "x", "refs": []}]}), "bad_section"),
    (json.dumps({"ops": [{"op": "add", "section": "stuck", "text": " ", "refs": []}]}), "empty"),
    (json.dumps({"ops": [{"op": "add", "section": "stuck", "text": "x", "refs": "ev:1"}]}), "bad_op"),
    (json.dumps({"ops": [{"op": "delete", "target_id": "m_x"}] * 9}), "too_many_ops"),
])
def test_parse_errors(text, reason):
    with pytest.raises(OpError) as e:
        parse(text)
    assert e.value.reason == reason


def test_parse_tolerates_a_fence():
    body = json.dumps({"ops": [{"op": "add", "section": "habits", "text": "近 3 节课常用 1.25 倍速",
                                "refs": [f"ev:{EV1}"]}]}, ensure_ascii=False)
    ops = parse(f"```json\n{body}\n```")
    assert ops == [MemoryAdd(op="add", section="habits", text="近 3 节课常用 1.25 倍速", refs=[f"ev:{EV1}"])]
    assert parse('{"ops": []}') == []


def test_apply_writes_and_cleans(tmp_path: Path):
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    lid = db.default_learner_id()
    with db.connect() as conn:
        for mid, source in ((M1, "model"), (M2, "model"), (U1, "user")):
            conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, created_at, "
                         "updated_at) VALUES (?, ?, 'stuck', 'old', ?, '[]', 1, 1)", (mid, lid, source))
        done = apply(conn, lid, [add(text="近 3 次<b>看了答案</b>"), edit(),
                                 MemoryDelete(op="delete", target_id=M2, reason="")], POOL, run_id="run_x", now=5.0)
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM entries")}
    assert len(done.added) == 1 and done.edited == [M1] and done.deleted == [M2]
    new = rows[done.added[0]]
    assert new["source"] == "model" and new["run_id"] == "run_x" and "<" not in new["text"]
    assert json.loads(new["refs_json"]) == [f"ev:{EV1}", "topic:math.solid.dihedral"]
    assert rows[M1]["text"] == "近 5 次检查题有 3 次看了答案" and M2 not in rows and rows[U1]["text"] == "old"
    with db.connect() as conn:
        before = conn.execute("SELECT * FROM entries ORDER BY id").fetchall()
        with pytest.raises(OpError):
            apply(conn, lid, [add(), edit(target=U1)], POOL, run_id="run_y", now=6.0)
        assert conn.execute("SELECT * FROM entries ORDER BY id").fetchall() == before
