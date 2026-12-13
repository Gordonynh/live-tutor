# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/math_animator/retry_manager.py (CodeRetryManager), structure only: a bounded repair loop fed
# with the checker's errors, failures that must not be retried told apart first, the repair budget given by code.
# The checker is the boardscript compiler, kernel, vet layer and teaching.py instead of a renderer.
"""Bounded repair of one stanza (docs/PREP-HARNESS.md §3 D, §6).

    first draft ─▶ check ─▶ repair ≤ 2 (this stanza only) ─▶ [only poll errors: drop the polls]
                                   └─ still failing ─▶ one fresh draft (no bad draft shown), checked once, if the budget
                                                       has room ─▶ still failing: stop the lesson here (prep_tail)

The check, the repairs and the poll drop are ``stream._Run.unit`` (shared with the legacy writer); this class decides
what happens around it. Not retried in place: a provider error (the provider layer already retried the transient
ones), a truncated answer and a timeout; the last two get the fresh draft, a provider error stops the lesson.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from ...providers.base import ProviderError
from .budget import BudgetSpent, Meter

log = logging.getLogger("tutor.prep")

FRESH_FIXES = 0  # a fresh draft is checked once (leniently, as a last attempt), never repaired


class UnitFailed(Exception):
    """The stanza could not be written; ``why`` is check | budget:<what> | provider:<code> | timeout."""

    def __init__(self, why: str, diagnostics: list[str] | None = None) -> None:
        super().__init__(why)
        self.why = why
        self.diagnostics = diagnostics or []


def _redo(exc: BaseException) -> str | None:
    """A failure that a fresh draft may get past (truncated, timeout), as its reason; None for the others."""
    if isinstance(exc, ProviderError) and exc.code == "truncated":
        return "truncated"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or (isinstance(exc, ProviderError) and exc.code == "timeout"):
        return "timeout"
    return None


class UnitRetryManager:
    def __init__(self, meter: Meter) -> None:
        self.meter = meter

    async def run(self, sid: str, draft: Callable[[bool], Awaitable[str]],
                  check: Callable[[str, int], Awaitable[tuple[bool, list[str]]]]) -> list[str]:
        """``draft(fresh)`` asks the model for the stanza; ``check(text, fixes)`` checks it with up to ``fixes`` repair
        rounds and pushes it when it passes (``(passed, last diagnostics)``). Returns the diagnostics of the passing
        check; raises ``UnitFailed`` (and ``ProviderError`` other than truncated / timeout, unchanged)."""
        diags: list[str] = []
        why = "check"
        for fresh in (False, True):
            if fresh and not self.meter.affords(1 + FRESH_FIXES):
                why = f"budget:{self.meter.over() or 'calls'}" if why == "check" else why
                break
            try:
                text = await draft(fresh)
                ok, diags = await check(text, FRESH_FIXES if fresh else -1)
            except BudgetSpent as e:
                raise UnitFailed(f"budget:{e.what}", diags) from e
            except (ProviderError, asyncio.TimeoutError, TimeoutError) as e:
                redo = _redo(e)
                if redo is None:
                    raise
                log.info("stanza %s: %s, %s", sid, redo, "giving up" if fresh else "asking a fresh draft")
                why = redo
                continue
            if ok:
                return diags
            why = "check"
        raise UnitFailed(why, diags)


__all__ = ["FRESH_FIXES", "UnitFailed", "UnitRetryManager"]
