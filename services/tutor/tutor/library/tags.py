"""The topic tree and rule tagging (docs/V09-ARCH.md §4.4; WP9-F).

``topics/<subject>.json`` is hand written::

    {"subject": "math", "name": "数学", "topics": [            # the roots are chapters
        {"id": "math.solid", "name": "立体几何", "children": [
            {"id": "math.solid.dihedral", "name": "二面角", "aliases": ["二面角的大小"], "kinds": ["solid3d"],
             "rules": ["二面角", {"re": "平面.{0,10}所成角", "w": 1}]}]}]}

A leaf's ``rules`` are regular expressions run on the *folded* text of a question (``fold``: NFKC, lower case, no
white space, ``x²`` → ``x^2``, dashes unified, LaTeX commands lose their backslash); a rule is a string (weight 2) or
``{"re", "w"}``. The name and aliases of a leaf also count as literal rules (weight 1) unless ``"namerule": false``.
A leaf's score is the sum over its rules of ``w × (1 + ½ × (min(hits, 3) − 1))``; the best five (score > 0) become
``tags`` rows with ``source = 'rule'``.

The ``tags`` table holds four kinds of rows (``rule`` and ``card`` are rebuilt, ``user`` is never touched by a
reindex):

* ``user`` weight 1: added by the teacher; weight 0: removed by the teacher. A removed topic is hidden whatever
  source says it and no reindex ever adds it back (``removed_ids``);
* ``rule`` / ``card``: weight in (0, 1), ``score / (score + 2)`` for rules, 0.9 for a card leaf, 0.5 for a free tag.

``topics_for`` is what ``QuestionSummary.topics`` shows: active rows, strongest first, one entry per topic.
Logs carry counts only, never question text.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from contracts.library import TopicNode, TopicTag

from . import meta

TOPICS_DIR = Path(__file__).resolve().parent / "topics"
SUBJECTS = ("math", "physics", "chem", "bio")
MAX_RULE_TAGS = 5
RULE_WEIGHT = 2.0
NAME_WEIGHT = 1.0
CARD_WEIGHT = 0.9
FREE_WEIGHT = 0.5
FREE = "free:"

_SUPER = str.maketrans({"⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "⁶": "^6", "⁷": "^7",
                        "⁸": "^8", "⁹": "^9", "⁺": "^+", "⁻": "^-", "ⁿ": "^n"})
_SUB = str.maketrans({"₀": "_0", "₁": "_1", "₂": "_2", "₃": "_3", "₄": "_4", "₅": "_5", "₆": "_6", "₇": "_7",
                      "₈": "_8", "₉": "_9", "ₙ": "_n", "ₘ": "_m"})
_MISC = str.maketrans({c: "-" for c in "−–—‐‑‒﹣－"} | {"′": "'", "’": "'", "∣": "|"})
_CMD = re.compile(r"\\(?:left|right|big|Big|displaystyle)\b|\\([A-Za-z]+)")
_LATEX_MAP = {"cdot": "·", "times": "×", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
              "pi": "π", "alpha": "α", "beta": "β", "theta": "θ", "omega": "ω", "varphi": "φ", "phi": "φ",
              "angle": "∠", "triangle": "△", "perp": "⊥", "parallel": "∥", "cap": "∩", "cup": "∪", "infty": "∞"}


def fold(text: str) -> str:
    """The form rules are written against. Not the search normaliser (``library/normalize.py`` is WP9-E's): a lighter
    one, enough for keyword rules."""
    s = unicodedata.normalize("NFKC", (text or "").translate(_SUPER).translate(_SUB).translate(_MISC))
    s = _CMD.sub(lambda m: "" if m.group(1) is None else _LATEX_MAP.get(m.group(1), m.group(1)), s)
    s = s.replace("$", "")
    return re.sub(r"\s+", "", s).lower()


# ---------------------------------------------------------------- the tree


@dataclass(frozen=True)
class Rule:
    pattern: re.Pattern[str]
    weight: float


@dataclass
class Leaf:
    id: str
    name: str
    aliases: list[str]
    kinds: list[str]
    subject: str
    rules: list[Rule] = field(default_factory=list)


@dataclass
class Tree:
    subject: str
    name: str
    roots: list[dict]  # the JSON chapters (nested dicts as written)
    leaves: dict[str, Leaf]


class TopicError(ValueError):
    pass


def _compile(rule: str | dict, default: float) -> Rule:
    if isinstance(rule, str):
        return Rule(re.compile(rule), default)
    return Rule(re.compile(rule["re"]), float(rule.get("w", default)))


def _walk(node: dict, subject: str, out: dict[str, Leaf]) -> None:
    children = node.get("children") or []
    if not children:
        leaf = Leaf(node["id"], node["name"], list(node.get("aliases") or []), list(node.get("kinds") or []), subject)
        for rule in node.get("rules") or []:
            leaf.rules.append(_compile(rule, RULE_WEIGHT))
        if node.get("namerule", True):
            for word in [leaf.name, *leaf.aliases]:
                w = fold(word)
                if len(w) >= 2:
                    leaf.rules.append(Rule(re.compile(re.escape(w)), NAME_WEIGHT))
        out[leaf.id] = leaf
    for child in children:
        _walk(child, subject, out)


def load_tree(path: Path) -> Tree:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    leaves: dict[str, Leaf] = {}
    for root in data["topics"]:
        _walk(root, data["subject"], leaves)
    return Tree(data["subject"], data.get("name", data["subject"]), data["topics"], leaves)


@lru_cache(maxsize=1)
def trees() -> dict[str, Tree]:
    """Every subject's tree by subject word (``math`` …), loaded once."""
    out: dict[str, Tree] = {}
    for path in sorted(TOPICS_DIR.glob("*.json")):
        tree = load_tree(path)
        out[tree.subject] = tree
    return out


def leaf(topic_id: str) -> Leaf | None:
    for tree in trees().values():
        if topic_id in tree.leaves:
            return tree.leaves[topic_id]
    return None


def topic_ids() -> set[str]:
    """Every node id of every tree: leaves and chapters (a user may tag a question with a chapter)."""
    out: set[str] = set()

    def walk(node: dict) -> None:
        out.add(node["id"])
        for c in node.get("children") or []:
            walk(c)

    for tree in trees().values():
        for root in tree.roots:
            walk(root)
    return out


def topic_name(topic_id: str) -> str | None:
    if topic_id.startswith(FREE):
        return topic_id[len(FREE):] or None
    found: list[str] = []

    def walk(node: dict) -> None:
        if node["id"] == topic_id:
            found.append(node["name"])
        for c in node.get("children") or []:
            walk(c)

    for tree in trees().values():
        for root in tree.roots:
            walk(root)
    return found[0] if found else None


@lru_cache(maxsize=1)
def _names() -> dict[str, tuple[str, list[str]]]:
    """node id → (name, aliases) for every node."""
    out: dict[str, tuple[str, list[str]]] = {}

    def walk(node: dict) -> None:
        out[node["id"]] = (node["name"], list(node.get("aliases") or []))
        for c in node.get("children") or []:
            walk(c)

    for tree in trees().values():
        for root in tree.roots:
            walk(root)
    return out


# ---------------------------------------------------------------- scoring


def score_text(subject: str | None, text: str) -> list[tuple[str, float]]:
    """``(leaf id, score)`` for every leaf with a hit in ``text``, best first (ties by id). ``subject`` limits the
    trees; None tries them all (a text of unknown subject)."""
    folded = fold(text)
    if not folded:
        return []
    candidates = [trees()[subject]] if subject in trees() else (list(trees().values()) if subject is None else [])
    scored: list[tuple[str, float]] = []
    for tree in candidates:
        for lf in tree.leaves.values():
            total = 0.0
            for rule in lf.rules:
                hits = len(rule.pattern.findall(folded))
                if hits:
                    total += rule.weight * (1 + 0.5 * (min(hits, 3) - 1))
            if total > 0:
                scored.append((lf.id, total))
    scored.sort(key=lambda p: (-p[1], p[0]))
    return scored


def rule_tags(subject: str | None, text: str, limit: int = MAX_RULE_TAGS) -> list[tuple[str, float]]:
    """The leaves a question gets from the rules, as ``(id, weight)`` with weight in (0, 1)."""
    return [(tid, round(s / (s + 2.0), 3)) for tid, s in score_text(subject, text)[:limit]]


# ---------------------------------------------------------------- the tags table


def removed_ids(conn: sqlite3.Connection, qid: int) -> set[str]:
    """Topics the teacher removed from this question (``user`` rows of weight 0)."""
    return {r[0] for r in conn.execute("SELECT topic_id FROM tags WHERE question_id = ? AND source = 'user' "
                                       "AND weight = 0", (qid,))}


def _question_inputs(conn: sqlite3.Connection, ids: Sequence[int]) -> list[sqlite3.Row]:
    out: list[sqlite3.Row] = []
    for i in range(0, len(ids), 500):
        chunk = list(ids[i:i + 500])
        marks = ",".join("?" * len(chunk))
        out += conn.execute(
            f"SELECT q.id, q.text, p.subject, p.source AS psource,"
            f" (SELECT group_concat(o.text, ' ') FROM question_opts o WHERE o.question_id = q.id) AS opts"
            f" FROM questions q JOIN papers p ON p.id = q.paper_id WHERE q.id IN ({marks})", chunk).fetchall()
    return out


def subject_of_row(row: sqlite3.Row) -> str | None:
    """The subject a question is tagged under: its paper's, else voted from its own text (the chat paper)."""
    if row["subject"]:
        return row["subject"]
    return meta.vote_subject([row["text"] or ""])


def apply(conn: sqlite3.Connection, question_ids: Iterable[int]) -> None:
    """Rebuild the ``rule`` tags of the questions. ``card``, ``model`` and ``user`` rows stay; a topic the teacher
    removed is not written."""
    ids = list(dict.fromkeys(question_ids))
    for row in _question_inputs(conn, ids):
        qid = row["id"]
        conn.execute("DELETE FROM tags WHERE question_id = ? AND source = 'rule'", (qid,))
        text = (row["text"] or "") + " " + (row["opts"] or "")
        removed = removed_ids(conn, qid)
        n = 0
        for tid, weight in rule_tags(subject_of_row(row), text, limit=MAX_RULE_TAGS + len(removed)):
            if tid in removed:
                continue
            conn.execute("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'rule', ?)",
                         (qid, tid, weight))
            n += 1
            if n >= MAX_RULE_TAGS:
                break


def set_user_tags(conn: sqlite3.Connection, qid: int, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None:
    """The teacher's edit: ``add`` → ``user`` weight 1, ``remove`` → ``user`` weight 0 (hides the topic whatever
    source says it, and survives every reindex). Unknown ids raise ``TopicError``; ``free:`` ids are accepted."""
    known = topic_ids()
    for tid in [*add, *remove]:
        if tid not in known and not (tid.startswith(FREE) and len(tid) > len(FREE)):
            raise TopicError(tid)
    for tid in add:
        conn.execute("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'user', 1)",
                     (qid, tid))
    for tid in remove:
        conn.execute("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'user', 0)",
                     (qid, tid))


_PRIORITY = {"user": 3, "card": 2, "model": 1, "rule": 0}


def topics_for(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, list[TopicTag]]:
    """What ``QuestionSummary.topics`` shows, for each id (an empty list when none): rows of weight > 0, without any
    topic the teacher removed, one entry per topic (the source with the best priority), strongest first."""
    out: dict[int, list[TopicTag]] = {i: [] for i in ids}
    for k in range(0, len(ids), 500):
        chunk = list(ids[k:k + 500])
        marks = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"SELECT question_id, topic_id, source, weight FROM tags WHERE question_id IN ({marks})", chunk).fetchall()
        removed = {(r["question_id"], r["topic_id"]) for r in rows if r["source"] == "user" and r["weight"] == 0}
        best: dict[tuple[int, str], sqlite3.Row] = {}
        for r in rows:
            key = (r["question_id"], r["topic_id"])
            if r["weight"] <= 0 or key in removed:
                continue
            cur = best.get(key)
            if cur is None or (_PRIORITY[r["source"]], r["weight"]) > (_PRIORITY[cur["source"]], cur["weight"]):
                best[key] = r
        for (qid, tid), r in sorted(best.items(), key=lambda kv: (kv[0][0], -kv[1]["weight"], kv[0][1])):
            name = topic_name(tid)
            if name:
                out[qid].append(TopicTag(id=tid, name=name, source=r["source"]))
    return out


def index_terms(conn: sqlite3.Connection, qid: int) -> list[str]:
    """Names and aliases of the active topics of a question: the words WP9-E puts in ``qfts.tags`` (free tags give
    their name)."""
    terms: list[str] = []
    for tag in topics_for(conn, [qid])[qid]:
        terms.append(tag.name)
        terms += _names().get(tag.id, ("", []))[1]
    return terms


ACTIVE_TAGS_SQL = (
    "SELECT t.question_id, t.topic_id FROM tags t WHERE t.weight > 0 AND NOT EXISTS ("
    " SELECT 1 FROM tags u WHERE u.question_id = t.question_id AND u.topic_id = t.topic_id"
    " AND u.source = 'user' AND u.weight = 0)")
"""Every (question, topic) pair that is shown: for the ``topic=`` filter of the search and for ``counts``. A removed
topic never counts."""


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Questions per node id, with the subtree folded in (a leaf's count rolls up into its chapter)."""
    per: dict[str, set[int]] = {}
    for r in conn.execute(ACTIVE_TAGS_SQL):
        tid = r["topic_id"]
        if tid.startswith(FREE):
            continue
        parts = tid.split(".")
        for k in range(1, len(parts) + 1):
            per.setdefault(".".join(parts[:k]), set()).add(r["question_id"])
    return {k: len(v) for k, v in per.items()}


def _node(raw: dict, cnt: dict[str, int] | None) -> TopicNode:
    return TopicNode(id=raw["id"], name=raw["name"], aliases=list(raw.get("aliases") or []),
                     children=[_node(c, cnt) for c in raw.get("children") or []], kinds=list(raw.get("kinds") or []),
                     count=None if cnt is None else cnt.get(raw["id"], 0))


def tree_nodes(subject: str | None = None, cnt: dict[str, int] | None = None) -> list[TopicNode]:
    """``GET /topics?subject``: the chapters (roots) with their subtrees; every subject when ``subject`` is None, an
    empty list for a subject without a tree."""
    subjects = [subject] if subject else list(trees())
    return [_node(root, cnt) for s in subjects if s in trees() for root in trees()[s].roots]
