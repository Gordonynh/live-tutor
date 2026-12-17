"""``start_lesson``: teach a problem as a lesson, from the chat (docs/V13-ARCH.md §5; WP13-6).

The tool never decides on its own text: what gets taught is fixed by code.

* ``source = user_message``: the problem is the **student's own message**, read by id from ``messages``
  (``message_id``; default: the message that started this turn, else the student's latest message that reads as a
  problem). Text the model wrote is never used. The message must read as a problem (:func:`route_of`, shared with
  the web page's ``routeOf`` through ``fixtures/agent/route_cases.json``).
* ``source = library``: a question of the library (``question_id``); its lesson is the one ``/questions/{id}/open``
  prepares.
* ``source = practice``: a problem the model wrote (``problem``): 30–500 characters, asks for something, no number
  longer than 4 digits, and its rule tags share a topic with the session (``library.tags.rule_tags``). When the
  library has the same problem (``text_similarity >= 0.85``) that question is taught instead. Practice problems go
  into the virtual paper 「聊天里出的练习题」 (``library.legacy.practice_question``), never into the exemplar index;
  a match is looked for among the library's own papers only (not the chat papers).

By default the tool posts an **offer card** and ends the turn (a terminal tool); the student starts the lesson with
``POST /api/sessions/{sid}/lessons`` (``agentic/api/lessons.py``). Only when the student's message that started the
turn asks for a lesson outright (``START_WORDS``) does the tool start it at once. Either way :class:`LessonStarter`
applies the same guards (§5.2): the problem must be definite; the prep's daily cap (``Spend.daily_cap``) and at most
``SESSION_DAILY_NEW`` newly prepared lessons per session and day (a reused ready lesson is free and not counted);
a lesson this session already has for the same problem is reused (its card is not posted again); one lesson
preparing per session at a time; for ``SESSION_COOLDOWN_TURNS`` turns after the student dismissed an offer card the
tool answers 「先不提」.

Per-turn services reach the tools through a context variable (:func:`bind_env`, set by the turn runtime for each
turn): the tools are instantiated once by the registry and take no constructor arguments. Nothing here logs problem
text, tool arguments or the student's words.
"""

from __future__ import annotations

import json
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

log = logging.getLogger("tutor.agentic")

# ---------------------------------------------------------------- is it a problem? (shared with Composer.tsx)

PROBLEM_WORDS = re.compile(r"已知|求|证明|如图")
OPTION_RE = re.compile(r"(?:^|[\s（(])([A-D])\s*[.．、:：)）]")
PART_RE = re.compile(r"[（(]\s*(?:[1-9]|[ⅠⅡⅢⅣ]|i{1,3}|iv)\s*[)）]|[①②③④⑤]", re.I)
NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def route_of(text: str) -> str:
    """``"lesson"`` when ``text`` reads as a problem, else ``"chat"`` (§5.2; the same rules as ``routeOf`` in
    ``apps/web/src/chat/Composer.tsx``): problem words (已知 / 求 / 证明 / 如图), options A–D (three letters or more),
    numbered sub-questions (two or more), or at least two numbers in 25 characters or more. Empty text → lesson (the
    page's default)."""
    t = (text or "").strip()
    if not t:
        return "lesson"
    if PROBLEM_WORDS.search(t):
        return "lesson"
    if len({m.group(1) for m in OPTION_RE.finditer(t)}) >= 3:
        return "lesson"
    if len(PART_RE.findall(t)) >= 2:
        return "lesson"
    if len(NUMBER_RE.findall(t)) >= 2 and len(t) >= 25:
        return "lesson"
    return "chat"


START_WORDS = ("讲一节课", "开一节课", "讲成一节课", "上一节课", "用白板讲", "给我讲讲这道题", "给我讲这道题")
"""The student asks for a lesson outright: the tool starts it instead of offering it (§5.2)."""


def asks_to_start(text: str) -> bool:
    t = re.sub(r"\s+", "", text or "")
    return any(w in t for w in START_WORDS)


# ---------------------------------------------------------------- limits

SESSION_DAILY_NEW = 3
SESSION_COOLDOWN_TURNS = 3
PRACTICE_MIN, PRACTICE_MAX = 30, 500
PRACTICE_MATCH = 0.85
ASKS_FOR = re.compile(r"求|证明|多少|是否|判断|哪|几|为何|什么|[?？]")
LONG_NUMBER = re.compile(r"\d{5,}")
EXCERPT = 200
PRACTICE_PAPER_TITLE = "聊天里出的练习题"


# ---------------------------------------------------------------- per-turn services


@dataclass
class AgentDeps:
    """What the tools and the lesson route use. ``sessions``: ``SessionStore``; ``agent``: ``AgentSessionStore``;
    ``lessons``: ``LessonStore``; ``runner``: ``PrepRunner`` (None: lessons cannot be prepared); ``spend``: the prep
    ledger (``Spend``; None: no cap); ``library``: ``LibraryService`` (None: no library); ``learners``:
    ``LearnerService`` (None: no learner data)."""

    sessions: Any
    agent: Any
    lessons: Any
    runner: Any = None
    spend: Any = None
    library: Any = None
    learners: Any = None
    clock: Any = time.time


@dataclass
class ToolEnv:
    """One turn as the tools see it."""

    deps: AgentDeps | None
    session_id: str
    turn_id: str = ""
    mode: str = "chat"
    user_text: str = ""
    user_message_id: int | None = None
    session: dict[str, Any] = field(default_factory=dict)


_ENV: ContextVar[ToolEnv | None] = ContextVar("lt_agent_tool_env", default=None)


def bind_env(env: ToolEnv | None):
    """Bind the tools' environment for the current task (and the tasks it starts); returns the reset token."""
    return _ENV.set(env)


def current_env() -> ToolEnv | None:
    return _ENV.get()


def env_factory(deps: AgentDeps):
    """The turn runtime's ``tool_env`` hook: ``(turn, session, text) -> None``, binding a :class:`ToolEnv`."""

    def make(turn: Any, session: dict[str, Any], text: str) -> None:
        bind_env(ToolEnv(deps=deps, session_id=str(session.get("id") or turn.session_id), turn_id=turn.turn_id,
                         mode=turn.mode, user_text=text, user_message_id=turn.user_message_id,
                         session=dict(session)))

    return make


# ---------------------------------------------------------------- guards


class Refused(Exception):
    """A guard said no: ``code`` (HTTP route: ``status``), ``say`` is what the model is told."""

    def __init__(self, code: str, say: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.say, self.status = code, say, status


@dataclass
class Plan:
    """What would be taught: the lesson id and what it is prepared from."""

    source: str
    lesson_id: str
    text: str | None = None
    material_id: str | None = None
    question_id: int | None = None
    message_id: int | None = None
    title: str = ""
    excerpt: str = ""
    prepared: bool = False


def _title(text: str) -> str:
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "")
    return (line[:30] + "…") if len(line) > 30 else (line or "这道题")


def practice_problem_ok(problem: str) -> str | None:
    """Why a practice problem is refused (a reason code), or None."""
    p = (problem or "").strip()
    if not PRACTICE_MIN <= len(p) <= PRACTICE_MAX:
        return "practice_length"
    if not ASKS_FOR.search(p):
        return "practice_no_ask"
    if LONG_NUMBER.search(p):
        return "practice_numbers"
    return None


class LessonStarter:
    """The guards and the start of a lesson in a session (shared by ``start_lesson`` and the lesson route)."""

    def __init__(self, deps: AgentDeps) -> None:
        self.deps = deps

    # ------------------------------------------------------------ reading

    def _conn(self):
        return self.deps.sessions.connection()

    def lesson_state(self, lesson_id: str) -> Any:
        try:
            return self.deps.lessons.get(lesson_id)
        except (OSError, ValueError):
            return None

    def ready(self, lesson_id: str) -> bool:
        st = self.lesson_state(lesson_id)
        return st is not None and st.status == "ready"

    def preparing(self, lesson_id: str) -> bool:
        st = self.lesson_state(lesson_id)
        runner = self.deps.runner
        if runner is not None and lesson_id in getattr(runner, "jobs", {}):
            return True
        return st is not None and st.status not in ("ready", "failed")

    def session_lessons(self, session_id: str) -> list[dict[str, Any]]:
        """The ``lesson`` messages of a session: ``id``, ``lesson_id``, ``prepared``, ``created_at``."""
        with self._conn() as conn:
            rows = conn.execute("SELECT id, lesson_id, extra_json, created_at FROM messages WHERE session_id = ?"
                                " AND kind = 'lesson' AND lesson_id IS NOT NULL ORDER BY created_at, id",
                                (session_id,)).fetchall()
        out = []
        for r in rows:
            try:
                extra = json.loads(r["extra_json"] or "{}")
            except ValueError:
                extra = {}
            card = extra.get("card") if isinstance(extra, dict) else None
            prepared = bool(card.get("prepared")) if isinstance(card, dict) else True  # a v1.2 card: not counted
            out.append({"id": r["id"], "lesson_id": r["lesson_id"], "prepared": prepared,
                        "created_at": r["created_at"]})
        return out

    def user_message(self, session_id: str, message_id: int) -> str | None:
        """The text of the student's message ``message_id`` in this session (never a tutor message)."""
        with self._conn() as conn:
            row = conn.execute("SELECT content FROM messages WHERE id = ? AND session_id = ? AND role = 'user'"
                               " AND kind IN ('chat', 'problem', 'ask')", (message_id, session_id)).fetchone()
        return row["content"] if row is not None else None

    def latest_problem_message(self, session_id: str) -> int | None:
        with self._conn() as conn:
            rows = conn.execute("SELECT id, content FROM messages WHERE session_id = ? AND role = 'user' AND kind IN"
                                " ('chat', 'problem') ORDER BY created_at DESC, id DESC LIMIT 20",
                                (session_id,)).fetchall()
        for r in rows:
            if route_of(r["content"] or "") == "lesson":
                return r["id"]
        return None

    def session_topics(self, env: ToolEnv) -> set[str]:
        """The topics of the session: its library question's tags, the questions of its lessons, the mastery path's
        rule tags."""
        out: set[str] = set()
        lib = self.deps.library
        qids: set[int] = set()
        if env.session.get("question_id"):
            qids.add(int(env.session["question_id"]))
        if lib is not None:
            lessons = [x["lesson_id"] for x in self.session_lessons(env.session_id)]
            if env.session.get("lesson_id"):
                lessons.append(env.session["lesson_id"])
            try:
                with lib.db.connect() as lconn:
                    for lid in set(lessons):
                        qids |= {r[0] for r in lconn.execute("SELECT id FROM questions WHERE lesson_id = ?", (lid,))}
                    for qid in qids:
                        out |= {r[0] for r in lconn.execute("SELECT topic_id FROM tags WHERE question_id = ? AND"
                                                            " weight > 0", (qid,))}
            except Exception as exc:  # noqa: BLE001 - no topics is a refusal, not a crash
                log.info("start_lesson: session topics not read (%s)", type(exc).__name__)
        path_id = env.session.get("path_id")
        if path_id:
            try:
                from tutor.agentic.learning.storage import LearningStore

                topic = LearningStore().get_topic(str(path_id))
                meta = getattr(topic, "metadata", None) if topic is not None else None
                for tags in (getattr(meta, "rule_tags", None) or {}).values():
                    out |= set(tags)
                if getattr(meta, "topic_id", None):
                    out.add(meta.topic_id)
            except Exception as exc:  # noqa: BLE001
                log.info("start_lesson: path topics not read (%s)", type(exc).__name__)
        return out

    # ------------------------------------------------------------ plans

    def plan_user_message(self, env: ToolEnv, message_id: int | None) -> Plan:
        from tutor.prep.store import lesson_id_for

        mid = message_id
        if mid is None:
            cur = env.user_message_id
            if cur is not None and route_of(self.user_message(env.session_id, cur) or "") == "lesson":
                mid = cur
            else:
                mid = self.latest_problem_message(env.session_id)
        text = self.user_message(env.session_id, int(mid)) if mid is not None else None
        if text is None:
            raise Refused("no_message", "这个会话里找不到学生的这条消息；只能用学生自己发的题。请换成题库里的题，或者先和学生聊清楚题目。",
                          404)
        if route_of(text) != "lesson":
            raise Refused("not_a_problem", "学生这条消息读不成一道确定的题（没有已知 / 求 / 证明、选项或小问）。不要开课，"
                                           "继续聊，或者用 library_questions 找一道题。", 422)
        text = text.strip()
        lid = lesson_id_for(None, text)
        return Plan("user_message", lid, text=text, message_id=int(mid), title=_title(text), excerpt=text[:EXCERPT],
                    prepared=self.ready(lid))

    def plan_library(self, question_id: int) -> Plan:
        from tutor.prep.store import lesson_id_for

        lib = self.deps.library
        q = lib.store.question_row(int(question_id)) if lib is not None else None
        if q is None:
            raise Refused("no_question", "题库里没有这道题；先用 library_questions 查到题号。", 404)
        material = q.get("material_id") or None
        text = None if material else ((q.get("text") or "").strip() or None)
        lid = q.get("lesson_id")
        if not lid or self.lesson_state(lid) is None:
            if not material and not text:
                raise Refused("no_question", "这道题没有题面，不能备课；换一道。", 422)
            lid = lesson_id_for(material, text)
        title = f"{q.get('paper_title') or '未命名试卷'} · 第 {q.get('label')} 题"
        return Plan("library", lid, text=text, material_id=material, question_id=int(question_id), title=title,
                    excerpt=(q.get("text") or "").strip()[:EXCERPT], prepared=self.ready(lid))

    def match_library(self, text: str) -> int | None:
        """A library question that is the same problem (``text_similarity >= PRACTICE_MATCH``), or None."""
        lib = self.deps.library
        if lib is None:
            return None
        try:
            from tutor.library.dedup import SIM_CHARS, bands_of, minhash
            from tutor.library.store import qkey_of
            from tutor.modelport.replay import text_similarity
        except ImportError:
            return None
        cands: list[int] = []
        try:
            with lib.db.connect() as conn:
                key = qkey_of(text)
                if key:
                    cands += [r[0] for r in conn.execute("SELECT id FROM questions WHERE qkey = ? LIMIT 20", (key,))]
                mh = minhash(text)
                if mh is not None:
                    for band, bucket in enumerate(bands_of(mh)):
                        cands += [r[0] for r in conn.execute("SELECT question_id FROM qband WHERE band = ? AND bucket = ?"
                                                             " LIMIT 20", (band, bucket))]
                best: tuple[float, int] | None = None
                for qid in dict.fromkeys(cands):
                    row = conn.execute("SELECT q.text, p.source FROM questions q JOIN papers p ON p.id = q.paper_id"
                                       " WHERE q.id = ?", (qid,)).fetchone()
                    if row is None or not (row["text"] or "").strip() or row["source"] == "chat":
                        continue
                    sim = text_similarity(text[:SIM_CHARS], row["text"][:SIM_CHARS])
                    if sim >= PRACTICE_MATCH and (best is None or sim > best[0]):
                        best = (sim, qid)
        except Exception as exc:  # noqa: BLE001 - matching is a nicety
            log.info("start_lesson: library match failed (%s)", type(exc).__name__)
            return None
        return best[1] if best else None

    def plan_practice(self, env: ToolEnv, problem: str) -> Plan:
        from tutor.prep.store import lesson_id_for

        p = (problem or "").strip()
        why = practice_problem_ok(p)
        if why is not None:
            raise Refused(why, "这道练习题不合要求：要 30–500 字、写明求什么、数字不超过 4 位。请改好再给，或者用题库里的题。", 422)
        same = self.match_library(p)
        if same is not None:
            return self.plan_library(same)
        try:
            from tutor.library.tags import rule_tags

            tags = {t for t, _ in rule_tags("math", p)}
        except Exception:  # noqa: BLE001
            tags = set()
        topics = self.session_topics(env)
        if not tags or (topics and not (tags & topics)):
            raise Refused("practice_topic", "这道练习题和这个会话讲的考点对不上；出一道同一考点的题，或者用 library_questions 找。",
                          422)
        lid = lesson_id_for(None, p)
        return Plan("practice", lid, text=p, title=_title(p), excerpt=p[:EXCERPT], prepared=self.ready(lid))

    # ------------------------------------------------------------ guards

    def cooling(self, session_id: str) -> bool:
        """An offer card was dismissed fewer than ``SESSION_COOLDOWN_TURNS`` turns ago (the current turn counts)."""
        with self._conn() as conn:
            rows = conn.execute("SELECT secret_json FROM messages WHERE session_id = ? AND kind = 'offer' AND"
                                " secret_json IS NOT NULL ORDER BY created_at DESC, id DESC LIMIT 20",
                                (session_id,)).fetchall()
            last = 0.0
            for r in rows:
                try:
                    data = json.loads(r["secret_json"] or "{}")
                except ValueError:
                    continue
                if isinstance(data, dict) and isinstance(data.get("dismissed_at"), (int, float)):
                    last = max(last, float(data["dismissed_at"]))
            if not last:
                return False
            turns = conn.execute("SELECT COUNT(*) FROM agent_turns WHERE session_id = ? AND created_at > ?",
                                 (session_id, last)).fetchone()[0]
        return turns <= SESSION_COOLDOWN_TURNS

    def existing(self, session_id: str, lesson_id: str) -> dict[str, Any] | None:
        return next((x for x in self.session_lessons(session_id) if x["lesson_id"] == lesson_id), None)

    def guard(self, session_id: str, plan: Plan) -> None:
        """Raises :class:`Refused` when this plan may not start now (§5.2). A lesson the session already has is not
        refused here (the caller reuses it)."""
        for x in self.session_lessons(session_id):
            if x["lesson_id"] != plan.lesson_id and self.preparing(x["lesson_id"]):
                raise Refused("preparing", "这个会话里已经有一节课在备，等它备好再开下一节。", 409)
        if plan.prepared or self.ready(plan.lesson_id) or self.preparing(plan.lesson_id):
            return
        spend = self.deps.spend
        if spend is not None:
            try:
                over = spend.day_total() >= spend.daily_cap().amount
            except Exception as exc:  # noqa: BLE001 - an unreadable ledger does not block
                log.info("start_lesson: prep cap not read (%s)", type(exc).__name__)
                over = False
            if over:
                raise Refused("cap", "今天备课的额度用完了，新课明天再备；题库里已经备好的课可以直接听。", 429)
        day = time.localtime(self.deps.clock())
        start = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1))
        fresh = [x for x in self.session_lessons(session_id) if not x["prepared"] and x["created_at"] >= start]
        if len(fresh) >= SESSION_DAILY_NEW:
            raise Refused("session_cap", f"这个会话今天已经新备了 {SESSION_DAILY_NEW} 节课，先把它们听完；已经备好的课不受限制。", 429)

    # ------------------------------------------------------------ starting

    async def prepare(self, plan: Plan, *, force: bool = False) -> bool:
        """Start (or join, or reuse) the lesson's prep; True when the lesson is ready now (nothing spent)."""
        if self.ready(plan.lesson_id) and not force:
            return True
        lib = self.deps.library
        queue = getattr(lib, "queue", None) if lib is not None else None
        if plan.source == "library" and queue is not None and plan.question_id is not None:
            lid = await queue.open_question(plan.question_id)
            if lid and lid != plan.lesson_id:
                plan.lesson_id = lid
            return self.ready(plan.lesson_id)
        runner = self.deps.runner
        if runner is None:
            raise Refused("no_prep", "现在不能备课。", 503)
        outcome = await runner.request(plan.lesson_id, plan.material_id, plan.text, force=force)
        return outcome == "cached" or self.ready(plan.lesson_id)

    def record_problem(self, session_id: str, plan: Plan) -> None:
        """v0.9: the student's problem goes into 「零散题目」, a practice problem into 「聊天里出的练习题」."""
        lib = self.deps.library
        sessions = self.deps.sessions
        try:
            if plan.source == "user_message":
                hook = getattr(sessions, "on_create", None)
                qid = hook(session_id, plan.lesson_id, plan.text, None) if hook is not None else None
            elif plan.source == "practice" and lib is not None:
                from tutor.library.legacy import practice_question

                qid = practice_question(lib.store, plan.text or "", plan.lesson_id)
            else:
                qid = plan.question_id
            row = sessions.get(session_id)
            if qid is not None and row is not None and row.get("question_id") is None:
                sessions.set_question(session_id, qid)
        except Exception as exc:  # noqa: BLE001 - the library record is an extra of the lesson
            log.info("start_lesson: problem not recorded in the library (%s)", type(exc).__name__)

    def point_session(self, session_id: str, lesson_id: str) -> None:
        """``sessions.lesson_id`` → this lesson (the panel opens it); the earlier lesson cards keep theirs."""
        with self._conn() as conn:
            conn.execute("UPDATE sessions SET lesson_id = ? WHERE id = ?", (lesson_id, session_id))

    async def start(self, session_id: str, plan: Plan, *, force: bool = False) -> tuple[dict[str, Any], bool]:
        """Run the guards and start the lesson: ``(lesson card, reused)``. ``reused``: the session already had a card
        for this lesson (nothing new is posted). The caller posts a new card."""
        old = self.existing(session_id, plan.lesson_id)
        if old is not None and not force:
            return {"kind": "lesson", "lesson_id": plan.lesson_id, "prepared": self.ready(plan.lesson_id)}, True
        self.guard(session_id, plan)
        ready_before = self.ready(plan.lesson_id)
        prepared = await self.prepare(plan, force=force)
        self.record_problem(session_id, plan)
        self.point_session(session_id, plan.lesson_id)
        log.info("session %s: lesson %s started from the thread (%s, %s)", session_id, plan.lesson_id, plan.source,
                 "ready" if prepared else "preparing")
        return {"kind": "lesson", "lesson_id": plan.lesson_id, "prepared": bool(prepared or ready_before)}, False

    # ------------------------------------------------------------ offers

    def offer_card(self, plan: Plan, reason: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        card: dict[str, Any] = {"kind": "offer", "source": plan.source, "title": plan.title[:80],
                                "excerpt": plan.excerpt, "prepared": plan.prepared, "state": "open"}
        if plan.message_id is not None and plan.source == "user_message":
            card["message_id"] = plan.message_id
        if plan.question_id is not None:
            card["question_id"] = plan.question_id
        if reason:
            card["reason"] = reason.strip()[:120]
        secret: dict[str, Any] = {"lesson_id": plan.lesson_id}
        if plan.source == "practice":
            secret["problem"] = plan.text
        return card, secret

    def offer_of(self, session_id: str, message_id: int) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """``(card, secret)`` of an offer card message of this session."""
        with self._conn() as conn:
            row = conn.execute("SELECT extra_json, secret_json FROM messages WHERE id = ? AND session_id = ? AND"
                               " kind = 'offer'", (message_id, session_id)).fetchone()
        if row is None:
            return None
        try:
            extra = json.loads(row["extra_json"] or "{}")
            secret = json.loads(row["secret_json"] or "{}")
        except ValueError:
            return None
        card = extra.get("card") if isinstance(extra, dict) else None
        if not isinstance(card, dict):
            return None
        return card, secret if isinstance(secret, dict) else {}

    def plan_of_offer(self, session_id: str, card: dict[str, Any], secret: dict[str, Any]) -> Plan:
        """The plan an offer card stands for, read again from its source (the student's message, the library, the
        stored practice problem): never from text the card shows."""
        from tutor.prep.store import lesson_id_for

        source = card.get("source")
        if source == "library" and card.get("question_id") is not None:
            return self.plan_library(int(card["question_id"]))
        if source == "user_message" and card.get("message_id") is not None:
            text = self.user_message(session_id, int(card["message_id"]))
            if text is None or route_of(text) != "lesson":
                raise Refused("no_message", "这张卡对应的题找不到了。", 404)
            text = text.strip()
            lid = lesson_id_for(None, text)
            return Plan("user_message", lid, text=text, message_id=int(card["message_id"]), title=_title(text),
                        excerpt=text[:EXCERPT], prepared=self.ready(lid))
        if source == "practice" and isinstance(secret.get("problem"), str):
            p = secret["problem"].strip()
            lid = lesson_id_for(None, p)
            return Plan("practice", lid, text=p, title=_title(p), excerpt=p[:EXCERPT], prepared=self.ready(lid))
        raise Refused("bad_offer", "这张卡读不出要讲的题。", 422)

    def set_offer(self, message_id: int, card: dict[str, Any], secret: dict[str, Any] | None = None) -> None:
        from tutor.agentic.session_store import clean_extra

        with self._conn() as conn:
            row = conn.execute("SELECT extra_json FROM messages WHERE id = ?", (message_id,)).fetchone()
            try:
                extra = json.loads(row["extra_json"] or "{}") if row is not None else {}
            except ValueError:
                extra = {}
            extra = clean_extra({**(extra if isinstance(extra, dict) else {}), "card": card})
            if secret is None:
                conn.execute("UPDATE messages SET extra_json = ? WHERE id = ?",
                             (json.dumps(extra, ensure_ascii=False, separators=(",", ":")), message_id))
            else:
                conn.execute("UPDATE messages SET extra_json = ?, secret_json = ? WHERE id = ?",
                             (json.dumps(extra, ensure_ascii=False, separators=(",", ":")),
                              json.dumps(secret, ensure_ascii=False, separators=(",", ":")), message_id))

    def dismiss(self, session_id: str, message_id: int) -> dict[str, Any]:
        """The student closed an offer card (「先不了」): state ``dismissed``; the cooldown counts from now."""
        got = self.offer_of(session_id, message_id)
        if got is None:
            raise Refused("no_offer", "no such offer", 404)
        card, secret = got
        if card.get("state") == "taken":
            return card
        card = {**card, "state": "dismissed"}
        self.set_offer(message_id, card, {**secret, "dismissed_at": self.deps.clock()})
        return card


# ---------------------------------------------------------------- the tool
# The *_SAY lines are shown in the chat as they are (docs/COPY-STYLE.md: name the button, never 「课卡」). A failed
# call's `summary` is meant for the model: the thread shows only 「没成功」 for it.

OFFER_SAY = "这道题适合讲成一节课，点下面的「开始听课」就能开始。"
START_SAY = "好，这节课开始准备了，备好后点下面的「开始听课」。"
READY_SAY = "这节课已经备好了，点下面的「开始听课」直接听。"
REUSED_SAY = "这道题已经讲成一节课了，就在上面。"
COOL_SAY = "学生刚关掉了一张开课卡片：先不提开课，接着用聊天讲。"


class StartLessonTool(BaseTool):
    """Offer (by default) or start a lesson for a definite problem (§5)."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="start_lesson",
            description=(
                "Teach a definite problem as a full whiteboard lesson instead of solving it in chat. By default "
                "this posts an offer card for the student and ENDS the turn; the lesson starts right away only "
                "when the student asked for a lesson. source=user_message uses the student's own message as the "
                "problem (message_id, default: the student's current message); source=library uses a library "
                "question (question_id from library_questions); source=practice uses a complete problem you wrote "
                "(problem: 30-500 characters, on this conversation's topic). Never rewrite the student's problem."
            ),
            parameters=[
                ToolParameter(name="source", type="string", enum=["user_message", "library", "practice"],
                              description="where the problem comes from"),
                ToolParameter(name="message_id", type="integer", required=False, nullable=True,
                              description="user_message: id of the student's message holding the problem"),
                ToolParameter(name="question_id", type="integer", required=False, nullable=True,
                              description="library: the question id"),
                ToolParameter(name="problem", type="string", required=False, nullable=True, sensitive=True,
                              description="practice: the complete problem"),
                ToolParameter(name="reason", type="string", required=False, nullable=True,
                              description="one short sentence for the student: why a lesson helps here"),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        env = current_env()
        if env is None or env.deps is None:
            return ToolResult(content="现在不能开课。", success=False, metadata={"summary": "不能开课"})
        starter = LessonStarter(env.deps)
        source = str(kwargs.get("source") or "")
        reason = kwargs.get("reason") if isinstance(kwargs.get("reason"), str) else None
        try:
            if starter.cooling(env.session_id):
                return ToolResult(content=COOL_SAY, success=False, metadata={"summary": "先不提"})
            if source == "user_message":
                mid = kwargs.get("message_id")
                plan = starter.plan_user_message(env, int(mid) if isinstance(mid, (int, float)) else None)
            elif source == "library":
                qid = kwargs.get("question_id")
                if not isinstance(qid, (int, float)):
                    raise Refused("no_question", "library 要给 question_id（用 library_questions 查）。", 422)
                plan = starter.plan_library(int(qid))
            elif source == "practice":
                plan = starter.plan_practice(env, str(kwargs.get("problem") or ""))
            else:
                raise Refused("bad_source", "source 只能是 user_message、library 或 practice。", 422)
            old = starter.existing(env.session_id, plan.lesson_id)
            if old is not None:
                return ToolResult(content=REUSED_SAY, terminate_turn=True, metadata={"summary": "已经有这节课"})
            starter.guard(env.session_id, plan)
            if asks_to_start(env.user_text):
                card, _ = await starter.start(env.session_id, plan)
                say = READY_SAY if card["prepared"] else START_SAY
                return ToolResult(content=say, terminate_turn=True,
                                  metadata={"card": card, "summary": "已备好，不花钱" if card["prepared"] else "开始备课"})
            card, secret = starter.offer_card(plan, reason)
            return ToolResult(content=OFFER_SAY, terminate_turn=True,
                              metadata={"card": card, "secret": secret,
                                        "summary": "已备好，不花钱" if plan.prepared else "建议讲一节课"})
        except Refused as r:
            log.info("start_lesson refused (%s)", r.code)
            return ToolResult(content=r.say, success=False, metadata={"summary": "没有开课", "refused": r.code})


__all__ = ["AgentDeps", "LessonStarter", "Plan", "Refused", "START_WORDS", "StartLessonTool", "ToolEnv",
           "asks_to_start", "bind_env", "current_env", "env_factory", "practice_problem_ok", "route_of"]
