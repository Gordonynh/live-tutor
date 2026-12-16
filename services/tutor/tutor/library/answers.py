"""卷面答案对照: the printed answer of a question against the answer of its ready lesson (docs/V09-ARCH.md §5.3;
WP9-K). The result is ``questions.answer_check``: ``agree`` / ``differ`` / ``unknown``; NULL = not compared (no
printed answer, no ready lesson, or the lesson is being made again).

**For the user only.** The check is written to ``library.db`` and shown in the library (the question's summary,
detail and ``question`` event); it is never written into a lesson folder, a ``LessonState`` or anything the lesson
panel receives, and it never changes a lesson. The printed answer itself may be misprinted, so ``differ`` is a hint.

What is compared
    The lesson's **final answer** is what its conclusion lines say (``jot conclusion`` in the stanzas of
    ``lesson.json``: the board's 结论 boxes; in the exact tier they are the kernel slot the script names, e.g.
    「二面角的大小为 ${=F.phi:deg}$」), widened by the other forms of a kernel fact equal to one of them (an angle in
    degrees, with or without the ° mark, and in radians). The lesson package does not record the scheme's answer slot,
    so the conclusion lines are the only place that tells the answer from an intermediate result. The lesson's other
    values are every value fact of its ``kernel.json`` (the calc block's asks in the general tier, the kernel's slots
    in the exact tier). The printed side is the answer text cut into its pieces (「(1) … (2) …」, 「；」, lines), with
    markers, a leading question number, words like 「答：」 and trailing units taken off.
How
    Both sides go through the vet layer's whitelist LaTeX reader (``kernel.vet.latex_in``; plain OCR text such as
    「12/5」「2√2」「120°」「1<x<2」「(1,2)」 is valid input to it). Numbers are compared exactly (numerically to 1e-9;
    a printed decimal like 1.41 against its rounding), sets (intervals, finite sets, unions, a relation in one
    unknown such as 1<x<2) as sets, points as tuples, expressions in letters by evaluation at sample points. When a
    piece does not read as mathematics the normalised texts are compared.
Verdict
    ``agree`` when at least one piece equals a final answer and every other piece does too or is prose without
    mathematics (「证明略」); ``differ`` when some piece reads as mathematics, the lesson has values of a comparable
    kind and none of them (final or intermediate) equals it; ``unknown`` otherwise: unreadable, a choice letter, a
    lesson without values, a piece that equals only an intermediate value, or a lesson without conclusion lines (it
    names no final answer, so nothing can agree; a ``differ`` is still reliable there: the printed value is nowhere
    in the lesson).

The column is read by ``LibraryStore`` itself (summaries, detail, ``QuestionState``) and by ``PrepWatcher``;
``tutor.library.queue`` calls ``clear`` when a job of a lesson starts, and ``check_lesson`` / ``refresh`` when a
lesson is ready or a question is linked.
Nothing here logs question or answer text.
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("tutor.library")

AGREE, DIFFER, UNKNOWN = "agree", "differ", "unknown"

# fact kinds whose value is a number, a set or an expression (not a species, a person, a genotype …)
VALUE_KINDS = frozenset({"length", "angle", "scalar", "area", "volume", "expr", "interval", "points", "count",
                         "oxstate", "bondangle", "set"})
MAX_PIECE = 200
REL_TOL = 1e-9

_MARK = re.compile(r"【\s*(?:参考)?答案\s*】\s*[:：]?|(?:^|\n)\s*(?:参考)?答案\s*[:：]")
_NEXT_MARK = re.compile(r"【[^】]{1,6}】")
_ANALYSIS_ONLY = re.compile(r"^\s*【\s*(?:解析|详解|分析|点睛|点评)\s*】")
_LEAD_NO = re.compile(r"^\s*\d{1,3}\s*[.．、](?!\d)")
_PART = re.compile(r"[（(]\s*(?:\d{1,2}|[ⅠⅡⅢⅣⅤⅰⅱⅲⅳⅴ]|i{1,3}|iv)\s*[)）]|[①②③④⑤⑥⑦⑧⑨⑩]")
_SPLIT = re.compile(r"[；;\n]+")
_PREFIX = re.compile(r"^(?:答|解|故|所以|因此|即|则|得|答案|结果)\s*(?:为|是)?\s*[:：]?\s*")
_UNIT = re.compile(r"(?<=[\d}）)°])(?:\s*(?:平方厘米|平方米|立方厘米|立方米|厘米|毫米|千米|公里|米|秒|千克|克|牛|焦|瓦|伏|安|"
                   r"cm\^?[23²³]?|mm\^?[23²³]?|km/h|m/s\^?2|m/s²|m/s|km|kg|mol|Pa|Hz|mL|Ω)"
                   r"|\s+(?:m\^?[23²³]?|s|g|N|J|W|V|A|L))\s*$")  # a lone letter only after a space: 2m may be a value
_TAIL = re.compile(r"(?:为|是|等于|[:：=])\s*([^\u3400-\u9fff]*[\d√π∞][^\u3400-\u9fff]*)$")
_BARE_SET = re.compile(r"(?<![\\^_}A-Za-z])\{([^{}]*,[^{}]*)\}")
_CJK = re.compile(r"[㐀-鿿]")
_MATHY = re.compile(r"[\d√π∞=<>≤≥≠∈∪∩^/]|\\[a-zA-Z]")
_CONCLUDED = re.compile(r"(?:[：:]|为|是)\s*([^：:]*)$")  # 「患病孩子的概率：1/6」 → 「1/6」


# ================================================================== readings


@dataclass(frozen=True)
class Reading:
    """One way to read an answer: ``num`` (a number), ``set`` (a SymPy set), ``tuple`` (a point), ``expr`` (an
    expression in letters). ``places``: digits after the point of a printed decimal (1.41 → 2), for rounding."""

    kind: str
    value: Any
    places: int | None = None


def _latex():
    try:
        from kernel.vet import latex_in  # type: ignore[import-not-found]
    except ImportError:  # the kernel is not installed in this environment: nothing can be read
        return None
    return latex_in


def _sp():
    import sympy as sp

    return sp


def _prepare(piece: str) -> str:
    s = piece.strip().strip("。.，,、 　")
    s = _PREFIX.sub("", s)
    tail = _TAIL.search(s)  # 「所求概率为 3/10」: the value after the last 「为 / 是 / 等于」
    if tail is not None and _CJK.search(re.sub("或者|并且|或|且", "", s[:tail.start()])):
        s = tail.group(1)
    s = _UNIT.sub("", s).strip()
    s = s.replace("或者", "或").replace("并且", "且")
    s = re.sub(r"(?<!\\text\{)(或|且)", r"\\text{\1}", s)
    return _BARE_SET.sub(lambda m: r"\{" + m.group(1) + r"\}", s)


def _is_name(e) -> bool:
    """A lone letter, or a run of letters such as BE (read as a product of symbols)."""
    sp = _sp()
    return isinstance(e, sp.Symbol) or (isinstance(e, sp.Mul) and all(isinstance(a, sp.Symbol) for a in e.args))


def _num_reading(side, L) -> Reading | None:
    sp = _sp()
    e = side.expr
    if not isinstance(e, sp.Expr) or e.has(sp.oo, -sp.oo, sp.zoo, sp.nan):
        return None
    if e.free_symbols:
        if _is_name(e):  # 「A」「BE」: a letter is a choice or a name, not a value
            return None
        return Reading("expr", e)
    places = L.decimal_places(side.text) if side.text else None
    return Reading("num", e, places if places else None)


def _as_set(r: Reading):
    sp = _sp()
    if r.kind == "set":
        return r.value
    if r.kind == "num":
        return sp.FiniteSet(r.value)
    return None


def _relation_set(piece, L):
    """A relation (chain) in exactly one unknown → its solution set over the reals; None otherwise."""
    sp = _sp()
    exprs = [s.expr for s in piece.sides]
    if any(not isinstance(e, sp.Expr) for e in exprs[:-1]):
        return None
    if piece.ops and piece.ops[-1] == "in":
        if len(piece.sides) == 2 and isinstance(exprs[1], sp.Set) and isinstance(exprs[0], sp.Symbol):
            return exprs[1]
        return None
    if not isinstance(exprs[-1], sp.Expr):
        return None
    syms = set().union(*(e.free_symbols for e in exprs))
    if len(syms) != 1:
        return None
    x = syms.pop()
    rel = {"eq": sp.Eq, "ne": sp.Ne, "lt": sp.Lt, "le": sp.Le, "gt": sp.Gt, "ge": sp.Ge}
    out = sp.S.Reals
    for a, op, b in zip(exprs, piece.ops, exprs[1:]):
        if op not in rel:
            return None
        sol = sp.solveset(rel[op](a, b), x, sp.S.Reals)
        if isinstance(sol, (sp.ConditionSet, sp.ImageSet)):
            return None
        out = sp.Intersection(out, sol)
    return out


def _piece_readings(piece, L) -> list[Reading]:
    sp = _sp()
    if hasattr(piece, "kids"):  # a Group: 或 (any), 且 (all), ± (pm)
        kids = [_piece_readings(k, L) for k in piece.kids]
        if piece.join == "pm":
            nums = [r.value for rs in kids for r in rs if r.kind == "num"]
            return [Reading("set", sp.FiniteSet(*nums))] if len(nums) == len(kids) else []
        sets = []
        for rs in kids:
            s = next((_as_set(r) for r in rs if _as_set(r) is not None), None)
            if s is None:
                return []
            sets.append(s)
        if piece.join == "any" or all(rs and rs[0].kind == "num" for rs in kids):  # x=1, x=2: a list of roots
            return [Reading("set", sp.Union(*sets))]
        return [Reading("set", sp.Intersection(*sets))]
    if not piece.ops:
        r = _num_reading(piece.sides[0], L)
        return [r] if r is not None else []
    if piece.ops == ["eq"] and len(piece.sides) == 2:
        a, b = piece.sides
        for name, val in ((a, b), (b, a)):
            if isinstance(name.expr, sp.Expr) and _is_name(name.expr) and isinstance(val.expr, sp.Expr) \
                    and not (val.expr.free_symbols & name.expr.free_symbols):
                r = _num_reading(val, L)
                if r is not None:
                    return [r]
    s = _relation_set(piece, L)
    return [Reading("set", s)] if s is not None else []


def readings(tex: str) -> list[Reading]:
    """Every reading of one answer piece (an empty list: it does not read as mathematics)."""
    L = _latex()
    if L is None or not tex or len(tex) > MAX_PIECE:
        return []
    sp = _sp()
    out: list[Reading] = []
    try:
        s = L.read_set(tex)
        if isinstance(s, sp.Set):
            out.append(Reading("set", s))
            if isinstance(s, sp.Interval) and s.left_open and s.right_open and s.start.is_finite and s.end.is_finite:
                out.append(Reading("tuple", (s.start, s.end)))  # 「(1,2)」 is also a point
    except Exception:  # noqa: BLE001 - VetOpen, or SymPy refusing an odd input: not a set
        pass
    try:
        segs = L.read(tex)
        if segs:
            out.extend(_piece_readings(segs[-1], L))  # after ⇒ / ∴ the last segment is the result
    except Exception:  # noqa: BLE001
        pass
    return out


# ================================================================== comparing


def _num_eq(a, b, places: int | None = None) -> bool | None:
    sp = _sp()
    try:
        fa, fb = complex(sp.N(a, 30)), complex(sp.N(b, 30))
    except (TypeError, ValueError):
        return None
    if abs(fa.imag) > 1e-12 or abs(fb.imag) > 1e-12:
        return abs(fa - fb) <= REL_TOL * max(1.0, abs(fa), abs(fb))
    if places is not None:
        return round(fa.real, places) == round(fb.real, places)
    return math.isclose(fa.real, fb.real, rel_tol=REL_TOL, abs_tol=1e-12)


def _concrete(s) -> bool:
    sp = _sp()
    if isinstance(s, (sp.Interval, sp.FiniteSet)) or s is sp.S.EmptySet or s is sp.S.Reals:
        return True
    return isinstance(s, sp.Union) and all(_concrete(a) for a in s.args)


def _set_eq(a, b) -> bool | None:
    sp = _sp()
    try:
        if a == b:
            return True
        d1, d2 = sp.Complement(a, b), sp.Complement(b, a)
    except Exception:  # noqa: BLE001
        return None
    if d1 is sp.S.EmptySet and d2 is sp.S.EmptySet:
        return True
    if _concrete(d1) and _concrete(d2):
        return False
    return None


def _expr_eq(a, b) -> bool | None:
    sp = _sp()
    na = {s.name for s in a.free_symbols}
    if na != {s.name for s in b.free_symbols}:
        return False
    rnd = random.Random(7)
    for _ in range(5):
        vals = {n: sp.Rational(rnd.randint(-40, 40), rnd.randint(1, 9)) + sp.Rational(1, 7) for n in na}
        try:
            va = a.subs({s: vals[s.name] for s in a.free_symbols})
            vb = b.subs({s: vals[s.name] for s in b.free_symbols})
            same = _num_eq(va, vb)
        except Exception:  # noqa: BLE001
            return None
        if same is None:
            return None
        if not same:
            return False
    return True


def same(a: Reading, b: Reading) -> bool | None:
    """True / False, or None when the two readings are not of comparable kinds (or cannot be decided)."""
    places = a.places if a.places is not None else b.places
    if a.kind == "num" and b.kind == "num":
        return _num_eq(a.value, b.value, places)
    if a.kind == "set" and b.kind == "set":
        return _set_eq(a.value, b.value)
    if {a.kind, b.kind} == {"num", "set"}:
        num, st = (a, b) if a.kind == "num" else (b, a)
        sp = _sp()
        if isinstance(st.value, sp.FiniteSet) and len(st.value) == 1:
            return _num_eq(num.value, next(iter(st.value)), places)
        return False
    if a.kind == "tuple" and b.kind == "tuple":
        if len(a.value) != len(b.value):
            return False
        got = [_num_eq(x, y) for x, y in zip(a.value, b.value)]
        return None if None in got else all(got)
    if a.kind == "expr" and b.kind == "expr":
        return _expr_eq(a.value, b.value)
    return None


def _norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(c for c in s if not c.isspace() and c not in "。.，,、；;：:（）()[]{}\\$")


def pieces(printed: str) -> list[str]:
    """The pieces of a printed answer: the 【答案】 part only, no leading number, cut at sub-question labels, 「；」
    and line breaks. An answer that is only an analysis (【解析】 …) has none: its last number is not the answer."""
    t = unicodedata.normalize("NFC", printed or "")
    m = _MARK.search(t)
    if m is not None:
        t = t[m.end():]
        nxt = _NEXT_MARK.search(t)
        if nxt is not None:
            t = t[:nxt.start()]
    elif _ANALYSIS_ONLY.match(t):
        return []
    t = _LEAD_NO.sub("", t, count=1)
    out = []
    for chunk in _PART.split(t):
        for p in _SPLIT.split(chunk):
            p = p.strip().strip("。.，,、 　")
            if p:
                out.append(p)
    return out


def _side(answers: Iterable[str]) -> tuple[list[Reading], set[str]]:
    cands: list[Reading] = []
    texts = set()
    for a in answers:
        cands.extend(readings(_prepare(a)))
        if a and _norm_text(a):
            texts.add(_norm_text(a))
    return cands, texts


def compare(printed: str, lesson_answers: Sequence[str], finals: Sequence[str] | None = None) -> str:
    """``agree`` / ``differ`` / ``unknown`` of one printed answer against the lesson's answers (LaTeX or plain text,
    e.g. the ``latex`` of the kernel facts).

    ``finals``: what the lesson gives as its answer (``final_answers``: its conclusion lines). A printed piece that
    equals one of them is a match; one that equals only another lesson value (an intermediate result) proves
    nothing and makes the verdict ``unknown``; ``differ`` still needs a piece that equals no lesson value at all
    (finals or not). ``finals=None`` treats every lesson answer as final (the loose rule of WP9-K); an empty list
    means the lesson names no final answer, so nothing can ``agree``."""
    other, other_texts = _side(lesson_answers)
    if finals is None:
        fin, fin_texts = other, other_texts
    else:
        fin, fin_texts = _side(finals)
    if not (other or other_texts or fin or fin_texts):
        return UNKNOWN
    matched = weak = mismatched = opened = 0
    for raw in pieces(printed):
        tex = _prepare(raw)
        rs = readings(tex) if not _CJK.search(tex.replace(r"\text{或}", "").replace(r"\text{且}", "")) else []
        if not rs:
            norm = _norm_text(raw)
            if norm and norm in fin_texts:
                matched += 1
            elif norm and norm in other_texts:
                weak += 1
            elif _MATHY.search(raw):
                opened += 1  # mathematics we cannot read (or prose around it)
            continue  # prose without mathematics, a choice letter: says nothing
        if any(same(r, c) is True for r in rs for c in fin):
            matched += 1
        elif any(same(r, c) is True for r in rs for c in other):
            weak += 1  # a value the lesson computed on the way, not its answer
        elif any(same(r, c) is False for r in rs for c in (*fin, *other)):
            mismatched += 1
        else:
            opened += 1
    if mismatched:
        return DIFFER
    if matched and not opened and not weak:
        return AGREE
    return UNKNOWN


# ================================================================== the lesson side


def _fact_groups(folder: Path) -> list[list[str]]:
    """The value facts of ``kernel.json``, one group per fact: its ``latex``, and for an angle the degrees with and
    without the ° mark."""
    try:
        raw = json.loads((Path(folder) / "kernel.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    results: Iterable[Any] = [raw] if isinstance(raw, dict) and "facts" in raw else \
        (raw.values() if isinstance(raw, dict) else [])
    out: list[list[str]] = []
    for res in results:
        facts = res.get("facts") if isinstance(res, dict) else None
        if not isinstance(facts, dict):
            continue
        for f in facts.values():
            if not isinstance(f, dict) or f.get("kind") not in VALUE_KINDS or not isinstance(f.get("latex"), str):
                continue
            group = [f["latex"]]
            deg = f.get("deg")
            if isinstance(deg, dict) and isinstance(deg.get("latex"), str):
                group.append(deg["latex"])
                group.append(deg["latex"].replace("^\\circ", "").replace("°", "").strip())
            out.append(group)
    return out


def lesson_answers(folder: Path | None) -> list[str]:
    """The computed answers of a ready lesson: the ``latex`` of every value fact in ``kernel.json`` (an angle also as
    plain degrees). Empty when the lesson has none or its folder cannot be read."""
    if folder is None:
        return []
    return list(dict.fromkeys(a for g in _fact_groups(Path(folder)) for a in g))


def conclusions(folder: Path | None) -> list[str]:
    """The conclusion lines of a ready lesson (``jot conclusion`` in its stanzas: the board's 结论 boxes, which the
    recap stanza and each part's last stanza write; the exact tier fills them from the kernel slot the script names,
    e.g. ``${=F.phi:deg}$``): every math run, the whole line, and the words after its last 「：」/「为」/「是」.
    Questions the student asks (``qas``) and polls are not the lesson's answer and are left out. Empty when the lesson
    writes none or ``lesson.json`` cannot be read."""
    if folder is None:
        return []
    try:
        raw = json.loads((Path(folder) / "lesson.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[str] = []
    for st in (raw.get("stanzas") or []) if isinstance(raw, dict) else []:
        for u in (st.get("utts") or []) if isinstance(st, dict) else []:
            for op in (u.get("ops") or []) if isinstance(u, dict) else []:
                if not isinstance(op, dict) or op.get("k") != "text" or op.get("role") != "conclusion":
                    continue
                runs = [r for r in op.get("runs") or [] if isinstance(r, dict) and isinstance(r.get("s"), str)]
                out.extend(r["s"] for r in runs if r.get("t") == "math")
                line = "".join(r["s"] for r in runs).strip()
                if line:
                    out.append(line)
                    tail = _CONCLUDED.search(line)
                    if tail is not None and tail.group(1).strip():
                        out.append(tail.group(1).strip())
    return list(dict.fromkeys(out))


def final_answers(folder: Path | None) -> list[str]:
    """What the lesson gives as its answer: its ``conclusions``, plus the other forms of every kernel fact equal to
    one of them (a conclusion 「120°」 also accepts a printed 「120」 or 「2π/3」). Empty when the lesson writes no
    conclusion: the lesson package does not record the scheme's answer slot, and nothing else in it tells the final
    answer from an intermediate one."""
    concl = conclusions(folder)
    if not concl:
        return []
    out = list(concl)
    marks = [r for c in concl for r in readings(_prepare(c))]
    if marks:
        for group in _fact_groups(Path(folder)):  # type: ignore[arg-type]
            rs = [r for a in group for r in readings(_prepare(a))]
            if any(same(r, m) is True for r in rs for m in marks):
                out.extend(group)
    return list(dict.fromkeys(out))


# ================================================================== the library side


def read_check(db, qid: int) -> str | None:
    with db.connect() as conn:
        try:
            r = conn.execute("SELECT answer_check FROM questions WHERE id = ?", (qid,)).fetchone()
        except Exception:  # noqa: BLE001 - a library before migration 0004
            return None
    return r[0] if r is not None else None


def _write(conn, qid: int, value: str | None) -> bool:
    cur = conn.execute("UPDATE questions SET answer_check = ? WHERE id = ? AND answer_check IS NOT ?",
                       (value, qid, value))
    return cur.rowcount > 0


def check_lesson(db, lessons_dir: Path | None, lesson_id: str, qids: Iterable[int] | None = None,
                 *, only_missing: bool = False) -> list[int]:
    """Compare the printed answers of the questions on ``lesson_id`` (or only ``qids`` of them) with the ready lesson
    in ``lessons_dir``; questions without a printed answer get NULL. ``only_missing``: leave rows that already have a
    value. Returns the ids whose value changed."""
    with db.connect() as conn:
        rows = conn.execute("SELECT q.id, q.answer_check, a.text FROM questions q LEFT JOIN answers a"
                            " ON a.question_id = q.id WHERE q.lesson_id = ?", (lesson_id,)).fetchall()
    want = set(qids) if qids is not None else None
    rows = [r for r in rows if (want is None or r[0] in want) and not (only_missing and r[1] is not None)]
    if not rows:
        return []
    folder = Path(lessons_dir) / lesson_id if lessons_dir is not None else None
    answers = lesson_answers(folder)
    finals = final_answers(folder)
    results: dict[int, str | None] = {}
    for qid, _old, text in rows:
        if not text or not text.strip():
            results[qid] = None
            continue
        try:
            results[qid] = compare(text, answers, finals)
        except Exception as exc:  # noqa: BLE001 - never let a check break the queue
            log.warning("answer check of question %s failed (%s)", qid, type(exc).__name__)
            results[qid] = UNKNOWN
    changed = []
    with db.connect() as conn:
        for qid, value in results.items():
            if _write(conn, qid, value):
                changed.append(qid)
    return changed


def clear(db, lesson_id: str | None = None, qids: Iterable[int] | None = None) -> list[int]:
    """Back to 「not compared」: every question on ``lesson_id`` (a job of it started: the lesson is being made
    again), or the questions ``qids``. Returns the ids that changed."""
    with db.connect() as conn:
        if lesson_id is not None:
            ids = [r[0] for r in conn.execute("SELECT id FROM questions WHERE lesson_id = ? AND answer_check IS NOT NULL",
                                              (lesson_id,))]
        else:
            ids = list(qids or [])
        return [qid for qid in ids if _write(conn, qid, None)]


def refresh(db, lessons_dir: Path | None, qid: int, lesson_id: str, ready: bool) -> bool:
    """A question was (re)linked to ``lesson_id``: compare when the lesson is ready and the row has no value yet,
    clear it when the lesson is not ready. True when the value changed."""
    if ready:
        return bool(check_lesson(db, lessons_dir, lesson_id, [qid], only_missing=True))
    return bool(clear(db, qids=[qid]))
