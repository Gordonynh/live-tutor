"""Per-turn limits of the agent loop (docs/V13-ARCH.md §8.2; WP13-5).

| limit                        | chat   | mastery |
|------------------------------|--------|---------|
| rounds per turn              | 4      | 5       |
| tool calls per round         | 3      | 3       |
| output tokens per round      | 1 500  | 2 000   |
| input tokens per turn (sum)  | 60 000 | 120 000 |
| settlement rounds            | 1      | 1       |
| turn time (seconds)          | 60     | 90      |

How the loop is held to them (``agentic/turns.py``):

* **Rounds.** ``rounds`` is every round that may call tools: ``rounds - settlement`` exploring rounds, then
  ``settlement`` rounds under upstream's ``settle_exhausted`` instruction (only finish what was started), then one
  forced tool-free finish (``finish_exhausted``). So a model that keeps calling tools makes ``rounds + 1`` calls
  (chat: 5 = 4 + the finish, as §10.5 expects).
* **Tool calls.** Calls beyond ``tools_per_round`` in one round are not run; each gets a tool result saying so (the
  way upstream treats its own batch cap), and the turn counts as over budget.
* **Output tokens.** ``max_tokens`` of every request (thinking included), lowered further to the model's own cap.
* **Input tokens and time.** Once the sum of input tokens (uncached + cache read + cache write) or the turn's time
  (the ``ask_user`` wait not counted) runs out, the next request still carries the tools but with
  ``tool_choice="none"``: the model has to answer with what it has. A turn still running ``grace_s`` after its time
  is up is cut (the text so far is kept).

Hitting any of them ends the turn with ``done.reason = budget``. The values can be changed in settings
(``with_overrides``); unknown or out-of-range values are ignored.

v1.4 (docs/V14-ARCH.md §8.3; WP14-3a): the ``practice`` entry, a practice turn (the question pipeline) and one batch:

| limit                                           | practice                  | upstream |
|-------------------------------------------------|---------------------------|----------|
| questions per batch                             | 10 (chat tool: 5)         | —        |
| explore rounds / rounds per question            | 2 / 3                     | 8 / 5    |
| tool-result summarising                         | off                       | on       |
| output tokens explore / plan / question / repair / summary | 1 200 / 1 500 / 3 000 / 2 000 / 600 | 4 000 / 6 000 / 3 000 / 2 500 / 800 |
| input tokens per batch (sum)                    | 150 000                   | —        |
| model calls per batch                           | 4 + 3 × questions         | —        |
| turn time (seconds)                             | 120 (chat tool: chat + 60) | —       |

``PRACTICE`` holds the turn side (time, input tokens, explore rounds, output tokens), :class:`PracticeBatch` the
batch side (question caps, calls, stage outputs); :func:`practice_budgets` turns both into the pipeline's
``budgets`` (``services/config/loader.py`` keys). Both read the same settings dict (``limits["practice"]``). Over any
of them, the questions already shown are kept and stored and the turn ends ``budget``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Mapping

GLOBAL_CONCURRENCY = 2  # turns running at once, all sessions together (§4.2)
ASK_WAIT_S = 600.0  # how long an ask_user card waits for its answer (§12.3 #7)
EVENTS_KEEP_S = 600.0  # a finished turn's events can be read on for this long (§4.4)
SPEND_ROLE_TURN = "agent_chat"  # request names (providers.base.REQUEST_ROLE)
SPEND_ROLE_MASTERY = "agent_mastery"
SPEND_ROLE_AUX = "agent_aux"
SPEND_ROLE_PRACTICE = "agent_practice"
SPEND_ROLE_PRACTICE_FOLLOWUP = "agent_practice_followup"
PRACTICE_EXTRA_S = 60.0  # §5.2: the chat tool adds this much to the chat turn's time


@dataclass(frozen=True)
class TurnLimits:
    rounds: int
    tools_per_round: int
    output_tokens: int
    input_tokens: int
    settlement: int
    seconds: float
    grace_s: float = 30.0

    @property
    def exploring_rounds(self) -> int:
        """Rounds before the settlement phase (at least one)."""
        return max(1, self.rounds - self.settlement)

    def with_overrides(self, values: Mapping[str, Any] | None) -> "TurnLimits":
        """These limits with the valid entries of ``values`` (a settings dict) applied."""
        if not values:
            return self
        bounds = {"rounds": (1, 12), "tools_per_round": (1, 15), "output_tokens": (256, 32000),
                  "input_tokens": (4000, 1_000_000), "settlement": (0, 3), "seconds": (5, 600), "grace_s": (0, 120)}
        changes: dict[str, Any] = {}
        for name, (lo, hi) in bounds.items():
            value = values.get(name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if lo <= value <= hi:
                changes[name] = type(getattr(self, name))(value)
        limits = replace(self, **changes)
        if limits.settlement >= limits.rounds:
            limits = replace(limits, settlement=max(0, limits.rounds - 1))
        return limits

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


CHAT = TurnLimits(rounds=4, tools_per_round=3, output_tokens=1500, input_tokens=60_000, settlement=1, seconds=60)
MASTERY = TurnLimits(rounds=5, tools_per_round=3, output_tokens=2000, input_tokens=120_000, settlement=1, seconds=90)
# v1.4: rounds = the explore loop's rounds (the pipeline's own count); the batch side is PracticeBatch
PRACTICE = TurnLimits(rounds=2, tools_per_round=3, output_tokens=1500, input_tokens=150_000, settlement=0,
                      seconds=120)
DEFAULTS: dict[str, TurnLimits] = {"chat": CHAT, "mastery": MASTERY, "practice": PRACTICE}


def limits_for(mode: str, overrides: Mapping[str, Mapping[str, Any]] | None = None) -> TurnLimits:
    """The limits of ``mode`` (``chat`` / ``mastery`` / ``practice``) with the settings' overrides for it."""
    base = DEFAULTS.get(mode, CHAT)
    return base.with_overrides((overrides or {}).get(mode))


@dataclass(frozen=True)
class PracticeBatch:
    """One practice batch (§8.3). ``calls_base + calls_per_question × questions`` model calls at most."""

    max_questions: int = 10
    max_questions_chat: int = 5
    calls_base: int = 4
    calls_per_question: int = 3
    explore_tokens: int = 1200
    plan_tokens: int = 1500
    # WP14-6 (real Haiku 5.5): adaptive thinking counts toward max_tokens; at 1 500 / 1 000 about one question call in
    # four stopped at the cap with its JSON cut off (successful calls used up to 1 488), and the cut questions were
    # dropped. Upstream's defaults are 3 000 / 2 500; a call only pays for what it writes.
    question_tokens: int = 3000
    repair_tokens: int = 2000
    summary_tokens: int = 600

    BOUNDS = {"max_questions": (1, 10), "max_questions_chat": (1, 5), "calls_base": (0, 20),
              "calls_per_question": (0, 10), "explore_tokens": (256, 8000), "plan_tokens": (256, 8000),
              "question_tokens": (256, 8000), "repair_tokens": (256, 8000), "summary_tokens": (128, 4000)}

    def with_overrides(self, values: Mapping[str, Any] | None) -> "PracticeBatch":
        if not values:
            return self
        changes: dict[str, Any] = {}
        for name, (lo, hi) in self.BOUNDS.items():
            value = values.get(name)
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            if lo <= value <= hi:
                changes[name] = value
        return replace(self, **changes)

    def max_calls(self, questions: int) -> int:
        return self.calls_base + self.calls_per_question * max(0, int(questions))

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.BOUNDS}


def practice_batch(overrides: Mapping[str, Mapping[str, Any]] | None = None) -> PracticeBatch:
    """The batch limits with the settings' ``practice`` overrides."""
    return PracticeBatch().with_overrides((overrides or {}).get("practice"))


def practice_budgets(turn: TurnLimits, batch: PracticeBatch) -> dict[str, Any]:
    """The pipeline's ``budgets`` (``services/config/loader.py`` ``DEFAULT_QUESTION_PARAMS`` keys)."""
    return {
        "answering": {"max_tokens": min(batch.explore_tokens, turn.output_tokens)},
        "planning": {"max_tokens": batch.plan_tokens},
        "quiz_finish": {"max_tokens": batch.question_tokens},
        "repair": {"max_tokens": batch.repair_tokens},
        "tool_summarizer": {"max_tokens": batch.summary_tokens},
        "batch": {"max_questions": batch.max_questions, "max_questions_chat": batch.max_questions_chat,
                  "calls_base": batch.calls_base, "calls_per_question": batch.calls_per_question,
                  "max_input_tokens": int(turn.input_tokens), "max_seconds": int(turn.seconds)},
    }


__all__ = [
    "ASK_WAIT_S", "CHAT", "DEFAULTS", "EVENTS_KEEP_S", "GLOBAL_CONCURRENCY", "MASTERY", "PRACTICE",
    "PRACTICE_EXTRA_S", "PracticeBatch", "SPEND_ROLE_AUX", "SPEND_ROLE_MASTERY", "SPEND_ROLE_PRACTICE",
    "SPEND_ROLE_PRACTICE_FOLLOWUP", "SPEND_ROLE_TURN", "TurnLimits", "limits_for", "practice_batch",
    "practice_budgets",
]
