"""Retrieval features of a problem and of an exemplar lesson (docs/V12-ARCH.md §3.1, §3.2; WP12-2).

Both sides get the same six items (``Features``): ``kind`` (figure kind, None when nothing says), ``topics`` (topic
leaves with weights, ``tags.rule_tags``), ``chapters`` (leaf ids without their last part), ``methods`` (method words),
``qtype`` and ``text`` (the problem, normalised, at most ``TEXT_CHARS``). An exemplar lesson (``LessonFeatures``) has
also its ``tier``, the ``kinds`` of all its fig blocks and ``ops``, the signature of its model layer.

Everything here is a pure function of its inputs (no clock, no randomness, no database). Nothing here reads a
learner's data, and nothing here logs text.

The ``tags`` / ``meta`` helpers live in ``tutor.library`` (pure modules: regular expressions over the topic tree).
They are imported inside the functions, so importing this module never imports the library package.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..prompts import _KIND_WORDS, GENERAL_EXAMPLE, KIND_EXAMPLE

# Bumped whenever anything that changes a retrieval result changes (METHOD_WORDS, the features, the scoring of
# WP12-4). Never part of a lesson cache key (§7.1).
RETRIEVER = "r1"
TEXT_CHARS = 1500  # problem text kept for text similarity (= library.dedup.SIM_CHARS)

# boardscript.parser.TEMPLATE_KINDS (= generate.TEMPLATE_KINDS) and the two general-tier kinds: a card figure that
# names one of these is the problem's kind; "general" (none fits) is not a kind.
TEMPLATE_KINDS = frozenset({"solid3d", "plot2d", "chem", "pedigree", "mol3d", "plane2d"})
GENERAL_KINDS = frozenset({"calc", "line1d"})
KNOWN_KINDS = TEMPLATE_KINDS | GENERAL_KINDS | frozenset(KIND_EXAMPLE) | frozenset(GENERAL_EXAMPLE)

# Method names of high-school mathematics (and a few of the science templates) a lesson may be about. A word counts
# when it occurs in the (NFKC, no white space) text it is looked for in. Changing this list changes RETRIEVER.
METHOD_WORDS: tuple[str, ...] = (
    # counting and probability
    "捆绑法", "插空法", "隔板法", "间接法", "列举", "分类讨论", "分步", "古典概型", "二项分布", "独立重复", "条件概率",
    "对立事件", "互斥",
    # algebra
    "配方", "因式分解", "换元", "判别式", "韦达定理", "待定系数", "数形结合", "数轴", "穿根", "去绝对值",
    "分式化整式", "基本不等式",
    # sequences
    "通项", "求和公式", "累加", "累乘", "错位相减", "裂项", "倒序相加", "数学归纳法",
    # trigonometry
    "弦化切", "二倍角", "和差角", "诱导公式", "辅助角", "同角三角函数", "正弦定理", "余弦定理",
    # functions and calculus
    "导数", "单调性", "极值", "零点", "平移",
    # geometry
    "建系", "向量法", "法向量", "等体积", "展开图", "割补", "三垂线", "射影", "反证法",
)

_SECTION = re.compile(r"^(stanza|qa|poll)\s+(\S+)(?:\s+(.*))?$")
_FIG = re.compile(r"^fig\s+(\S+)\s+(\S+)")
_HEAD = re.compile(r"^(lesson|use|tier|aim)(?:\s+(.*))?$")
_CALL = re.compile(r"(?<![A-Za-z0-9_.])([a-z][a-z0-9_]*)\(")
_QUOTED = re.compile(r'"[^"]*"')
_FUNC_DEF = re.compile(r"^\s*func\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
# Statement words every model layer has: they say nothing about what kind of lesson it is.
GENERIC_HEADS = frozenset({"ask", "let", "prove", "check"})


# ---------------------------------------------------------------- text helpers


def squash(text: str | None) -> str:
    """NFKC, no white space: the form method words and card methods are compared in."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def problem_text(text: str | None) -> str:
    """The problem as the features keep it: NFKC, runs of white space as one space, at most ``TEXT_CHARS``."""
    return " ".join(unicodedata.normalize("NFKC", text or "").split())[:TEXT_CHARS]


def method_hits(text: str | None) -> list[str]:
    """``METHOD_WORDS`` found in ``text``, in list order."""
    s = squash(text)
    return [w for w in METHOD_WORDS if w in s] if s else []


def chapters_of(topics: Iterable[str]) -> tuple[str, ...]:
    """``math.seq.arith`` → ``math.seq``; a chapter id (``math.seq``) is its own chapter; a subject id (``math``) has
    none. Sorted, without duplicates."""
    return tuple(sorted({t.rsplit(".", 1)[0] if t.count(".") >= 2 else t for t in topics if "." in t}))


def kind_from_words(problem: str | None) -> str | None:
    """``prompts.guess_kind`` without its default: the first kind of ``_KIND_WORDS`` one of whose words occurs in the
    problem, else None (``guess_kind`` would say ``solid3d``, §2.5)."""
    text = problem or ""
    for kind, words in _KIND_WORDS:
        if any(w in text for w in words):
            return kind
    return None


def card_dict(card: Any) -> dict[str, Any] | None:
    """A ``ProblemCard`` (model or plain dict), as a dict; None for anything else."""
    if card is None:
        return None
    dump = getattr(card, "model_dump", None)
    got = dump() if callable(dump) else card
    return got if isinstance(got, dict) else None


def card_kind(card: Any) -> str | None:
    figure = (card_dict(card) or {}).get("figure")
    return figure if isinstance(figure, str) and figure in KNOWN_KINDS else None


def card_methods(card: Any) -> list[str]:
    """``parts[].methods`` of a card, squashed, in order, without duplicates."""
    out: list[str] = []
    for part in (card_dict(card) or {}).get("parts") or []:
        for m in (part.get("methods") if isinstance(part, dict) else None) or []:
            s = squash(m) if isinstance(m, str) else ""
            if s and s not in out:
                out.append(s)
    return out


# ---------------------------------------------------------------- the two sides


@dataclass(frozen=True)
class Features:
    """What retrieval knows about one problem (§3.1). ``topics`` are ``(leaf id, weight)`` sorted by id."""

    kind: str | None
    topics: tuple[tuple[str, float], ...]
    chapters: tuple[str, ...]
    methods: tuple[str, ...]
    qtype: str
    text: str

    @property
    def topic_ids(self) -> tuple[str, ...]:
        return tuple(t for t, _ in self.topics)


@dataclass(frozen=True)
class LessonFeatures(Features):
    """An exemplar lesson's features (§3.2): the problem's six items plus what its script says."""

    tier: str | None = None
    kinds: tuple[str, ...] = ()
    ops: tuple[str, ...] = ()
    pkey: str = ""


def topics_of(problem: str, subject: str | None = None, added: Iterable[str] = (),
              removed: Iterable[str] = ()) -> tuple[tuple[str, float], ...]:
    """The topic leaves of a problem: ``tags.rule_tags`` (subject from ``meta.detect_subject`` when not given). With no
    subject the rules of every subject run; then only the leaves of the subject of the strongest leaf are kept (a
    counting problem should not also be a chemistry isomer problem). The teacher's ``added`` leaves (weight 1) are
    joined, ``removed`` ones dropped."""
    from tutor.library import meta, tags

    subject = subject or meta.detect_subject(None, [problem])
    found = [(t, float(w)) for t, w in tags.rule_tags(subject, problem)]
    if subject is None and found:
        root = found[0][0].split(".", 1)[0]  # rule_tags is strongest first, ties by id
        found = [(t, w) for t, w in found if t.split(".", 1)[0] == root]
    gone = set(removed)
    out = {t: w for t, w in found if t not in gone}
    for t in added:
        if t not in gone:
            out[t] = 1.0
    return tuple(sorted(out.items()))


def query_features(problem: str, card: Any = None, *, subject: str | None = None, added: Iterable[str] = (),
                   removed: Iterable[str] = ()) -> Features:
    """The new problem's side (§3.1), known before fig: from the problem text and step A's card (None when step A
    did not run). ``added`` / ``removed``: the teacher's topic edits when the problem is in the question bank."""
    from tutor.library import meta

    text = problem_text(problem)
    topics = topics_of(problem or "", subject, added, removed)
    methods = card_methods(card)
    for words in [*[method_hits(m) for m in methods], method_hits(problem)]:
        methods += [w for w in words if w not in methods]
    return Features(kind=card_kind(card) or kind_from_words(problem), topics=topics,
                    chapters=chapters_of(t for t, _ in topics), methods=tuple(methods),
                    qtype=meta.guess_qtype(problem or ""), text=text)


def lesson_features(problem: str, script: str, card: Any = None, scheme: Any = None, *, tier: str | None = None,
                    subject: str | None = None, added: Iterable[str] = (), removed: Iterable[str] = ()) -> LessonFeatures:
    """An exemplar lesson's side (§3.2), computed when it is indexed: the problem's features (problem text from the
    question bank or the evaluation case), plus ``tier`` (given, else the script's ``tier`` line, else exact),
    ``kinds``, ``ops``, and method words of the scheme's titles / briefs (``scheme.json``, when there is one) and of
    the script's stanza titles."""
    from tutor.modelport.replay import problem_key

    base = query_features(problem, card, subject=subject, added=added, removed=removed)
    parsed = parse_script(script)
    methods = list(base.methods)
    sources = [*scheme_words(scheme), *(s.title for s in parsed.sections if s.kind == "stanza")]
    for words in (method_hits(s) for s in sources):
        methods += [w for w in words if w not in methods]
    head_tier = parsed.head.get("tier")
    kinds = tuple(sorted({k for _, k in parsed.figs}))
    first = parsed.figs[0][1] if parsed.figs else None  # the lesson's own figure when neither card nor words say
    return LessonFeatures(kind=base.kind or first, topics=base.topics,
                          chapters=base.chapters, methods=tuple(methods), qtype=base.qtype, text=base.text,
                          tier=tier or head_tier or "exact", kinds=kinds, ops=ops_signature(script),
                          pkey=problem_key(problem or ""))


def scheme_words(scheme: Any) -> list[str]:
    """Titles and briefs of a ``LessonScheme`` (model or dict), in order; [] for None."""
    dump = getattr(scheme, "model_dump", None)
    data = dump() if callable(dump) else scheme
    if not isinstance(data, dict):
        return []
    out: list[str] = []
    for part in data.get("parts") or []:
        if isinstance(part, dict):
            out += [str(part.get(k) or "") for k in ("title", "brief")]
    return out


# ---------------------------------------------------------------- the script


@dataclass(frozen=True)
class Section:
    """One ``stanza`` / ``qa`` / ``poll`` block of a script: its head line and every line up to the next block."""

    kind: str
    id: str
    title: str
    text: str  # the block, comment lines dropped, trailing blank lines trimmed


@dataclass(frozen=True)
class ParsedScript:
    head: dict[str, str]  # lesson / use / tier / aim → the rest of the line (the first of each)
    figs: tuple[tuple[str, str], ...]  # (name, kind) of every fig block, in order
    front: str  # header and fig blocks: everything before the first section (comments dropped)
    sections: tuple[Section, ...]


def without_comments(text: str) -> list[str]:
    """The lines of a script without ``#`` comment lines (a ``#k1`` tag inside an action line stays)."""
    return [ln for ln in (text or "").splitlines() if not ln.lstrip().startswith("#")]


def _tidy(lines: list[str]) -> str:
    """Join lines, keeping at most one blank line in a row, no blank lines at either end."""
    out: list[str] = []
    for ln in lines:
        if ln.strip() or (out and out[-1].strip()):
            out.append(ln.rstrip())
    return "\n".join(out).strip("\n")


def parse_script(text: str) -> ParsedScript:
    """A light, line-based reading of a ``.bs`` script: enough for features and cuts, never a compile."""
    lines = without_comments(text)
    head: dict[str, str] = {}
    figs: list[tuple[str, str]] = []
    front: list[str] = []
    sections: list[tuple[str, str, str, list[str]]] = []
    for ln in lines:
        m = _SECTION.match(ln)
        if m:
            sections.append((m.group(1), m.group(2), (m.group(3) or "").strip(), [ln]))
            continue
        if sections:
            sections[-1][3].append(ln)
            continue
        front.append(ln)
        if (h := _HEAD.match(ln)) and h.group(1) not in head:
            head[h.group(1)] = (h.group(2) or "").strip()
        if f := _FIG.match(ln):
            figs.append((f.group(1), f.group(2)))
    return ParsedScript(head=head, figs=tuple(figs), front=_tidy(front),
                        sections=tuple(Section(k, i, t, _tidy(body)) for k, i, t, body in sections))


def script_kinds(script: str) -> tuple[str, ...]:
    """Every ``fig X <kind>`` of a script, sorted, without duplicates."""
    return tuple(sorted({k for _, k in parse_script(script).figs}))


def ops_signature(script: str) -> tuple[str, ...]:
    """The model layer's signature (§3.2): for every line of every fig block, its head word (``solid`` with its
    solid: ``solid pyramid``) and the names of the measures / constructions it calls (``dihedral``, ``len``,
    ``value``, ``solve``…). Left out: the statement words every block has (``GENERIC_HEADS``), the ``check`` lines
    (numbers only), the functions the script defines itself (``func a(n)``) and anything that is not a lower-case
    identifier (``HCl(浓)``). Sorted, without duplicates."""
    front = parse_script(script).front.splitlines()
    own = {m.group(1) for ln in front if (m := _FUNC_DEF.match(ln))}
    out: set[str] = set()
    in_fig = False
    for ln in front:
        if _FIG.match(ln):
            in_fig = True
            continue
        if not ln.strip():
            continue
        if not ln[:1].isspace():  # a header line (lesson / use / tier / aim) ends a fig block
            in_fig = False
            continue
        if not in_fig:
            continue
        words = ln.split()
        head = words[0]
        if head == "check":
            continue
        if head not in GENERIC_HEADS:
            out.add(f"solid {words[1]}" if head == "solid" and len(words) > 1 else head)
        if head in ("rxn", "mol", "ind"):  # formulas and individuals, never calls
            continue
        out.update(name for name in _CALL.findall(_QUOTED.sub(" ", ln)) if name not in own)
    return tuple(sorted(out))


__all__ = ["GENERAL_KINDS", "GENERIC_HEADS", "KNOWN_KINDS", "METHOD_WORDS", "RETRIEVER", "TEMPLATE_KINDS", "TEXT_CHARS",
           "Features", "LessonFeatures", "ParsedScript", "Section", "card_dict", "card_kind", "card_methods",
           "chapters_of", "kind_from_words", "lesson_features", "method_hits", "ops_signature", "parse_script",
           "problem_text", "query_features", "scheme_words", "script_kinds", "squash", "topics_of", "without_comments"]
