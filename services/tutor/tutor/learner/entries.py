"""Memory entries: list, write, edit, hide, delete, and what an orphan becomes (docs/V10-ARCH.md §4.3, §4.5; WP10-C).

Rows of ``entries`` (``refs_json`` holds citation strings ``ev:<id>`` / ``topic:<id>`` / ``user``, the syntax of
``ops.py``, ``rules.py`` and the export). ``list_entries`` turns them into ``MemoryEntry`` with each ``EntryRef``
labelled for the page (date, question label, stanza, kind and result of the cited evidence; the topic's name) and its
age in days; a citation whose evidence is gone keeps its kind and id with the label 「已删除」.

Who may change what (§4.3): the learner may edit, hide and delete every entry; editing the text or the section makes
the entry the learner's (``source = user``; a rule entry keeps its ``rule_key``, so the template never writes a second
copy). An ``orphan`` (all its evidence deleted, marked by ``rules.mark_orphans``) is kept with ``status: active``: the
dead citations are dropped, ``user`` is added and the entry becomes the learner's, so the next deletion does not mark it
again; or it is deleted. Nothing here logs entry text.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable

from contracts.learner import EntryCreate, EntryPatch, EntryRef, MemoryEntry

from .guards import ENTRY_TEXT_MAX, clean
from .ids import new_entry_id
from .learners import LearnerError
from .ops import parse_ref

KIND_NAMES = {"study": "学题", "play": "播放", "ask": "提问", "check": "检查题", "self": "自评"}
STANZA_NAMES = {"read": "读题段", "idea": "思路段", "solve": "求解段", "verify": "检验段", "recap": "小结段"}
SELF_NAMES = {"understood": "听懂了", "unsure": "还不太懂", "known": "本来就会"}
DAY_S = 86400.0


def refs_of(raw: str | None) -> list[str]:
    """Citation strings of a ``refs_json`` value (dicts ``{kind, id}`` are turned into strings)."""
    try:
        data: Any = json.loads(raw or "[]")
    except ValueError:
        return []
    out: list[str] = []
    for r in data if isinstance(data, list) else []:
        if isinstance(r, str):
            s = r
        elif isinstance(r, dict) and r.get("kind") in ("ev", "topic", "user"):
            s = "user" if r["kind"] == "user" else f"{r['kind']}:{r.get('id')}"
        else:
            continue
        if parse_ref(s) is not None and s not in out:
            out.append(s)
    return out


def outcome_text(row: Any) -> str:
    kind = row["kind"]
    if kind == "check":
        out, data = row["outcome"], json.loads(row["data_json"] or "{}")
        if out == "right":
            tries = int(data.get("tries") or 1)
            return "答对" if tries <= 1 else f"第 {tries} 次答对"
        return {"reveal": "看了答案", "timeout": "超时", "skipped": "跳过"}.get(out, "")
    if kind == "self":
        return SELF_NAMES.get(row["outcome"] or "", "")
    return ""


def evidence_label(row: Any, question_label: Callable[[int], str | None] | None = None) -> str:
    """``12-03 · 第 5 题 · 思路段 · 提问`` (no words, no question text)."""
    parts = [time.strftime("%m-%d", time.localtime(row["ts"]))]
    if row["question_id"] is not None and question_label is not None:
        try:
            lab = question_label(int(row["question_id"]))
        except Exception:  # noqa: BLE001 - a label is decoration
            lab = None
        if lab:
            parts.append(lab)
    if row["stanza_kind"] in STANZA_NAMES:
        parts.append(STANZA_NAMES[row["stanza_kind"]])
    parts.append(KIND_NAMES.get(row["kind"], row["kind"]))
    res = outcome_text(row)
    if res:
        parts.append(res)
    return " · ".join(parts)


def _topic_name(tid: str) -> str:
    try:
        from .stats import topic_name

        return topic_name(tid)
    except Exception:  # noqa: BLE001
        return tid


def _rows(conn: sqlite3.Connection, lid: str, ids: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in range(0, len(ids), 400):
        chunk = ids[k:k + 400]
        for r in conn.execute(f"SELECT id, ts, kind, question_id, stanza_kind, outcome, data_json FROM evidence "
                              f"WHERE learner_id = ? AND id IN ({','.join('?' * len(chunk))})", (lid, *chunk)):
            out[r["id"]] = r
    return out


def to_entries(conn: sqlite3.Connection, lid: str, rows: list[Any], *, now: float | None = None,
               question_label: Callable[[int], str | None] | None = None) -> list[MemoryEntry]:
    now = time.time() if now is None else now
    all_refs = {r["id"]: refs_of(r["refs_json"]) for r in rows}
    ev_ids = sorted({s[3:] for refs in all_refs.values() for s in refs if s.startswith("ev:")})
    evs = _rows(conn, lid, ev_ids)
    labels: dict[int, str | None] = {}

    def qlabel(qid: int) -> str | None:
        if question_label is None:
            return None
        if qid not in labels:
            labels[qid] = question_label(qid)
        return labels[qid]

    out = []
    for r in rows:
        refs: list[EntryRef] = []
        for s in all_refs[r["id"]]:
            kind, _, rid = s.partition(":")
            if kind == "user":
                refs.append(EntryRef(kind="user", label="学习者自述"))
            elif kind == "topic":
                refs.append(EntryRef(kind="topic", id=rid, label=_topic_name(rid)))
            else:
                ev = evs.get(rid)
                if ev is None:
                    refs.append(EntryRef(kind="ev", id=rid, label="已删除"))
                else:
                    refs.append(EntryRef(kind="ev", id=rid, label=evidence_label(ev, qlabel),
                                         days_ago=max(0, int((now - ev["ts"]) // DAY_S))))
        out.append(MemoryEntry(id=r["id"], section=r["section"], text=r["text"][:ENTRY_TEXT_MAX], source=r["source"],
                               rule_key=r["rule_key"], refs=refs, status=r["status"], run_id=r["run_id"],
                               created_at=r["created_at"], updated_at=r["updated_at"]))
    return out


SECTION_ORDER = {"goals": 0, "style": 1, "habits": 2, "stuck": 3}


def _known(conn: sqlite3.Connection, lid: str) -> None:
    if conn.execute("SELECT 1 FROM learners WHERE id = ?", (lid,)).fetchone() is None:
        raise LearnerError(404, "no_learner", "没有这个学习者")


def _row(conn: sqlite3.Connection, lid: str, mid: str) -> Any:
    _known(conn, lid)
    row = conn.execute("SELECT * FROM entries WHERE id = ? AND learner_id = ?", (mid, lid)).fetchone()
    if row is None:
        raise LearnerError(404, "no_entry", "没有这条记忆")
    return row


def list_entries(conn: sqlite3.Connection, lid: str, *, now: float | None = None,
                 question_label: Callable[[int], str | None] | None = None) -> list[MemoryEntry]:
    """Every entry of the learner (hidden and orphan ones too), by section, oldest first."""
    _known(conn, lid)
    rows = conn.execute("SELECT * FROM entries WHERE learner_id = ? ORDER BY created_at, id", (lid,)).fetchall()
    rows.sort(key=lambda r: SECTION_ORDER.get(r["section"], 9))
    return to_entries(conn, lid, rows, now=now, question_label=question_label)


def get_entry(conn: sqlite3.Connection, lid: str, mid: str, *, now: float | None = None,
              question_label: Callable[[int], str | None] | None = None) -> MemoryEntry:
    return to_entries(conn, lid, [_row(conn, lid, mid)], now=now, question_label=question_label)[0]


def create(conn: sqlite3.Connection, lid: str, body: EntryCreate, *, now: float | None = None) -> str:
    """A learner's own entry (``source = user``, cites ``user``)."""
    _known(conn, lid)
    now = time.time() if now is None else now
    text = clean(body.text)
    if not text:
        raise LearnerError(422, "empty", "条目不能是空的")
    mid = new_entry_id()
    conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, status, created_at, "
                 "updated_at) VALUES (?, ?, ?, ?, 'user', ?, 'active', ?, ?)",
                 (mid, lid, body.section, text, json.dumps(["user"]), now, now))
    return mid


def _live_refs(conn: sqlite3.Connection, lid: str, refs: list[str]) -> list[str]:
    ev = [s[3:] for s in refs if s.startswith("ev:")]
    alive = set(_rows(conn, lid, ev)) if ev else set()
    out = [s for s in refs if not s.startswith("ev:") or s[3:] in alive]
    return out if "user" in out else out + ["user"]


def patch(conn: sqlite3.Connection, lid: str, mid: str, body: EntryPatch, *, now: float | None = None) -> None:
    row = _row(conn, lid, mid)
    now = time.time() if now is None else now
    text, section, source, status = row["text"], row["section"], row["source"], row["status"]
    refs = refs_of(row["refs_json"])
    if body.text is not None:
        new = clean(body.text)
        if not new:
            raise LearnerError(422, "empty", "条目不能是空的")
        if new != text:
            text, source = new, "user"
    if body.section is not None and body.section != section:
        section, source = body.section, "user"
    if body.status is not None:
        status = body.status
    if row["status"] == "orphan" and (status == "active" or source != row["source"]):
        status, source, refs = "active", "user", _live_refs(conn, lid, refs)  # 「保留」: now the learner's
    if source == "user" and row["source"] != "user" and "user" not in refs:
        refs = refs + ["user"]
    conn.execute("UPDATE entries SET text = ?, section = ?, source = ?, status = ?, refs_json = ?, updated_at = ? "
                 "WHERE id = ?", (text, section, source, status, json.dumps(refs), now, mid))


def delete(conn: sqlite3.Connection, lid: str, mid: str) -> None:
    _row(conn, lid, mid)
    conn.execute("DELETE FROM entries WHERE id = ?", (mid,))


def orphans(conn: sqlite3.Connection, lid: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM entries WHERE learner_id = ? AND status = 'orphan'",
                            (lid,)).fetchone()[0])


__all__ = ["KIND_NAMES", "STANZA_NAMES", "create", "delete", "evidence_label", "get_entry", "list_entries",
           "orphans", "outcome_text", "patch", "refs_of", "to_entries"]
