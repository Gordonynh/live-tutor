"""Same and similar questions (docs/V09-ARCH.md §4.6; WP9-F).

* **same** (``kind = 'same'``): equal ``qkey`` (``problem_key`` of the text, sha256, 16 hex) and the figures agree:
  neither question has a figure hash and both agree on having a figure, or both have one and the 64-bit dHash
  (9×8 gray differences) differ in at most ``DHASH_MAX`` (6) bits. Same questions share a lesson (``adopt_lessons``).
* **near** (``kind = 'near'``): a different question that reads almost the same: MinHash over the character
  3-grams of the normalised text (64 × u32, ``questions.mh``), 16 bands × 4 rows in ``qband``; a candidate is
  confirmed when ``text_similarity`` ≥ ``NEAR_MIN`` (0.85). ``score`` is that similarity (at most 0.99) and ``diff`` the
  first three places where the problem keys differ (「型为Aa的」→「型为aa的」), written from the side of ``question_id``;
  the same text with another figure is near with ``diff = ["题图不同"]``. Near questions never share a lesson.

``similar`` has one row per direction. ``apply(conn, question_ids)`` (what WP9-E's ``after_questions_changed`` calls)
recomputes key, MinHash, bands and both directions of every pair of the given questions, and lets a question without
a lesson adopt the ready lesson of a same twin. It needs no PIL: figure hashes are read from ``questions.fig_hash``;
``figure=`` (a function ``qid → image bytes | None``) lets the caller hash the figure now (PIL is imported only then).
Nothing here logs question text.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from difflib import SequenceMatcher
from io import BytesIO

import numpy as np
from contracts.library import SimilarQuestion

from ..modelport.replay import normalize_text, problem_key, text_similarity
from .store import qkey_of

MH_N = 64
BANDS = 16
ROWS = 4
DHASH_MAX = 6
DHASH_DEAD_ZONE = 2.0  # gray levels (0..255): a difference smaller than this is noise, not an edge, and counts as 0
NEAR_MIN = 0.85
NEAR_CAP = 20
LSH_CANDIDATES = 60
SIM_CHARS = 1500  # text_similarity is quadratic: look at the start of very long questions only
FIGURE_DIFF = "题图不同"

# 64 fixed (a, b) pairs: h → (a·h + b) mod 2^64, a odd. A constant seed keeps ``mh`` the same across runs and machines.
_rng = np.random.default_rng(0x4C54_5F57_5039)
_A = _rng.integers(1, 2**63 - 1, size=MH_N, dtype=np.uint64) * np.uint64(2) + np.uint64(1)
_B = _rng.integers(0, 2**63 - 1, size=MH_N, dtype=np.uint64)


# ---------------------------------------------------------------- MinHash and LSH


def shingles(text: str, k: int = 3) -> set[str]:
    t = normalize_text(text)
    if len(t) < k:
        return {t} if t else set()
    return {t[i:i + k] for i in range(len(t) - k + 1)}


def minhash(text: str) -> np.ndarray | None:
    """64 × u32, or None for a text with nothing to hash."""
    grams = shingles(text)
    if not grams:
        return None
    base = np.fromiter((int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "little") for g in grams),
                       dtype=np.uint64, count=len(grams))
    with np.errstate(over="ignore"):
        mixed = base[:, None] * _A[None, :] + _B[None, :]
    return (mixed.min(axis=0) >> np.uint64(32)).astype(np.uint32)


def mh_bytes(mh: np.ndarray) -> bytes:
    return mh.astype("<u4").tobytes()


def mh_from_bytes(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<u4")


def jaccard_estimate(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(a == b))


def bands_of(mh: np.ndarray) -> list[int]:
    """The 16 band keys: each the blake2b of 4 consecutive hash values, as a signed 64-bit integer."""
    out = []
    raw = mh.astype("<u4")
    for band in range(BANDS):
        digest = hashlib.blake2b(raw[band * ROWS:(band + 1) * ROWS].tobytes(), digest_size=8).digest()
        out.append(int.from_bytes(digest, "little", signed=True))
    return out


# ---------------------------------------------------------------- figure hash


def _mean_resize(gray: np.ndarray, rows: int, cols: int) -> np.ndarray:
    h, w = gray.shape
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    out = np.empty((rows, cols), dtype=np.float64)
    for i in range(rows):
        for j in range(cols):
            cell = gray[ys[i]:max(ys[i + 1], ys[i] + 1), xs[j]:max(xs[j + 1], xs[j] + 1)]
            out[i, j] = cell.mean()
    return out


def dhash_gray(gray: np.ndarray) -> str:
    """dHash of a 2-D gray array (0..255; an array whose largest value is at most 1 is read as 0..1): area-average to
    8 rows × 9 columns, bit = left cell brighter than its right neighbour by more than ``DHASH_DEAD_ZONE``; 16 hex
    digits. The dead zone keeps the flat white of a scanned page, where the plain comparison flips on noise alone,
    from turning a re-scan of the same figure into another hash."""
    arr = np.asarray(gray, dtype=np.float64)
    if arr.ndim == 3:
        arr = arr.mean(axis=2)
    if arr.ndim != 2 or arr.size == 0:
        raise ValueError("a figure needs a 2-D (or H×W×C) array")
    if arr.max() <= 1.0:
        arr = arr * 255.0
    small = _mean_resize(arr, 8, 9)
    bits = ((small[:, :-1] - small[:, 1:]) > DHASH_DEAD_ZONE).flatten()
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return f"{value:016x}"


def dhash_bytes(data: bytes) -> str | None:
    """dHash of an encoded image (PNG / JPEG / WebP …), or None when PIL is not installed or the bytes are no image."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(BytesIO(data)) as im:
            return dhash_gray(np.asarray(im.convert("L")))
    except Exception:  # noqa: BLE001 - any decoder error means "no hash"
        return None


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def figures_agree(hash_a: str | None, has_a: bool, hash_b: str | None, has_b: bool) -> bool:
    if hash_a and hash_b:
        return hamming(hash_a, hash_b) <= DHASH_MAX
    if hash_a or hash_b:
        return False
    return bool(has_a) == bool(has_b)


# ---------------------------------------------------------------- differences


def diff_list(a: str, b: str, limit: int = 3) -> list[str]:
    """The first places where the problem keys of two texts differ, each as ``「…Aa…」→「…aa…」`` with two characters of
    context (the same way ``replay.key_difference`` writes them, as a list)."""
    ka, kb = problem_key(a), problem_key(b)
    parts: list[str] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        i1, j1 = max(i1 - 2, 0), max(j1 - 2, 0)
        parts.append(f"「{ka[i1:i2 + 2]}」→「{kb[j1:j2 + 2]}」")
        if len(parts) == limit:
            break
    return parts


def reverse_diff(parts: list[str]) -> list[str]:
    """The same differences seen from the other question: 「a」→「b」 becomes 「b」→「a」."""
    out = []
    for p in parts:
        if p.startswith("「") and p.endswith("」") and "」→「" in p:
            left, _, right = p[1:-1].partition("」→「")
            out.append(f"「{right}」→「{left}」")
        else:
            out.append(p)
    return out


# ---------------------------------------------------------------- the database


def _rows(conn: sqlite3.Connection, ids: Sequence[int]) -> list[sqlite3.Row]:
    out: list[sqlite3.Row] = []
    for i in range(0, len(ids), 500):
        chunk = list(ids[i:i + 500])
        marks = ",".join("?" * len(chunk))
        out += conn.execute(f"SELECT id, text, qkey, fig_hash, has_figure, lesson_id, prep FROM questions"
                            f" WHERE id IN ({marks})", chunk).fetchall()
    return out


def _index(conn: sqlite3.Connection, row: sqlite3.Row, figure: Callable[[int], bytes | None] | None) -> None:
    qid = row["id"]
    key = qkey_of(row["text"] or "")
    if key != row["qkey"]:
        conn.execute("UPDATE questions SET qkey = ? WHERE id = ?", (key, qid))
    if figure is not None:
        data = figure(qid)
        h = dhash_bytes(data) if data else None
        if h and h != row["fig_hash"]:
            conn.execute("UPDATE questions SET fig_hash = ? WHERE id = ?", (h, qid))
    mh = minhash(row["text"] or "")
    conn.execute("DELETE FROM qband WHERE question_id = ?", (qid,))
    if mh is None:
        conn.execute("UPDATE questions SET mh = NULL WHERE id = ?", (qid,))
        return
    conn.execute("UPDATE questions SET mh = ? WHERE id = ?", (mh_bytes(mh), qid))
    conn.executemany("INSERT OR IGNORE INTO qband (band, bucket, question_id) VALUES (?, ?, ?)",
                     [(b, k, qid) for b, k in enumerate(bands_of(mh))])


def _relate(conn: sqlite3.Connection, qid: int) -> None:
    conn.execute("DELETE FROM similar WHERE question_id = ? OR other_id = ?", (qid, qid))
    me = conn.execute("SELECT id, text, qkey, fig_hash, has_figure FROM questions WHERE id = ?", (qid,)).fetchone()
    if me is None or not (me["text"] or "").strip():
        return
    cands: dict[int, int] = {}
    if me["qkey"]:
        for r in conn.execute("SELECT id FROM questions WHERE qkey = ? AND id <> ?", (me["qkey"], qid)):
            cands[r["id"]] = BANDS
    for r in conn.execute(
            "SELECT b2.question_id AS id, COUNT(*) AS c FROM qband b1 JOIN qband b2 ON b2.band = b1.band"
            " AND b2.bucket = b1.bucket WHERE b1.question_id = ? AND b2.question_id <> ?"
            " GROUP BY b2.question_id ORDER BY c DESC, b2.question_id LIMIT ?", (qid, qid, LSH_CANDIDATES)):
        cands.setdefault(r["id"], r["c"])
    near: list[tuple[float, int, list[str]]] = []
    for cid in cands:
        other = conn.execute("SELECT id, text, qkey, fig_hash, has_figure FROM questions WHERE id = ?",
                             (cid,)).fetchone()
        if other is None or not (other["text"] or "").strip():
            continue
        agree = figures_agree(me["fig_hash"], bool(me["has_figure"]), other["fig_hash"], bool(other["has_figure"]))
        same_key = bool(me["qkey"]) and me["qkey"] == other["qkey"]
        if same_key and agree:
            _insert(conn, qid, cid, "same", 1.0, [])
            continue
        sim = text_similarity(me["text"][:SIM_CHARS], other["text"][:SIM_CHARS])
        if sim < NEAR_MIN:
            continue
        parts = [FIGURE_DIFF] if same_key else diff_list(me["text"], other["text"])
        if not same_key and not agree:
            parts = (parts + [FIGURE_DIFF])[:3]
        near.append((min(sim, 0.99), cid, parts))
    near.sort(key=lambda t: (-t[0], t[1]))
    for score, cid, parts in near[:NEAR_CAP]:
        _insert(conn, qid, cid, "near", round(score, 4), parts)


def _insert(conn: sqlite3.Connection, a: int, b: int, kind: str, score: float, parts: list[str]) -> None:
    conn.execute("INSERT OR REPLACE INTO similar (question_id, other_id, kind, score, diff) VALUES (?, ?, ?, ?, ?)",
                 (a, b, kind, score, json.dumps(parts, ensure_ascii=False)))
    conn.execute("INSERT OR REPLACE INTO similar (question_id, other_id, kind, score, diff) VALUES (?, ?, ?, ?, ?)",
                 (b, a, kind, score, json.dumps(reverse_diff(parts), ensure_ascii=False)))


def adopt_lessons(conn: sqlite3.Connection, question_ids: Iterable[int]) -> int:
    """A question without a lesson takes the lesson of a same twin whose lesson is ready (``prep = 'ready'``); the
    cached ``prep`` comes along. Returns how many questions adopted one. (A twin that is queued or running is the
    queue's business, WP9-G.)"""
    n = 0
    for qid in dict.fromkeys(question_ids):
        r = conn.execute("SELECT lesson_id FROM questions WHERE id = ?", (qid,)).fetchone()
        if r is None or r["lesson_id"]:
            continue
        twin = same_lesson(conn, qid)
        if twin is not None and twin[1] == "ready":
            conn.execute("UPDATE questions SET lesson_id = ?, prep = 'ready', prep_reason = NULL WHERE id = ?",
                         (twin[0], qid))
            n += 1
    return n


def same_lesson(conn: sqlite3.Connection, qid: int) -> tuple[str, str] | None:
    """``(lesson_id, prep)`` of the best same twin that has a lesson (ready first), or None. For the queue: a question
    whose twin is ready or still being prepared needs no lesson of its own."""
    order = "CASE q.prep WHEN 'ready' THEN 0 WHEN 'running' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END"
    r = conn.execute(f"SELECT q.lesson_id, q.prep FROM similar s JOIN questions q ON q.id = s.other_id"
                     f" WHERE s.question_id = ? AND s.kind = 'same' AND q.lesson_id IS NOT NULL"
                     f" AND q.prep IN ('ready', 'running', 'queued') ORDER BY {order}, q.id LIMIT 1", (qid,)).fetchone()
    return (r["lesson_id"], r["prep"]) if r else None


def apply(conn: sqlite3.Connection, question_ids: Iterable[int], *, figure: Callable[[int], bytes | None] | None = None,
          adopt: bool = True) -> None:
    """Recompute key, MinHash, bands and the ``similar`` rows (both directions) of the questions; then let those
    without a lesson adopt a ready twin's (``adopt``). Two passes, so a batch of questions that are twins of each
    other finds all of them."""
    ids = list(dict.fromkeys(question_ids))
    rows = _rows(conn, ids)
    for row in rows:
        _index(conn, row, figure)
    for row in rows:
        _relate(conn, row["id"])
    if adopt:
        adopt_lessons(conn, [r["id"] for r in rows])


# ---------------------------------------------------------------- reading


def similar_list(conn: sqlite3.Connection, qid: int, kind: str | None = None, limit: int = NEAR_CAP) -> list[SimilarQuestion]:
    """The ``SimilarQuestion`` rows of a question: same ones first, then near ones by score."""
    where = "s.question_id = ?" + (" AND s.kind = ?" if kind else "")
    params: list = [qid] + ([kind] if kind else [])
    rows = conn.execute(
        f"SELECT s.other_id, s.kind, s.score, s.diff, q.paper_id, q.label, q.text, q.prep, p.title"
        f" FROM similar s JOIN questions q ON q.id = s.other_id JOIN papers p ON p.id = q.paper_id WHERE {where}"
        f" ORDER BY CASE s.kind WHEN 'same' THEN 0 ELSE 1 END, s.score DESC, s.other_id LIMIT ?", (*params, limit)).fetchall()
    return [SimilarQuestion(id=r["other_id"], paper_id=r["paper_id"], paper_title=r["title"] or "未命名试卷",
                            label=r["label"], kind=r["kind"], score=r["score"], diff=json.loads(r["diff"] or "[]")[:3],
                            prep=r["prep"], excerpt=(r["text"] or "")[:80]) for r in rows]


def near_counts(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, int]:
    """Number of near questions per id (0 when none)."""
    out = {i: 0 for i in ids}
    for k in range(0, len(ids), 500):
        chunk = list(ids[k:k + 500])
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT question_id, COUNT(*) AS n FROM similar WHERE kind = 'near'"
                              f" AND question_id IN ({marks}) GROUP BY question_id", chunk):
            out[r["question_id"]] = r["n"]
    return out


def fill_detail(conn: sqlite3.Connection, detail):
    """``detail`` (a ``QuestionDetail``) with ``same`` and ``near`` filled from the ``similar`` table. Returns a copy."""
    items = similar_list(conn, detail.id, limit=NEAR_CAP * 2)
    return detail.model_copy(update={"same": [s for s in items if s.kind == "same"],
                                     "near": [s for s in items if s.kind == "near"][:NEAR_CAP]})
