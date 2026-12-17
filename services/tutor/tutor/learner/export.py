"""Export and import of one learner (docs/V10-ARCH.md §4.5; WP10-A).

``export_learner`` → ``LearnerExport`` (v 1): the learner, its evidence (oldest first), topic stats (whole rows, with
the folded ``base``), memory entries and consolidation runs. ``to_markdown``: the entries with footnote citations
(WP10-C's ``document.render_markdown`` when it exists, else a plain rendering here).

``import_learner(service, data, lid, mode)``: only this project's JSON (validated as ``LearnerExport`` before this
is called). ``replace`` (default) replaces everything of learner ``lid`` (its name is kept, profile / prefs /
settings come from the file); ``new`` makes a new learner. Ids are kept unless another learner already holds them,
then every id is minted again and the citations (``ev:<id>``) follow. ``seq`` is given again by the trigger, in the
file's order. Entries store their citations as strings ``ev:<id>`` / ``topic:<id>`` / ``user`` in ``refs_json``.

v1.3 (docs/V13-ARCH.md §4.5; WP13-7): ``mastery`` holds the learner's guided-learning rows (``MasteryExport``, the
0002 tables without leases; absent when the learner has none). ``replace`` replaces them too (a file without
``mastery`` leaves the learner with none); a path or question id another learner holds gets a fresh id (exact JSON
string values are rewritten, nothing else), and a session membership another path already claims is left out.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from typing import Any

from contracts import ConsolidateRun, EntryRef, LearnerExport, MasteryExport, MemoryEntry, TopicStatRecord

from . import evidence as ev
from .db import insert_learner
from .ids import new_entry_id, new_evidence_id, new_run_id
from .learners import EvidenceChange, LearnerError

log = logging.getLogger("tutor.learner")

_STAT_COLS = ("studied", "lessons", "listen_ms", "graded", "mastery", "stability", "difficulty", "risk", "due_at",
              "asks_30d", "replays_30d", "skips", "last_ts")


# MasteryExport field -> (table, columns without learner_id, order)
MASTERY_TABLES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "paths": ("mastery_paths", ("path_id", "state_json", "revision", "created_at", "updated_at", "owner_session_id"),
              "created_at, path_id"),
    "topics": ("mastery_topic_meta", ("path_id", "goal", "description", "emoji", "map_seed", "status", "topic_id",
                                      "rule_tags_json", "created_at", "updated_at"), "path_id"),
    "sessions": ("mastery_path_sessions", ("path_id", "session_id", "created_at", "last_seen_at"),
                 "path_id, session_id"),
    "interactions": ("mastery_interactions", ("interaction_id", "path_id", "status", "question_json", "session_id",
                                              "turn_id", "user_answer", "result_json", "created_at", "updated_at"),
                     "created_at, interaction_id"),
    "events": ("mastery_events", ("path_id", "revision", "event_type", "payload_json", "session_id", "turn_id",
                                  "created_at"), "id"),
    "evidence": ("mastery_learning_evidence", ("path_id", "ordinal", "knowledge_point_id", "timestamp", "source",
                                               "assessment_type", "result", "quality", "session_id", "turn_id",
                                               "evidence_json"), "path_id, ordinal"),
}


def _export_mastery(conn: sqlite3.Connection, lid: str) -> MasteryExport | None:
    out: dict[str, list[dict[str, Any]]] = {}
    for field_name, (table, cols, order) in MASTERY_TABLES.items():
        out[field_name] = [dict(zip(cols, r)) for r in conn.execute(
            f"SELECT {', '.join(cols)} FROM {table} WHERE learner_id = ? ORDER BY {order}", (lid,))]
    return MasteryExport(**out) if out["paths"] else None


def _swap_ids(value: Any, remap: dict[str, str]) -> Any:
    """Exact string values of ``remap`` replaced, recursively."""
    if isinstance(value, str):
        return remap.get(value, value)
    if isinstance(value, list):
        return [_swap_ids(v, remap) for v in value]
    if isinstance(value, dict):
        return {k: _swap_ids(v, remap) for k, v in value.items()}
    return value


def _import_mastery(conn: sqlite3.Connection, lid: str, data: MasteryExport | None) -> int:
    """Replace the learner's guided-learning rows (cascade from ``mastery_paths``) with the file's; returns the
    number of paths written."""
    conn.execute("DELETE FROM mastery_paths WHERE learner_id = ?", (lid,))
    if data is None:
        return 0
    for field_name, (_table, cols, _order) in MASTERY_TABLES.items():
        for row in getattr(data, field_name):
            if set(row) != set(cols):
                raise LearnerError(422, "bad_mastery", f"导学数据 {field_name} 的列不对")
    remap: dict[str, str] = {}
    for row in data.paths:
        pid = str(row["path_id"])
        if conn.execute("SELECT 1 FROM mastery_paths WHERE path_id = ?", (pid,)).fetchone() is not None:
            remap[pid] = f"topic_{uuid.uuid4().hex}"
    for row in data.interactions:
        iid = str(row["interaction_id"])
        if conn.execute("SELECT 1 FROM mastery_interactions WHERE interaction_id = ?", (iid,)).fetchone() is not None:
            remap[iid] = uuid.uuid4().hex
    paths = {remap.get(str(r["path_id"]), str(r["path_id"])) for r in data.paths}
    for field_name, (table, cols, _order) in MASTERY_TABLES.items():
        for row in getattr(data, field_name):
            values = []
            for c in cols:
                v = row[c]
                if c.endswith("_json") and isinstance(v, str) and remap:
                    v = json.dumps(_swap_ids(json.loads(v), remap), ensure_ascii=False)
                elif c in ("path_id", "interaction_id"):
                    v = remap.get(str(v), v)
                values.append(v)
            rec = dict(zip(cols, values))
            if table != "mastery_paths" and rec["path_id"] not in paths:
                raise LearnerError(422, "bad_mastery", f"导学数据 {field_name} 指向文件里没有的路径")
            if table == "mastery_path_sessions" and conn.execute(
                    "SELECT 1 FROM mastery_path_sessions WHERE session_id = ?", (rec["session_id"],)).fetchone():
                continue  # the conversation is on another path already (one path per conversation)
            conn.execute(f"INSERT INTO {table} (learner_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                         (lid, *values))
    return len(data.paths)


def _refs_in(raw: str | None) -> list[EntryRef]:
    out: list[EntryRef] = []
    for r in json.loads(raw or "[]"):
        if isinstance(r, str):
            kind, _, rid = r.partition(":")
            if kind in ("ev", "topic", "user"):
                out.append(EntryRef(kind=kind, id=rid or None))
        elif isinstance(r, dict):
            out.append(EntryRef.model_validate({k: r[k] for k in ("kind", "id", "label", "days_ago") if k in r}))
    return out


def _ref_out(r: EntryRef) -> str:
    return "user" if r.kind == "user" else f"{r.kind}:{r.id}"


def export_learner(service: Any, lid: str) -> LearnerExport:
    learner = service.get(lid)
    with service.db.connect() as conn:
        evidence = [ev.from_row(r) for r in conn.execute(
            "SELECT * FROM evidence WHERE learner_id = ? ORDER BY seq", (lid,))]
        topics = [TopicStatRecord(topic_id=r["topic_id"], **{k: r[k] for k in _STAT_COLS},
                                  base=json.loads(r["base_json"] or "{}"))
                  for r in conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? ORDER BY topic_id", (lid,))]
        entries = [MemoryEntry(id=r["id"], section=r["section"], text=r["text"], source=r["source"],
                               rule_key=r["rule_key"], refs=_refs_in(r["refs_json"]), status=r["status"],
                               run_id=r["run_id"], created_at=r["created_at"], updated_at=r["updated_at"])
                   for r in conn.execute("SELECT * FROM entries WHERE learner_id = ? ORDER BY created_at, id", (lid,))]
        runs = [ConsolidateRun(id=r["id"], status=r["status"], started_at=r["started_at"],
                               finished_at=r["finished_at"], seq_from=r["seq_from"], seq_to=r["seq_to"],
                               ops=json.loads(r["ops_json"] or "[]"),
                               cost=json.loads(r["cost_json"]) if r["cost_json"] else None, reason=r["reason"])
                for r in conn.execute("SELECT * FROM runs WHERE learner_id = ? ORDER BY started_at, id", (lid,))]
        mastery = _export_mastery(conn, lid)
    log.info("learner %s exported (%d evidence, %d entries, %d paths)", lid, len(evidence), len(entries),
             len(mastery.paths) if mastery else 0)
    return LearnerExport(v=1, exported_at=time.time(), learner=learner, evidence=evidence, topics=topics,
                         entries=entries, runs=runs, mastery=mastery)


def to_markdown(data: LearnerExport) -> str:
    try:
        from .document import render_markdown  # type: ignore[attr-defined]  # WP10-C
    except ImportError:
        render_markdown = None
    if render_markdown is not None:
        return render_markdown(data)
    names = {"goals": "目标与背景", "style": "讲法偏好", "habits": "学习习惯", "stuck": "常见卡点"}
    lines, footnotes = [f"# 学习记忆：{data.learner.name}", ""], []
    for section, title in names.items():
        rows = [e for e in data.entries if e.section == section and e.status != "hidden"]
        if not rows:
            continue
        lines += [f"## {title}", ""]
        for e in rows:
            marks = ""
            for r in e.refs:
                footnotes.append(f"[^{len(footnotes) + 1}]: {r.kind}" + (f" {r.id}" if r.id else ""))
                marks += f"[^{len(footnotes)}]"
            lines.append(f"- {e.text}{marks}")
        lines.append("")
    return "\n".join(lines + footnotes) + "\n"


def import_learner(service: Any, data: LearnerExport, lid: str | None = None, mode: str = "replace") -> Any:
    if mode not in ("replace", "new"):
        raise LearnerError(422, "bad_mode", "mode 只能是 replace 或 new")
    if mode == "replace":
        service.get(lid)
    taken_ids = [e.id for e in data.evidence] + [e.id for e in data.entries] + [r.id for r in data.runs]
    with service.db.connect() as conn:
        if mode == "new":
            lid = insert_learner(conn, data.learner.name)
        mint = False
        for k in range(0, len(taken_ids), 300):
            chunk = taken_ids[k:k + 300]
            marks = ",".join("?" * len(chunk))
            for table in ("evidence", "entries", "runs"):
                if conn.execute(f"SELECT 1 FROM {table} WHERE id IN ({marks}) AND learner_id != ? LIMIT 1",
                                (*chunk, lid)).fetchone() is not None:
                    mint = True
        ev_map = {e.id: new_evidence_id() if mint else e.id for e in data.evidence}
        run_map = {r.id: new_run_id() if mint else r.id for r in data.runs}
        old = [r[0] for r in conn.execute("SELECT id FROM evidence WHERE learner_id = ?", (lid,))]
        for table in ("evidence", "topic_stats", "entries", "runs"):
            conn.execute(f"DELETE FROM {table} WHERE learner_id = ?", (lid,))
        conn.execute("UPDATE learners SET profile_json = ?, prefs_json = ?, settings_json = ?, updated_at = ? "
                     "WHERE id = ?", (data.learner.profile.model_dump_json(), data.learner.prefs.model_dump_json(),
                                      data.learner.settings.model_dump_json(), time.time(), lid))
        for item in data.evidence:
            upd = {"learner_id": lid, "id": ev_map[item.id]}
            if item.kind == "self":
                upd["ref"] = ev_map[item.id]
            ev.insert(conn, item.model_copy(update=upd))
        for t in data.topics:
            conn.execute(f"INSERT INTO topic_stats (learner_id, topic_id, {', '.join(_STAT_COLS)}, base_json) "
                         f"VALUES (?, ?, {', '.join('?' * len(_STAT_COLS))}, ?)",
                         (lid, t.topic_id, *(getattr(t, c) for c in _STAT_COLS), json.dumps(t.base)))

        def ref(r: EntryRef) -> str:
            return _ref_out(r.model_copy(update={"id": ev_map.get(r.id, r.id)}) if r.kind == "ev" else r)

        for e in data.entries:
            conn.execute("INSERT INTO entries (id, learner_id, section, text, source, rule_key, refs_json, status, "
                         "run_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (new_entry_id() if mint else e.id, lid, e.section, e.text, e.source, e.rule_key,
                          json.dumps([ref(r) for r in e.refs], ensure_ascii=False), e.status,
                          run_map.get(e.run_id, e.run_id) if e.run_id else None, e.created_at, e.updated_at))
        for r in data.runs:
            ops = json.dumps([op.model_dump(mode="json") for op in r.ops], ensure_ascii=False)
            for a, b in ev_map.items():
                if a != b:
                    ops = ops.replace(f"ev:{a}", f"ev:{b}")
            conn.execute("INSERT INTO runs (id, learner_id, started_at, finished_at, status, seq_from, seq_to, "
                         "ops_json, cost_json, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_map[r.id], lid, r.started_at, r.finished_at, r.status, r.seq_from, r.seq_to, ops,
                          r.cost.model_dump_json() if r.cost else None, r.reason))
        _import_mastery(conn, lid, data.mastery)
    log.info("learner %s imported (%s, %d evidence, %d entries)", lid, mode, len(data.evidence), len(data.entries))
    service.changed(EvidenceChange(lid, added=tuple(ev_map.values()), deleted=tuple(old),
                                   topics=frozenset(t for e in data.evidence for t in ev.topic_ids(e)),
                                   graded=any(e.kind in ev.GRADED for e in data.evidence), reason="import"))
    return service.get(lid)
