# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/memory/consolidator/runs.py (at most one active run per key, RunBusyError, cancellable
# asyncio task, terminal runs kept for the page, oldest evicted). Changed: one key per learner, runs are rows of
# learner.db (newest 50 kept), no event ring, a restart closes unfinished runs instead of replaying them.
"""Consolidation runs (docs/V10-ARCH.md §6.2, §7.2; WP10-C).

``RunRegistry``: at most one active run per learner (``start`` raises ``RunBusy``), cancellable; the run's coroutine
owns its row. DB helpers on the ``runs`` table: ``insert`` (prunes to the newest ``KEEP`` per learner), ``finish``,
``get``, ``list_runs``, ``last_started``, ``close_unfinished`` (a restart does not resume: the cursor did not move, so
the next run reads the same evidence again).
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Any, Awaitable, Callable

from contracts.learner import ConsolidateRun
from contracts.library import Cost

from .ids import new_run_id

log = logging.getLogger("tutor.learner")

KEEP = 50


class RunBusy(Exception):
    """The learner already has a run in progress."""


def _cost(raw: str | None) -> Cost | None:
    try:
        return Cost.model_validate(json.loads(raw)) if raw else None
    except ValueError:
        return None


def to_run(r: Any) -> ConsolidateRun:
    return ConsolidateRun(id=r["id"], status=r["status"], started_at=r["started_at"], finished_at=r["finished_at"],
                          seq_from=r["seq_from"], seq_to=r["seq_to"], ops=json.loads(r["ops_json"] or "[]"),
                          cost=_cost(r["cost_json"]), reason=r["reason"])


def insert(conn: sqlite3.Connection, lid: str, *, now: float, seq_from: int | None, status: str = "running") -> str:
    rid = new_run_id()
    conn.execute("INSERT INTO runs (id, learner_id, started_at, status, seq_from, ops_json) VALUES (?, ?, ?, ?, ?, "
                 "'[]')", (rid, lid, now, status, seq_from))
    conn.execute("DELETE FROM runs WHERE learner_id = ? AND id NOT IN (SELECT id FROM runs WHERE learner_id = ? "
                 "ORDER BY started_at DESC, id DESC LIMIT ?)", (lid, lid, KEEP))
    return rid


def finish(conn: sqlite3.Connection, rid: str, *, status: str, now: float, seq_to: int | None = None,
           ops: list[Any] | None = None, cost: Cost | None = None, reason: str | None = None) -> None:
    conn.execute("UPDATE runs SET status = ?, finished_at = ?, seq_to = ?, ops_json = ?, cost_json = ?, reason = ? "
                 "WHERE id = ?",
                 (status, now, seq_to, json.dumps([o.model_dump() if hasattr(o, "model_dump") else o
                                                   for o in (ops or [])], ensure_ascii=False),
                  cost.model_dump_json() if cost is not None else None, reason, rid))


def get(conn: sqlite3.Connection, lid: str, rid: str) -> ConsolidateRun | None:
    r = conn.execute("SELECT * FROM runs WHERE id = ? AND learner_id = ?", (rid, lid)).fetchone()
    return to_run(r) if r is not None else None


def list_runs(conn: sqlite3.Connection, lid: str, limit: int = KEEP) -> list[ConsolidateRun]:
    return [to_run(r) for r in conn.execute("SELECT * FROM runs WHERE learner_id = ? ORDER BY started_at DESC, id DESC "
                                            "LIMIT ?", (lid, limit))]


def last_started(conn: sqlite3.Connection, lid: str) -> float | None:
    r = conn.execute("SELECT MAX(started_at) FROM runs WHERE learner_id = ?", (lid,)).fetchone()
    return r[0] if r is not None else None


def close_unfinished(conn: sqlite3.Connection, now: float) -> int:
    cur = conn.execute("UPDATE runs SET status = 'cancelled', finished_at = ?, reason = 'restart' WHERE status IN "
                       "('queued', 'running')", (now,))
    return cur.rowcount


class RunRegistry:
    """One asyncio task per learner at most."""

    def __init__(self) -> None:
        self._active: dict[str, tuple[str, asyncio.Task[Any]]] = {}

    def active(self, lid: str) -> str | None:
        cur = self._active.get(lid)
        if cur is not None and cur[1].done():
            self._active.pop(lid, None)
            return None
        return cur[0] if cur is not None else None

    def start(self, lid: str, rid: str, coro_factory: Callable[[], Awaitable[Any]]) -> asyncio.Task[Any]:
        """Start ``coro_factory()`` as the learner's run ``rid`` (call ``active`` first: ``RunBusy`` otherwise)."""
        if self.active(lid) is not None:
            raise RunBusy(lid)
        task = asyncio.get_running_loop().create_task(coro_factory())
        self._active[lid] = (rid, task)
        task.add_done_callback(lambda t, lid=lid, rid=rid: self._done(lid, rid, t))
        return task

    def _done(self, lid: str, rid: str, task: asyncio.Task[Any]) -> None:
        cur = self._active.get(lid)
        if cur is not None and cur[0] == rid:
            self._active.pop(lid, None)
        if not task.cancelled() and task.exception() is not None:
            log.warning("learner %s: consolidation run ended with %s", lid, type(task.exception()).__name__)

    def cancel(self, lid: str, rid: str) -> bool:
        cur = self._active.get(lid)
        if cur is None or cur[0] != rid or cur[1].done():
            return False
        cur[1].cancel()
        return True

    def task(self, lid: str) -> asyncio.Task[Any] | None:
        cur = self._active.get(lid)
        return cur[1] if cur is not None else None

    async def close(self) -> None:
        tasks = [t for _, t in self._active.values() if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._active.clear()


__all__ = ["KEEP", "RunBusy", "RunRegistry", "close_unfinished", "finish", "get", "insert", "last_started",
           "list_runs", "to_run"]
