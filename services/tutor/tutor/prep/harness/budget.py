"""The per-prep budget of the harness (docs/PREP-HARNESS.md §6): model calls, output tokens, input tokens (cache reads
count 0.1) and wall-clock time, plus the timeout of each kind of call. Code gives the budget, never the model.

    meter = Meter(PrepBudget.from_env())
    model = BudgetedModel(model, meter)     # every call of the prep (fig, scheme, dual, stanza, qa) goes through it
    meter.check()                           # BudgetSpent once a limit is reached: no new request is sent

Tokens come from the prep's accounting rows (``modelport.provider.CALLS``, one per ``ProviderModel`` call); a model
that writes no rows (the replay model, test doubles) is charged characters / 1.5 per call. The idea of charging
per step is DeepSeek Harness's ``llm/token-meter`` (no code taken).
"""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ...modelport import ModelRequest
from ...modelport.provider import CALLS, estimate_tokens, request_chars

ENV = "LT_PREP_BUDGET"  # e.g. "calls=24 output=120000 input=400000 wall=720"


class BudgetSpent(Exception):
    """A limit of the prep's budget is reached; ``what`` is calls | output | input | wall."""

    def __init__(self, what: str) -> None:
        super().__init__(f"prep budget spent: {what}")
        self.what = what


@dataclass(frozen=True)
class PrepBudget:
    calls: int = 24  # model calls (vision and TTS not counted: they do not go through the harness)
    output_tokens: int = 120_000  # thinking included
    input_tokens: int = 400_000  # uncached + cache writes + 0.1 × cache reads
    wall_s: float = 720.0  # the doc says 8 min; per-stanza writing is sequential, see §11 item 5
    # seconds per call by step (the doc's 60 / 120 / 180 s raised where a real fig answer needs longer, §11 item 5)
    timeouts: Mapping[str, float] = field(default_factory=lambda: {
        "analyze": 60.0, "review": 60.0, "stanza": 180.0, "qa": 180.0, "fig": 300.0, "scheme": 300.0})

    def timeout(self, step: str, default: float = 180.0) -> float:
        return float(self.timeouts.get(step, default))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "PrepBudget":
        """``LT_PREP_BUDGET`` (``calls=… output=… input=… wall=…``, any subset); a bad value keeps the default."""
        raw = (os.environ if env is None else env).get(ENV, "")
        keys = {"calls": "calls", "output": "output_tokens", "input": "input_tokens", "wall": "wall_s"}
        kw: dict[str, Any] = {}
        for item in raw.replace(",", " ").split():
            k, _, v = item.partition("=")
            if k.strip() in keys:
                try:
                    kw[keys[k.strip()]] = float(v) if k.strip() == "wall" else int(v)
                except ValueError:
                    continue
        return cls(**kw)


class Meter:
    """What the prep has spent so far, against its ``PrepBudget``."""

    def __init__(self, budget: PrepBudget, clock: Callable[[], float] = time.monotonic) -> None:
        self.budget, self.clock = budget, clock
        self.start = clock()
        rows = CALLS.get()
        self._rows = rows
        self._first_row = len(rows) if rows is not None else 0
        self.asked = 0  # calls sent through BudgetedModel
        self.est_in = 0  # estimates for calls that wrote no accounting row
        self.est_out = 0
        self.spent: str | None = None  # the first limit reached

    def _own_rows(self) -> list[dict[str, Any]]:
        return self._rows[self._first_row:] if self._rows is not None else []

    def totals(self) -> dict[str, float]:
        rows = self._own_rows()
        calls = sum(1 for r in rows if r.get("result") != "cached")
        inp = sum(r.get("input_tokens", 0) + r.get("cache_write_tokens", 0) + 0.1 * r.get("cache_read_tokens", 0)
                  for r in rows)
        out = sum(r.get("output_tokens", 0) for r in rows)
        if not rows:  # a model without accounting rows
            calls, inp, out = self.asked, self.est_in, self.est_out
        return {"calls": calls, "input_tokens": round(inp), "output_tokens": out,
                "wall_s": round(self.clock() - self.start, 1)}

    def over(self) -> str | None:
        t, b = self.totals(), self.budget
        for what, used, cap in (("calls", t["calls"], b.calls), ("output", t["output_tokens"], b.output_tokens),
                                ("input", t["input_tokens"], b.input_tokens), ("wall", t["wall_s"], b.wall_s)):
            if used >= cap:
                return what
        return None

    def check(self) -> None:
        what = self.over()
        if what is not None:
            self.spent = self.spent or what
            raise BudgetSpent(what)

    def affords(self, calls: int = 1) -> bool:
        """Room for ``calls`` more calls (a fresh draft is only asked when the budget still has it)."""
        return self.over() is None and self.totals()["calls"] + calls <= self.budget.calls

    def charge(self, req: ModelRequest, text: str) -> None:
        self.est_in += estimate_tokens(request_chars(req))
        self.est_out += estimate_tokens(len(text))

    def summary(self) -> dict[str, Any]:
        return {**self.totals(), "spent": self.spent,
                "budget": {"calls": self.budget.calls, "output_tokens": self.budget.output_tokens,
                           "input_tokens": self.budget.input_tokens, "wall_s": self.budget.wall_s}}


class BudgetedModel:
    """A ModelPort that checks the meter before every call and charges it after. Everything else (``name``,
    ``two_step``, ``resolve``, ``label``) is the wrapped model's."""

    def __init__(self, model: Any, meter: Meter) -> None:
        self.model, self.meter = model, meter

    def __getattr__(self, name: str) -> Any:
        return getattr(self.model, name)

    async def complete(self, req: ModelRequest) -> str:
        self.meter.check()
        self.meter.asked += 1
        text = await self.model.complete(req)
        self.meter.charge(req, text)
        return text

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        self.meter.check()
        self.meter.asked += 1
        parts: list[str] = []
        stream = getattr(self.model, "stream", None)
        if not callable(stream):
            text = await self.model.complete(req)
            parts.append(text)
            yield text
        else:
            async for delta in stream(req):
                parts.append(delta)
                yield delta
        self.meter.charge(req, "".join(parts))


__all__ = ["BudgetSpent", "BudgetedModel", "Meter", "PrepBudget"]
