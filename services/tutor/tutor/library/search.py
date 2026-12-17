"""Full-text search over the question library (docs/V09-ARCH.md §4.5, §4.7, §9.1; WP9-E).

Index. ``qfts`` is a contentless FTS5 table (migration 0002) whose rowid is ``questions.id`` and whose three columns
hold text this module has normalised (``normalize.py``) and cut itself, tokens separated by one space:

* every run of Han characters becomes overlapping bigrams (``单调递增`` → ``单调 调递 递增``; a run of one character
  stays one token);
* every other run of letters and digits is one token (``x``, ``2ax``); ``^`` and ``_`` are separators to FTS5, so
  ``x^2`` is the two adjacent tokens ``x`` ``2``;
* where the text between two tokens is anything but ``^`` / ``_`` a separator token is put between them, so a phrase
  never reads across a stop (``二面`` / ``面角`` as two words are not the phrase ``二面角``) and ``1/2`` is not
  ``1=2``: one punctuation character (white space around it ignored) gives ``qq<hex of the character>`` (``qq2f``
  for ``/``), anything else (only white space, several characters) gives ``qqgap``.

``body`` is the question text, ``tags`` the names (and aliases, and parents' names) of its topics, ``src`` the paper
title, year, exam and subject. Answers never go in. There is no trigger: ``write_rows`` (called by
``indexing.after_questions_changed``) deletes and inserts rows by id, ``reindex`` rebuilds everything into
``qfts_new`` in one transaction and renames it over ``qfts``. Every search joins ``qfts`` to ``questions``, so a row
left behind by a cascade never shows up.

Query. ``find`` is normalised and split on white space; each piece is a phrase, pieces are AND-ed; ranking is
``bm25(qfts, 3, 1, 0.5)`` with ``(paper_id, ord)`` breaking ties. A piece that is one lone Han character cannot be
looked up in a bigram index: it becomes an ``instr`` condition on ``questions.text`` (all pieces like that → mode
``scan``, ordered by paper title and number). A single Han character at the edge of a longer piece is dropped from
the phrase (the document may have it inside a longer run); pieces with no letters, digits or Han at all (``≤``)
are ``instr`` conditions too, over their usual spellings. Filters are plain SQL conditions on the joined rows.

Paging. ``paper`` and ``recent`` sorts use keyset cursors, ``relevance`` (and scan) an offset cursor that stops at the
1000th row (``capped``). Cursors are opaque strings.

Highlights are found in the normalised text and mapped back to the original with ``Normalized.span``; the excerpt is
a window of at most 120 characters of the original text around the first hit and ``hl`` is relative to it.

Nothing here logs.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from contracts.library import QuestionQuery

from .normalize import normalize, normalize_map
from .textsplit import excerpt as head_excerpt

GAP = "qqgap"
OFFSET_CAP = 1000
EXCERPT_CHARS = 120
MAX_PIECES = 8
MAX_HITS = 40
BM25 = "bm25(qfts, 3.0, 1.0, 0.5)"
BATCH = 2000
TOPICS_DIR = Path(__file__).resolve().parent / "topics"
SUBJECT_NAMES = {"math": "数学", "physics": "物理", "chem": "化学", "bio": "生物", "chinese": "语文", "english": "英语",
                 "history": "历史", "geo": "地理", "politics": "政治"}

FTS_OPTIONS = "tokenize = 'unicode61 remove_diacritics 0', content = '', contentless_delete = 1"


def fts_ddl(name: str = "qfts") -> str:
    return f"CREATE VIRTUAL TABLE IF NOT EXISTS {name} USING fts5(body, tags, src, {FTS_OPTIONS})"


# ================================================================== cutting

_HAN = "㐀-䶿一-鿿豈-﫿\U00020000-\U0003134f"
_TOK = re.compile(rf"(?P<han>[{_HAN}]+)|(?P<alnum>(?:(?![{_HAN}])[^\W_])+)")
_SOFT = re.compile(r"[\^_]*")
_IS_HAN = re.compile(rf"[{_HAN}]")
_USES_P = re.compile(r"(?<![\w.])p\.")


def cut(norm: str) -> list[tuple[str, str]]:
    """``(token, kind)`` of normalised text; kind is ``han1`` (a lone Han character), ``han2`` (a bigram), ``alnum``
    or ``gap``."""
    out: list[tuple[str, str]] = []
    prev = -1
    for m in _TOK.finditer(norm):
        a = m.start()
        if prev >= 0 and a > prev and not _SOFT.fullmatch(norm, prev, a):
            sep = "".join(norm[prev:a].split())
            out.append((f"qq{ord(sep):x}" if len(sep) == 1 else GAP, "gap"))
        prev = m.end()
        run = m.group()
        if m.lastgroup == "alnum":
            out.append((run, "alnum"))
        elif len(run) == 1:
            out.append((run, "han1"))
        else:
            out.extend((run[i:i + 2], "han2") for i in range(len(run) - 1))
    return out


def cut_text(norm: str) -> str:
    return " ".join(t for t, _ in cut(norm))


# ================================================================== topics (names for the ``tags`` column)

_topic_cache: dict[str, list[str]] | None = None


def reset_topic_cache() -> None:
    global _topic_cache
    _topic_cache = None


def _walk(obj, into: dict[str, list[str]]) -> None:
    if isinstance(obj, dict):
        if isinstance(obj.get("id"), str) and isinstance(obj.get("name"), str):
            names = [obj["name"]] + [a for a in obj.get("aliases") or [] if isinstance(a, str)]
            into[obj["id"]] = names
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk(v, into)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, into)


def topic_table() -> dict[str, list[str]]:
    """``{topic id: [name, *aliases]}`` read once from ``topics/*.json`` (whatever their nesting; WP9-F writes them)."""
    global _topic_cache
    if _topic_cache is None:
        table: dict[str, list[str]] = {}
        for path in sorted(TOPICS_DIR.glob("*.json")) if TOPICS_DIR.is_dir() else []:
            try:
                _walk(json.loads(path.read_text(encoding="utf-8")), table)
            except (OSError, ValueError):
                continue
        _topic_cache = table
    return _topic_cache


def topic_names(topic_id: str) -> list[str]:
    """Names to index for a topic: its own, its aliases and its parents' names (``free:<name>`` is the name)."""
    if topic_id.startswith("free:"):
        return [topic_id[5:]]
    table = topic_table()
    names = list(table.get(topic_id, []))
    parts = topic_id.split(".")
    for k in range(len(parts) - 1, 0, -1):
        names += table.get(".".join(parts[:k]), [])[:1]
    return names


def topic_name(topic_id: str) -> str:
    """The display name of a topic id (the id when the tree does not know it)."""
    if topic_id.startswith("free:"):
        return topic_id[5:]
    names = topic_table().get(topic_id)
    return names[0] if names else topic_id


# ================================================================== writing the index


def doc_columns(text: str, title: str | None, year: int | None, exam: str | None, subject: str | None,
                topic_ids: Iterable[str]) -> tuple[str, str, str]:
    body = cut_text(normalize(text or ""))
    names: list[str] = []
    for tid in topic_ids:
        names += topic_names(tid)
    tags = cut_text(normalize("\n".join(names))) if names else ""
    src_parts = [title or "", str(year) if year else "", exam or "", SUBJECT_NAMES.get(subject or "", "")]
    return body, tags, cut_text(normalize("\n".join(p for p in src_parts if p)))


_DOC_SQL = ("SELECT q.id, q.text, p.title, p.year, p.exam, p.subject FROM questions q JOIN papers p ON p.id = q.paper_id")
_LIVE_TAGS = ("SELECT t.question_id, t.topic_id FROM tags t WHERE t.weight > 0 AND NOT EXISTS ("
              "SELECT 1 FROM tags u WHERE u.question_id = t.question_id AND u.topic_id = t.topic_id "
              "AND u.source = 'user' AND u.weight = 0) ORDER BY t.question_id, t.weight DESC")


def live_topic_ids(conn: sqlite3.Connection, ids: list[int] | None) -> dict[int, list[str]]:
    """Topic ids of the questions (all when ``ids`` is None) that count: weight above 0 and not removed by the user."""
    out: dict[int, list[str]] = {}
    if ids is None:
        rows = conn.execute(_LIVE_TAGS).fetchall()
    else:
        marks = ",".join("?" * len(ids))
        rows = conn.execute(_LIVE_TAGS.replace("WHERE t.weight > 0", f"WHERE t.question_id IN ({marks}) AND t.weight > 0"),
                            ids).fetchall()
    for r in rows:
        lst = out.setdefault(r[0], [])
        if r[1] not in lst:
            lst.append(r[1])
    return out


def _doc_rows(conn: sqlite3.Connection, where: str, params: Iterable, topics: dict[int, list[str]]):
    for r in conn.execute(_DOC_SQL + where, tuple(params)):
        body, tags, src = doc_columns(r["text"], r["title"], r["year"], r["exam"], r["subject"], topics.get(r["id"], ()))
        yield r["id"], body, tags, src


def write_rows(conn: sqlite3.Connection, ids: Iterable[int]) -> None:
    """Make ``qfts`` agree with the questions ``ids``: a row for each that exists, none for each that does not."""
    ids = sorted({int(i) for i in ids})
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        marks = ",".join("?" * len(chunk))
        conn.execute(f"DELETE FROM qfts WHERE rowid IN ({marks})", chunk)
        rows = list(_doc_rows(conn, f" WHERE q.id IN ({marks})", chunk, live_topic_ids(conn, chunk)))
        conn.executemany("INSERT INTO qfts (rowid, body, tags, src) VALUES (?, ?, ?, ?)", rows)


def has_rows(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM qfts_docsize LIMIT 1").fetchone() is not None


def reindex(conn: sqlite3.Connection) -> int:
    """Rebuild the whole index: fill ``qfts_new`` from every question, then drop ``qfts`` and rename it into place, in
    one transaction (searches on other connections keep reading the old table until it commits). Returns the number of
    rows. The caller commits (``LibraryDB.connect()`` does)."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("DROP TABLE IF EXISTS qfts_new")
    conn.execute(fts_ddl("qfts_new").replace(" IF NOT EXISTS", ""))
    topics = live_topic_ids(conn, None)
    total, batch = 0, []
    for row in _doc_rows(conn, " ORDER BY q.id", (), topics):
        batch.append(row)
        if len(batch) >= BATCH:
            conn.executemany("INSERT INTO qfts_new (rowid, body, tags, src) VALUES (?, ?, ?, ?)", batch)
            total += len(batch)
            batch = []
    if batch:
        conn.executemany("INSERT INTO qfts_new (rowid, body, tags, src) VALUES (?, ?, ?, ?)", batch)
        total += len(batch)
    conn.execute("DROP TABLE IF EXISTS qfts")
    conn.execute("ALTER TABLE qfts_new RENAME TO qfts")
    return total


def ensure_index(conn: sqlite3.Connection) -> bool:
    """A library that predates the index (v0.9a, or a restored copy): build it when ``qfts`` is empty and there are
    questions. Returns whether it built."""
    if has_rows(conn):
        return False
    if conn.execute("SELECT 1 FROM questions LIMIT 1").fetchone() is None:
        return False
    reindex(conn)
    return True


def fts_check(conn: sqlite3.Connection) -> dict[str, int]:
    """Counts for ``reindex --check``: ``indexed`` rows, ``questions``, ``stray`` rows (no such question: left by a
    cascade, harmless) and ``missing`` questions (not indexed)."""
    indexed = conn.execute("SELECT COUNT(*) FROM qfts_docsize").fetchone()[0]
    questions = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    stray = conn.execute("SELECT COUNT(*) FROM qfts_docsize d WHERE NOT EXISTS (SELECT 1 FROM questions q WHERE q.id = d.id)"
                         ).fetchone()[0]
    missing = conn.execute("SELECT COUNT(*) FROM questions q WHERE NOT EXISTS (SELECT 1 FROM qfts_docsize d WHERE d.id = q.id)"
                           ).fetchone()[0]
    return {"indexed": indexed, "questions": questions, "stray": stray, "missing": missing}


# ================================================================== reading the query

_REV = {"≤": [r"\le", r"\leq", "≦", "⩽", "<="], "≥": [r"\ge", r"\geq", "≧", "⩾", ">="], "≠": [r"\ne", r"\neq", "!="],
        "×": [r"\times", r"\cdot", "·", "⋅"], "÷": [r"\div"], "±": [r"\pm"], "∞": [r"\infty"], "→": [r"\to", r"\rightarrow"],
        "°": [r"^\circ", "^{\\circ}"], "√": [r"\sqrt"], "∠": [r"\angle"], "π": [r"\pi"], "∈": [r"\in"]}


@dataclass(frozen=True)
class Piece:
    text: str                       # normalised
    phrase: str | None              # the FTS5 phrase, None when this piece is an instr condition
    tokens: tuple[str, ...] = ()    # the phrase's words (separator tokens left out)
    scan: tuple[str, ...] = ()      # spellings looked for with instr in questions.text when phrase is None


def _variants(piece: str) -> tuple[str, ...]:
    out = [piece]
    if len(piece) == 1:
        out += _REV.get(piece, [])
        if piece.isascii() and piece.isprintable() and piece != " ":
            out.append(chr(ord(piece) + 0xFEE0))
    return tuple(dict.fromkeys(out))


def parse_find(find: str | None) -> list[Piece]:
    pieces: list[Piece] = []
    for text in normalize(find or "").split()[:MAX_PIECES]:
        toks = cut(text)
        real = [t for t in toks if t[1] != "gap"]
        if len(real) > 1:  # a lone Han character at the edge may be half of a longer run in the document
            while toks and toks[0][1] in ("han1", "gap"):
                toks.pop(0)
            while toks and toks[-1][1] in ("han1", "gap"):
                toks.pop()
        if not toks or (len(toks) == 1 and toks[0][1] == "han1"):  # nothing a bigram index can look up
            pieces.append(Piece(text, None, (), _variants(text)))
            continue
        pieces.append(Piece(text, '"' + " ".join(t for t, _ in toks) + '"', tuple(t for t, k in toks if k != "gap")))
    return pieces


# ================================================================== searching


@dataclass
class Found:
    ids: list[int]
    total: int
    mode: str
    pieces: list[Piece]
    next_cursor: str | None
    capped: bool


def _filters(q: QuestionQuery) -> tuple[list[str], list]:
    where: list[str] = []
    params: list = []

    def add(cond: str, *vals) -> None:
        where.append(cond)
        params.extend(vals)

    if q.paper is not None:
        add("q.paper_id = ?", q.paper)
    if q.subject is not None:
        add("p.subject = ?", q.subject)
    if q.year_from is not None:
        add("p.year >= ?", q.year_from)
    if q.year_to is not None:
        add("p.year <= ?", q.year_to)
    if q.exam is not None:
        add("p.exam = ?", q.exam)
    if q.qtype is not None:
        add("q.qtype = ?", q.qtype)
    if q.prep is not None:
        add("q.prep = ?", q.prep)
    if q.has_figure is not None:
        add("q.has_figure = ?", int(q.has_figure))
    if q.answer_known is not None:
        add("q.answer_known = ?", int(q.answer_known))
    if getattr(q, "generated", None) is not None:  # v1.4 (WP14-2): 「生成」, the questions of gen papers
        add(("" if q.generated else "NOT ") + "EXISTS (SELECT 1 FROM papers g WHERE g.id = q.paper_id"
            " AND g.source = 'gen')")
    if q.topic:
        like = q.topic.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + ".%"
        add("EXISTS (SELECT 1 FROM tags t WHERE t.question_id = q.id AND t.weight > 0 AND (t.topic_id = ? OR "
            "t.topic_id LIKE ? ESCAPE '\\') AND NOT EXISTS (SELECT 1 FROM tags u WHERE u.question_id = t.question_id "
            "AND u.topic_id = t.topic_id AND u.source = 'user' AND u.weight = 0))", q.topic, like)
    return where, params


def _cursor_values(cursor: str | None, n: int) -> list | None:
    from .store import decode_cursor  # one cursor codec for the whole library

    return decode_cursor(cursor, n)


def run(conn: sqlite3.Connection, q: QuestionQuery) -> Found:
    """The ids of the page of ``q`` in order, how many match, and how the page was made. Raises ``ValueError`` on a
    bad cursor."""
    from .store import encode_cursor

    pieces = parse_find(q.find)
    fts = [p for p in pieces if p.phrase is not None]
    scans = [p for p in pieces if p.phrase is None]
    if fts and scans:  # symbols beside real words add nothing the words do not
        scans = [p for p in scans if _IS_HAN.search(p.text)]
    mode = "list" if not pieces else ("fts" if fts else "scan")
    sort = q.sort
    if mode == "list" and sort == "relevance":
        sort = "paper"
    where, params = _filters(q)
    ranked = sort == "relevance"
    # the papers table is joined only when a filter or the order reads it (every join is a lookup per matching row)
    join_p = ranked and not fts or any(_USES_P.search(c) for c in where)
    frm = "FROM questions q" + (" JOIN papers p ON p.id = q.paper_id" if join_p else "")
    lead: list = []
    if fts:
        frm = "FROM qfts JOIN questions q ON q.id = qfts.rowid" + (" JOIN papers p ON p.id = q.paper_id" if join_p else "")
        where.insert(0, "qfts MATCH ?")
        lead = [" AND ".join(p.phrase for p in fts)]
    for p in scans:
        where.append("(" + " OR ".join("instr(q.text, ?) > 0" for _ in p.scan) + ")")
        params.extend(p.scan)
    params = lead + params
    n = q.limit
    base = " WHERE " + " AND ".join(where) if where else ""
    total = -1 if ranked and not fts else conn.execute(f"SELECT COUNT(*) {frm}{base}", params).fetchone()[0]
    if ranked:
        order = f"ORDER BY {BM25}, q.paper_id, q.ord" if fts else "ORDER BY p.title, q.paper_id, q.ord"
        cur = _cursor_values(q.cursor, 1)
        offset = int(cur[0]) if cur is not None and isinstance(cur[0], int) and cur[0] >= 0 else 0
        if cur is not None and offset != cur[0]:
            raise ValueError("bad cursor")
        take = max(0, min(n, OFFSET_CAP - offset))
        if total < 0:  # a scan reads every text: count in the same pass as the page
            rows = conn.execute(f"SELECT q.id, COUNT(*) OVER () {frm}{base} {order} LIMIT ? OFFSET ?",
                                (*params, take, offset)).fetchall()
            total = rows[0][1] if rows else conn.execute(f"SELECT COUNT(*) {frm}{base}", params).fetchone()[0]
            ids = [r[0] for r in rows]
        else:
            ids = [r[0] for r in conn.execute(f"SELECT q.id {frm}{base} {order} LIMIT ? OFFSET ?",
                                              (*params, take, offset))]
        end = offset + len(ids)
        more = end < min(total, OFFSET_CAP)
        nxt = encode_cursor([end]) if more else None
        return Found(ids, total, mode, pieces, nxt, total > OFFSET_CAP and nxt is None)
    if sort == "recent":
        order = "ORDER BY q.updated_at DESC, q.paper_id, q.ord"
        cur = _cursor_values(q.cursor, 3)
        keyed = list(where)
        kp = list(params)
        if cur is not None:
            keyed.append("(q.updated_at < ? OR (q.updated_at = ? AND (q.paper_id > ? OR (q.paper_id = ? AND q.ord > ?))))")
            kp += [cur[0], cur[0], cur[1], cur[1], cur[2]]
        last = ("updated_at", "paper_id", "ord")
    else:
        order = "ORDER BY q.paper_id, q.ord"
        cur = _cursor_values(q.cursor, 2)
        keyed = list(where)
        kp = list(params)
        if cur is not None:
            keyed.append("(q.paper_id > ? OR (q.paper_id = ? AND q.ord > ?))")
            kp += [cur[0], cur[0], cur[1]]
        last = ("paper_id", "ord")
    cols = ", ".join(f"q.{c}" for c in last)
    rows = conn.execute(f"SELECT q.id, {cols} {frm} WHERE {' AND '.join(keyed)} {order} LIMIT ?" if keyed else
                        f"SELECT q.id, {cols} {frm} {order} LIMIT ?", (*kp, n + 1)).fetchall()
    nxt = encode_cursor(list(rows[n - 1][1:])) if len(rows) > n else None
    return Found([r[0] for r in rows[:n]], total, mode, pieces, nxt, False)


# ================================================================== excerpt and highlights


def _word_char(c: str) -> bool:
    return c.isalnum() and not _IS_HAN.match(c)


def _occurrences(hay: str, needle: str, whole_words: bool = True) -> Iterable[tuple[int, int]]:
    """Where ``needle`` is in ``hay``; a needle that starts or ends in a letter or digit must not be cut out of a longer
    word (``a_1`` is in ``a_1=2`` but not in ``a_10``)."""
    if not needle:
        return
    i = hay.find(needle)
    count = 0
    while i != -1 and count < MAX_HITS:
        j = i + len(needle)
        if not whole_words or not ((i > 0 and _word_char(hay[i - 1]) and _word_char(needle[0]))
                                   or (j < len(hay) and _word_char(hay[j]) and _word_char(needle[-1]))):
            yield i, j
            count += 1
        i = hay.find(needle, i + 1 if whole_words else j)
def hits_in(text: str, pieces: list[Piece]) -> list[tuple[int, int]]:
    """Merged ``[start, end)`` ranges of the original ``text`` where the query pieces occur."""
    norm = normalize_map(text)
    out: list[tuple[int, int]] = []
    for p in pieces:
        if p.phrase is None:
            for v in p.scan:
                out += list(_occurrences(text, v, False))
            continue
        found = list(_occurrences(norm.text, p.text))
        if not found:  # the phrase matched across a separator: mark its words
            for w in dict.fromkeys(p.tokens):
                found += _occurrences(norm.text, w)
        out += [norm.span(a, b) for a, b in found]
    out.sort()
    merged: list[list[int]] = []
    for a, b in out:
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def excerpt_and_hl(text: str, pieces: list[Piece], *, has_options: bool = False) -> tuple[str, list[tuple[int, int]]]:
    """``(excerpt, hl)``: the window of the question around its first hit (≤ 120 characters with the ellipses) and the
    hit ranges inside it relative to the excerpt. Without a hit in the text (the match was in the topic or paper
    name) the excerpt is the start of the question and ``hl`` is empty."""
    text = text or ""
    hits = hits_in(text, pieces) if text else []
    if not hits:
        return head_excerpt(text, EXCERPT_CHARS, has_options=has_options), []
    if len(text) <= EXCERPT_CHARS:
        return text, hits
    room = EXCERPT_CHARS - 2
    start = max(0, hits[0][0] - EXCERPT_CHARS // 4)
    end = min(len(text), start + room)
    if end == len(text):
        start = max(0, end - room)
    lead = "…" if start > 0 else ""
    tail = "…" if end < len(text) else ""
    shift = len(lead) - start
    inside = [(max(a, start) + shift, min(b, end) + shift) for a, b in hits if a < end and b > start]
    return lead + text[start:end] + tail, inside


def now() -> float:
    return time.time()
