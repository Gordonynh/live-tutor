"""Guided learning installed into live-tutor (docs/V13-ARCH.md §3.2, §4.2, §4.3, §4.5, §4.7; WP13-7).

WP13-3 left the guided-learning engine with hooks (``agentic/learning/seams.py``); this module fills them and gives
the turn runtime its ``around`` hook:

- **learner scope**: per turn and per request ``learner_scope(db, learner)`` with the session's learner
  (``sessions.learner_id``, none: the default learner) or the ``X-Learner`` header's; no process-wide default.
- **session store** (:class:`MasterySessions`): session summaries for the atlas and the navigation tools, session
  preferences (``mastery_path_id`` is the ``sessions.path_id`` column, everything else ``preferences_json``), no turn
  events (raw tool arguments are not kept, so the legacy option recovery has nothing to read).
- **aux model** (:func:`mastery_aux`): open-answer grading, path naming and outline drafts on the ``task`` role
  (request name ``agent_aux``), charged to spend scope ``mastery`` with the path id as ref.
- **the turn** (:class:`MasteryTurns`, ``TurnHub(around=…)``): every turn runs inside the learner scope and states
  ``has_mastery_topics`` (the navigation tools' gate). A mastery turn also resolves its path (the session's
  ``path_id``, else the session's own scratch path), binds the session to it, holds the path lease for the turn
  (another window on the same path → a fixed sentence, no model call), resumes the session's mode, gives a path
  built from a library topic its topic brief while it has no outline, and after the turn persists a changed mode,
  computes the knowledge points' ``rule_tags`` and releases the lease.
- **rule tags** (:func:`refresh_rule_tags`): knowledge point id → library topic ids (the topic rules on the point's
  name and module, limited to the path's library topic), stored in ``mastery_topic_meta.rule_tags_json``; the
  assessment sink (WP13-6) writes evidence under these topics.

Card mapping (``mastery_question`` → quiz, ``mastery_handoff`` → handoff, ``mastery_grade`` → the quiz card's result)
is ``agentic/sse.py``'s (WP13-5); the scripted mastery turn in ``tests/agentic/test_mastery_api.py`` checks it end
to end. Logs carry ids and counts only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

log = logging.getLogger("tutor.agentic")

#: Leases are per turn and per request; any lease older than this process was left by a process that died.
PROCESS_START = time.time()
BUSY_TEXT = "这个导学正在另一个窗口里学，等那边说完再继续。"
NO_PATH_TEXT = "这个导学打不开了，回「我的导学」重新选一个。"
OUTLINE, STUDY = "outline", "study"
#: ``TurnCreate.stage`` / the page's words (规划 / 学习 / 复习) → the engine's mode names (``capabilities.mastery.mode``).
STAGE_MODES = {"plan": "outline", "learn": "study", "review": "review", "outline": "outline", "study": "study"}


def engine_mode(value: object) -> str:
    """The engine mode of a stage or mode name, or ``""``."""
    return STAGE_MODES.get(str(value or "").strip().lower(), "")
MAX_POINT_TAGS = 3
EXAMPLES = 3

_aux_ref: ContextVar[str] = ContextVar("tutor_mastery_aux_ref", default="")
_stale_cleared: set[str] = set()
_stale_lock = threading.Lock()


def set_aux_ref(path_id: str) -> Any:
    """The path the next aux calls are charged to (a context variable token)."""
    return _aux_ref.set(str(path_id or ""))


def clear_stale_leases(db_path: Path | str) -> int:
    """Once per process and file: drop the leases an earlier process left (turns and requests release theirs)."""
    key = str(Path(db_path).resolve())
    with _stale_lock:
        if key in _stale_cleared:
            return 0
        _stale_cleared.add(key)
    import sqlite3

    if not Path(db_path).exists():
        return 0
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        with conn:
            cur = conn.execute("DELETE FROM mastery_path_leases WHERE acquired_at < ?", (PROCESS_START,))
        if cur.rowcount:
            log.info("released %d mastery path lease(s) left by an earlier process", cur.rowcount)
        return int(cur.rowcount or 0)
    except sqlite3.OperationalError:  # no table yet: nothing to clear
        return 0
    finally:
        conn.close()


# ---------------------------------------------------------------- session store seam


class MasterySessions:
    """``learning.seams.SessionStoreSeam`` over ``sessions.db``. ``running``: session id → its running turn id."""

    def __init__(self, sessions: Any, running: Callable[[str], str | None] | None = None) -> None:
        self.sessions = sessions
        self.running = running

    def preferences(self, session_id: str) -> dict[str, Any]:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT preferences_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
        try:
            prefs = json.loads(row["preferences_json"] or "{}") if row is not None else {}
        except ValueError:
            prefs = {}
        return prefs if isinstance(prefs, dict) else {}

    def set_preferences(self, session_id: str, preferences: dict[str, Any]) -> bool:
        changes = dict(preferences)
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT preferences_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                return False
            if "mastery_path_id" in changes:
                conn.execute("UPDATE sessions SET path_id = ? WHERE id = ?",
                             (str(changes.pop("mastery_path_id") or "") or None, session_id))
            if changes:
                try:
                    prefs = json.loads(row["preferences_json"] or "{}")
                except ValueError:
                    prefs = {}
                prefs = {**(prefs if isinstance(prefs, dict) else {}), **changes}
                conn.execute("UPDATE sessions SET preferences_json = ? WHERE id = ?",
                             (json.dumps(prefs, ensure_ascii=False), session_id))
        return True

    def summaries(self, session_ids: list[str]) -> list[dict[str, Any]]:
        ids = [str(s) for s in session_ids if s]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with self.sessions.connection() as conn:
            rows = conn.execute(
                f"""SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS n,
                       (SELECT m.content FROM messages m WHERE m.session_id = s.id AND m.content != ''
                        AND m.kind IN ('chat', 'reply', 'ask', 'answer') ORDER BY m.created_at DESC, m.id DESC
                        LIMIT 1) AS last
                    FROM sessions s WHERE s.id IN ({marks})""", ids).fetchall()
        out = []
        for r in rows:
            try:
                prefs = json.loads(r["preferences_json"] or "{}")
            except ValueError:
                prefs = {}
            running = self.running(r["id"]) if self.running is not None else None
            out.append({"session_id": r["id"], "id": r["id"], "title": r["title"], "created_at": r["created_at"],
                        "updated_at": r["updated_at"], "status": "running" if running else "idle",
                        "active_turn_id": running or "", "message_count": int(r["n"] or 0),
                        "last_message": str(r["last"] or ""), "preferences": prefs if isinstance(prefs, dict) else {},
                        "mode": r["mode"], "path_id": r["path_id"]})
        return out

    async def get_session_summaries(self, session_ids: list[str]) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.summaries, list(session_ids))

    async def update_session_preferences(self, session_id: str, preferences: dict[str, Any]) -> bool:
        return await asyncio.to_thread(self.set_preferences, session_id, dict(preferences))

    async def get_turn_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        _ = (turn_id, after_seq)
        return []


# ---------------------------------------------------------------- aux model


def mastery_aux(resolve: Callable[[str], Any], spend: Any = None) -> Callable[..., Any]:
    """``learning.seams`` aux completion over the ``task`` role, charged to scope ``mastery`` (ref: the path)."""

    async def aux(messages: list[dict[str, Any]], *, max_tokens: int, purpose: str = "assessment") -> str:
        from tutor.library.spend import cost_of
        from tutor.providers.base import ChatMsg, ChatRequest

        from .learning.seams import AuxUnavailable

        target = resolve("task")
        if target is None:
            raise AuxUnavailable("no task model")
        ref = _aux_ref.get() or "mastery"

        def charge(usage: dict[str, int]) -> None:
            if spend is not None:
                try:
                    spend.add("mastery", ref, cost_of(usage, target.price))
                except Exception as exc:  # noqa: BLE001 - accounting never breaks grading
                    log.info("mastery aux spend not recorded (%s)", type(exc).__name__)

        system = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        msgs = tuple(ChatMsg(role="assistant" if m.get("role") == "assistant" else "user",
                             text=str(m.get("content") or "")) for m in messages if m.get("role") != "system")
        req = ChatRequest(model=target.model, system=system, messages=msgs, max_tokens=max(64, int(max_tokens)),
                          timeout_s=45.0, on_usage=charge)
        text = "".join([delta async for delta in target.client.stream(req)])
        log.info("mastery aux call (%s, path %s)", str(purpose)[:20], ref[:60])
        return text

    return aux


# ---------------------------------------------------------------- library topics


def _node(topic_id: str) -> tuple[str, dict[str, Any]] | None:
    """``(subject, node)`` of a topic-tree id (a chapter or a leaf)."""
    from tutor.library.tags import trees

    for subject, tree in trees().items():
        stack = list(tree.roots)
        while stack:
            node = stack.pop()
            if node.get("id") == topic_id:
                return subject, node
            stack.extend(node.get("children") or [])
    return None


def topic_leaves(topic_id: str) -> list[tuple[str, str]]:
    """``(id, name)`` of the leaves under a topic (the topic itself when it is a leaf)."""
    found = _node(topic_id)
    if found is None:
        return []
    out: list[tuple[str, str]] = []
    stack = [found[1]]
    while stack:
        node = stack.pop(0)
        children = node.get("children") or []
        if not children:
            out.append((str(node["id"]), str(node["name"])))
        stack[0:0] = list(children)
    return out


def topic_info(topic_id: str) -> dict[str, Any] | None:
    """``{id, name, subject, leaves}`` of a topic-tree id, or None."""
    found = _node(topic_id)
    if found is None:
        return None
    subject, node = found
    return {"id": str(node["id"]), "name": str(node["name"]), "subject": subject,
            "leaves": [{"id": i, "name": n} for i, n in topic_leaves(topic_id)]}


def point_tags(text: str, topic_id: str | None) -> list[str]:
    """Library topics of one knowledge point: the rule tags of its text, inside the path's topic when it has one
    (nothing inside it: the topic itself)."""
    from tutor.library.tags import rule_tags

    info = topic_info(topic_id) if topic_id else None
    subject = info["subject"] if info else "math"
    scope = {leaf["id"] for leaf in info["leaves"]} if info else None
    hits = [tid for tid, _ in rule_tags(subject, text, limit=12) if scope is None or tid in scope]
    if not hits and info is not None:
        hits = [info["leaves"][0]["id"]] if len(info["leaves"]) == 1 else [info["id"]]
    return hits[:MAX_POINT_TAGS]


def refresh_rule_tags(store: Any, path_id: str) -> int:
    """Compute ``rule_tags`` for the path's knowledge points that have none yet (and drop points that are gone).
    Only a path with a topic card (``mastery_topic_meta``) keeps them. Returns how many points were tagged."""
    progress = store.load(path_id)
    if progress is None:
        return 0
    topic = store.get_topic(path_id, progress=progress)
    with store._connect() as conn:  # noqa: SLF001 - the card exists or not; get_topic always synthesises one
        has_card = conn.execute("SELECT 1 FROM mastery_topic_meta WHERE path_id = ? AND learner_id = ?",
                                (path_id, store.learner_id)).fetchone() is not None
    if topic is None or not has_card:
        return 0
    meta = topic.metadata
    points = {kp.id: (kp, m) for m in progress.modules for kp in m.knowledge_points}
    tags = {k: list(v) for k, v in (meta.rule_tags or {}).items() if k in points}
    added = 0
    for kp_id, (kp, module) in points.items():
        if kp_id in tags:
            continue
        found = point_tags(f"{kp.name} {module.name} {getattr(module, 'objective', '') or ''}", meta.topic_id)
        tags[kp_id] = found
        added += 1
    if tags == (meta.rule_tags or {}):
        return 0
    meta.rule_tags = tags
    store.put_topic(meta, [])
    log.info("path %s: rule tags for %d knowledge point(s)", path_id, added)
    return added


def topic_brief(topic_id: str, examples: list[str]) -> str:
    """The runtime block of a path built from a library topic, while it has no outline (§4.7): the topic, its
    sub-topics and a few library question stems (data, not instructions)."""
    info = topic_info(topic_id)
    if info is None:
        return ""
    lines = [f"这条导学路径来自题库的考点「{info['name']}」。"]
    leaves = [leaf["name"] for leaf in info["leaves"] if leaf["id"] != info["id"]]
    if leaves:
        lines.append("考点下的小考点：" + "、".join(leaves) + "。")
    if examples:
        lines.append("题库里的几道例题题干（只用来判断这个考点通常怎么考，不要写出解答）：")
        lines.append("<library_examples>")
        lines += [f"{i}. {text}" for i, text in enumerate(examples, 1)]
        lines.append("</library_examples>")
    return "\n".join(lines)


def library_examples(library: Any) -> Callable[[str], list[str]]:
    """Up to ``EXAMPLES`` question excerpts of a topic from the question library (virtual papers left out)."""

    def examples(topic_id: str) -> list[str]:
        if library is None or getattr(library, "store", None) is None:
            return []
        from contracts import QuestionQuery

        try:
            from tutor.library.legacy import PRACTICE_PAPER_ID
            from tutor.library.store import CHAT_PAPER_ID

            page = library.store.search_questions(QuestionQuery(topic=topic_id, limit=20))
        except Exception as exc:  # noqa: BLE001 - examples are an extra
            log.info("topic examples not read (%s)", type(exc).__name__)
            return []
        out = [it.excerpt.strip() for it in page.items
               if it.paper_id not in (CHAT_PAPER_ID, PRACTICE_PAPER_ID) and it.excerpt.strip()]
        return out[:EXAMPLES]

    return examples


# ---------------------------------------------------------------- the turn


class MasteryTurns:
    """The ``around`` hook of ``TurnHub`` and the learner of a session / request.

    ``learners``: ``LearnerService`` (its ``db.path`` and ``resolve``); ``seam``: :class:`MasterySessions`;
    ``examples``: topic id → question stems (:func:`library_examples`)."""

    def __init__(self, learners: Any, seam: MasterySessions,
                 examples: Callable[[str], list[str]] | None = None) -> None:
        self.learners = learners
        self.seam = seam
        self.examples = examples

    @property
    def db_path(self) -> Path:
        return Path(self.learners.db.path)

    def learner_of(self, session: dict[str, Any] | None) -> str:
        return self.learners.resolve((session or {}).get("learner_id"))

    def _has_topics(self) -> bool:
        from .learning.storage import LearningStore

        try:
            return LearningStore().has_active_topics()
        except Exception:  # noqa: BLE001 - fail closed: no navigation tools
            return False

    @asynccontextmanager
    async def around(self, turn: Any, session: dict[str, Any], context: Any):
        from .learning.seams import learner_scope

        lid = await asyncio.to_thread(self.learner_of, session)
        with learner_scope(self.db_path, lid):
            context.metadata["has_mastery_topics"] = await asyncio.to_thread(self._has_topics)
            if getattr(turn, "mode", "chat") != "mastery":
                yield
                return
            async with self._mastery(turn, session, context):
                yield

    @asynccontextmanager
    async def _mastery(self, turn: Any, session: dict[str, Any], context: Any):
        from .capabilities.mastery.mode import MODES
        from .learning.identity import resolve_mastery_path_binding
        from .learning.storage import LearningStore, LearningStoreError, PathLeaseConflictError
        from .turns import TurnRefused

        sid, turn_id = str(session["id"]), str(turn.turn_id)
        binding = resolve_mastery_path_binding(configured_path_id=str(session.get("path_id") or ""),
                                               session_id=sid)
        path_id = binding.path_id
        store = LearningStore()
        await asyncio.to_thread(clear_stale_leases, store.db_path)
        try:
            await asyncio.to_thread(store.bind_session, path_id, sid, owns_path=binding.owned_by_session)
            await asyncio.to_thread(store.acquire_path_lease, path_id, sid, turn_id)
        except PathLeaseConflictError:
            log.info("turn %s: path %s busy in another session", turn_id, path_id)
            raise TurnRefused(BUSY_TEXT) from None
        except (LearningStoreError, ValueError) as exc:
            log.warning("turn %s: path not bound (%s)", turn_id, type(exc).__name__)
            raise TurnRefused(NO_PATH_TEXT) from None
        token = set_aux_ref(path_id)
        prefs: dict[str, Any] = {}
        try:
            progress = await asyncio.to_thread(store.load, path_id)
            has_outline = progress is not None and any(m.knowledge_points for m in progress.modules)
            prefs = await asyncio.to_thread(self.seam.preferences, sid)
            asked = engine_mode(context.metadata.get("mastery_session_mode"))  # the turn's stage, if it gave one
            stored = engine_mode(prefs.get("mastery_session_mode"))
            mode = asked or stored or (STUDY if has_outline else OUTLINE)
            context.metadata.update(mastery_mode=True, mastery_path_id=path_id, mastery_session_mode=mode,
                                    mastery_path_lease_managed=True)
            if not has_outline and self.examples is not None:
                topic = await asyncio.to_thread(store.get_topic, path_id)
                tid = topic.metadata.topic_id if topic is not None else None
                if tid:
                    brief = topic_brief(tid, await asyncio.to_thread(self.examples, tid))
                    if brief:
                        context.learning_journal_context = brief
            await asyncio.to_thread(refresh_rule_tags, store, path_id)
            yield
        finally:
            _aux_ref.reset(token)
            final_mode = str(context.metadata.get("mastery_session_mode") or "")
            final_path = str(context.metadata.get("mastery_path_id") or path_id)
            try:
                if final_mode in MODES and final_mode != str(prefs.get("mastery_session_mode") or ""):
                    await asyncio.shield(asyncio.to_thread(self.seam.set_preferences, sid,
                                                           {"mastery_session_mode": final_mode}))
                await asyncio.shield(asyncio.to_thread(refresh_rule_tags, store, final_path))
            except Exception as exc:  # noqa: BLE001 - the turn is over; the next one tries again
                log.warning("turn %s: mastery state not stored (%s)", turn_id, type(exc).__name__)
            finally:
                try:
                    await asyncio.shield(asyncio.to_thread(store.release_leases_for_turn, turn_id))
                except Exception as exc:  # noqa: BLE001 - a process restart clears it
                    log.warning("turn %s: lease not released (%s)", turn_id, type(exc).__name__)


def install(*, learners: Any, sessions: Any, resolve: Callable[[str], Any], spend: Any = None,
            running: Callable[[str], str | None] | None = None, library: Any = None) -> MasteryTurns:
    """Fill the guided-learning seams (process-wide) and return the turn hook. No default ``learner.db`` is
    configured: every turn and request names its learner (``learner_scope``), so nothing can fall back to the wrong
    learner or file."""
    from .learning.seams import set_aux_completion, set_session_store

    seam = MasterySessions(sessions, running)
    set_session_store(lambda: seam)
    set_aux_completion(mastery_aux(resolve, spend))
    return MasteryTurns(learners, seam, library_examples(library))


__all__ = ["BUSY_TEXT", "STAGE_MODES", "engine_mode", "MasterySessions", "MasteryTurns", "clear_stale_leases", "install", "library_examples",
           "mastery_aux", "point_tags", "refresh_rule_tags", "set_aux_ref", "topic_brief", "topic_info",
           "topic_leaves"]
