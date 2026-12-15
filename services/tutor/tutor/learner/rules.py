"""Rule entries (docs/V10-ARCH.md §4.3; WP10-B): memory entries written by templates over the stats and the newest
evidence, ``source = 'rule'``, one per stable ``rule_key``.

========================  ========  =====================================================================
rule_key                  section   text (when)
========================  ========  =====================================================================
``checks:<topic>``        stuck     『二面角』：近 30 天检查题 4 次对 1 次 (≥ 2 graded checks, < 60 % right)
``asks:<topic>``          stuck     『二面角』：近 30 天 2 节课问了 5 次 (≥ 2 asks, ≥ 1.5 per lesson: maybe_weak)
``ask_stanza``            habits    常在思路段打断提问（近 10 节课 7 次） (≥ 5 asks in one stanza kind, ≥ half)
``rate``                  habits    常用 1.25 倍速 (≥ 3 of the newest 5 plays at one rate other than 1)
``read_skip``             habits    近 5 节课 3 次跳过读题段
``poll_timeout``          habits    近 10 次检查题 5 次没来得及作答
========================  ========  =====================================================================

``refresh`` makes the table match: a rule entry whose condition holds is inserted or updated in place (text, refs,
``updated_at`` only when they changed; an ``orphan`` one becomes ``active`` again because its refs are fresh), one
whose condition no longer holds is deleted. A ``hidden`` entry stays hidden (it remembers the learner's choice) and
an entry the learner edited (``source`` no longer ``rule``) is never touched. Refs (``refs_json``) use the citation
syntax of §4.3 that the other packages store too (``["ev:<id>", …]``), at most ``MAX_REFS`` evidence rows; with more,
the entry cites its topic instead (``["topic:<id>"]``).

``mark_orphans`` (after evidence was deleted): every active ``user`` / ``model`` entry that cited evidence, all of
which is gone, becomes ``orphan`` (§4.3 「依据被删时」).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, defaultdict
from typing import Any

from contracts.learner import ENTRY_TEXT_MAX

from . import stats
from .ids import new_entry_id

MAX_REFS = 20
CHECKS_MIN, CHECKS_RIGHT_BELOW = 2, 0.6
ASK_LESSONS, ASK_STANZA_MIN = 10, 5
RATE_PLAYS, RATE_MIN = 5, 3
STANZA_NAMES = {"read": "读题", "idea": "思路", "solve": "求解", "verify": "检验", "recap": "小结"}


def _refs(ev_ids: list[str], topic: str | None = None) -> list[str]:
    if len(ev_ids) > MAX_REFS and topic is not None:
        return [f"topic:{topic}"]
    return [f"ev:{i}" for i in ev_ids[:MAX_REFS]]


def desired(conn: sqlite3.Connection, lid: str, *, now: float) -> dict[str, tuple[str, str, list[str]]]:
    """``{rule_key: (section, text, refs)}`` of every rule whose condition holds now."""
    out: dict[str, tuple[str, str, list[str]]] = {}
    since = now - stats.WINDOW_S
    # per topic: graded checks and asks of the last 30 days
    checks: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    asks: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    for r in conn.execute(
            "SELECT e.id, e.kind, e.outcome, e.question_id, et.topic_id FROM evidence e JOIN evidence_topic et ON "
            "et.evidence_id = e.id WHERE e.learner_id = ? AND e.ts >= ? AND (e.kind = 'ask' OR (e.kind = 'check' AND "
            "e.quality IS NOT NULL)) ORDER BY e.ts, e.seq", (lid, since)):
        if r["kind"] == "check":
            checks[r["topic_id"]].append((r["id"], r["outcome"] == "right"))
        else:
            asks[r["topic_id"]].append((r["id"], r["question_id"]))
    for tid, rows in checks.items():
        right = sum(ok for _, ok in rows)
        if len(rows) >= CHECKS_MIN and right / len(rows) < CHECKS_RIGHT_BELOW:
            out[f"checks:{tid}"] = ("stuck", f"『{stats.topic_name(tid)}』：近 30 天检查题 {len(rows)} 次对 {right} 次",
                                    _refs([i for i, _ in rows], tid))
    lessons = stats.window_lessons(conn, lid, now=now) if asks else {}
    for tid, rows in asks.items():
        n = max(1, lessons.get(tid, 0))
        if len(rows) >= stats.MAYBE_WEAK_ASKS and len(rows) >= stats.MAYBE_WEAK_RATE * n:
            out[f"asks:{tid}"] = ("stuck", f"『{stats.topic_name(tid)}』：近 30 天 {n} 节课问了 {len(rows)} 次",
                                  _refs([i for i, _ in rows], tid))
    # the stanza kind most questions are asked in, over the newest lessons
    conns = [r[0] for r in conn.execute(
        "SELECT conn FROM evidence WHERE learner_id = ? AND kind = 'study' AND conn IS NOT NULL "
        "ORDER BY ts DESC, seq DESC LIMIT ?", (lid, ASK_LESSONS))]
    if conns:
        by_kind: dict[str, list[str]] = defaultdict(list)
        total = 0
        for r in conn.execute(f"SELECT id, stanza_kind FROM evidence WHERE learner_id = ? AND kind = 'ask' AND conn IN "
                              f"({','.join('?' * len(conns))}) ORDER BY ts, seq", (lid, *conns)):
            total += 1
            if r["stanza_kind"] in STANZA_NAMES:
                by_kind[r["stanza_kind"]].append(r["id"])
        if by_kind:
            kind, ids = max(by_kind.items(), key=lambda kv: (len(kv[1]), kv[0]))
            if len(ids) >= ASK_STANZA_MIN and len(ids) * 2 >= total:
                out["ask_stanza"] = ("habits", f"常在{STANZA_NAMES[kind]}段打断提问（近 {len(conns)} 节课 {len(ids)} 次）",
                                     _refs(ids))
    # playback rate
    plays = conn.execute("SELECT id, json_extract(data_json, '$.rate') AS rate FROM evidence WHERE learner_id = ? AND "
                         "kind = 'play' AND json_extract(data_json, '$.rate') IS NOT NULL ORDER BY ts DESC, seq DESC "
                         "LIMIT ?", (lid, RATE_PLAYS)).fetchall()
    rates = Counter(round(float(r["rate"]), 2) for r in plays)
    if rates:
        rate, n = max(rates.items(), key=lambda kv: (kv[1], kv[0]))
        if n >= RATE_MIN and rate != 1.0:
            out["rate"] = ("habits", f"常用 {rate:g} 倍速",
                           _refs([r["id"] for r in plays if round(float(r["rate"]), 2) == rate]))
    h = stats.habits(conn, lid)
    if h.read_skips >= stats.READ_SKIP_MIN:
        out["read_skip"] = ("habits", f"近 {h.plays} 节课 {h.read_skips} 次跳过读题段", _refs(h.read_skip_ids))
    if h.timeouts >= stats.POLL_TIMEOUTS:
        out["poll_timeout"] = ("habits", f"近 {h.polls} 次检查题 {h.timeouts} 次没来得及作答", _refs(h.timeout_ids))
    return {k: (sec, text[:ENTRY_TEXT_MAX], refs) for k, (sec, text, refs) in out.items()}


def refresh(conn: sqlite3.Connection, lid: str, *, now: float | None = None) -> dict[str, int]:
    """Make the learner's rule entries match ``desired``; returns ``{"added", "updated", "deleted"}`` counts."""
    now = time.time() if now is None else now
    want = desired(conn, lid, now=now)
    have = {r["rule_key"]: r for r in conn.execute(
        "SELECT id, rule_key, source, section, text, refs_json, status FROM entries WHERE learner_id = ? AND "
        "rule_key IS NOT NULL", (lid,))}
    added = updated = deleted = 0
    for key, (section, text, refs) in want.items():
        refs_json = json.dumps(refs, ensure_ascii=False)
        cur = have.get(key)
        if cur is None:
            conn.execute("INSERT INTO entries (id, learner_id, section, text, source, rule_key, refs_json, status, "
                         "created_at, updated_at) VALUES (?, ?, ?, ?, 'rule', ?, ?, 'active', ?, ?)",
                         (new_entry_id(), lid, section, text, key, refs_json, now, now))
            added += 1
            continue
        if cur["source"] != "rule":
            continue
        status = "active" if cur["status"] == "orphan" else cur["status"]
        if (cur["section"], cur["text"], cur["refs_json"], cur["status"]) != (section, text, refs_json, status):
            conn.execute("UPDATE entries SET section = ?, text = ?, refs_json = ?, status = ?, updated_at = ? "
                         "WHERE id = ?", (section, text, refs_json, status, now, cur["id"]))
            updated += 1
    for key, cur in have.items():
        if key not in want and cur["source"] == "rule" and cur["status"] != "hidden":
            conn.execute("DELETE FROM entries WHERE id = ?", (cur["id"],))
            deleted += 1
    return {"added": added, "updated": updated, "deleted": deleted}


def ref_ids(refs_json: str | None, kind: str = "ev") -> list[str]:
    """Ids of one kind in a ``refs_json`` value (dicts ``{kind, id}``, or the op syntax ``"ev:<id>"``)."""
    try:
        refs: Any = json.loads(refs_json or "[]")
    except ValueError:
        return []
    out = []
    for ref in refs if isinstance(refs, list) else []:
        if isinstance(ref, dict) and ref.get("kind") == kind and ref.get("id"):
            out.append(str(ref["id"]))
        elif isinstance(ref, str) and ref.startswith(kind + ":"):
            out.append(ref[len(kind) + 1:])
    return out


def mark_orphans(conn: sqlite3.Connection, lid: str, *, now: float | None = None) -> list[str]:
    """Active ``user`` / ``model`` entries that cite evidence, none of which exists any more, become ``orphan``;
    returns their ids."""
    now = time.time() if now is None else now
    out = []
    for r in conn.execute("SELECT id, refs_json FROM entries WHERE learner_id = ? AND status = 'active' AND "
                          "source IN ('user', 'model')", (lid,)).fetchall():
        ids = ref_ids(r["refs_json"])
        if not ids:
            continue
        marks = ",".join("?" * len(ids))
        if conn.execute(f"SELECT 1 FROM evidence WHERE id IN ({marks}) LIMIT 1", ids).fetchone() is None:
            conn.execute("UPDATE entries SET status = 'orphan', updated_at = ? WHERE id = ?", (now, r["id"]))
            out.append(r["id"])
    return out


__all__ = ["desired", "mark_orphans", "ref_ids", "refresh"]
