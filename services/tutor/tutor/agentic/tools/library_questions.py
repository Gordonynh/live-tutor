"""``library_questions``: look questions up in the library, read only (docs/V13-ARCH.md §3.3, §4.7; WP13-6).

Takes the place of upstream's question-bank / retrieval tools. A topic (an id of the topic tree, or a name or alias
of one) and / or search words go through the library's own search (``LibraryStore.search_questions``); questions of
the virtual papers (「零散题目」, 「聊天里出的练习题」) are left out. Ranking (§4.7, the same pieces as the V10
recommendation, ``learner.recommend``): questions the learner studied in the last 7 days (and their ``same`` twins)
last, a ready lesson first, then the difficulty closest to the target (``difficulty_fit``), then the id.

Each hit gives the model the question id, paper and number, difficulty, whether a lesson is ready (opening it costs
nothing) and the first 200 characters of the question. Never the printed answer, never the answer check. The search
words may show on the tool row (``agentic/sse.py`` whitelist); they are never logged.

v1.4 (docs/V14-ARCH.md §3.3, §4.5, §5.3; WP14-3b): generated questions (``papers.source = gen``) are ordinary hits
now (the ``gen`` paper is not a virtual paper); each hit also says ``generated`` (a generated practice question) and
``keyed`` (the library holds an answer the code can grade: a generated question's ``gen_keys`` row graded by choice
or value, or an imported question whose printed answer is an option letter of a choice question or reads as a
value). :func:`question_key` reads that answer for ``mastery_quiz(library_question_id)``; it is server-side only and
never part of a tool result.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

from .start_lesson import current_env

log = logging.getLogger("tutor.agentic")

MAX_HITS = 5
SEARCH_ROWS = 40
EXCERPT = 200
VIRTUAL_SOURCES = ("chat", "practice")
DIFFICULTY_NAMES = {1: "易", 2: "中", 3: "难"}
GEN_SOURCE = "gen"
LETTERS = "ABCD"
TRUE_FALSE_OPTIONS = (("A", "对"), ("B", "错"))
# a printed answer that names one option: 「B」, 「答案：B」, 「(B)」, 「选 B。」
_LETTER_ANSWER = re.compile(r"^\s*(?:答案|故选|选)?\s*[:：]?\s*[（(]?\s*([A-Da-d])\s*[)）]?\s*[.。]?\s*$")


# ---------------------------------------------------------------- the server-side answer of a library question


@dataclass
class LibraryKey:
    """What ``mastery_quiz(library_question_id)`` poses: the stem, the options (choice), the card type (``choice`` /
    ``short`` / ``open``), the answer (an option letter for choice, else the value / model answer), the explanation and
    ``verify`` of a generated question. Server side only: never in a tool result, never logged."""

    question_id: int
    prompt: str
    question_type: str
    answer: str
    options: list[dict[str, str]] = field(default_factory=list)
    explanation: str = ""
    verify: str = ""
    difficulty: int | None = None
    generated: bool = False


def _letter(text: str) -> str | None:
    m = _LETTER_ANSWER.match(text or "")
    return m.group(1).upper() if m else None


def _reads_as_value(text: str) -> bool:
    try:
        from tutor.agentic.judging import read_value
    except ImportError:
        return False
    try:
        return read_value(text) is not None
    except Exception:  # noqa: BLE001 - an unreadable answer is "not a value"
        return False


def _gen_key(gen: Any, opts: list[dict[str, str]]) -> tuple[str, str, list[dict[str, str]]] | None:
    """``(card type, answer, options)`` of a generated question from its ``gen_keys`` row, or None."""
    if gen is None or not (gen.answer or "").strip():
        return None
    if gen.up_type == "true_false":
        letter = (gen.answer or "").strip().upper()[:1]
        options = opts or [{"label": lab, "body": body} for lab, body in TRUE_FALSE_OPTIONS]
        return ("choice", letter, options) if letter in LETTERS[:len(options)] else None
    if gen.up_type == "choice" or gen.grader == "choice":
        letter = (gen.answer or "").strip().upper()[:1]
        return ("choice", letter, opts) if len(opts) >= 2 and letter in LETTERS[:len(opts)] else None
    if gen.grader == "judge":
        return "short", gen.answer.strip(), []
    return "open", gen.answer.strip(), []  # a model-graded question: its answer is the model answer


def _imported_key(qtype: str, answer: str, opts: list[dict[str, str]]) -> tuple[str, str, list[dict[str, str]]] | None:
    """``(card type, answer, options)`` of an imported question from its printed answer: an option letter of a choice
    question, or a value (§5.3); anything else is not usable."""
    text = (answer or "").strip()
    if not text:
        return None
    letter = _letter(text)
    if len(opts) >= 2 and letter is not None and letter in LETTERS[:len(opts)]:
        return "choice", letter, opts
    if qtype == "choice" or opts:
        return None
    if _reads_as_value(text):
        return "short", text, []
    return None


def _options_of(conn: Any, ids: list[int]) -> dict[int, list[dict[str, str]]]:
    out: dict[int, list[dict[str, str]]] = {}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    for r in conn.execute(f"SELECT question_id, label, text FROM question_opts WHERE question_id IN ({marks})"
                          " ORDER BY question_id, label", ids):
        body = " ".join((r["text"] or "").split())
        label = str(r["label"] or "").strip().upper()[:1]
        if body and label in LETTERS:
            out.setdefault(int(r["question_id"]), []).append({"label": label, "body": body[:300]})
    return out


def _gen_keys(conn: Any, ids: list[int]) -> dict[int, Any]:
    try:
        from tutor.library.generated import keys_of
    except ImportError:
        return {}
    try:
        return keys_of(conn, ids)
    except Exception:  # noqa: BLE001 - a library before migration 0006 has no generated keys
        return {}


def key_flags(conn: Any, rows: dict[int, Any]) -> dict[int, tuple[bool, bool]]:
    """``{question id: (generated, keyed)}`` for the question rows ``rows`` (they carry ``qtype`` and ``source``)."""
    ids = sorted(rows)
    if not ids:
        return {}
    opts = _options_of(conn, ids)
    gens = _gen_keys(conn, [i for i in ids if rows[i]["source"] == GEN_SOURCE])
    marks = ",".join("?" * len(ids))
    printed = {int(r[0]): r[1] for r in conn.execute(f"SELECT question_id, text FROM answers WHERE question_id IN"
                                                     f" ({marks})", ids)}
    out: dict[int, tuple[bool, bool]] = {}
    for qid in ids:
        generated = rows[qid]["source"] == GEN_SOURCE
        if generated:
            got = _gen_key(gens.get(qid), opts.get(qid, []))
            keyed = got is not None and got[0] in ("choice", "short")
        else:
            keyed = _imported_key(rows[qid]["qtype"] or "", printed.get(qid, ""), opts.get(qid, [])) is not None
        out[qid] = (generated, keyed)
    return out


def question_key(library: Any, question_id: int) -> LibraryKey | None:
    """The question ``question_id`` with its answer, for ``mastery_quiz(library_question_id)`` (§5.3): a generated
    question's ``gen_keys`` row (choice, true / false, value or model answer), an imported question's printed answer
    when it is an option letter of a choice question or reads as a value. None when the question is missing or has
    no usable answer. Server side only."""
    if library is None:
        return None
    with library.db.connect() as conn:
        r = conn.execute("SELECT q.id, q.text, q.qtype, q.difficulty_set, q.difficulty_est, p.source FROM questions q"
                         " JOIN papers p ON p.id = q.paper_id WHERE q.id = ?", (int(question_id),)).fetchone()
        if r is None or not (r["text"] or "").strip():
            return None
        qid = int(r["id"])
        opts = _options_of(conn, [qid]).get(qid, [])
        generated = r["source"] == GEN_SOURCE
        explanation = verify = ""
        if generated:
            gen = _gen_keys(conn, [qid]).get(qid)
            got = _gen_key(gen, opts)
            if gen is not None:
                explanation, verify = gen.explanation or "", gen.verify or ""
        else:
            a = conn.execute("SELECT text FROM answers WHERE question_id = ?", (qid,)).fetchone()
            got = _imported_key(r["qtype"] or "", a[0] if a is not None else "", opts)
    if got is None:
        return None
    qtype, answer, options = got
    diff = r["difficulty_set"] if r["difficulty_set"] is not None else r["difficulty_est"]
    return LibraryKey(question_id=qid, prompt=(r["text"] or "").strip(), question_type=qtype, answer=answer,
                      options=options, explanation=explanation, verify=verify,
                      difficulty=int(diff) if isinstance(diff, (int, float)) else None, generated=generated)


def resolve_topic(raw: str) -> str | None:
    """A topic id from an id, a name or an alias of the topic tree (exact first, then the shortest containing
    match); None when nothing matches."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        from tutor.library.search import topic_table
        from tutor.library.tags import topic_ids
    except ImportError:
        return None
    if s in topic_ids():
        return s
    table = topic_table()
    for tid, names in sorted(table.items()):
        if s in names:
            return tid
    loose = [(len(n), tid) for tid, names in table.items() for n in names if n and (s in n or n in s) and len(n) >= 2]
    return min(loose)[1] if loose else None


def search(deps: Any, *, query: str | None, topic: str | None, learner: str | None, target: int = 2,
           limit: int = 3, now: float | None = None) -> list[dict[str, Any]]:
    """Ranked hits: ``id``, ``title``, ``difficulty``, ``ready``, ``excerpt``, ``recent``, ``generated``, ``keyed``
    (no answers)."""
    from contracts import QuestionQuery

    lib = deps.library
    if lib is None:
        return []
    tid = resolve_topic(topic or "") if topic else None
    find = (query or "").strip() or (None if tid else (topic or "").strip() or None)
    pages = []
    try:
        pages.append(lib.store.search_questions(QuestionQuery(find=find[:200] if find else None, topic=tid,
                                                              limit=SEARCH_ROWS)))
        if not pages[0].items and find and tid:  # the words narrowed a topic to nothing: the topic alone
            pages.append(lib.store.search_questions(QuestionQuery(topic=tid, limit=SEARCH_ROWS)))
    except ValueError:
        return []
    items = [it for page in pages for it in page.items]
    if not items:
        return []
    with lib.db.connect() as lconn:
        ids = sorted({it.id for it in items})
        marks = ",".join("?" * len(ids))
        rows = {r["id"]: r for r in lconn.execute(
            f"SELECT q.id, q.text, q.label, q.qtype, q.difficulty_set, q.difficulty_est, p.title, p.source"
            f" FROM questions q JOIN papers p ON p.id = q.paper_id WHERE q.id IN ({marks})", ids)}
        try:
            flags = key_flags(lconn, {i: r for i, r in rows.items() if r["source"] not in VIRTUAL_SOURCES})
        except Exception as exc:  # noqa: BLE001 - hits without the key flags
            log.info("library_questions: key flags not read (%s)", type(exc).__name__)
            flags = {}
        recent: set[int] = set()
        learners = deps.learners
        if learners is not None and learner:
            try:
                from tutor.learner.recommend import recent_questions

                with learners.db.connect() as conn:
                    recent = recent_questions(conn, lconn, learner, now=time.time() if now is None else now)
            except Exception as exc:  # noqa: BLE001 - ranking without the learner's history
                log.info("library_questions: recent questions not read (%s)", type(exc).__name__)
    from tutor.learner.recommend import difficulty_fit

    seen: set[int] = set()
    hits = []
    for it in items:
        r = rows.get(it.id)
        if r is None or it.id in seen or r["source"] in VIRTUAL_SOURCES:
            continue
        seen.add(it.id)
        diff = r["difficulty_set"] if r["difficulty_set"] is not None else r["difficulty_est"]
        ready = it.prep == "ready" and bool(it.lesson_id)
        hits.append({"id": it.id, "title": f"{r['title'] or '未命名试卷'} · 第 {r['label']} 题", "difficulty": diff,
                     "ready": ready, "excerpt": " ".join((r["text"] or "").split())[:EXCERPT],
                     "recent": it.id in recent, "generated": flags.get(it.id, (r["source"] == GEN_SOURCE, False))[0],
                     "keyed": flags.get(it.id, (False, False))[1], "_fit": difficulty_fit(diff, target)})
    hits.sort(key=lambda h: (h["recent"], not h["ready"], -h["_fit"], h["id"]))
    for h in hits:
        h.pop("_fit")
    return hits[:max(1, min(MAX_HITS, limit))]


def render(hits: list[dict[str, Any]]) -> str:
    if not hits:
        return "题库里没有找到合适的题。换个关键词或考点再查，或者直接用聊天讲。"
    lines = []
    for h in hits:
        diff = DIFFICULTY_NAMES.get(h["difficulty"] or 0, "未定")
        state = "课已备好（开课不花钱）" if h["ready"] else "还没有课"
        recent = "；7 天内学过" if h["recent"] else ""
        gen = "；生成的练习题" if h.get("generated") else ""
        keyed = "；有可判分的答案" if h.get("keyed") else ""
        lines.append(f"- 题号 {h['id']}：{h['title']}，难度{diff}，{state}{recent}{gen}{keyed}。题目：{h['excerpt']}")
    return ("题库里找到这些题（用 start_lesson 的 source=library 和题号开课；导学里「有可判分的答案」的题可以用"
            " mastery_quiz 的 library_question_id 直接出）：\n" + "\n".join(lines))


class LibraryQuestionsTool(BaseTool):
    """Search the question library (read only)."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="library_questions",
            description=(
                "Search the question library by topic and/or keywords (read only). Returns up to 5 questions: id, "
                "paper and number, difficulty, whether a lesson is already prepared (starting it costs nothing) and "
                "the start of the question, whether it is a generated practice question and whether the library "
                "holds a gradable answer (keyed). Use it to find a practice problem or a problem to teach as a lesson "
                "(start_lesson source=library); in guided learning a keyed question can be posed with mastery_quiz "
                "library_question_id."
            ),
            parameters=[
                ToolParameter(name="query", type="string", required=False, nullable=True,
                              description="search words, e.g. 二面角 正方体"),
                ToolParameter(name="topic", type="string", required=False, nullable=True,
                              description="a topic name (e.g. 二面角) or topic id"),
                ToolParameter(name="difficulty", type="integer", required=False, nullable=True, minimum=1, maximum=3,
                              description="wanted difficulty: 1 easy, 2 medium, 3 hard"),
                ToolParameter(name="limit", type="integer", required=False, nullable=True, minimum=1,
                              maximum=MAX_HITS, description="how many questions (default 3)"),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        env = current_env()
        if env is None or env.deps is None or env.deps.library is None:
            return ToolResult(content="现在查不了题库。", success=False, metadata={"summary": "题库不可用"})
        query = kwargs.get("query") if isinstance(kwargs.get("query"), str) else None
        topic = kwargs.get("topic") if isinstance(kwargs.get("topic"), str) else None
        if not (query or "").strip() and not (topic or "").strip():
            return ToolResult(content="给一个考点或关键词再查。", success=False, metadata={"summary": "没有关键词"})
        diff = kwargs.get("difficulty")
        limit = kwargs.get("limit")
        learner = None
        if env.deps.learners is not None:
            try:
                learner = env.deps.learners.resolve(env.session.get("learner_id"))
            except Exception:  # noqa: BLE001
                learner = None
        try:
            hits = search(env.deps, query=query, topic=topic, learner=learner,
                          target=int(diff) if isinstance(diff, (int, float)) and 1 <= diff <= 3 else 2,
                          limit=int(limit) if isinstance(limit, (int, float)) else 3)
        except Exception as exc:  # noqa: BLE001 - a broken search is "nothing found" for the model
            log.warning("library_questions failed (%s)", type(exc).__name__)
            hits = []
        ready = sum(1 for h in hits if h["ready"])
        summary = f"{len(hits)} 道，{ready} 道已备好课" if hits else "没有找到"
        return ToolResult(content=render(hits), metadata={"summary": summary, "question_ids": [h["id"] for h in hits],
                                                          "generated": [h["id"] for h in hits if h["generated"]],
                                                          "keyed": [h["id"] for h in hits if h["keyed"]]})


__all__ = ["LibraryKey", "LibraryQuestionsTool", "key_flags", "question_key", "render", "resolve_topic", "search"]
