"""The turn runtime of the agent chat (docs/V13-ARCH.md §4.2, §4.4, §8; WP13-5).

One student message starts a **turn**: :meth:`TurnHub.start` stores the message, opens the turn row and starts one
``asyncio`` task that is independent of any HTTP connection. The task:

1. resolves the ``answerer`` model (none: ``done.reason = no_model``) and checks the daily tutoring cap
   (``spend.agent_total`` against ``agent_cap`` in the unit of the answerer's price; over it: no model request, a
   fixed sentence, ``done.reason = cap``);
2. waits for a slot (``GLOBAL_CONCURRENCY`` turns at once, all sessions together);
3. scopes the turn's ``LLMConfig`` (``set_scoped_llm_config``) and binds an adapter over the provider client
   (``runtime.agentic.client``), records what the model can do (``set_capability_overrides``);
4. builds the history with upstream's ``ContextBuilder`` over ``agentic/session_store.py`` (the rolling summary is
   written by the ``task`` model and charged to the same scope);
5. runs the chat loop (``AgenticChatPipeline``) or, in a mastery session, the mastery loop, both held to the
   per-turn limits of ``agentic/limits.py``;
6. turns the loop's bus events into SSE events as they happen (``agentic/sse.py``): ``turn`` first, ``para`` per
   paragraph, ``tool`` / ``tool_done`` rows, ``card``, ``wait`` while an ``ask_user`` card waits, then ``result``
   (the reply message), ``error`` (a reason code, only when the turn failed) and ``done`` last;
7. stores the reply (``messages``), the cards and the turn's model protocol and usage (``agent_turns``).

A page reads the turn's events from any ``seq`` while the turn runs and for ``EVENTS_KEEP_S`` after it ends
(after that the thread's messages are the record). ``cancel`` stops the loop, keeps the text that came so far and
marks the reply ``cut``. A message sent while the session runs a turn is read into it between rounds
(``drain_user_inputs``) or, while an ``ask_user`` card waits, taken as its answer.

Spend: every model call's token counts (``ChatRequest.on_usage``) are priced at the serving model
(``spend.cost_of``) and added to scope ``chat`` (ref = session id) or ``mastery`` (ref = path id). Logs carry ids,
counts and reason codes only: never the student's words, the answer, tool arguments or the model's thinking.

v1.4 (docs/V14-ARCH.md §4.2, §4.3, §6.3; WP14-3a): a third mode, ``practice``. A practice turn runs the question
pipeline (``agentic/practice.py``) instead of the loop, with the same model binding, slot, cap check, watchdog and
storage; spend goes to scope ``practice`` (ref = session id). ``TurnCreate.practice`` asks for a set (stored as a
``practice_req`` message), ``TurnCreate.followup`` asks about one question card (in any agent session); a plain
message in a practice session asks for a set on that topic; an answer to a practice card is graded by the
``quiz_grader`` before any model is needed (a question in it becomes a follow-up). Requests that would start a set
or a follow-up while the session runs a turn get 409. Every paragraph passes the guard chain: the hook's guard (the
lesson's ``poll_leak``) and then ``keyguard.KeyGuard`` (the session's pending card answers, ``key_leak``).

V13-UX1 (docs/handoff/V13-UX1.md, ``agentic/answering.py``): in a mastery turn, ``TurnCreate.intent`` (a quick reply)
or a form answer marked 「不会」 / 「不确定」 makes the turn a teach turn (``mastery_intent``, read by the loop's seed and
by :class:`answering.TeachGate`, which turns away a question before the turn has taught anything); an ``ask_user`` call
in a learn / review turn is an answer form that ends the turn (``AgentAsk.form``), answered by the next turn
(``TurnCreate.form``); a question list written as prose is taken out of the reply and posted as a form when the turn
posted no card.

V13-UX2 (docs/handoff/V13-UX2.md): in a learn / review turn that has taught, a check question (``mastery_quiz``, an
answer form, a resumed card) whose answer that teaching already states is sent back once with a remark to rewrite it
(:class:`answering.EchoGuard`); a second one goes through. ``agent_turns.usage.echo`` keeps the counts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from contracts import AskReply, TurnCreate

from . import answering as A
from . import limits as L
from .session_store import AgentSessionStore, ContextView, safe_card
from .sse import (Guard, ParaGate, TurnEvents, card_of, clean_text, grade_result, tool_label, tool_show,
                  tool_summary)

log = logging.getLogger("tutor.agentic")

CAP_TEXT = "今天的辅导额度用完了，明天再来接着聊；题库里已经备好的课可以直接听，不花钱。"
DEFAULT_TITLES = {"chat": "新对话", "mastery": "导学", "practice": "练习"}
MODES = ("chat", "mastery", "practice")
# V13-FIX2 (docs/handoff/V13-FIX2.md §1): modes whose history is replayed byte for byte. Their runtime snapshots (the
# mastery_status snapshot, the <learner> block, the date) stay in the history where they were sent, and a section is
# appended again only when its value changed; upstream's per-request state sharing is off. Chat keeps upstream's
# latest-snapshot replay (its snapshots rarely change, V13-EVAL measured no cache loss there).
CACHE_STABLE = frozenset({"mastery"})
NOTICE_KEYS = ("notices.loop_settlement", "notices.loop_budget_exhausted", "notices.context_window_guard",
               "notices.provider_retry", "notices.reasoning_progress")
SKIPPED_TOOL_TEXT = ("Tool call not executed: this turn allows at most {limit} tool calls per round. Answer with "
                     "what you have, or request it again in a later round if still needed.")


@dataclass(frozen=True)
class ModelTarget:
    """A role's model, ready to call: the provider client (a ``ToolChatClient``), model id, ``<connection>:<model>``
    label (safe to log), the connection id (the loop's ``binding``), thinking level, price (None: wtok) and the
    listing's output cap."""

    client: Any
    model: str
    label: str
    binding: str
    effort: str | None = None
    price: Any = None
    max_output: int | None = None


Resolver = Callable[[str], ModelTarget | None]
Around = Callable[[Any, dict[str, Any], Any], Any]
Vet = Callable[[int, str, dict[str, Any]], Awaitable[list[dict[str, Any]]]]
QuizGrader = Callable[[dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any] | None]]


def hub_resolver(hub: Any) -> Resolver:
    """``ModelTarget``s from the provider hub: ``answerer`` (the turn), ``task`` (side calls; falls back to the
    lesson writer like ``modelport`` does)."""

    def resolve(role: str) -> ModelTarget | None:
        r = hub.resolve(role)
        if r is None and role == "task":
            r = hub.resolve("lesson_writer")
        if r is None:
            return None
        info = hub.model_info(r.connection.id, r.binding.model)
        return ModelTarget(client=hub.chat_client(r.connection), model=r.binding.model, label=r.label,
                           binding=r.connection.id, effort=r.binding.effort,
                           price=hub.model_price(r.connection.id, r.binding.model),
                           max_output=info.max_output_tokens if info is not None else None)

    return resolve


class TurnRefused(Exception):
    """Raised by the ``around`` hook (WP13-7) before the loop runs: the turn ends ``end`` with ``say`` as its only
    paragraph (e.g. the mastery path is being tutored in another window)."""

    def __init__(self, say: str) -> None:
        super().__init__("refused")
        self.say = say


class TurnError(Exception):
    """A refused request: ``status`` is the HTTP status, ``code`` a short reason."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if code == "not_configured":
        return "model_not_configured"
    if code in ("auth", "forbidden", "quota"):
        return "model_auth"
    if code == "rate_limited":
        return "model_rate_limited"
    if isinstance(code, str):
        return "model_error"
    name = type(exc).__name__
    if name.startswith("LLM"):
        return "model_error"
    return "internal"


# ---------------------------------------------------------------- one turn


@dataclass
class Turn:
    """One running (or recently finished) turn."""

    turn_id: str
    session_id: str
    mode: str
    limits: L.TurnLimits
    user_message_id: int | None
    events: TurnEvents = field(default_factory=TurnEvents)
    task: asyncio.Task | None = None
    inner: asyncio.Task | None = None
    inbox: list[dict[str, Any]] = field(default_factory=list)
    # ask_user
    pending_ask: str | None = None
    ask_message_id: int | None = None
    reply_future: asyncio.Future | None = None
    ask_timed_out: bool = False
    # time budget (the ask_user wait does not count)
    started: float | None = None
    paused_at: float | None = None
    paused_total: float = 0.0
    # outcome
    cancelled: bool = False
    timed_out: bool = False
    budget_hit: bool = False
    error: str | None = None
    # usage
    usage: dict[str, int] = field(default_factory=dict)
    calls: int = 0
    cost: dict[str, float] = field(default_factory=dict)
    input_used: int = 0


class _TurnRun:
    """The work of one turn: the bridge from bus events to SSE events and messages, the waiter, the budget."""

    def __init__(self, hub: "TurnHub", turn: Turn, session: dict[str, Any]) -> None:
        self.hub = hub
        self.turn = turn
        self.session = session
        self.store = hub.store
        self.gate = ParaGate()
        self.round = 0
        self.paras: list[str] = []
        self.tools: list[dict[str, Any]] = []
        self.tool_state: dict[str, str] = {}
        self.tool_names: dict[str, str] = {}
        self.marks: list[dict[str, Any]] = []
        self.vet_tasks: list[asyncio.Task] = []
        self.reply_id: int | None = None
        self.notices: set[str] = set()
        self.model_turn: dict[str, Any] | None = None
        self.target: ModelTarget | None = None
        # V13-UX1: the answering tools of a mastery turn
        self.context: Any = None
        self.teach_gate: A.TeachGate | None = None
        self.echo = A.EchoGuard()  # V13-UX2: a check the turn's teaching already answers is sent back once
        self.cards_posted = 0
        self.held_questions: list[str] = []
        self.held_intro: str | None = None
        self.scope = turn.mode if turn.mode in ("mastery", "practice") else "chat"
        self.ref = str(session.get("path_id") or turn.session_id) if turn.mode == "mastery" else turn.session_id

    # ---------------------------------------------------------------- clock and budget

    def now(self) -> float:
        return self.hub.clock()

    def elapsed(self) -> float:
        t = self.turn
        if t.started is None:
            return 0.0
        paused = t.paused_total + ((self.now() - t.paused_at) if t.paused_at is not None else 0.0)
        return self.now() - t.started - paused

    def extend(self, seconds: float) -> None:
        """v1.4: more time for this turn (the chat tool ``practice_questions``, §5.2); the watchdog follows."""
        from dataclasses import replace

        if seconds > 0:
            self.turn.limits = replace(self.turn.limits, seconds=self.turn.limits.seconds + float(seconds))

    def tools_allowed(self) -> bool:
        """False once the turn's input tokens or time ran out: the next request may not call tools."""
        over = self.turn.input_used >= self.turn.limits.input_tokens or self.elapsed() >= self.turn.limits.seconds
        if over:
            self.turn.budget_hit = True
        return not over

    def add_usage(self, usage: dict[str, int], price: Any = None, *, turn_call: bool = True) -> None:
        from ..library.spend import cost_of

        t = self.turn
        clean = {k: int(v) for k, v in usage.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        for key, value in clean.items():
            t.usage[key] = t.usage.get(key, 0) + value
        t.calls += 1
        if turn_call:
            t.input_used += clean.get("input_tokens", 0) + clean.get("cache_read_tokens", 0) + \
                clean.get("cache_write_tokens", 0)
        cost = cost_of(clean, price)
        t.cost[cost.unit] = t.cost.get(cost.unit, 0.0) + cost.amount
        if self.hub.spend is not None:
            try:
                self.hub.spend.add(self.scope, self.ref, cost)
            except Exception as exc:  # noqa: BLE001 - accounting never breaks a turn
                log.warning("turn %s: spend not recorded (%s)", t.turn_id, type(exc).__name__)

    # ---------------------------------------------------------------- messages

    # ---------------------------------------------------------------- V13-UX1: answer forms and the teach gate

    def form_mode(self) -> bool:
        """A learn / review turn of a mastery session: its questions go out as answer forms."""
        if self.turn.mode != "mastery" or self.context is None:
            return False
        return str(self.context.metadata.get("mastery_session_mode") or "") in ("study", "review")

    def gate_for(self, context: Any) -> A.TeachGate:
        """The turn's :class:`answering.TeachGate`, made at its first tool batch (the status snapshot is read by
        then): teach when the student asked to be taught or the point's plan says teach first; probe when the point
        is untouched and the plan says test first."""
        if self.teach_gate is None:
            meta = context.metadata if context is not None else {}
            action = A.next_action(context.extension("mastery").get("status_snapshot") if context is not None
                                   else None)
            teach = meta.get("mastery_intent") == "teach" or action == "teach"
            self.teach_gate = A.TeachGate(teach=teach, probe=action == "probe" and not teach)
        return self.teach_gate

    def taught_chars(self) -> int:
        return sum(len(p) for p in self.paras)

    def echo_check(self, name: str, args: Any, skipping: bool = False) -> str | None:
        """V13-UX2: :class:`answering.EchoGuard` on a learn / review turn's question call (the open question it would
        bring back is read from the path; ``skipping``: the batch skips that question first)."""
        if not self.form_mode():
            return None
        before = self.echo.passed
        remark = self.echo.check(name, args, self.paras, pending=self.pending_items, skipping=skipping)
        if remark is not None:
            log.info("turn %s: a check question echoed the teaching, sent back once", self.turn.turn_id)
        elif self.echo.passed > before:
            log.info("turn %s: a check question echoed the teaching again, let through", self.turn.turn_id)
        return remark

    def pending_items(self) -> list[A.CheckItem]:
        """The path's open question (``learner.db``), as the echo guard reads it."""
        from .learning.storage import LearningStore

        path_id = str((self.context.metadata if self.context is not None else {}).get("mastery_path_id") or "")
        progress = LearningStore().load(path_id) if path_id else None
        return A.pending_items(progress.pending_question if progress is not None else None)

    def prose_card(self, reason: str) -> None:
        """At the end of a learn / review turn that posted no card: the questions it wrote as prose, as a form."""
        if reason not in ("end", "budget") or not self.form_mode():
            return
        questions, intro = list(self.held_questions), self.held_intro
        if self.cards_posted:
            if questions:
                log.info("turn %s: %d prose question(s) dropped (a card was posted)", self.turn.turn_id,
                         len(questions))
            return
        if not questions and self.paras:
            single = A.last_question(self.paras[-1])
            if single is not None:
                index = len(self.paras) - 1
                self.paras.pop()
                self.marks = [m for m in self.marks if m.get("para") != index]
                questions = [single]
        if questions:
            log.info("turn %s: %d prose question(s) posted as a form", self.turn.turn_id, len(questions))
            self.save_card(A.prose_form(questions, intro))

    def ensure_reply(self) -> int | None:
        if self.reply_id is None:
            msg = self.store.add_reply(self.turn.session_id, self.turn.turn_id)
            self.reply_id = msg["id"] if msg else None
        return self.reply_id

    def emit(self, t: str, **fields: Any) -> None:
        if not self.turn.events.done:
            self.turn.events.emit(t, **fields)

    def release(self, raw: str) -> None:
        text = clean_text(raw)
        guard = self.hub.guard
        if text and guard is not None:
            try:
                check = getattr(guard, "check", None)
                text = check(text, self.session) if callable(check) else guard(text)
            except Exception as exc:  # noqa: BLE001 - a failing guard withholds the paragraph
                log.warning("turn %s: paragraph guard failed (%s)", self.turn.turn_id, type(exc).__name__)
                text = ""
        if text and self.form_mode():
            rest, questions = A.split_questions(text)
            if questions:  # V13-UX1: a question list goes on a form, not in the reply
                self.held_questions.extend(questions)
                lead = A.lead_of(rest)
                if lead is not None:
                    self.held_intro, rest = lead, ""
                text = rest
        if not text:
            return
        self.ensure_reply()
        index = len(self.paras)
        self.paras.append(text)
        self.emit("para", round=self.round, index=index, text=text)
        if self.hub.vet is not None:
            self.vet_tasks.append(asyncio.create_task(self._vet(index, text)))

    async def _vet(self, index: int, text: str) -> None:
        try:
            marks = await self.hub.vet(index, text, self.session)
        except Exception as exc:  # noqa: BLE001 - marks are an extra
            log.warning("turn %s: vet marks failed (%s)", self.turn.turn_id, type(exc).__name__)
            return
        marks = [dict(m, para=index) for m in marks or [] if isinstance(m, dict)]
        if marks:
            self.marks.extend(marks)
            self.emit("marks", marks=marks)

    def save_card(self, card: dict[str, Any], secret: Any = None) -> int | None:
        card = safe_card(card)
        if card is None:
            return None
        self.ensure_reply()  # the turn's text comes before its cards in the thread
        msg = self.store.add_card(self.turn.session_id, card, self.turn.turn_id,
                                  secret=secret if isinstance(secret, dict) else None)
        message_id = msg["id"] if msg else None
        self.cards_posted += 1
        if card["kind"] == "ask" and not card.get("form"):  # V13-UX1: nothing waits on an answer form
            self.turn.pending_ask = card["call_id"]
            self.turn.ask_message_id = message_id
        self.emit("card", message_id=message_id, card=card)
        return message_id

    def replace_card(self, message_id: int, card: dict[str, Any]) -> None:
        """WP13-6: a card graded outside the loop (a check answer): stored and re-sent in place."""
        extra = self.store.message_extra(message_id) or {}
        fixed = safe_card(card)
        if fixed is None:
            return
        self.store.update_message(message_id, extra={**extra, "card": fixed})
        self.emit("card", message_id=message_id, card=fixed)

    def grade_card(self, grade: dict[str, Any]) -> None:
        """A ``mastery_grade`` result: the quiz card that asked the question shows it (stored and re-sent)."""
        result = grade_result(grade)
        found = self.store.find_card(self.turn.session_id, "quiz", "question_id", result["question_id"])
        if found is None:
            return
        message_id, extra = found
        result = grade_result(grade, (extra.get("card") or {}).get("question_type"))
        card = dict(extra.get("card") or {}, result=result)
        card = safe_card(card)
        if card is None:
            return
        self.store.update_message(message_id, extra={**extra, "card": card})
        self.emit("card", message_id=message_id, card=card)

    # ---------------------------------------------------------------- bus events

    async def on_event(self, event: Any) -> None:
        from .core.stream import StreamEventType as E

        kind = event.type
        meta = event.metadata if isinstance(event.metadata, dict) else {}
        if kind == E.CONTENT:
            for para in self.gate.feed(event.content or ""):
                self.release(para)
        elif kind in (E.STAGE_START, E.STAGE_END):
            if event.stage:
                self.emit("stage", stage=str(event.stage)[:40], state="start" if kind == E.STAGE_START else "end")
        elif kind == E.PROGRESS:
            self._on_progress(event, meta)
        elif kind == E.TOOL_CALL:
            call_id = str(meta.get("tool_call_id") or "")
            name = str(event.content or meta.get("tool_name") or "")
            show = tool_show(name, meta.get("args"))
            self.tool_names[call_id] = name
            self.ensure_reply()
            self.tools.append({"call_id": call_id, "name": name, "label": tool_label(name, show), "ok": None,
                               "summary": ""})
            fields: dict[str, Any] = {"call_id": call_id, "name": name, "label": tool_label(name, show)}
            if show:
                fields["show"] = show
            self.emit("tool", **fields)
        elif kind == E.TOOL_RESULT:
            call_id = str(meta.get("tool_call_id") or "")
            name = str(meta.get("tool") or self.tool_names.get(call_id) or "")
            tool_meta = meta.get("tool_metadata")
            ok = self.tool_state.get(call_id) != "error"
            summary = tool_summary(tool_meta)
            for row in self.tools:
                if row["call_id"] == call_id:
                    row.update(ok=ok, summary=summary)
            self.emit("tool_done", call_id=call_id, ok=ok, summary=summary)
            card, secret = card_of(name, call_id, tool_meta)
            if card is not None:
                if card.get("kind") == "ask" and self.form_mode():
                    card = {**card, "form": True}
                self.save_card(card, secret)
            if isinstance(tool_meta, dict) and isinstance(tool_meta.get("mastery_grade"), dict):
                self.grade_card(tool_meta["mastery_grade"])
        # thinking, observation, sources, result, error: never shown (§4.4)

    def _on_progress(self, event: Any, meta: dict[str, Any]) -> None:
        trace_kind = meta.get("trace_kind")
        if trace_kind == "tool_args_started":
            # V13-EVAL2: the round's text ended where its tool calls began; show the sentence now, not after the
            # tool arguments have streamed (mastery_loop.v2's opening sentence waited 4-5 s for them)
            rest = self.gate.flush()
            if rest is not None:
                self.release(rest)
            return
        if trace_kind == "call_status":
            call_id = meta.get("tool_call_id")
            if call_id:
                if meta.get("call_state") in ("complete", "error"):
                    self.tool_state[str(call_id)] = str(meta["call_state"])
            elif meta.get("call_state") == "complete" and meta.get("trace_role") in ("explore", "response"):
                rest = self.gate.flush()
                if rest is not None:
                    self.release(rest)
                self.round += 1
            return
        text = (event.content or "").strip()
        if text and text in self.notices:
            self.emit("progress", label=text[:200])

    # ---------------------------------------------------------------- ask_user and messages sent meanwhile

    async def wait_for_reply(self) -> dict[str, Any] | None:
        t = self.turn
        call_id = t.pending_ask or ""
        self.emit("wait", call_id=call_id, timeout_s=self.hub.ask_wait_s)
        loop = asyncio.get_running_loop()
        t.reply_future = loop.create_future()
        t.paused_at = self.now()
        try:
            return await asyncio.wait_for(asyncio.shield(t.reply_future), self.hub.ask_wait_s)
        except asyncio.TimeoutError:
            t.ask_timed_out = True
            return None
        finally:
            if t.paused_at is not None:
                t.paused_total += self.now() - t.paused_at
                t.paused_at = None
            t.reply_future = None
            t.pending_ask = None

    def drain(self) -> list[dict[str, Any]]:
        items, self.turn.inbox[:] = list(self.turn.inbox), []
        return items

    # ---------------------------------------------------------------- the model side

    async def summarize(self, *, user_prompt: str, system_prompt: str, max_tokens: int, outcome: Any = None,
                        **_replay: Any):
        """``ContextBuilder``'s summarizer: the ``task`` model, charged to this turn's scope."""
        from ..providers.base import ChatMsg, ChatRequest

        target = self.hub.resolve("task") or self.target
        if target is None:
            raise RuntimeError("no model for the summary")
        req = ChatRequest(model=target.model, system=system_prompt, messages=(ChatMsg(role="user", text=user_prompt),),
                          max_tokens=max(256, min(int(max_tokens), 2000)), timeout_s=60.0,
                          on_usage=lambda u: self.add_usage(u, target.price, turn_call=False))
        async for delta in target.client.stream(req):
            yield delta
        if outcome is not None:
            outcome.finish_reason = "stop"

    def pipeline(self):
        """The loop for this turn's mode, held to its limits."""
        from .agents.chat.agentic_pipeline import AgenticChatPipeline

        base: type = AgenticChatPipeline
        if self.turn.mode == "mastery":
            from .capabilities.mastery.pipeline import MasteryLoopPipeline

            base = MasteryLoopPipeline
        run = self

        class Budgeted(base):  # type: ignore[misc, valid-type]
            # V13-FIX2: a mastery turn resends its history exactly as earlier requests sent it (runtime snapshots
            # stay where they were, no per-request state sharing), so the prompt cache reads it (see CACHE_STABLE)
            retain_runtime_snapshots = run.turn.mode in CACHE_STABLE
            share_history = run.turn.mode not in CACHE_STABLE

            def _settle_exhausted_instruction(self) -> str:
                run.turn.budget_hit = True
                return super()._settle_exhausted_instruction()

            def _finish_exhausted_instruction(self) -> str:
                run.turn.budget_hit = True
                return super()._finish_exhausted_instruction()

            async def _dispatch_tool_calls(self, *, tool_calls, **kwargs):
                if run.turn.mode == "mastery":  # V13-UX1: teach before testing, one question at a time
                    gate = run.gate_for(kwargs.get("context"))
                    skipping = any(str(c.get("name") or "") == "mastery_skip_question" for c in tool_calls)
                    refused: list[dict[str, Any]] = []
                    allowed: list[Any] = []
                    for c in tool_calls:
                        name = str(c.get("name") or "")
                        remark = gate.check(name, c.get("arguments"), run.taught_chars())
                        if remark is None:  # V13-UX2: the check must not be answered by this turn's teaching
                            remark = run.echo_check(name, c.get("arguments"), skipping)
                        if remark is None:
                            allowed.append(c)
                        else:
                            refused.append({"role": "tool", "tool_call_id": str(c.get("id") or ""),
                                            "name": str(c.get("name") or ""), "content": remark})
                    if refused:
                        log.info("turn %s: %d question call(s) turned away (teach first / one at a time / echo)",
                                 run.turn.turn_id, len(refused))
                        outcome = await self._dispatch_capped(tool_calls=allowed, **kwargs)
                        outcome.tool_messages.extend(refused)
                        return outcome
                return await self._dispatch_capped(tool_calls=tool_calls, **kwargs)

            async def _await_user_reply_and_resolve(self, *, context, stream, dispatch):
                if run.form_mode():  # V13-UX1: an answer form ends the turn; its answers are the next message
                    for tm in dispatch.tool_messages:
                        if tm.get("tool_call_id") == dispatch.pause_tool_call_id:
                            tm["content"] = A.FORM_SENT_REMARK
                    return False
                return await super()._await_user_reply_and_resolve(context=context, stream=stream,
                                                                   dispatch=dispatch)

            async def _dispatch_capped(self, *, tool_calls, **kwargs):
                cap = run.turn.limits.tools_per_round
                if len(tool_calls) <= cap:
                    return await super()._dispatch_tool_calls(tool_calls=tool_calls, **kwargs)
                run.turn.budget_hit = True
                kept, skipped = list(tool_calls[:cap]), list(tool_calls[cap:])
                outcome = await super()._dispatch_tool_calls(tool_calls=kept, **kwargs)
                outcome.tool_messages.extend({"role": "tool", "tool_call_id": str(c.get("id") or ""),
                                              "name": str(c.get("name") or ""),
                                              "content": SKIPPED_TOOL_TEXT.format(limit=cap)} for c in skipped)
                return outcome

        lim = self.turn.limits
        pipe = Budgeted(language="zh", max_rounds=lim.exploring_rounds, settlement_rounds=lim.settlement,
                        max_tokens=lim.output_tokens)
        self.notices = {text for key in NOTICE_KEYS if (text := pipe._t(key).strip()) and "{" not in text}
        return pipe

    async def drive(self, text: str, extra_metadata: dict[str, Any]) -> None:
        """Everything that may call a model; cancelled by ``cancel`` and by the time watchdog."""
        from .core.context import TurnRuntimeContext, UnifiedContext
        from .runtime.agentic.client import (ProviderOpenAIAdapter, bind_turn_client, reset_turn_client,
                                             set_client_factory, turn_client_factory)
        from .runtime.stream_bus import StreamBus
        from .services.llm.capabilities import set_capability_overrides
        from .services.llm.config import LLMConfig, reset_scoped_llm_config, set_scoped_llm_config
        from .services.session.context_builder import ContextBuilder

        t, target = self.turn, self.target
        practice = is_practice(t.mode, extra_metadata)
        assert target is not None
        adapter = ProviderOpenAIAdapter(target.client, model=target.model, effort=target.effort or "low",
                                        max_output=target.max_output,
                                        timeout_s=max(30.0, float(t.limits.seconds) + t.limits.grace_s),
                                        on_usage=lambda u: self.add_usage(u, target.price),
                                        tools_allowed=self.tools_allowed)
        set_capability_overrides(target.binding, target.model, {"supports_tools": adapter.takes_tools(),
                                                                "supports_streaming": True,
                                                                "supports_vision": False})
        config = LLMConfig(binding=target.binding, model=target.model, reasoning_effort=target.effort or "low",
                           max_tokens=t.limits.output_tokens, temperature=0.2)
        cfg_token = set_scoped_llm_config(config)
        client_token = bind_turn_client(adapter)
        set_client_factory(turn_client_factory)
        hub = self.hub
        try:
            if practice:  # v1.4: the question pipeline, inside the same hooks as the loop
                await self.drive_practice(text, extra_metadata)
                return
            built = await ContextBuilder(ContextView(self.store, t.turn_id), summarizer=self.summarize,
                                         retain_runtime_snapshots=t.mode in CACHE_STABLE).build(
                session_id=t.session_id, llm_config=config, language="zh")
            metadata: dict[str, Any] = {
                "turn_id": t.turn_id, "session_id": t.session_id, "mode": t.mode,
                "lesson_id": self.session.get("lesson_id"), "path_id": self.session.get("path_id"),
                "conversation_summary": built.conversation_summary, **extra_metadata,
            }
            if t.mode == "mastery":
                metadata.update(mastery_mode=True, mastery_path_id=self.session.get("path_id") or "")
                self.teach_gate = None
                self.echo = A.EchoGuard()
            memory = ""
            if hub.memory_of is not None:
                try:
                    memory = hub.memory_of(self.session) or ""
                except Exception as exc:  # noqa: BLE001 - the learner block is an extra
                    log.warning("turn %s: learner block failed (%s)", t.turn_id, type(exc).__name__)
            context = UnifiedContext(
                session_id=t.session_id, user_message=text, conversation_history=built.conversation_history,
                language="zh", memory_context=memory, metadata=metadata,
                runtime=TurnRuntimeContext(turn_id=t.turn_id, wait_for_user_reply=self.wait_for_reply,
                                           drain_user_inputs=self.drain, model_history=built.model_history,
                                           previous_model_turn=built.previous_model_turn))
            self.context = context
            if hub.memory_reader is not None:
                context.extension("memory")["read"] = lambda: hub.memory_reader(self.session)
            pipeline = self.pipeline()
            run = self

            class Bus(StreamBus):
                async def emit(self, event: Any) -> None:
                    await super().emit(event)
                    await run.on_event(event)

            # WP13-7: the learner scope, path binding, lease and mastery flags of the turn (docs/handoff/V13-7.md)
            around = hub.around(t, self.session, context) if hub.around is not None else contextlib.nullcontext()
            try:
                async with around:
                    await pipeline.run(context, Bus())
            except TurnRefused as exc:
                self.release(exc.say)
            finally:
                self.model_turn = context.runtime.model_turn
        finally:
            reset_turn_client(client_token)
            reset_scoped_llm_config(cfg_token)

    async def drive_practice(self, text: str, extra: dict[str, Any]) -> None:
        """v1.4: a set or a follow-up (``agentic/practice.py``), inside the ``around`` hook (learner scope)."""
        from .core.context import TurnRuntimeContext, UnifiedContext
        from .practice import drive_turn

        t, hub = self.turn, self.hub
        context = UnifiedContext(session_id=t.session_id, user_message=text, language="zh",
                                 metadata={"turn_id": t.turn_id, "session_id": t.session_id, "mode": t.mode},
                                 runtime=TurnRuntimeContext(turn_id=t.turn_id))
        around = hub.around(t, self.session, context) if hub.around is not None else contextlib.nullcontext()
        try:
            async with around:
                await drive_turn(self, text, extra)
        except TurnRefused as exc:
            self.release(exc.say)


def is_practice(mode: str, extra: dict[str, Any]) -> bool:
    """Whether a turn runs the question pipeline: any turn of a practice session that reaches a model, or a set /
    follow-up asked for in any agent session."""
    return extra.get("practice") is not None or bool(extra.get("followup")) or mode == "practice"


# ---------------------------------------------------------------- the hub


class TurnHub:
    """Every turn of the process. ``store``: the agent rows of ``sessions.db``; ``resolve``: role → model;
    ``spend``: the ledger (None: nothing recorded, no cap). Hooks (WP13-6 and later): ``guard`` (a paragraph →
    the paragraph to send, e.g. the leak check), ``vet`` (a paragraph → vet marks), ``memory_of`` (the session → the
    ``<learner>`` block), ``memory_reader`` (``read_memory``), ``quiz_grader`` (a card answer → metadata for the
    turn; WP13-6: it may also return ``card`` = ``(message id, card)`` to store and re-send, ``say`` = a fixed
    paragraph, and ``finish`` = end the turn without a model call), ``tool_env`` (WP13-6: ``(turn, session, text)``
    binds the per-turn environment of the project's tools in the turn's task), ``around`` (WP13-7:
    ``(turn, session, context)`` → an async context manager the loop runs inside; it may raise ``TurnRefused``).
    ``limits``: settings overrides per mode (``agentic/limits.py``). v1.4: ``key_guard`` (default on) chains
    ``keyguard.KeyGuard`` after ``guard``."""

    def __init__(self, store: AgentSessionStore, resolve: Resolver, spend: Any = None, *,
                 limits: dict[str, dict[str, Any]] | None = None, concurrency: int = L.GLOBAL_CONCURRENCY,
                 ask_wait_s: float = L.ASK_WAIT_S, keep_s: float = L.EVENTS_KEEP_S, guard: Guard | None = None,
                 vet: Vet | None = None, memory_of: Callable[[dict[str, Any]], str] | None = None,
                 memory_reader: Callable[[dict[str, Any]], str] | None = None,
                 quiz_grader: QuizGrader | None = None,
                 tool_env: Callable[[Turn, dict[str, Any], str], None] | None = None,
                 around: Around | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 vet_wait_s: float = 2.0, watch_s: float = 0.25, key_guard: bool = True) -> None:
        from .keyguard import KeyGuard

        self.store = store
        self.resolve = resolve
        self.spend = spend
        self.limits = limits or {}
        self.concurrency = max(1, int(concurrency))
        self.ask_wait_s = ask_wait_s
        self.keep_s = keep_s
        # v1.4 (§6.3): the guard chain; the hook's guard (the lesson's poll_leak) first, then the pending card answers
        self.guard: Guard | None = KeyGuard(store, guard) if key_guard else guard
        self.vet = vet
        self.memory_of = memory_of
        self.memory_reader = memory_reader
        self.quiz_grader = quiz_grader
        self.tool_env = tool_env
        self.around = around
        self.clock = clock
        self.vet_wait_s = vet_wait_s
        self.watch_s = watch_s
        self.turns: dict[str, Turn] = {}
        self.running: dict[str, str] = {}
        self._slots: asyncio.Semaphore | None = None
        self._stale_closed = False  # on first use, so building the app never touches the disk

    def _close_stale(self) -> None:
        if self._stale_closed:
            return
        self._stale_closed = True
        try:
            stale = self.store.close_stale()
            if stale:
                log.info("closed %d turn(s) left running by an earlier process", stale)
        except Exception as exc:  # noqa: BLE001 - a fresh database has nothing to close
            log.debug("stale turns not checked (%s)", type(exc).__name__)

    def slots(self) -> asyncio.Semaphore:
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.concurrency)
        return self._slots

    def prune(self) -> None:
        now = time.time()
        for tid, t in list(self.turns.items()):
            if t.events.done and t.events.finished_at is not None and now - t.events.finished_at > self.keep_s:
                del self.turns[tid]

    # ---------------------------------------------------------------- requests

    def start(self, session_id: str, body: TurnCreate) -> tuple[str, Turn]:
        """``("started", turn)``, or ``("queued", running turn)`` when the session runs one already (the message was
        read into it). ``TurnError`` 404 / 400 otherwise."""
        self.prune()
        self._close_stale()
        session = self.store.sessions.get(session_id)
        if session is None:
            raise TurnError(404, "no_session")
        quiz = body.quiz.model_dump(mode="json") if body.quiz is not None else None
        practice = body.practice
        form_items: list[dict[str, Any]] | None = None
        form_at: tuple[int, dict[str, Any]] | None = None
        if body.form is not None:  # V13-UX1: the answers to an answer form
            form_at = self.store.find_card(session_id, "asku", "call_id", body.form.call_id or "")
            card = (form_at[1].get("card") or {}) if form_at else {}
            if form_at is None or not card.get("form"):
                raise TurnError(404, "no_card")
            if card.get("answers"):
                raise TurnError(409, "answered")
            form_items = A.form_items(card, [a.model_dump(mode="json") for a in body.form.answers])
        text = (body.text or "").strip() or (str(quiz.get("answer") or "").strip() if quiz else "")
        if form_items is not None and not text:
            text = A.form_message(form_items)
        if practice is not None:
            from .practice import user_text

            text = user_text(practice, text)
        if not text and quiz is None:
            raise TurnError(400, "empty")
        running = self.running.get(session_id)
        if running is not None and running in self.turns and not self.turns[running].events.done:
            turn = self.turns[running]
            if practice is not None or body.followup or session.get("mode") == "practice" or form_at is not None:
                raise TurnError(409, "busy")  # v1.4: one set or follow-up at a time (§4.2); V13-UX1: a form
            msg = self.store.add_user(session_id, text, turn.turn_id)
            if turn.reply_future is not None and not turn.reply_future.done():
                self.reply(session_id, turn.turn_id, AskReply(text=text[:4000]))  # the waiting card's answer
            else:
                turn.inbox.append({"command_id": str(msg["id"]) if msg else uuid.uuid4().hex[:8], "content": text})
            return "queued", turn
        turn_id = "t" + uuid.uuid4().hex[:12]
        if practice is not None:
            msg = self._add_user(session_id, "practice_req", text, {"turn_id": turn_id,
                                                                    "practice": practice.model_dump(mode="json")})
        elif body.followup:
            msg = self._add_user(session_id, "chat", text, {"turn_id": turn_id, "followup": body.followup})
        else:
            msg = self.store.add_user(session_id, text, turn_id)
        if form_at is not None and form_items is not None:
            message_id, stored = form_at
            answered = safe_card({**(stored.get("card") or {}), "answers": A.stored_answers(form_items)})
            if answered is not None:
                self.store.update_message(message_id, extra={**stored, "card": answered})
        title = session.get("title")
        if session.get("mode") and title in DEFAULT_TITLES.values():
            from ..sessions.store import title_from_text

            self.store.sessions.auto_title(session_id, title_from_text(text))
        extra: dict[str, Any] = {}
        if quiz is not None:
            extra["quiz_reply"] = quiz
        if body.stage is not None:
            extra["mastery_session_mode"] = body.stage
        if practice is not None:
            extra["practice"] = practice.model_dump(mode="json")
        if body.followup:
            extra["followup"] = body.followup
        if session.get("mode") == "mastery":  # V13-UX1: a quick reply, a form, or a short 「不会」
            intent = A.intent_of(body.intent, text, form_items)
            if intent is not None:
                extra["mastery_intent"] = intent
            if form_items is not None:
                extra["mastery_form"] = form_items
        return "started", self._launch(session, turn_id, text, msg["id"] if msg else None, extra)

    def _add_user(self, session_id: str, kind: str, text: str, extra: dict[str, Any]) -> dict[str, Any] | None:
        """v1.4: the student's ``practice_req`` (the form's request) or a ``chat`` message asking about a card."""
        import json

        from .session_store import clean_extra

        return self.store.sessions.add_message(session_id, "user", kind, text,
                                               extra_json=json.dumps(clean_extra(extra), ensure_ascii=False,
                                                                     separators=(",", ":")))

    def _launch(self, session: dict[str, Any], turn_id: str, text: str, user_id: int | None,
                extra: dict[str, Any]) -> Turn:
        session_id = session["id"]
        mode = session.get("mode") if session.get("mode") in MODES else "chat"
        self.store.begin_turn(session_id, turn_id, user_id)
        turn = Turn(turn_id=turn_id, session_id=session_id, mode=mode, user_message_id=user_id,
                    limits=L.limits_for(mode, self.limits))
        self.turns[turn_id] = turn
        self.running[session_id] = turn_id
        turn.events.emit("turn", turn_id=turn_id, message_id=user_id, mode=mode)
        turn.task = asyncio.create_task(self._run(turn, session, text, extra))
        log.info("turn %s started (session %s, mode %s)", turn_id, session_id, mode)
        return turn

    def current(self, session_id: str) -> Turn | None:
        """The session's running turn (a page that reloads, or got 202, reads it from here)."""
        tid = self.running.get(session_id)
        turn = self.turns.get(tid) if tid else None
        return turn if turn is not None and not turn.events.done else None

    def _leftovers(self, turn: Turn, reason: str) -> None:
        """Messages sent into ``turn`` after its last read of the inbox. A turn that ended normally is followed by a
        new turn that answers them; otherwise they stay in the thread as plain messages for the next turn."""
        items, turn.inbox[:] = list(turn.inbox), []
        ids = [int(i["command_id"]) for i in items if str(i.get("command_id", "")).isdigit()]
        if not ids:
            return
        session = self.store.sessions.get(turn.session_id)
        follow = reason in ("end", "budget") and session is not None and turn.session_id not in self.running
        turn_id = "t" + uuid.uuid4().hex[:12] if follow else None
        for message_id in ids:
            self.store.update_message(message_id, extra={"turn_id": turn_id} if turn_id else {})
        if follow and session is not None and turn_id is not None:
            text = "\n\n".join(str(i["content"]) for i in items)
            self._launch(session, turn_id, text, ids[0], {})

    def get(self, session_id: str, turn_id: str) -> Turn:
        """A turn whose events can be read; ``TurnError`` 404 (unknown) or 410 (finished too long ago)."""
        self.prune()
        turn = self.turns.get(turn_id)
        if turn is not None and turn.session_id == session_id:
            return turn
        row = self.store.get_turn(turn_id)
        if row is not None and row["session_id"] == session_id:
            raise TurnError(410, "gone")
        raise TurnError(404, "no_turn")

    def reply(self, session_id: str, turn_id: str, body: AskReply) -> None:
        turn = self.get(session_id, turn_id)
        fut = turn.reply_future
        if fut is None or fut.done() or turn.events.done:
            raise TurnError(409, "not_waiting")
        if body.call_id and turn.pending_ask and body.call_id != turn.pending_ask:
            raise TurnError(409, "other_card")
        answers = [{"questionId": a.question_id, "text": a.text} for a in body.answers]
        text = (body.text or "").strip()
        if turn.ask_message_id is not None:
            extra = self.store.message_extra(turn.ask_message_id) or {}
            card = dict(extra.get("card") or {})
            if card.get("kind") == "ask":
                stored = [{"question_id": a.question_id, "text": a.text} for a in body.answers]
                if not stored and text and card.get("questions"):
                    stored = [{"question_id": card["questions"][0]["id"], "text": text[:2000]}]
                card["answers"] = stored
                fixed = safe_card(card)
                if fixed is not None:
                    self.store.update_message(turn.ask_message_id, extra={**extra, "card": fixed})
        fut.set_result({"text": text, "answers": answers})

    def cancel(self, session_id: str, turn_id: str) -> None:
        turn = self.get(session_id, turn_id)
        if turn.events.done:
            return
        turn.cancelled = True
        if turn.inner is not None and not turn.inner.done():
            turn.inner.cancel()
        elif turn.task is not None and not turn.task.done() and turn.inner is None:
            turn.task.cancel()

    # ---------------------------------------------------------------- the task

    async def _run(self, turn: Turn, session: dict[str, Any], text: str, extra: dict[str, Any]) -> None:
        from .practice import bind_host

        run = _TurnRun(self, turn, session)
        reason = "end"
        bind_host(run)  # v1.4: the chat tool practice_questions streams its cards into this turn
        if self.tool_env is not None:  # WP13-6: bound in this task, so the loop, the guard and the vet hook see it
            try:
                self.tool_env(turn, session, text)
            except Exception as exc:  # noqa: BLE001 - the tools then refuse politely
                log.warning("turn %s: tool environment not bound (%s)", turn.turn_id, type(exc).__name__)
        try:
            reason = await self._prepare_and_drive(run, text, extra)
        except asyncio.CancelledError:
            reason = "cut"
        except Exception as exc:  # noqa: BLE001 - the turn ends with a reason code, the process goes on
            turn.error = _error_code(exc)
            log.warning("turn %s failed (%s: %s)", turn.turn_id, type(exc).__name__, turn.error)
            reason = "error"
        finally:
            await self._finish(run, reason)

    async def _prepare_and_drive(self, run: _TurnRun, text: str, extra: dict[str, Any]) -> str:
        turn = run.turn
        if self.quiz_grader is not None and "quiz_reply" in extra:
            # WP13-6: a check answer is graded by code before any model is needed (§8.1: 0 calls)
            more = await self.quiz_grader(run.session, extra["quiz_reply"])
            if isinstance(more, dict):
                more = dict(more)
                card, say, finish = more.pop("card", None), more.pop("say", None), more.pop("finish", False)
                if isinstance(card, tuple) and len(card) == 2:
                    run.replace_card(card[0], card[1])
                if isinstance(say, str) and say:
                    run.release(say)
                if finish:
                    return "end"
                extra = {**extra, **more}
        if extra.get("practice") is not None:
            # v1.4 (§1.3): 「做这道题」 on generated questions: their stored cards, no model, no cap, no answerer
            from .practice import serve_stored

            if serve_stored(run, extra["practice"]) is not None:
                return "end"
        if turn.mode == "practice" and "quiz_reply" in extra and not extra.get("followup"):
            # v1.4: an answer the grader did not take (a question about the card): a follow-up about it
            extra = {**extra, "followup": str((extra["quiz_reply"] or {}).get("question_id") or "")}
        target = self.resolve("answerer")
        if target is None:
            return "no_model"
        run.target = target
        if self.spend is not None:
            unit = "cny" if target.price is not None else "wtok"
            try:
                try:  # V13-FIX2: the no-price cap is sized by the answerer's model (library/spend.agent_wtok_cap)
                    cap = self.spend.agent_cap(unit, target.model)
                except TypeError:  # a spend without the model argument
                    cap = self.spend.agent_cap(unit)
                over = self.spend.agent_total(unit) >= cap.amount
            except Exception as exc:  # noqa: BLE001 - an unreadable ledger does not block tutoring
                log.warning("turn %s: tutoring cap not read (%s)", turn.turn_id, type(exc).__name__)
                over = False
            if over:
                run.release(CAP_TEXT)
                return "cap"
        async with self.slots():
            turn.started = self.clock()
            if turn.cancelled:
                return "cut"
            turn.inner = asyncio.create_task(run.drive(text, extra))
            while True:
                done, _ = await asyncio.wait({turn.inner}, timeout=self.watch_s)
                if done:
                    break
                limit = turn.limits.seconds + turn.limits.grace_s  # read each time: a tool may extend it (v1.4)
                if run.elapsed() > limit and not turn.inner.done():
                    turn.timed_out = True
                    turn.budget_hit = True
                    turn.inner.cancel()
            try:
                turn.inner.result()
            except asyncio.CancelledError:
                return "budget" if turn.timed_out and not turn.cancelled else "cut"
        if turn.ask_timed_out:
            return "timeout"
        if turn.error is not None:  # v1.4: a practice set that came to nothing (its reason code)
            return "error"
        return "budget" if turn.budget_hit else "end"

    async def _finish(self, run: _TurnRun, reason: str) -> None:
        turn = run.turn
        try:
            rest = run.gate.flush()
            if rest is not None:
                run.release(rest)
            if run.vet_tasks:
                _, pending = await asyncio.wait(run.vet_tasks, timeout=self.vet_wait_s)
                for task in pending:
                    task.cancel()
            try:
                run.prose_card(reason)
            except Exception as exc:  # noqa: BLE001 - the reply is stored either way
                log.warning("turn %s: prose questions not posted (%s)", turn.turn_id, type(exc).__name__)
            text = "\n\n".join(run.paras)
            if run.reply_id is not None:
                if run.paras or run.tools:
                    extra: dict[str, Any] = {"turn_id": turn.turn_id}
                    if run.tools:
                        extra["tools"] = run.tools
                    if run.marks:
                        extra["marks"] = run.marks
                    if reason in ("cut", "budget") and (turn.cancelled or turn.timed_out):
                        extra["cut"] = True
                    run.store.update_message(run.reply_id, text=text, extra=extra)
                else:
                    run.store.delete_message(run.reply_id)
                    run.reply_id = None
            usage = {"calls": turn.calls, **turn.usage, "cost": turn.cost, "rounds": run.round,
                     "limits": turn.limits.as_dict(), "reason": reason,
                     "model": run.target.label if run.target else None}
            if run.teach_gate is not None and run.teach_gate.refused:
                usage["refused"] = dict(run.teach_gate.refused)
            if run.echo.nudged or run.echo.passed:  # V13-UX2: counts only
                usage["echo"] = {"nudged": run.echo.nudged, "passed": run.echo.passed}
            try:
                from .services.prompt import get_prompt_manager

                pack = {"mastery": "mastery_loop", "practice": "question_pipeline"}.get(turn.mode, "agentic_chat")
                digest = get_prompt_manager().digest(pack)
                if digest:
                    usage["prompt"] = {"file": digest[0], "sha16": digest[1]}
            except Exception:  # noqa: BLE001 - the digest is a record, not a requirement
                pass
            run.store.finish_turn(turn.turn_id, reason, model_turn=run.model_turn, usage=usage)
        except Exception as exc:  # noqa: BLE001 - the page still gets its done event
            log.warning("turn %s: not stored (%s)", turn.turn_id, type(exc).__name__)
            if reason not in ("error",):
                turn.error = turn.error or "internal"
                reason = "error"
        finally:
            if run.reply_id is not None:
                run.emit("result", message_id=run.reply_id)
            if reason == "error":
                run.emit("error", code=turn.error or "internal")
            run.emit("done", reason=reason)
            if self.running.get(turn.session_id) == turn.turn_id:
                del self.running[turn.session_id]
            try:
                self._leftovers(turn, reason)
            except Exception as exc:  # noqa: BLE001 - the messages are stored either way
                log.warning("turn %s: follow-up not started (%s)", turn.turn_id, type(exc).__name__)
            log.info("turn %s done (%s; %d model calls, %d rounds)", turn.turn_id, reason, turn.calls, run.round)

    async def aclose(self) -> None:
        """Stop every running turn (shutdown)."""
        for turn in list(self.turns.values()):
            if not turn.events.done:
                turn.cancelled = True
                for task in (turn.inner, turn.task):
                    if task is not None and not task.done():
                        task.cancel()


__all__ = ["CAP_TEXT", "MODES", "ModelTarget", "Turn", "TurnError", "TurnHub", "TurnRefused", "hub_resolver",
           "is_practice"]
