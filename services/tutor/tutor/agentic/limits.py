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
DEFAULTS: dict[str, TurnLimits] = {"chat": CHAT, "mastery": MASTERY}


def limits_for(mode: str, overrides: Mapping[str, Mapping[str, Any]] | None = None) -> TurnLimits:
    """The limits of ``mode`` (``chat`` / ``mastery``) with the settings' overrides for it."""
    base = DEFAULTS.get(mode, CHAT)
    return base.with_overrides((overrides or {}).get(mode))


__all__ = [
    "ASK_WAIT_S", "CHAT", "DEFAULTS", "EVENTS_KEEP_S", "GLOBAL_CONCURRENCY", "MASTERY", "SPEND_ROLE_AUX",
    "SPEND_ROLE_MASTERY", "SPEND_ROLE_TURN", "TurnLimits", "limits_for",
]
