"""The practice turn: the question pipeline inside the turn runtime (docs/V14-ARCH.md §4.2, §4.3, §5, §6; WP14-3a).

A practice session (``mode = practice``) runs DeepTutor's ``DeepQuestionCapability`` (``agents/question``, WP14-1)
instead of the chat loop, on the same ``TurnHub``: same SSE, cancel, read-on, spend, daily cap. A turn is one of

* **a set** (``TurnCreate.practice`` = ``PracticeRequest``, or a plain message in a practice session = its topic):
  explore → plan → one call per question (mimic: one call per library question, no explore or plan);
* **a follow-up** (``TurnCreate.followup`` = a card's ``question_id``): one ``FollowupAgent`` call about that card;
  before the card is graded its context holds no answer (§5.4) and the reply passes the pending-answer guard
  (``agentic/keyguard.py``);
* **an answer** to a practice card (``TurnCreate.quiz``): graded by ``judging.CheckGrader`` before any model call;
* **「做这道题」** (a mimic request naming only generated library questions): :func:`serve_stored` streams their stored
  cards (keys from ``gen_keys``, server side) and a set card, with no model call and no answerer needed (§1.3).

What :class:`PracticeSet` does with the pipeline's stream (§4.3): explore text → ``para`` (paragraph gate, cleaning,
the guard chain), tool rows as in chat, ``stage`` events as they come; each question reaches
``on_question`` **with** its answer: a ``progress`` (「第 i/n 题」) and a ``card{practice}`` (``sse.practice_card``:
stem, options, type, difficulty, number, set id) whose server part (answer, explanation, ``verify``, grader) goes to
``secret_json`` only; the pipeline's question events (upstream's Markdown, answer-free here) are dropped. When the set
ends (normally, over budget, cancelled, or cut by the watchdog) the questions shown are stored as one ``gen`` paper
(``library.generated.save_batch``), each card gets its ``library_question_id`` (stored and re-sent in place) and the
``card{practice_set}`` closes the set. A set without one good question shows no set card and ends with the
pipeline's reason code (``plan_unusable``, ``quiz_failed``, ``topic_required``, ``mimic_empty``).

Limits (§8.3, ``limits.PRACTICE`` / ``limits.PracticeBatch``): at most 10 questions (the chat tool 5); the pipeline's
own call and input-token budget per batch; ``should_stop`` ends the batch once the turn's time or input tokens are
spent (``done.reason = budget``); the daily tutoring cap is checked before the turn (no request when over it).

:func:`run_set` is also the entry of the chat tool ``practice_questions`` (WP14-3b): inside a chat turn it runs a set
with ``explore=False`` and the tool's own trace, streams the cards into that turn, adds ``PRACTICE_EXTRA_S`` to the
turn's time and returns a :class:`PracticeOutcome` (counts and ids, never an answer).

Logs carry ids, counts and reason codes only: never a topic, question, answer or the student's words.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from contracts import PracticeRequest
from pydantic import ValidationError

from . import limits as L
from .sse import practice_card, practice_progress, practice_set_card

log = logging.getLogger("tutor.agentic")

#: Reason codes of the pipeline that are not ``AgentErrorCode`` values.
ERROR_CODES = {"plan_unusable": "plan_unusable", "quiz_failed": "quiz_failed", "topic_required": "topic_required",
               "mimic_empty": "mimic_empty", "mimic_needs_source": "mimic_empty", "llm_call_failed": "model_error"}
HISTORY_MESSAGES = 6  # §5.4: the conversation in the context, trimmed to the last six messages
HISTORY_CHARS = 400
LIBRARY_EXAMPLES = 3
MIMIC_TOPIC = "仿题"
NO_CARD_SAY = "没找到这道题，回到题卡上点「问这道题」再问一次。"
CHOICE_TYPES = ("choice", "true_false")

_HOST: ContextVar[Any] = ContextVar("lt_practice_host", default=None)


def bind_host(host: Any):
    """Bind the running turn (``turns._TurnRun``) for this task and the tasks it starts; returns the reset token."""
    return _HOST.set(host)


def current_host() -> Any:
    """The running turn the chat tool streams its cards into (None outside a turn)."""
    return _HOST.get()


# ---------------------------------------------------------------- the request


def request_of(text: str, extra: dict[str, Any]) -> PracticeRequest:
    """The set a turn asks for: ``extra["practice"]`` (the form), else a custom set on the message as its topic."""
    raw = extra.get("practice")
    if isinstance(raw, PracticeRequest):
        return raw
    if isinstance(raw, dict):
        return PracticeRequest.model_validate(raw)
    return PracticeRequest(topic=(text or "").strip()[:200])


def user_text(req: PracticeRequest, text: str = "") -> str:
    """The student's line in the thread for a request from the form (never empty)."""
    t = (text or "").strip()
    if t:
        return t
    if req.mode == "mimic":
        return "仿这份卷出题" if req.paper_id else f"仿这 {len(req.question_ids)} 道题出题"
    return (req.topic or "").strip() or "出一组题"


@dataclass
class PracticeOutcome:
    """What a set came to (no answer, no question text). ``error``: an ``AgentErrorCode`` when no question came
    out; ``stopped``: the batch ran out of its budget."""

    set_id: str
    mode: str = "custom"
    topic: str = ""
    requested: int = 0
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    question_ids: list[str] = field(default_factory=list)
    library_question_ids: list[int] = field(default_factory=list)
    paper_id: str | None = None
    paper_title: str | None = None
    error: str | None = None
    stopped: bool = False
    card: dict[str, Any] | None = None

    def summary(self) -> str:
        """One line for a tool result (counts only)."""
        if self.completed == 0:
            return f"没有出成题（{self.error or 'quiz_failed'}）"
        line = f"出了 {self.completed}/{self.requested} 道题"
        if self.paper_id:
            line += "，已存进题库"
        if self.skipped:
            line += f"，跳过 {self.skipped} 道有图的题"
        return line


# ---------------------------------------------------------------- reading the session


def _deps() -> Any:
    try:
        from .tools.start_lesson import current_env

        env = current_env()
    except Exception:  # noqa: BLE001
        return None
    return getattr(env, "deps", None) if env is not None else None


def conversation_text(store: Any, session_id: str, *, limit: int = HISTORY_MESSAGES) -> str:
    """The last ``limit`` messages of the thread as plain lines (data for the model, never logged)."""
    with store.sessions.connection() as conn:
        rows = conn.execute("SELECT role, kind, content FROM messages WHERE session_id = ? AND kind IN"
                            " ('chat', 'reply', 'practice_req', 'problem', 'ask', 'answer') AND content != ''"
                            " ORDER BY id DESC LIMIT ?", (session_id, int(limit))).fetchall()
    lines = []
    for r in reversed(rows):
        who = "学生" if r["role"] == "user" else "老师"
        lines.append(f"{who}：{str(r['content'])[:HISTORY_CHARS]}")
    return "\n".join(lines)


def find_card(store: Any, session_id: str, question_id: str) -> tuple[int, dict[str, Any], dict[str, Any]] | None:
    """``(message id, card, secret)`` of a question card (practice, check, quiz) by its ``question_id``."""
    for kind in ("practice", "check", "quiz"):
        found = store.find_card(session_id, kind, "question_id", question_id)
        if found is not None:
            message_id, extra = found
            secret = store.secret(message_id)
            return message_id, dict(extra.get("card") or {}), secret if isinstance(secret, dict) else {}
    return None


def followup_context(card: dict[str, Any], secret: dict[str, Any]) -> dict[str, Any]:
    """Upstream's ``question_followup_context`` for one card. Before the card is graded it holds no answer, no
    explanation and no ``verify`` (§5.4); after it, the student's answer, the result, the key and the explanation."""
    ctx: dict[str, Any] = {
        "question_id": str(card.get("question_id") or ""),
        "question": str(card.get("prompt") or ""),
        "question_type": str(secret.get("up_type") or card.get("question_type") or ""),
        "options": [dict(o) for o in card.get("options") or [] if isinstance(o, dict)],
        "difficulty": str(card.get("difficulty") or ""),
        "topic": str(card.get("objective") or ""),
    }
    result = card.get("result")
    if isinstance(result, dict):
        outcome = result.get("outcome")
        ctx.update(graded=True, user_answer=str(result.get("learner_answer") or ""),
                   is_correct=True if outcome == "right" else False if outcome == "wrong" else None)
        key = " ".join(x for x in (str(result.get("correct_label") or ""), str(result.get("correct_body") or ""))
                       if x).strip() or str(secret.get("correct_answer") or secret.get("answer") or "")
        ctx["correct_answer"] = key
        ctx["explanation"] = str(result.get("explanation") or secret.get("explanation") or "")
    return ctx


def library_examples(library: Any, topic_ids: list[str], limit: int = LIBRARY_EXAMPLES) -> list[str]:
    """Up to ``limit`` library stems under the requested topics (§5.1: data in the explore prompt)."""
    if library is None or not topic_ids:
        return []
    from contracts import QuestionQuery

    out: list[str] = []
    for tid in topic_ids[:3]:
        try:
            page = library.store.search_questions(QuestionQuery(topic=tid, limit=limit))
        except Exception as exc:  # noqa: BLE001 - examples are an extra
            log.info("practice: library examples not read (%s)", type(exc).__name__)
            continue
        for item in getattr(page, "items", None) or []:
            text = str(getattr(item, "text", "") or getattr(item, "excerpt", "") or "").strip()
            if text and text not in out:
                out.append(text[:300])
            if len(out) >= limit:
                return out
    return out


def point_topic(point_ref: Any) -> tuple[str, list[str]]:
    """``(name, library topic ids)`` of a guided-learning knowledge point (§5.3), or ``("", [])``."""
    if point_ref is None:
        return "", []
    try:
        from .learning.storage import LearningStore

        store = LearningStore()
        progress = store.load(point_ref.path_id)
        topic = store.get_topic(point_ref.path_id, progress=progress) if progress is not None else None
    except Exception as exc:  # noqa: BLE001
        log.info("practice: knowledge point not read (%s)", type(exc).__name__)
        return "", []
    name = ""
    for module in getattr(progress, "modules", None) or []:
        for kp in getattr(module, "knowledge_points", None) or []:
            if getattr(kp, "id", None) == point_ref.point_id:
                name = str(getattr(kp, "name", "") or "")
    tags = (getattr(getattr(topic, "metadata", None), "rule_tags", None) or {}).get(point_ref.point_id) or []
    return name, [str(t) for t in tags]


# ---------------------------------------------------------------- one set


def _gen_item(pair: Any, secret: dict[str, Any], card: dict[str, Any]) -> Any:
    from tutor.library.generated import GenItem

    return GenItem(text=pair.question, up_type=pair.question_type, answer=str(secret.get("answer") or ""),
                   explanation=str(secret.get("explanation") or ""),
                   options=[(o["label"], o["body"]) for o in card.get("options") or []],
                   verify=str(secret.get("verify") or ""), verified=str(secret.get("verified") or "none"),
                   grader=str(card.get("grader") or "model"), difficulty=str(pair.difficulty or ""),
                   ref_question_id=pair.metadata.get("ref_question_id"))


class PracticeSet:
    """One set inside a turn. ``host``: the running turn (``turns._TurnRun``: ``save_card``, ``replace_card``,
    ``emit``, ``release``, ``on_event``, ``gate``, ``elapsed``, ``turn``, ``session``); ``forward``: the explore
    text, stages and tool rows go to the turn too (a practice turn; the chat tool keeps them to itself)."""

    def __init__(self, host: Any, req: PracticeRequest, *, topic: str, topic_ids: list[str],
                 forward: bool = True, max_questions: int = 10, library: Any = None) -> None:
        from tutor.library.generated import new_batch_id

        self.host, self.req, self.topic, self.topic_ids = host, req, topic, topic_ids
        self.forward, self.max_questions, self.library = forward, max_questions, library
        self.set_id = new_batch_id()
        self.shown: list[tuple[Any, dict[str, Any], int, Any]] = []  # (pair, card, message id, GenItem)
        self.failed = 0
        self.total = 0
        self.summary: dict[str, Any] = {}
        self.error: str | None = None
        self.finished: PracticeOutcome | None = None

    # ------------------------------------------------------------ the pipeline's hooks

    def should_stop(self) -> bool:
        t = self.host.turn
        over = self.host.elapsed() >= t.limits.seconds or t.input_used >= t.limits.input_tokens
        if over:
            t.budget_hit = True
        return over

    def on_question(self, pair: Any, index: int, total: int) -> dict[str, Any]:
        """Every question, answer included: the card and its server part (§4.3, §6.1)."""
        from .agents.question.pipeline import QuestionPipeline

        self.total = max(self.total, int(total))
        number = index + 1
        if pair.issues:
            self.failed += 1
            self.host.emit("progress", **practice_progress(number, total, failed=True))
            log.info("practice set %s: question %d dropped (%d issues)", self.set_id, number, len(pair.issues))
            return {"set_id": self.set_id}
        card = practice_card(QuestionPipeline.public_qa_dict(pair), set_id=self.set_id, index=number, total=total)
        server = QuestionPipeline.server_qa_dict(pair)
        secret = {k: server.get(k) for k in ("answer", "correct_answer", "explanation", "verify", "verified", "grader",
                                             "up_type", "ref_question_id")}
        secret["grader"] = card["grader"]
        self.host.emit("progress", **practice_progress(number, total))
        message_id = self.host.save_card(card, secret)
        if message_id is None:
            self.failed += 1
            return {"set_id": self.set_id}
        self.shown.append((pair, card, message_id, _gen_item(pair, secret, card)))
        return {"set_id": self.set_id}

    def hooks(self, *, library_near: Any = None) -> dict[str, Any]:
        batch = L.practice_batch(getattr(self.host.hub, "limits", None))
        hooks: dict[str, Any] = {"on_question": self.on_question, "should_stop": self.should_stop,
                                 "budgets": L.practice_budgets(self.host.turn.limits, batch)}
        if library_near is not None:
            hooks["library_near"] = library_near
        if self.library is not None:
            hooks["library"] = self.library
        hooks["agent_store"] = self.host.store
        return hooks

    # ------------------------------------------------------------ the stream

    async def on_event(self, event: Any) -> None:
        from .core.stream import StreamEventType as E

        meta = event.metadata if isinstance(event.metadata, dict) else {}
        kind = event.type
        if kind == E.CONTENT and meta.get("call_kind") == "quiz_question_emitted":
            return  # upstream's question Markdown: the card came through on_question
        if kind == E.ERROR:
            code = str(meta.get("code") or "")
            if code:
                self.error = ERROR_CODES.get(code, "internal")
            return
        if kind == E.RESULT:
            if isinstance(meta.get("summary"), dict):
                self.summary = meta["summary"]
            return
        if kind == E.PROGRESS and meta.get("trace_kind") == "quiz_question_failed":
            return
        if not self.forward:
            return
        if kind == E.CONTENT and str(event.stage or "") not in ("exploring", "generation"):
            return  # plan and question text never reach the page
        if kind in (E.STAGE_START, E.STAGE_END):
            rest = self.host.gate.flush()  # the explore preface ends with its stage
            if rest is not None:
                self.host.release(rest)
        await self.host.on_event(event)

    # ------------------------------------------------------------ the end of the set

    def _store(self) -> Any:
        if self.library is None:
            return None
        from tutor.library.generated import GenBatch, save_batch

        t, session = self.host.turn, self.host.session
        learner = None
        deps = _deps()
        if deps is not None and getattr(deps, "learners", None) is not None:
            try:
                learner = deps.learners.resolve(session.get("learner_id"))
            except Exception:  # noqa: BLE001
                learner = None
        point = self.req.point_ref.model_dump(mode="json") if self.req.point_ref is not None else None
        prompt_sha = ""
        try:
            from .services.prompt import get_prompt_manager

            digest = get_prompt_manager().digest("question_pipeline")
            prompt_sha = digest[1] if digest else ""
        except Exception:  # noqa: BLE001
            pass
        target = getattr(self.host, "target", None)
        batch = GenBatch(mode=self.req.mode, topic=self.topic, topic_ids=list(self.topic_ids), learner_id=learner,
                         session_id=t.session_id, point_ref=point, mimic_of=list(self.req.question_ids),
                         requested=max(self.total, len(self.shown) + self.failed), failed=self.failed,
                         prompt_sha=prompt_sha, model=getattr(target, "label", "") or "")
        items = [it for _, _, _, it in self.shown]
        saved = save_batch(self.library.store, batch, items)
        if saved.batch_id != self.set_id:
            # the cards already carry the set id: the batch row takes it (one row, no references to it)
            with self.library.store.db.connect() as conn:
                conn.execute("UPDATE gen_batches SET id = ? WHERE id = ?", (self.set_id, saved.batch_id))
        return saved

    def finish(self) -> PracticeOutcome:
        """Store what was shown, link the cards to the library, close the set (idempotent; safe after a cancel)."""
        if self.finished is not None:
            return self.finished
        summary = self.summary or {}
        out = PracticeOutcome(set_id=self.set_id, mode=self.req.mode, topic=self.topic,
                              requested=int(summary.get("asked") or self.total or self.req.count),
                              completed=len(self.shown), failed=self.failed,
                              skipped=int(summary.get("skipped_figures") or 0),
                              question_ids=[c["question_id"] for _, c, _, _ in self.shown],
                              stopped=summary.get("stopped") == "budget")
        self.finished = out
        saved = None
        try:
            saved = self._store()
        except Exception as exc:  # noqa: BLE001 - the student keeps the cards; the library misses the set
            log.warning("practice set %s: not stored (%s)", self.set_id, type(exc).__name__)
        if saved is not None and saved.paper_id:
            out.paper_id = saved.paper_id
            out.library_question_ids = list(saved.question_ids)
            try:
                with self.library.store.db.connect() as conn:
                    row = conn.execute("SELECT title FROM papers WHERE id = ?", (saved.paper_id,)).fetchone()
                out.paper_title = row[0] if row is not None else None
            except Exception:  # noqa: BLE001
                out.paper_title = None
            if len(saved.question_ids) == len(self.shown):
                for (_, card, message_id, _), qid in zip(self.shown, saved.question_ids):
                    card["library_question_id"] = qid
                    self.host.replace_card(message_id, card)
            else:
                log.warning("practice set %s: %d stored for %d shown, cards not linked", self.set_id,
                            len(saved.question_ids), len(self.shown))
        if out.completed:
            out.card = practice_set_card(set_id=self.set_id, mode=out.mode, topic=out.topic,
                                         requested=out.requested, completed=out.completed, failed=out.failed,
                                         skipped=out.skipped, question_ids=out.question_ids, paper_id=out.paper_id,
                                         paper_title=out.paper_title)
            self.host.save_card(out.card)
        else:
            out.error = self.error or ("quiz_failed" if self.failed else None)
        if out.stopped:
            self.host.turn.budget_hit = True
        log.info("practice set %s: %d shown, %d failed, stored %s", self.set_id, out.completed, out.failed,
                 "yes" if out.paper_id else "no")
        return out


# ---------------------------------------------------------------- 「做这道题」: stored questions, no model


def _stored_card(conn: Any, key: Any, *, set_id: str, index: int, total: int) -> tuple[dict[str, Any], dict[str, Any]] | None:
    row = conn.execute("SELECT text, difficulty_est FROM questions WHERE id = ?", (key.question_id,)).fetchone()
    if row is None or not str(row[0] or "").strip():
        return None
    options = [{"label": str(r[0]), "body": str(r[1] or "")} for r in conn.execute(
        "SELECT label, text FROM question_opts WHERE question_id = ? ORDER BY label", (key.question_id,))]
    choice = key.up_type in CHOICE_TYPES
    if choice and not options:
        return None
    card_type = "choice" if choice else ("short" if key.grader == "judge" else "open")
    public = {"question": row[0], "card_type": card_type, "options": options if choice else [],
              "grader": "choice" if choice else key.grader, "verified": key.verified == "ok",
              "difficulty": {1: "easy", 2: "medium", 3: "hard"}.get(row[1], "")}
    card = practice_card(public, set_id=set_id, index=index, total=total, library_question_id=key.question_id)
    secret = {"answer": key.answer, "correct_answer": key.answer, "explanation": key.explanation, "verify": key.verify,
              "verified": key.verified, "grader": card["grader"], "up_type": key.up_type,
              "ref_question_id": key.ref_question_id}
    return card, secret


def serve_stored(host: Any, request: PracticeRequest | dict[str, Any]) -> PracticeOutcome | None:
    """「做这道题」 (§1.3): a mimic request whose every question is a generated one (a ``gen_keys`` row) is answered
    from the library without a model: its stored card(s), answer held in ``secret_json``, then the set card. No
    model call, no spend, no answerer needed. None when the request is anything else (the pipeline runs)."""
    try:
        req = request if isinstance(request, PracticeRequest) else PracticeRequest.model_validate(request)
    except ValidationError:
        return None
    if req.mode != "mimic" or not req.question_ids:
        return None
    deps = _deps()
    library = getattr(deps, "library", None) if deps is not None else None
    if library is None:
        return None
    from tutor.library.generated import keys_of, new_batch_id

    ids = list(dict.fromkeys(int(q) for q in req.question_ids))[:req.count]
    db = library.store.db
    with db.connect() as conn:
        keys = keys_of(conn, ids)
        if not ids or any(q not in keys or keys[q].issues for q in ids):
            return None
        set_id = new_batch_id()
        made = [_stored_card(conn, keys[q], set_id=set_id, index=i, total=len(ids)) for i, q in enumerate(ids, 1)]
        papers = {r[0]: r[1] for r in conn.execute(
            f"SELECT p.id, p.title FROM questions q JOIN papers p ON p.id = q.paper_id WHERE q.id IN"
            f" ({','.join('?' for _ in ids)})", ids)}
    if any(m is None for m in made):
        return None
    out = PracticeOutcome(set_id=set_id, mode="mimic", topic="", requested=len(ids), completed=0,
                          library_question_ids=list(ids))
    for i, (card, secret) in enumerate(made, 1):  # type: ignore[misc]
        host.emit("progress", **practice_progress(i, len(ids)))
        if host.save_card(card, secret) is not None:
            out.completed += 1
            out.question_ids.append(card["question_id"])
    if len(papers) == 1:
        out.paper_id, out.paper_title = next(iter(papers.items()))
    if out.completed:
        out.card = practice_set_card(set_id=set_id, mode="mimic", topic="", requested=out.requested,
                                     completed=out.completed, question_ids=out.question_ids, paper_id=out.paper_id,
                                     paper_title=out.paper_title)
        host.save_card(out.card)
    log.info("practice: %d stored question(s) served without a model (turn %s)", out.completed, host.turn.turn_id)
    return out


# ---------------------------------------------------------------- running it


def _context(host: Any, *, user_message: str, overrides: dict[str, Any] | None, metadata: dict[str, Any],
             memory: str) -> Any:
    from .core.context import TurnRuntimeContext, UnifiedContext

    t = host.turn
    meta = {"turn_id": t.turn_id, "session_id": t.session_id, "mode": t.mode, **metadata}
    return UnifiedContext(session_id=t.session_id, user_message=user_message, conversation_history=[],
                          language="zh", memory_context=memory, metadata=meta, config_overrides=overrides or {},
                          runtime=TurnRuntimeContext(turn_id=t.turn_id))


def _memory(host: Any) -> str:
    hub = host.hub
    if getattr(hub, "memory_of", None) is None:
        return ""
    try:
        return hub.memory_of(host.session) or ""
    except Exception as exc:  # noqa: BLE001 - the learner block is an extra
        log.warning("turn %s: learner block failed (%s)", host.turn.turn_id, type(exc).__name__)
        return ""


def _bus(handler: Callable[[Any], Any]) -> Any:
    from .runtime.stream_bus import StreamBus

    class Bus(StreamBus):
        async def emit(self, event: Any) -> None:
            await super().emit(event)
            await handler(event)

    return Bus()


def _library_near(library: Any, exclude: list[int]) -> Any:
    if library is None:
        return None
    from tutor.library.generated import near_in_library

    db = library.store.db

    def near(text: str) -> Any:
        return near_in_library(db, text, exclude=exclude)

    return near


def set_topic(req: PracticeRequest, point_name: str, topic_ids: list[str], text: str = "") -> str:
    """The topic a custom set is made on: the request's own, the knowledge point's name, the names of the topic ids,
    and only then the turn's text. (WP14-6: the text came before the topic ids, and a request with topic ids alone has
    the thread line 「出一组题」 as its text, so such a set was made on 「出一组题」: off-topic questions.)"""
    if req.mode != "custom":
        return req.topic.strip() or point_name
    topic = req.topic.strip() or point_name
    if not topic and topic_ids:
        from tutor.library.search import topic_name

        topic = "、".join(n for n in (topic_name(t) for t in topic_ids[:3]) if n)
    return topic or (text or "").strip()


async def run_set(request: PracticeRequest | dict[str, Any], *, host: Any = None, explore: bool = True,
                  exploration_trace: str | None = None, max_questions: int | None = None, text: str = "",
                  forward: bool | None = None, extra_time_s: float | None = None) -> PracticeOutcome:
    """Run one practice set inside the current turn and stream its cards (the practice turn, and the chat tool
    ``practice_questions`` of WP14-3b with ``explore=False``, its own ``exploration_trace``, ``max_questions=5``).

    ``host``: the running turn (default: :func:`current_host`); ``forward``: show the explore text, stages and tool
    rows (default: only in a practice session); ``extra_time_s``: added to the turn's time first (default
    ``PRACTICE_EXTRA_S`` outside a practice session). Returns the outcome; ``outcome.error`` is set when no question
    came out (the caller decides how the turn ends)."""
    from .agents.question.capability import DeepQuestionCapability

    host = host or current_host()
    if host is None:
        raise RuntimeError("no running turn")
    req = request if isinstance(request, PracticeRequest) else PracticeRequest.model_validate(request)
    in_practice = host.turn.mode == "practice"
    forward = in_practice if forward is None else forward
    batch = L.practice_batch(getattr(host.hub, "limits", None))
    cap = batch.max_questions if in_practice else batch.max_questions_chat
    cap = min(cap, max_questions) if max_questions else cap
    if req.count > cap:
        req = req.model_copy(update={"count": cap})
    extra_s = (0.0 if in_practice else L.PRACTICE_EXTRA_S) if extra_time_s is None else extra_time_s
    if extra_s and hasattr(host, "extend"):
        host.extend(extra_s)

    deps = _deps()
    library = getattr(deps, "library", None) if deps is not None else None
    name, point_tags = await asyncio.to_thread(point_topic, req.point_ref) if req.point_ref is not None else ("", [])
    topic_ids = list(dict.fromkeys([*req.topic_ids, *point_tags]))
    topic = set_topic(req, name, topic_ids, text)
    shown_topic = topic or (MIMIC_TOPIC if req.mode == "mimic" else "")
    overrides = req.model_dump(mode="json")
    overrides["topic"] = topic
    overrides["count"] = req.count

    examples = await asyncio.to_thread(library_examples, library, topic_ids) if req.mode == "custom" else []
    metadata = {"conversation_context_text": await asyncio.to_thread(conversation_text, host.store,
                                                                     host.turn.session_id),
                "library_examples": examples}
    pset = PracticeSet(host, req, topic=shown_topic, topic_ids=topic_ids, forward=forward, max_questions=cap,
                       library=library)
    context = _context(host, user_message=topic, overrides=overrides, metadata=metadata,
                       memory=await asyncio.to_thread(_memory, host))
    hooks = context.extension("practice")
    hooks.update(pset.hooks(library_near=_library_near(library, list(req.question_ids))))
    hooks["explore"] = bool(explore)
    if exploration_trace is not None:
        hooks["exploration_trace"] = exploration_trace
    log.info("practice set %s started (turn %s, %s, %d asked)", pset.set_id, host.turn.turn_id, req.mode, req.count)
    try:
        await DeepQuestionCapability().run(context, _bus(pset.on_event))
    finally:
        out = pset.finish()
    if out.error is None and out.completed == 0:
        out.error = pset.error or "quiz_failed"
    return out


async def run_followup(host: Any, question_id: str, text: str) -> str | None:
    """One follow-up call about a card; returns an error code, or None. The reply goes through the paragraph gate and
    the guard chain like any paragraph (§5.4, §6.3)."""
    from .agents.question.capability import DeepQuestionCapability

    found = await asyncio.to_thread(find_card, host.store, host.turn.session_id, question_id)
    if found is None:
        host.release(NO_CARD_SAY)
        return None
    _, card, secret = found
    metadata = {"question_followup_context": followup_context(card, secret),
                "conversation_context_text": await asyncio.to_thread(conversation_text, host.store,
                                                                     host.turn.session_id)}
    context = _context(host, user_message=text, overrides={}, metadata=metadata,
                       memory=await asyncio.to_thread(_memory, host))
    errors: list[str] = []

    async def on_event(event: Any) -> None:
        from .core.stream import StreamEventType as E

        meta = event.metadata if isinstance(event.metadata, dict) else {}
        if event.type == E.ERROR:
            errors.append(ERROR_CODES.get(str(meta.get("code") or ""), "internal"))
            return
        if event.type == E.CONTENT and str(event.stage or "") != "generation":
            return
        if event.type in (E.CONTENT, E.STAGE_START, E.STAGE_END):
            await host.on_event(event)

    log.info("practice follow-up (turn %s, graded %s)", host.turn.turn_id, "yes" if card.get("result") else "no")
    await DeepQuestionCapability().run(context, _bus(on_event))
    return errors[0] if errors else None


async def drive_turn(host: Any, text: str, extra: dict[str, Any]) -> None:
    """The model side of a practice turn (``turns._TurnRun.drive`` with the turn's model bound): a follow-up, or a
    set. Sets ``turn.error`` when the turn should end with a reason code."""
    t = host.turn
    followup = extra.get("followup")
    if isinstance(followup, str) and followup:
        code = await run_followup(host, followup, text)
        if code:
            t.error = code
        return
    try:
        req = request_of(text, extra)
    except ValidationError:
        t.error = "internal"
        return
    out = await run_set(req, host=host, text=text, forward=True)
    if out.completed == 0 and out.error:
        t.error = out.error


__all__ = ["ERROR_CODES", "PracticeOutcome", "PracticeSet", "bind_host", "current_host", "drive_turn",
           "find_card", "followup_context", "request_of", "run_followup", "run_set", "serve_stored", "set_topic",
           "user_text"]
