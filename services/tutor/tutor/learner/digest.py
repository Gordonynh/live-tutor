"""The consolidation digest (docs/V10-ARCH.md §6.1 steps 1–2; WP10-C): deterministic text from the evidence after the
cursor, the stats of the topics it touches and the current entries.

``build(conn, lid, after_seq, …) -> Digest``: the evidence with ``seq > after_seq`` (oldest first, at most
``MAX_ROWS``), grouped by question: a header with the question's label and paper title and the topic names, then one
line per evidence row (check result and time, ask stanza and words in 「」 (at most ``MAX_WORDS_SHOWN`` asks with words,
each ≤ ``WORDS_SHOWN_MAX`` characters), the playback summary, the self rating), each ending with its citation
``(ev:<id>)``; then at most ``MAX_STAT_LINES`` topic lines ``(topic:<id>)``. The citation pool is exactly the ids
printed. No question text is ever read (only ids, labels, paper titles and topic names), and every free text (words,
titles, entry text) goes through ``guards.clean``. When the text is over ``DIGEST_TOKENS`` the newest rows are left for
the next run (``seq_to`` is the last row included, so the cursor never skips evidence that was not shown).

``tokens(text)``: a conservative count (one per non-ASCII character, one per two ASCII characters: ids are random letters), used for the
§6.3 input limit (``REQUEST_TOKENS``).
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable

from . import profile as profile_mod
from .entries import KIND_NAMES, SELF_NAMES, STANZA_NAMES
from .guards import clean

MAX_ROWS = 200
MAX_WORDS_SHOWN = 20
WORDS_SHOWN_MAX = 120
MAX_STAT_LINES = 10
DIGEST_TOKENS = 6000
ENTRIES_TOKENS = 1500
REQUEST_TOKENS = 8000
GRADED_KINDS = ("check", "ask", "self")  # what the auto trigger counts
STATE_NAMES = {"weak": "薄弱", "maybe_weak": "可能薄弱", "due": "该复习", "ok": "一般", "mastered": "掌握"}

QuestionInfo = Callable[[int], "tuple[str | None, str | None] | None"]  # question id → (label, paper title)


def tokens(text: str) -> int:
    ascii_n = sum(1 for c in text if ord(c) < 128)
    return (len(text) - ascii_n) + math.ceil(ascii_n / 2)


@dataclass
class Digest:
    text: str  # <pool> <digest> <stats>
    entries: str  # <entries> (and <profile>)
    pool: list[str] = field(default_factory=list)
    seq_from: int = 0  # exclusive
    seq_to: int = 0  # inclusive; == seq_from when there is nothing new
    rows: int = 0
    graded: int = 0  # check + ask + self rows included

    @property
    def user_message(self) -> str:
        return self.text + "\n" + self.entries


def _new_rows(conn: sqlite3.Connection, lid: str, after_seq: int, limit: int = MAX_ROWS) -> list[Any]:
    return conn.execute("SELECT * FROM evidence WHERE learner_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                        (lid, after_seq, limit)).fetchall()


def count_new(conn: sqlite3.Connection, lid: str, after_seq: int) -> tuple[int, int]:
    """``(all rows, check + ask + self rows)`` after the cursor."""
    r = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(kind IN ({','.join('?' * len(GRADED_KINDS))})), 0) FROM evidence "
                     f"WHERE learner_id = ? AND seq > ?", (*GRADED_KINDS, lid, after_seq)).fetchone()
    return int(r[0]), int(r[1])


def _topic_name(tid: str) -> str:
    try:
        from .stats import topic_name

        return topic_name(tid)
    except Exception:  # noqa: BLE001
        return tid


def _line(r: Any, words_left: list[int]) -> str:
    data = json.loads(r["data_json"] or "{}")
    day = time.strftime("%m-%d", time.localtime(r["ts"]))
    where = f"（{STANZA_NAMES[r['stanza_kind']]}）" if r["stanza_kind"] in STANZA_NAMES else ""
    kind = r["kind"]
    if kind == "study":
        body = "开始学这道题"
    elif kind == "check":
        out = r["outcome"]
        tries = int(data.get("tries") or 1)
        res = {"right": "答对" if tries <= 1 else f"第 {tries} 次答对", "reveal": f"试了 {tries} 次后看了答案",
               "timeout": "没来得及作答", "skipped": "跳过"}.get(out, str(out))
        secs = f"，用时 {round(r['ms'] / 1000)} 秒" if r["ms"] else ""
        body = f"检查题{where}：{res}{secs}"
    elif kind == "ask":
        words = r["words"]
        said = ""
        if words and words_left[0] > 0:
            words_left[0] -= 1
            said = f"：「{clean(words, WORDS_SHOWN_MAX).replace('」', '』')}」"
        poll = "（检查题等待中）" if data.get("in_poll") else ""
        body = f"提问{where}{poll}{said}"
    elif kind == "play":
        bits = []
        if data.get("replays"):
            bits.append(f"往回跳 {data['replays']} 次")
        if data.get("read_skipped"):
            bits.append("跳过读题")
        if data.get("skipped"):
            bits.append(f"跳过 {len(data['skipped'])} 段")
        if data.get("rate") and data["rate"] != 1:
            bits.append(f"{data['rate']:g} 倍速")
        bits.append("播完" if data.get("finished") else "没播完")
        if r["ms"]:
            bits.append(f"听了 {max(1, round(r['ms'] / 60000))} 分钟")
        body = "播放：" + "，".join(bits)
    elif kind == "self":
        body = f"自评：{SELF_NAMES.get(r['outcome'] or '', r['outcome'] or '')}"
    else:
        body = KIND_NAMES.get(kind, kind)
    return f"- {day} {body} (ev:{r['id']})"


def _render(conn: sqlite3.Connection, lid: str, rows: list[Any], question_info: QuestionInfo | None,
            now: float) -> tuple[str, list[str]]:
    groups: OrderedDict[Any, list[Any]] = OrderedDict()
    for r in rows:
        groups.setdefault(r["question_id"] if r["question_id"] is not None else f"lesson:{r['lesson_id']}",
                          []).append(r)
    pool: list[str] = []
    topics: OrderedDict[str, None] = OrderedDict()
    words_left = [MAX_WORDS_SHOWN]
    body: list[str] = []
    for key, items in groups.items():
        tids: list[str] = []
        for r in items:
            for t in json.loads(r["topics_json"] or "[]"):
                tid = t.get("topic_id") if isinstance(t, dict) else None
                if tid and tid not in tids:
                    tids.append(tid)
        head = "其他学习"
        if isinstance(key, int):
            info = None
            if question_info is not None:
                try:
                    info = question_info(key)
                except Exception:  # noqa: BLE001 - the digest works without the library
                    info = None
            label, paper = info or (None, None)
            head = f"第 {clean(label, 12)} 题" if label else f"题 {key}"
            if paper:
                head += f"（{clean(paper, 40)}）"
        if tids:
            head += " · 考点：" + "、".join(f"{clean(_topic_name(t), 20)} (topic:{t})" for t in tids[:5])
            for t in tids[:5]:
                if t not in topics:
                    topics[t] = None
                    pool.append(f"topic:{t}")
        body.append(f"## {head}")
        for r in items:
            body.append(_line(r, words_left))
            pool.append(f"ev:{r['id']}")
    stat_lines: list[str] = []
    if topics:
        try:
            from . import stats

            found = [s for t in topics if (s := stats.topic_stat(conn, lid, t, now=now)) is not None]
        except Exception:  # noqa: BLE001 - stats are optional context
            found = []
        found.sort(key=lambda s: (s.mastery if s.mastery is not None else 2.0, s.topic_id))
        for s in found[:MAX_STAT_LINES]:
            m = f"掌握度 {s.mastery:.2f}" if s.mastery is not None else "掌握度 还没有"
            stat_lines.append(f"- {clean(s.name, 20)}：{m}，依据 {s.graded} 条，近 30 天提问 {s.asks_30d} 次，"
                              f"状态 {STATE_NAMES.get(s.state, s.state)} (topic:{s.topic_id})")
    text = ("<pool>\n" + "\n".join(pool) + "\n</pool>\n<digest>\n" + "\n".join(body) + "\n</digest>\n<stats>\n"
            + ("\n".join(stat_lines) or "（无）") + "\n</stats>")
    return text, pool


def render_entries(conn: sqlite3.Connection, lid: str, budget: int = ENTRIES_TOKENS) -> str:
    """Model entries (every status), then active user and rule entries, one line each, within ``budget``."""
    rows = conn.execute(
        "SELECT id, source, section, text, status FROM entries WHERE learner_id = ? AND (source = 'model' OR "
        "status = 'active') ORDER BY CASE source WHEN 'model' THEN 0 WHEN 'user' THEN 1 ELSE 2 END, created_at, id",
        (lid,)).fetchall()
    names = {"goals": "目标与背景", "style": "讲法偏好", "habits": "学习习惯", "stuck": "常见卡点"}
    lines: list[str] = []
    used = tokens("<entries>\n</entries>")
    for r in rows:
        mark = "，依据已删" if r["status"] == "orphan" else ""
        line = f"{r['id']} [{r['source']}{mark}] {names.get(r['section'], r['section'])}：{clean(r['text'])}"
        if used + tokens(line) + 1 > budget:
            break
        lines.append(line)
        used += tokens(line) + 1
    out = "<entries>\n" + ("\n".join(lines) or "（无）") + "\n</entries>"
    prof = conn.execute("SELECT profile_json FROM learners WHERE id = ?", (lid,)).fetchone()
    block = profile_mod.prompt_block(json.loads(prof[0] or "{}")) if prof is not None else ""
    if block:
        out += "\n<profile>\n" + block + "\n</profile>"
    return out


def build(conn: sqlite3.Connection, lid: str, after_seq: int, *, now: float | None = None,
          question_info: QuestionInfo | None = None, budget: int = DIGEST_TOKENS) -> Digest:
    now = time.time() if now is None else now
    rows = _new_rows(conn, lid, after_seq)
    text, pool = _render(conn, lid, rows, question_info, now)
    while rows and tokens(text) > budget:
        rows = rows[:max(1, int(len(rows) * 0.8))] if len(rows) > 1 else []
        text, pool = _render(conn, lid, rows, question_info, now)
    entries = render_entries(conn, lid)
    return Digest(text=text, entries=entries, pool=pool, seq_from=after_seq,
                  seq_to=int(rows[-1]["seq"]) if rows else after_seq, rows=len(rows),
                  graded=sum(1 for r in rows if r["kind"] in GRADED_KINDS))


def library_info(library_db: Any) -> QuestionInfo | None:
    """``question id → (label, paper title)`` from ``library.db`` (None without a library)."""
    if library_db is None:
        return None

    def info(qid: int) -> tuple[str | None, str | None] | None:
        with library_db.connect() as lconn:
            r = lconn.execute("SELECT q.label, p.title FROM questions q LEFT JOIN papers p ON p.id = q.paper_id "
                              "WHERE q.id = ?", (qid,)).fetchone()
        return (r[0] or None, r[1] or None) if r is not None else None

    return info


__all__ = ["DIGEST_TOKENS", "Digest", "ENTRIES_TOKENS", "GRADED_KINDS", "REQUEST_TOKENS", "build", "count_new",
           "library_info", "render_entries", "tokens"]
