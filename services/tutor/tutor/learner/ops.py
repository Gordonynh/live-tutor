# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/memory/ops.py (add / edit / delete ops, whole-batch validation before apply, edit-delete
# conflicts reject the batch). Changed: the citation syntax (ev: / topic: / user, a citation pool), 120 characters,
# fixed sections, only model entries may be edited or deleted, the guards, rows of learner.db instead of a document.
"""Atomic add / edit / delete operations on a learner's memory entries (docs/V10-ARCH.md §4.3, §6.1; WP10-C).

A batch is validated as a whole and applied only if every op passes; anything wrong rejects the entire batch and the
entries stay as they were (the model doesn't get to half-apply or contradict itself). ``parse`` turns the model's JSON
into ops, ``validate`` checks them against the current entries and the citation pool, ``apply`` writes them in the
caller's transaction. Every failure is an ``OpError`` with a reason code (for the run record and the logs) and a short
Chinese message naming the op (sent back to the model once); neither repeats entry text.

Rules: at most ``MAX_OPS`` ops; add / edit text 1–120 characters with no absolute or judging phrase
(``guards.banned``); add needs a fixed section; refs (``ev:<evidence id>`` / ``topic:<topic id>`` / ``user``) are
well formed, at least one ``ev:``, every one in the pool, no ``user`` (a model cannot speak for the learner); edit and
delete target an existing ``model`` entry (``user`` and ``rule`` entries are never touched), at most one op per
target; after the batch the learner has at most ``MAX_MODEL_ENTRIES`` model entries (or no more than before).
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Iterable

from contracts.learner import MemoryAdd, MemoryDelete, MemoryEdit

from .guards import ENTRY_TEXT_MAX, MAX_MODEL_ENTRIES, MAX_OPS, banned, clean
from .ids import is_entry_id, is_evidence_id, new_entry_id

SECTIONS: tuple[str, ...] = ("goals", "style", "habits", "stuck")
_TOPIC_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")

Op = MemoryAdd | MemoryEdit | MemoryDelete


class OpError(Exception):
    """A batch failed. ``reason``: a code (``bad_json`` ``bad_op`` ``too_many_ops`` ``too_long`` ``empty``
    ``bad_section`` ``no_refs`` ``bad_ref`` ``no_evidence_ref`` ``ref_not_in_pool`` ``not_found`` ``not_model``
    ``conflict`` ``banned`` ``too_many_entries``); ``message``: what to fix, without entry text."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class Current:
    """An existing entry as validation sees it."""

    id: str
    source: str
    status: str = "active"


@dataclass
class Applied:
    ops: list[Op]
    added: list[str] = field(default_factory=list)
    edited: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)


def parse_ref(ref: Any) -> tuple[str, str | None] | None:
    """``("ev", id)`` / ``("topic", id)`` / ``("user", None)`` of a well-formed citation, else None."""
    if not isinstance(ref, str):
        return None
    if ref == "user":
        return "user", None
    kind, sep, rid = ref.partition(":")
    if not sep:
        return None
    if kind == "ev" and is_evidence_id(rid):
        return "ev", rid
    if kind == "topic" and _TOPIC_ID.fullmatch(rid):
        return "topic", rid
    return None


def _strip_fence(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


def parse(text: str) -> list[Op]:
    """The model's reply ``{"ops": [...]}`` (a code fence around it is tolerated) → ops. Length, section and type
    errors are reported with reason codes before the contract types see them."""
    try:
        data = json.loads(_strip_fence(text))
    except ValueError:
        raise OpError("bad_json", "回答不是一个 JSON 对象，只输出 {\"ops\": [...]}") from None
    if not isinstance(data, dict) or not isinstance(data.get("ops"), list):
        raise OpError("bad_json", "回答要是 {\"ops\": [...]} 这样的 JSON 对象")
    raw = data["ops"]
    if len(raw) > MAX_OPS:
        raise OpError("too_many_ops", f"一次最多 {MAX_OPS} 条操作，这次有 {len(raw)} 条")
    ops: list[Op] = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict) or item.get("op") not in ("add", "edit", "delete"):
            raise OpError("bad_op", f"第 {i} 条操作的 op 只能是 add、edit、delete")
        kind = item["op"]
        text_key = {"add": "text", "edit": "new_text", "delete": "reason"}[kind]
        value = item.get(text_key, "")
        if not isinstance(value, str):
            raise OpError("bad_op", f"第 {i} 条操作的 {text_key} 要是字符串")
        if len(value) > ENTRY_TEXT_MAX:
            raise OpError("too_long", f"第 {i} 条操作的 {text_key} 超过 {ENTRY_TEXT_MAX} 字")
        if kind != "delete" and not value.strip():
            raise OpError("empty", f"第 {i} 条操作的 {text_key} 是空的")
        if kind == "add" and item.get("section") not in SECTIONS:
            raise OpError("bad_section", f"第 {i} 条操作的 section 只能是 {'、'.join(SECTIONS)}")
        refs_key = {"add": "refs", "edit": "new_refs"}.get(kind)
        if refs_key and not (isinstance(item.get(refs_key), list) and all(isinstance(r, str) for r in item[refs_key])):
            raise OpError("bad_op", f"第 {i} 条操作的 {refs_key} 要是字符串列表")
        try:
            if kind == "add":
                ops.append(MemoryAdd(op="add", section=item["section"], text=value, refs=list(item["refs"])))
            elif kind == "edit":
                ops.append(MemoryEdit(op="edit", target_id=str(item.get("target_id", "")), new_text=value,
                                      new_refs=list(item["new_refs"])))
            else:
                ops.append(MemoryDelete(op="delete", target_id=str(item.get("target_id", "")), reason=value))
        except ValueError:
            raise OpError("bad_op", f"第 {i} 条操作的字段不对") from None
    return ops


def _check_refs(i: int, refs: list[str], pool: set[str]) -> None:
    if not refs:
        raise OpError("no_refs", f"第 {i} 条操作没有引用")
    has_ev = False
    for ref in refs:
        parsed = parse_ref(ref)
        if parsed is None or parsed[0] == "user":
            raise OpError("bad_ref", f"第 {i} 条操作有格式不对的引用（只许 ev:<id> 或 topic:<id>）")
        if ref not in pool:
            raise OpError("ref_not_in_pool", f"第 {i} 条操作引用了引用池以外的 id")
        has_ev = has_ev or parsed[0] == "ev"
    if not has_ev:
        raise OpError("no_evidence_ref", f"第 {i} 条操作至少要引一条 ev:")


def _check_text(i: int, text: str) -> None:
    if not text.strip() or len(text) > ENTRY_TEXT_MAX:
        raise OpError("too_long" if text.strip() else "empty", f"第 {i} 条操作的文字要在 1 到 {ENTRY_TEXT_MAX} 字之间")
    phrase = banned(text)
    if phrase is not None:
        raise OpError("banned", f"第 {i} 条操作用了绝对化或评价人的词，改成对冲的、只说行为与结果的说法")


def validate(current: Iterable[Current], ops: list[Op], pool: Iterable[str], *,
             max_ops: int = MAX_OPS, max_model: int = MAX_MODEL_ENTRIES) -> None:
    """Raise ``OpError`` unless the whole batch may be applied to ``current`` (every entry of the learner)."""
    entries = {c.id: c for c in current}
    pool = set(pool)
    if len(ops) > max_ops:
        raise OpError("too_many_ops", f"一次最多 {max_ops} 条操作，这次有 {len(ops)} 条")
    touched: dict[str, str] = {}
    model_count = before = sum(1 for c in entries.values() if c.source == "model")
    for i, op in enumerate(ops, 1):
        if isinstance(op, MemoryAdd):
            if op.section not in SECTIONS:
                raise OpError("bad_section", f"第 {i} 条操作的 section 不对")
            _check_text(i, op.text)
            _check_refs(i, op.refs, pool)
            model_count += 1
            continue
        target = op.target_id
        if not is_entry_id(target) or target not in entries:
            raise OpError("not_found", f"第 {i} 条操作的 target_id 不是现有的条目")
        if entries[target].source != "model":
            raise OpError("not_model", f"第 {i} 条操作想改删学习者自己写的或规则生成的条目，只能改删 model 条目")
        if target in touched:
            raise OpError("conflict", f"第 {i} 条操作与第 {touched[target]} 条操作改删同一个条目")
        touched[target] = str(i)
        if isinstance(op, MemoryEdit):
            _check_text(i, op.new_text)
            _check_refs(i, op.new_refs, pool)
        else:
            model_count -= 1
    if model_count > max_model and model_count > before:  # a batch that does not grow an oversized set may pass
        raise OpError("too_many_entries", f"整理后 model 条目会有 {model_count} 条，最多 {max_model} 条：先删除或合并")


def current_entries(conn: sqlite3.Connection, lid: str) -> list[Current]:
    return [Current(r["id"], r["source"], r["status"]) for r in conn.execute(
        "SELECT id, source, status FROM entries WHERE learner_id = ?", (lid,))]


def apply(conn: sqlite3.Connection, lid: str, ops: list[Op], pool: Iterable[str], *, run_id: str | None,
          now: float) -> Applied:
    """Validate against the rows in this transaction, then write the batch (texts cleaned; a model entry starts
    ``active``). Raises ``OpError`` with nothing written."""
    validate(current_entries(conn, lid), ops, pool)
    out = Applied(ops=list(ops))
    for op in ops:
        if isinstance(op, MemoryAdd):
            eid = new_entry_id()
            conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, status, run_id, "
                         "created_at, updated_at) VALUES (?, ?, ?, ?, 'model', ?, 'active', ?, ?, ?)",
                         (eid, lid, op.section, clean(op.text), json.dumps(list(dict.fromkeys(op.refs))), run_id,
                          now, now))
            out.added.append(eid)
        elif isinstance(op, MemoryEdit):
            conn.execute("UPDATE entries SET text = ?, refs_json = ?, status = 'active', run_id = ?, updated_at = ? "
                         "WHERE id = ? AND learner_id = ? AND source = 'model'",
                         (clean(op.new_text), json.dumps(list(dict.fromkeys(op.new_refs))), run_id, now,
                          op.target_id, lid))
            out.edited.append(op.target_id)
        else:
            conn.execute("DELETE FROM entries WHERE id = ? AND learner_id = ? AND source = 'model'",
                         (op.target_id, lid))
            out.deleted.append(op.target_id)
    return out


__all__ = ["Applied", "Current", "Op", "OpError", "SECTIONS", "apply", "current_entries", "parse", "parse_ref",
           "validate"]
