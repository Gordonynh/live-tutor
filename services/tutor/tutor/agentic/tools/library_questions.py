"""``library_questions``: look questions up in the library, read only (docs/V13-ARCH.md §3.3, §4.7; WP13-6).

Takes the place of upstream's question-bank / retrieval tools. A topic (an id of the topic tree, or a name or alias
of one) and / or search words go through the library's own search (``LibraryStore.search_questions``); questions of
the virtual papers (「零散题目」, 「聊天里出的练习题」) are left out. Ranking (§4.7, the same pieces as the V10
recommendation, ``learner.recommend``): questions the learner studied in the last 7 days (and their ``same`` twins)
last, a ready lesson first, then the difficulty closest to the target (``difficulty_fit``), then the id.

Each hit gives the model the question id, paper and number, difficulty, whether a lesson is ready (opening it costs
nothing) and the first 200 characters of the question. Never the printed answer, never the answer check. The search
words may show on the tool row (``agentic/sse.py`` whitelist); they are never logged.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

from .start_lesson import current_env

log = logging.getLogger("tutor.agentic")

MAX_HITS = 5
SEARCH_ROWS = 40
EXCERPT = 200
VIRTUAL_SOURCES = ("chat", "practice")
DIFFICULTY_NAMES = {1: "易", 2: "中", 3: "难"}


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
    """Ranked hits: ``id``, ``title``, ``difficulty``, ``ready``, ``excerpt``, ``recent`` (no answers)."""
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
            f"SELECT q.id, q.text, q.label, q.difficulty_set, q.difficulty_est, p.title, p.source FROM questions q"
            f" JOIN papers p ON p.id = q.paper_id WHERE q.id IN ({marks})", ids)}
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
                     "recent": it.id in recent, "_fit": difficulty_fit(diff, target)})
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
        lines.append(f"- 题号 {h['id']}：{h['title']}，难度{diff}，{state}{recent}。题目：{h['excerpt']}")
    return "题库里找到这些题（用 start_lesson 的 source=library 和题号开课）：\n" + "\n".join(lines)


class LibraryQuestionsTool(BaseTool):
    """Search the question library (read only)."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="library_questions",
            description=(
                "Search the question library by topic and/or keywords (read only). Returns up to 5 questions: id, "
                "paper and number, difficulty, whether a lesson is already prepared (starting it costs nothing) and "
                "the start of the question. Use it to find a practice problem or a problem to teach as a lesson "
                "(start_lesson source=library)."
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
        return ToolResult(content=render(hits), metadata={"summary": summary, "question_ids": [h["id"] for h in hits]})


__all__ = ["LibraryQuestionsTool", "render", "resolve_topic", "search"]
