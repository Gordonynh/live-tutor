"""Optional model consolidation of a learner's memory (docs/V10-ARCH.md §6; WP10-C). Written for live-tutor; the idea
of an incremental "new since last time" pass follows DeepTutor's consolidator, the code does not.

One run = one model call (one more only when the first batch is rejected):

1. the digest of the evidence after the learner's cursor (``digest.build``: ``seq > cursor``, the citation pool, the
   topic stats, the user / model / rule entries and the profile), sized so one request stays within
   ``REQUEST_TOKENS`` (system + user message, with room for the retry turn);
2. ``memory@v1`` to the ``task`` role (request name ``memory``), at most ``MAX_OUTPUT`` tokens;
3. ``ops.parse`` + ``ops.apply`` in one transaction with the cursor move and the run row: any rule broken rejects the
   whole batch with nothing written; the reason goes back to the model once; a second rejection (or any failure)
   records the run as ``failed`` with its reason code and the cursor where it was;
4. the cost (``task`` model price, else weighted tokens; estimated from the text when the provider gives no usage, 0 on
   a cache hit) goes to the ``memory`` scope of ``library.spend``, ref = learner id.

The model's reply is data: it is only ever parsed as JSON, and its texts are cleaned (``guards.clean``) before they
are stored. Logs carry ids, counts and reason codes only.

When (§6.2): ``check(lid, auto=…)`` gives the reason a run may not start: ``paused``, ``no_model``, ``running``,
``lesson_open`` (a lesson connection of the learner is live, or ended less than ``IDLE_S`` ago for an automatic run),
``no_new_evidence``, ``budget`` (today's ``memory`` spend of the learner reached its cap: ``LearnerSettings.daily_cap``
in the current unit, else ``spend.DEFAULT_MEMORY_CAP``); automatic runs also need ``auto_consolidate`` (None = on when a
model is configured: ``auto_off``), ≥ ``AUTO_MIN_NEW`` new check / ask / self rows (``too_few``) and ``AUTO_GAP_S``
since the last run started (``too_soon``). The evidence hook marks a learner dirty; ``tick`` (every ``TICK_S`` from the
router's lifespan) starts the runs that may start and keeps the learners whose reason is only a matter of time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable

from contracts.learner import ConsolidateEstimate, ConsolidateRun, LearnerSettings
from contracts.library import Cost

from ..library.spend import DEFAULT_MEMORY_CAP, cost_of
from ..modelport import ModelNotConfigured, ModelRequest, Msg
from . import digest as digest_mod
from . import runs as runs_mod
from .ops import OpError, apply, parse

log = logging.getLogger("tutor.learner")

PROMPT = "memory"
MARKER = "这一步只整理学习记忆"  # the fixed phrase of memory@v1 that scripted mock models key on
MAX_OUTPUT = 800
RETRY_RESERVE = 1100  # tokens kept free in the first request for the retry turn (the reply echoed + the reason)
AUTO_MIN_NEW = 8
AUTO_GAP_S = 20 * 3600.0
IDLE_S = 60.0
TICK_S = 60.0
TIMEOUT_S = 120.0
CURSOR_KEY = "memory_cursor:"
KEEP_DIRTY = frozenset({"lesson_open", "too_soon", "budget", "running"})


def request_role() -> str:
    """``memory`` once ``ModelRequest.role`` accepts it, else ``analyze`` (the same ``task`` provider role)."""
    try:
        ModelRequest(role="memory", system="", messages=[])  # type: ignore[arg-type]
        return "memory"
    except ValueError:
        return "analyze"


def _system() -> tuple[str, str]:
    from ..prep.prompts import prompt

    p = prompt(PROMPT)
    return p.render(), p.id


def _trim(text: str, budget: int) -> str:
    while text and digest_mod.tokens(text) > budget:
        text = text[:int(len(text) * 0.9)]
    return text


class Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


MESSAGES = {
    "paused": "正在暂停记录，不整理",
    "no_model": "需要在设置里配一个模型",
    "running": "已经有一次整理在进行",
    "lesson_open": "正在上课，下课后再整理",
    "no_new_evidence": "上次整理以来没有新的学习记录",
    "budget": "今天的整理花费已到上限",
    "auto_off": "没有开自动整理",
    "too_few": "新的学习记录还不够多",
    "too_soon": "距上次整理不到 20 小时",
    "no_learner": "没有这个学习者",
}


def sink_lessons(sink: Any, resolve: Callable[[str | None], str]) -> Callable[[str], tuple[bool, float | None]]:
    """``lid → (a lesson connection is live, when the newest one ended)`` from the evidence sink's connection table
    (WP10-A ``EvidenceSink``); ``(False, None)`` without a sink."""

    def state(lid: str) -> tuple[bool, float | None]:
        if sink is None:
            return False, None
        try:
            with sink._cv:  # noqa: SLF001 - the sink keeps its connections under this lock
                conns = list(sink._conns.values())  # noqa: SLF001
                ended = list(sink._ended.items())  # noqa: SLF001
        except Exception:  # noqa: BLE001
            return False, None
        live = any(not c.closed and resolve(c.learner) == lid for c in conns)
        last = max((at for (learner, _chat, _lesson), (_key, at) in ended if resolve(learner or None) == lid),
                   default=None)
        return live, last

    return state


class Consolidator:
    """``db``: ``LearnerDB``. ``model``: returns the ``ModelPort`` when a model can serve the ``task`` role, else None.
    ``spend``: ``library.spend.Spend`` (None: nothing is booked and the cap is never reached). ``price``: the price of
    the ``task`` model (None: weighted tokens). ``lessons``: ``lid → (live, last ended)``. ``question_info``: labels
    and paper titles for the digest."""

    def __init__(self, db: Any, *, model: Callable[[], Any], spend: Any = None,
                 price: Callable[[], Any] = lambda: None,
                 lessons: Callable[[str], tuple[bool, float | None]] = lambda lid: (False, None),
                 question_info: Any = None, clock: Callable[[], float] = time.time,
                 registry: runs_mod.RunRegistry | None = None) -> None:
        self.db = db
        self.model = model
        self.spend = spend
        self.price = price
        self.lessons = lessons
        self.question_info = question_info
        self.clock = clock
        self.registry = registry or runs_mod.RunRegistry()
        self.role = request_role()
        self.dirty: set[str] = set()

    # ---------------------------------------------------------------- state

    def cursor(self, lid: str) -> int:
        raw = self.db.meta_get(CURSOR_KEY + lid)
        try:
            return int(raw) if raw is not None else 0
        except ValueError:
            return 0

    def settings(self, lid: str) -> LearnerSettings | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT settings_json FROM learners WHERE id = ?", (lid,)).fetchone()
        return None if r is None else LearnerSettings.model_validate(json.loads(r[0] or "{}"))

    def unit(self) -> str:
        return "cny" if self.price() is not None else "wtok"

    def cap(self, lid: str, settings: LearnerSettings | None = None) -> Cost:
        unit = self.unit()
        s = settings or self.settings(lid)
        if s is not None and s.daily_cap is not None and s.daily_cap.unit == unit:
            return s.daily_cap
        return Cost(amount=DEFAULT_MEMORY_CAP[unit], unit=unit)  # type: ignore[arg-type]

    def spent_today(self, lid: str) -> float:
        if self.spend is None:
            return 0.0
        return self.spend.scope_total("memory", self.unit(), ref=lid, now=self.clock())

    def check(self, lid: str, *, auto: bool = False) -> str | None:
        """The reason a run may not start now, or None."""
        s = self.settings(lid)
        if s is None:
            return "no_learner"
        if s.paused:
            return "paused"
        if self.model() is None:
            return "no_model"
        if self.registry.active(lid) is not None:
            return "running"
        live, ended = self.lessons(lid)
        if live or (auto and ended is not None and self.clock() - ended < IDLE_S):
            return "lesson_open"
        if auto and s.auto_consolidate is False:
            return "auto_off"
        with self.db.connect() as conn:
            total, graded = digest_mod.count_new(conn, lid, self.cursor(lid))
            last = runs_mod.last_started(conn, lid) if auto else None
        if total == 0:
            return "no_new_evidence"
        if auto and graded < AUTO_MIN_NEW:
            return "too_few"
        if auto and last is not None and self.clock() - last < AUTO_GAP_S:
            return "too_soon"
        if self.spent_today(lid) >= self.cap(lid, s).amount:
            return "budget"
        return None

    # ---------------------------------------------------------------- request

    def _digest(self, lid: str, system: str) -> digest_mod.Digest:
        room = digest_mod.REQUEST_TOKENS - digest_mod.tokens(system) - RETRY_RESERVE
        with self.db.connect() as conn:
            d = digest_mod.build(conn, lid, self.cursor(lid), now=self.clock(), question_info=self.question_info)
            extra = digest_mod.tokens(d.user_message) - room
            if extra > 0:
                budget = max(200, digest_mod.tokens(d.text) - extra)
                d = digest_mod.build(conn, lid, self.cursor(lid), now=self.clock(), question_info=self.question_info,
                                     budget=budget)
        return d

    def _request(self, system: str, pid: str, messages: list[Msg]) -> ModelRequest:
        return ModelRequest(role=self.role, system=system, messages=messages, max_tokens=MAX_OUTPUT,  # type: ignore[arg-type]
                            prompt=pid, step="memory", timeout_s=TIMEOUT_S)

    def estimate(self, lid: str) -> ConsolidateEstimate:
        reason = self.check(lid)
        if reason == "no_learner":
            raise Refused(reason)
        with self.db.connect() as conn:
            total, _ = digest_mod.count_new(conn, lid, self.cursor(lid))
        cost = None
        if self.model() is not None and total:
            system, _ = _system()
            d = self._digest(lid, system)
            usage = {"input_tokens": digest_mod.tokens(system) + digest_mod.tokens(d.user_message),
                     "output_tokens": MAX_OUTPUT}
            cost = cost_of(usage, self.price())
        return ConsolidateEstimate(new_evidence=total, cost=cost, allowed=reason is None, reason=reason)

    async def _call(self, port: Any, req: ModelRequest) -> tuple[str, Cost]:
        from ..modelport.provider import USAGE

        totals: dict[str, int] = {}
        token = USAGE.set(totals)
        try:
            text = await port.complete(req)
        finally:
            USAGE.reset(token)
        if totals.get("answer_cache_hits") and not totals.get("calls"):
            usage: dict[str, int] = {}
        elif totals.get("calls"):
            usage = totals
        else:  # a port that reports nothing (tests, replay): estimate from the text
            usage = {"input_tokens": digest_mod.tokens(req.system) + sum(digest_mod.tokens(m.content)
                                                                         for m in req.messages),
                     "output_tokens": digest_mod.tokens(text)}
        return text, cost_of(usage, self.price())

    # ---------------------------------------------------------------- runs

    def start(self, lid: str, *, auto: bool = False) -> ConsolidateRun:
        """Check, record the run and start it on the running loop; ``Refused`` with the reason otherwise."""
        reason = self.check(lid, auto=auto)
        if reason is not None:
            raise Refused(reason)
        now = self.clock()
        cursor = self.cursor(lid)
        with self.db.connect() as conn:
            rid = runs_mod.insert(conn, lid, now=now, seq_from=cursor)
        self.registry.start(lid, rid, lambda: self._run(lid, rid))
        log.info("learner %s: consolidation %s started (%s)", lid, rid, "auto" if auto else "manual")
        return ConsolidateRun(id=rid, status="running", started_at=now, seq_from=cursor)

    async def run(self, lid: str, *, auto: bool = False) -> ConsolidateRun:
        """``start`` and wait for the end (tests, the command line)."""
        first = self.start(lid, auto=auto)
        task = self.registry.task(lid)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        return self.get(lid, first.id) or first

    def get(self, lid: str, rid: str) -> ConsolidateRun | None:
        with self.db.connect() as conn:
            return runs_mod.get(conn, lid, rid)

    def cancel(self, lid: str, rid: str) -> ConsolidateRun | None:
        if not self.registry.cancel(lid, rid):
            return self.get(lid, rid)
        with self.db.connect() as conn:
            cur = runs_mod.get(conn, lid, rid)
            if cur is not None and cur.status in ("queued", "running"):
                runs_mod.finish(conn, rid, status="cancelled", now=self.clock(), reason="cancelled")
        return self.get(lid, rid)

    def _fail(self, lid: str, rid: str, reason: str, cost: Cost | None, seq_to: int | None = None) -> None:
        with self.db.connect() as conn:
            cur = runs_mod.get(conn, lid, rid)
            if cur is not None and cur.status in ("queued", "running"):
                runs_mod.finish(conn, rid, status="failed", now=self.clock(), seq_to=seq_to, cost=cost, reason=reason)
        log.info("learner %s: consolidation %s failed (%s)", lid, rid, reason)

    def _book(self, lid: str, cost: Cost) -> None:
        if self.spend is not None and cost.amount > 0:
            try:
                self.spend.add("memory", lid, cost, self.clock())
            except Exception as e:  # noqa: BLE001 - a lost ledger row must not lose the run
                log.warning("learner %s: memory spend not booked (%s)", lid, type(e).__name__)

    async def _run(self, lid: str, rid: str) -> None:
        total: Cost | None = None
        d: digest_mod.Digest | None = None
        try:
            port = self.model()
            if port is None:
                raise ModelNotConfigured("no task model")
            system, pid = _system()
            d = await asyncio.to_thread(self._digest, lid, system)
            if d.rows == 0:
                self._fail(lid, rid, "no_new_evidence", None)
                return
            messages = [Msg(role="user", content=d.user_message)]
            last: OpError | None = None
            for attempt in (1, 2):
                text, cost = await self._call(port, self._request(system, pid, messages))
                total = cost if total is None else Cost(amount=total.amount + cost.amount, unit=cost.unit)
                await asyncio.to_thread(self._book, lid, cost)
                try:
                    ops = parse(text)
                    await asyncio.to_thread(self._apply, lid, rid, ops, d, total)
                    return
                except OpError as e:
                    last = e
                    log.info("learner %s: consolidation %s batch rejected (%s, attempt %d)", lid, rid, e.reason,
                             attempt)
                    messages = messages[:1] + [
                        Msg(role="assistant", content=_trim(text, MAX_OUTPUT)),
                        Msg(role="user", content=f"这批操作没有通过检查，整批作废：{e.message}。按规则重写整批，"
                                                 f"只输出 JSON；没有把握就输出 {{\"ops\": []}}。")]
            self._fail(lid, rid, f"rejected:{last.reason}" if last else "rejected", total)
        except asyncio.CancelledError:
            with self.db.connect() as conn:
                cur = runs_mod.get(conn, lid, rid)
                if cur is not None and cur.status in ("queued", "running"):
                    runs_mod.finish(conn, rid, status="cancelled", now=self.clock(), cost=total, reason="cancelled")
            raise
        except ModelNotConfigured:
            self._fail(lid, rid, "no_model", total)
        except Exception as e:  # noqa: BLE001 - a provider error, a timeout: the run fails, nothing changes
            self._fail(lid, rid, getattr(e, "code", None) or type(e).__name__, total)

    def _apply(self, lid: str, rid: str, ops: list[Any], d: digest_mod.Digest, cost: Cost | None) -> None:
        now = self.clock()
        with self.db.connect() as conn:
            done = apply(conn, lid, ops, d.pool, run_id=rid, now=now)
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                         "excluded.value", (CURSOR_KEY + lid, str(d.seq_to)))
            runs_mod.finish(conn, rid, status="done", now=now, seq_to=d.seq_to, ops=ops, cost=cost)
        log.info("learner %s: consolidation %s done (%d rows, +%d ~%d -%d)", lid, rid, d.rows, len(done.added),
                 len(done.edited), len(done.deleted))

    # ---------------------------------------------------------------- automatic

    def on_change(self, change: Any) -> None:
        """The evidence hook (``LearnerService.on_change``): written evidence makes the learner a candidate."""
        if getattr(change, "reason", None) == "write" and getattr(change, "added", ()):
            self.dirty.add(change.learner_id)

    async def tick(self) -> list[str]:
        """Start the automatic runs that may start; returns their run ids."""
        started = []
        for lid in list(self.dirty):
            try:
                reason = await asyncio.to_thread(self.check, lid, auto=True)
                if reason is None:
                    started.append(self.start(lid, auto=True).id)
                    self.dirty.discard(lid)
                elif reason not in KEEP_DIRTY:
                    self.dirty.discard(lid)
            except Refused as e:
                if e.reason not in KEEP_DIRTY:
                    self.dirty.discard(lid)
            except Exception as e:  # noqa: BLE001
                log.warning("learner %s: auto consolidation check failed (%s)", lid, type(e).__name__)
                self.dirty.discard(lid)
        return started

    async def loop(self, every: float = TICK_S) -> None:
        while True:
            await asyncio.sleep(every)
            await self.tick()


__all__ = ["AUTO_GAP_S", "AUTO_MIN_NEW", "Consolidator", "IDLE_S", "MARKER", "MESSAGES", "Refused", "request_role",
           "sink_lessons"]
