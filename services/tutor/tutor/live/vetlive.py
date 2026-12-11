"""Vetting a live answer (v0.6, docs/V05-ARCH.md §2.4.4, §2.7, §3.3; WP6-K).

A live answer is spliced into the lesson script as ``qa live<k>`` and compiled with the whole lesson, sentence by
sentence (``answerer.LiveAnswerer.compile_sentence``). In a general-tier lesson the compiler sends every checkable
claim to the vet layer (``KernelPort.vet``); a ``bad`` claim is a ``[核验]`` diagnostic, ``open`` ones are marked
「未核验」 on the board. What this module adds for the live path:

* **the live budget** (§2.4.4: 300 ms a claim, 800 ms a sentence). The compiler makes one ``vet`` call per compile,
  i.e. per sentence, with ``vet_budget_ms`` (prep: 20000); the toolchain's ``compile`` has no budget keyword
  (``prep/toolchain.py`` belongs to WP6-M), so ``live_toolchain`` wraps the toolchain's kernel in ``BudgetKernel``,
  which caps every ``vet`` call at ``LIVE_SENTENCE_MS``. The kernel then uses its live per-claim limit (300 ms when
  the budget is ≤ 800, ``kernel.vet.LIVE_CLAIM_MS``). A claim that runs out of time is ``open`` (``timeout``), never
  ``bad``; ``MemoKernel`` keeps no timeouts, so the lesson's own claims (vetted with the prep budget when the session
  warmed up) come from its cache and the budget goes to the answer's new claims.
* **the poll guard** (§3.4, V06-A §2.1): a live answer never states the expected answer of a poll the student has not
  finished yet: the one they are answering (``AskContext.poll``) and every poll after the stanza being played. The
  check is the compiler's own page check (``boardscript.poll.answer_leaks``) run on the compiled sentence, so the same
  spellings count (digits, the Chinese reading, the LaTeX, a ``why`` text, a right / reveal sentence).
* ``vet_counts``: how many ops of a sentence are ``ok`` / ``open`` (for the log: counts only, never text).
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

from contracts import Lesson, Poll, Utt

LIVE_CLAIM_MS = 300  # §2.4.4; the kernel applies it itself when a call's budget is ≤ 800 ms
LIVE_SENTENCE_MS = 800  # one compile = one sentence = one vet call


class BudgetKernel:
    """A kernel whose ``vet`` calls get at most ``budget_ms``. ``evaluate`` / ``holds`` are passed through; ``vet``
    exists only when the inner kernel has it (``isinstance(k, VetPort)`` keeps telling whether vetting is possible).
    ``calls`` records the budgets actually passed down (tests and measurements)."""

    def __init__(self, inner: Any, budget_ms: int = LIVE_SENTENCE_MS):
        self.inner, self.budget_ms = inner, budget_ms
        self.calls: list[int] = []
        if callable(getattr(inner, "vet", None)):
            self.vet = self._vet

    def evaluate(self, scene):
        return self.inner.evaluate(scene)

    def holds(self, scene, rel):
        return self.inner.holds(scene, rel)

    def _vet(self, basis, claims, budget_ms: int):
        budget = min(int(budget_ms), self.budget_ms)
        self.calls.append(budget)
        return self.inner.vet(basis, claims, budget)

    def __getattr__(self, name: str):  # hits, misses, vet_hits … of a MemoKernel
        return getattr(self.inner, name)


def _names_budget(fn: Any) -> bool:
    """``compile`` names a ``vet_budget_ms`` parameter (a bare ``**kw`` does not count: no guessing)."""
    try:
        return "vet_budget_ms" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


class _BudgetToolchain:
    """The same toolchain, with a compile that passes ``vet_budget_ms`` (a toolchain that takes the keyword)."""

    def __init__(self, inner: Any, budget_ms: int):
        self.inner, self.budget_ms = inner, budget_ms
        self.name = getattr(inner, "name", "toolchain")

    def compile(self, src, materials, *, problem_text=None, strict=True, **kw):
        return self.inner.compile(src, materials, problem_text=problem_text, strict=strict,
                                  vet_budget_ms=self.budget_ms, **kw)

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


def live_toolchain(tc: Any, budget_ms: int = LIVE_SENTENCE_MS) -> Any:
    """``tc`` with the live vet budget: a toolchain whose ``compile`` takes ``vet_budget_ms`` gets it passed; the real
    ``BoardScriptToolchain`` gets a twin over ``BudgetKernel(tc.kernel)`` (same compiler, same memo cache); anything
    else (a test double without a vet layer) is returned as it is."""
    if _names_budget(getattr(tc, "compile", None)):
        return _BudgetToolchain(tc, budget_ms)
    try:
        from ..prep.toolchain import BoardScriptToolchain
    except ImportError:  # pragma: no cover - the prep package is always there
        return tc
    if isinstance(tc, BoardScriptToolchain) and not isinstance(tc.kernel, BudgetKernel):
        return BoardScriptToolchain(BudgetKernel(tc.kernel, budget_ms))
    return tc


# ---------------------------------------------------------------- polls


def pending_polls(lesson: Lesson, stanza: str | None, poll: str | None,
                  closed: "tuple[str, ...] | frozenset[str] | set[str]" = ()) -> list[Poll]:
    """The polls whose answer is not out yet when the student asks: the one being answered (``poll``) and every poll
    after the stanza being played (its ``after`` stanza is this one or a later one; a poll after this stanza may not
    have been asked yet). Position unknown: all of them. Only polls with a key count. ``closed`` (FIX6 #1): polls
    the session has already closed (their answer is out) never count, wherever the student is."""
    order = {st.id: i for i, st in enumerate(lesson.stanzas)}
    here = order.get(stanza) if stanza else None
    out = []
    for p in lesson.polls:
        if p.key is None or (p.id in closed and p.id != poll):
            continue
        if p.id == poll or here is None or order.get(p.after, len(order)) >= here:
            out.append(p)
    return out


def letter_leak(text: str, poll: Poll) -> bool:
    """FIX6 #9: ``text`` names the right option of a choice poll (``boardscript.poll.letter_leak``)."""
    from boardscript.poll import letter_leak as leak

    return leak(text, poll)


def poll_leak(utt: Utt, polls: list[Poll]) -> str | None:
    """The id of a poll whose answer ``utt`` gives away (in what it says or writes), or None: the expected value in any
    spelling (``answer_leaks``), and for a choice poll its right option named by letter or ordinal (FIX6 #9)."""
    if not polls:
        return None
    try:
        from boardscript.poll import answer_leaks
    except ImportError:  # pragma: no cover - WP6-B's module is part of the compiler
        return None
    for p in polls:
        page = {"stanzas": [{"id": p.after, "utts": [utt.model_dump(mode="json")]}], "polls": [{"id": p.id}]}
        if answer_leaks(page, SimpleNamespace(polls=[p])):  # type: ignore[arg-type]
            return p.id
        if letter_leak(utt.say, p) or any(letter_leak(t, p) for t in _op_texts(utt)):
            return p.id
    return None


def _op_texts(utt: Utt) -> list[str]:
    """The text runs an utterance writes on the board (for the letter check)."""
    out: list[str] = []
    for op in utt.ops:
        d = op.model_dump(mode="json") if hasattr(op, "model_dump") else dict(op)
        runs = [*(d.get("runs") or []), *(d.get("gloss") or [])]
        out.append("".join(str(r.get("s", "")) for r in runs if isinstance(r, dict)))
        if isinstance(d.get("tex"), str):
            out.append(d["tex"])
    return [t for t in out if t]


# ---------------------------------------------------------------- counts


def vet_counts(utt: Utt) -> dict[str, int]:
    """``{"ok": n, "open": m}`` over the ops of a sentence (general tier; the exact tier has no marks)."""
    out = {"ok": 0, "open": 0}
    for op in utt.ops:
        v = getattr(op, "vet", None)
        if v in out:
            out[v] += 1
    return out


__all__ = ["LIVE_CLAIM_MS", "LIVE_SENTENCE_MS", "BudgetKernel", "live_toolchain", "letter_leak", "pending_polls", "poll_leak",
           "vet_counts"]
