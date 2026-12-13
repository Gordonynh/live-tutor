# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/capabilities/solve/session.py (SolveSession) and capabilities/solve/tools.py (solve_plan /
# solve_finish_step / solve_replan), structure only: a committed plan, a completion gate per step, a replan budget
# given by code. Here code, not the model, advances the state; no tool calls (docs/PREP-HARNESS.md §2.3, §5).
"""The plan of one harness prep (docs/PREP-HARNESS.md §2.3): the scheme is the committed plan, each stanza is a step
whose completion gate is the deterministic check (compile, kernel, vet, P1–P4, ``[讲法]``), and the state of every step
goes into ``meta.json`` (``harness.units``). Phase 1 makes no replans (a failing scheme is the pipeline's
``scheme_dropped``, as today), so ``max_replans`` is 0."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from contracts import LessonScheme

Status = Literal["pending", "done", "failed", "skipped"]


@dataclass
class UnitState:
    id: str
    status: Status = "pending"
    calls: int = 0  # requests for this stanza (first draft, repairs, fresh draft)
    repairs: int = 0
    fresh: bool = False  # a fresh draft was asked after the repairs ran out
    cached: bool = False  # phase 3: reused from the step cache (no model call)
    stop: str | None = None  # why the lesson stopped here: check | budget:<what> | provider:<code> | timeout


@dataclass
class PrepSession:
    units: list[UnitState] = field(default_factory=list)
    max_replans: int = 0
    replans: int = 0

    @classmethod
    def plan(cls, scheme: LessonScheme) -> "PrepSession":
        return cls([UnitState(p.id) for p in scheme.parts])

    def unit(self, sid: str) -> UnitState:
        found = next((u for u in self.units if u.id == sid), None)
        if found is None:
            found = UnitState(sid)
            self.units.append(found)
        return found

    def asked(self, sid: str, *, repair: bool = False, fresh: bool = False) -> None:
        u = self.unit(sid)
        u.calls += 1
        u.repairs += int(repair)
        u.fresh = u.fresh or fresh

    def done(self, sid: str) -> None:
        self.unit(sid).status = "done"

    def failed(self, sid: str, why: str) -> None:
        u = self.unit(sid)
        u.status, u.stop = "failed", why
        for later in self.units[self.units.index(u) + 1:]:
            later.status = "skipped"

    def summary(self) -> list[dict[str, Any]]:
        return [asdict(u) for u in self.units]


__all__ = ["PrepSession", "UnitState"]
