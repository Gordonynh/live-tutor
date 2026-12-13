# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/math_animator/pipeline.py (_record_only_review: a review stage whose findings are recorded,
# never acted on) and services/model_selection/task_agent.py (a fast model for small calls), structure only.
"""Step F of the prep harness (docs/PREP-HARNESS.md §3, §4.1, §9 phase 4): a cheap ``task`` model reads each stanza that
passed its checks next to its scheme part and the stanza before it, and writes short remarks.

    review@v1 (role "review" → provider role task, effort low) ─▶ {skip, repeat, off_brief, unclear}

Record-only, like DeepTutor's ``_record_only_review``: the remarks never go to a repair round, never hold a stanza back
and never fail a prep. A review starts when its stanza has been pushed and runs beside the next stanza's writing
(``Reviewer.submit`` makes a task); the pipeline collects them before it writes ``meta.json`` (``Reviewer.finish``,
at most ``GRACE_S`` more seconds; what is still out then is cancelled and counted ``late``). Every call goes through the
prep's budget, and a review is only asked while the budget keeps room for the stanzas still to write (``reserve``).

When it runs (``LT_PREP_REVIEW``): ``auto`` (default) only when the ``task`` role resolves to another model than
``lesson_writer`` (the rule of step A), ``on`` always, ``off`` never.

Accounting: ``meta.json`` ``harness.review`` (counts, kinds, why a review gave nothing; never remark text), the remarks
themselves in the lesson folder's ``review.json`` (like ``card.json``). Nothing here logs problem, script or remark text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import Counter
from collections.abc import Mapping
from typing import Any

from contracts import SchemePart

from ...modelport import ModelPort, ModelRequest, Msg
from ...providers.base import ProviderError
from ..prompts import prompt
from ..scheme import scheme_text
from ..teaching import _BOARD, _texts
from .budget import BudgetSpent, Meter

log = logging.getLogger("tutor.prep")

ENV = "LT_PREP_REVIEW"  # auto | on | off
EFFORT = "low"
MAX_TOKENS = 2_000  # the doc says 1 K; a small model that thinks spends some of it before the JSON (as step A)
KINDS = ("skip", "repeat", "off_brief", "unclear")
MAX_REMARK = 80  # characters kept of one remark (the prompt asks for 40)
GRACE_S = 20.0  # how long the pipeline waits for reviews still out once the lesson is written
RESERVE = 2  # calls kept free beyond the stanzas still to write (their repairs, the qa repair)


class ReviewError(Exception):
    """An answer that is not the remarks object; ``code`` goes into meta.json."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def mode(env: Mapping[str, str] | None = None) -> str:
    """``LT_PREP_REVIEW`` normalised: on | off | auto (unset or unknown)."""
    v = ((os.environ if env is None else env).get(ENV) or "").strip().lower()
    return "on" if v in ("on", "1", "yes", "true") else "off" if v in ("off", "0", "no", "false") else "auto"


def task_model(model: ModelPort) -> str | None:
    """The label of the model serving ``review`` when it is not the writer's (a real task model), else None."""
    port = getattr(model, "provider", model)
    label = getattr(port, "label", None)
    if not callable(label):
        return None
    task, writer = label("review"), label("script")
    return task if task is not None and task != writer else None


def enabled(model: ModelPort, env: Mapping[str, str] | None = None) -> bool:
    m = mode(env)
    return m == "on" or (m == "auto" and task_model(model) is not None)


def read_remarks(out: str) -> dict[str, str]:
    """The remarks of a model answer: every kind present (missing or null → ""), stripped, at most ``MAX_REMARK``
    characters; ``ReviewError`` when it is not a JSON object of those kinds with string values."""
    try:
        data = json.loads(scheme_text(out))
    except ValueError:
        raise ReviewError("json") from None
    if not isinstance(data, dict):
        raise ReviewError("json")
    if set(data) - set(KINDS):
        raise ReviewError("schema")
    remarks: dict[str, str] = {}
    for k in KINDS:
        v = data.get(k)
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise ReviewError("schema")
        v = " ".join(v.split())
        remarks[k] = v if len(v) <= MAX_REMARK else v[:MAX_REMARK - 1] + "…"
    return remarks


def spoken(lesson: Any, sid: str) -> str | None:
    """Stanza ``sid`` of a compiled lesson as the student meets it: its title, each sentence as said (slots read out,
    cues gone) and under it what that sentence writes on the board. None when the lesson has no such stanza."""
    st = next((s for s in getattr(lesson, "stanzas", None) or [] if s.id == sid), None)
    if st is None:
        return None
    out = [f"stanza {st.id} {st.title}"]
    for utt in st.utts:
        out.append(f"> {utt.say.strip()}")
        for op in utt.ops:
            text = " ".join(t.strip() for t in _texts(op) if t.strip())
            if text and op.k in _BOARD:
                out.append(f"  [板书] {text}")
    return "\n".join(out)


def request(part: SchemePart, prev: str | None, unit: str, timeout_s: float) -> ModelRequest:
    p = prompt("review")
    plan = json.dumps(part.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
    body = (f"<scheme_part>\n{plan}\n</scheme_part>\n\n<previous_stanza>\n{(prev or '（这是第一段，前面没有讲稿）').strip()}\n"
            f"</previous_stanza>\n\n<stanza>\n{unit.strip()}\n</stanza>\n\n请审这一段讲稿（只输出 JSON）。")
    return ModelRequest(role="review", system=p.render(), prompt=p.id, step="review", unit=part.id, effort=EFFORT,
                        max_tokens=MAX_TOKENS, timeout_s=timeout_s, messages=[Msg(role="user", content=body)])


class Reviewer:
    """The reviews of one harness prep: ``submit`` one per pushed stanza, ``finish`` before meta.json is written."""

    def __init__(self, model: ModelPort, meter: Meter, *, timeout_s: float = 60.0) -> None:
        self.model, self.meter, self.timeout_s = model, meter, timeout_s
        self.tasks: list[asyncio.Task[None]] = []
        self.remarks: dict[str, dict[str, str]] = {}  # stanza id → the non-empty remarks (review.json)
        self.asked = 0
        self.ok = 0  # answers that were a remarks object
        self.why: Counter[str] = Counter()  # no remarks: budget | timeout | provider:<code> | json | schema | error | late
        self.cached = 0  # stanzas from the step cache (not reviewed)

    def submit(self, part: SchemePart, prev: str | None, unit: str, left: int) -> None:
        """Review ``unit`` (stanza ``part``, after ``prev``; ``spoken`` text) beside the writing; ``left``: stanzas still
        to write."""
        if not self.meter.affords(calls=1 + left + RESERVE):
            self.why["budget"] += 1
            return
        self.asked += 1
        self.tasks.append(asyncio.create_task(self._one(request(part, prev, unit, self.timeout_s))))

    async def _one(self, req: ModelRequest) -> None:
        sid = req.unit or "?"
        try:
            out = await asyncio.wait_for(self.model.complete(req), self.timeout_s + 5)
            remarks = read_remarks(out)
        except asyncio.CancelledError:
            raise
        except (asyncio.TimeoutError, TimeoutError):
            self.why["timeout"] += 1
            return
        except BudgetSpent:
            self.why["budget"] += 1
            return
        except ProviderError as e:
            self.why[f"provider:{e.code}"] += 1
            return
        except ReviewError as e:
            self.why[e.code] += 1
            return
        except Exception as e:  # noqa: BLE001 - record-only: a review never fails a prep
            log.info("review %s: %s", sid, type(e).__name__)
            self.why["error"] += 1
            return
        self.ok += 1
        found = {k: v for k, v in remarks.items() if v}
        if found:
            self.remarks[sid] = found
        log.info("review %s: %s", sid, " ".join(found) or "no remarks")

    async def finish(self, grace_s: float | None = None) -> None:
        """Wait at most ``grace_s`` (default ``GRACE_S``) for the reviews still out; cancel the rest (``late``)."""
        pending = [t for t in self.tasks if not t.done()]
        if pending:
            _, late = await asyncio.wait(pending, timeout=GRACE_S if grace_s is None else grace_s)
            for t in late:
                t.cancel()
            if late:
                self.why["late"] += len(late)
                await asyncio.gather(*late, return_exceptions=True)

    def cancel(self) -> None:
        for t in self.tasks:
            if not t.done():
                t.cancel()

    def summary(self) -> dict[str, Any]:
        """meta.json ``harness.review``: counts and kinds only."""
        kinds = Counter(k for n in self.remarks.values() for k in n)
        out: dict[str, Any] = {"prompt": prompt("review").id, "asked": self.asked, "ok": self.ok,
                               "flagged": len(self.remarks), "remarks": {k: kinds[k] for k in KINDS if kinds[k]}}
        if self.remarks:
            out["units"] = {sid: sorted(n) for sid, n in self.remarks.items()}
        if self.why:
            out["why"] = dict(self.why)
        if self.cached:
            out["cached"] = self.cached
        return out

    def file(self) -> str | None:
        """``review.json`` for the lesson folder (the remarks; None when there are none)."""
        return json.dumps(self.remarks, ensure_ascii=False, indent=1) if self.remarks else None


__all__ = ["KINDS", "ReviewError", "Reviewer", "enabled", "mode", "read_remarks", "request", "task_model"]
