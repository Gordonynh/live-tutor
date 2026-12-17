"""V13-FIX2 item 5: without a price, the daily tutoring cap is about 3 yuan at the answerer model's list input price
(docs/handoff/V13-FIX2.md §5, docs/DEPLOY.md), never below v1.3's 300 000 wtok."""

from __future__ import annotations

import pytest

from contracts import Cost
from tutor.library.db import LibraryDB
from tutor.library.spend import AGENT_WTOK_FLOOR, Spend, agent_wtok_cap


@pytest.mark.parametrize("model, cap", [
    ("claude-haiku-5-5", 4_170_000.0),  # 0.10 USD/M: about 300 eval-sized turns (V13-EVAL: 13.7k wtok a turn)
    ("claude-haiku-4-5", 420_000.0),
    ("claude-sonnet-5-5", 300_000.0),  # 3 yuan would be 210 000: the floor
    ("claude-opus-5-5", 300_000.0),
    ("qwen-flash", 20_000_000.0),
    ("qwen-plus", 3_750_000.0),
    ("deepseek-chat", 1_500_000.0),
    ("some-new-model", 3_000_000.0),  # unknown: a small model
    (None, 3_000_000.0),
])
def test_the_no_price_cap_follows_the_model_class(model, cap) -> None:
    assert agent_wtok_cap(model) == cap and cap >= AGENT_WTOK_FLOOR


def test_a_cap_the_user_set_still_wins(tmp_path) -> None:
    spend = Spend(LibraryDB(tmp_path / "library.db"))
    assert spend.agent_cap("wtok", "claude-haiku-5-5") == Cost(amount=4_170_000.0, unit="wtok")
    assert spend.agent_cap("cny", "claude-haiku-5-5") == Cost(amount=3.0, unit="cny")
    spend.set_agent_cap(500_000, "wtok")
    assert spend.agent_cap("wtok", "claude-haiku-5-5").amount == 500_000.0


def test_the_turn_reads_the_cap_of_its_answerer() -> None:
    """The 26 eval turns (355 214 wtok) fit in one Haiku 5.5 day now; they ran over the old 300 000."""
    import asyncio
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("_turns_fx", Path(__file__).parents[1] / "agentic" / "test_turns.py")
    fx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fx)  # type: ignore[union-attr]
    from tutor.testing.agent_script import FakeChatClient, Round

    seen: list[str | None] = []

    class Ledger:
        def agent_total(self, unit: str) -> float:
            return 355_214.0

        def agent_cap(self, unit: str, model: str | None = None) -> Cost:
            seen.append(model)
            return Cost(amount=agent_wtok_cap(model), unit=unit)  # type: ignore[arg-type]

        def add(self, *a, **k) -> None:
            return None

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        from tutor.agentic.session_store import AgentSessionStore
        from tutor.sessions.store import SessionStore

        sessions = SessionStore(Path(tmp) / "s.db")
        sessions.open()
        store = AgentSessionStore(sessions)
        for model, reason in (("claude-haiku-5-5", "end"), ("claude-opus-5-5", "cap")):
            client = FakeChatClient([Round(text="好。")])
            import dataclasses

            from tutor.agentic.turns import TurnHub

            tgt = dataclasses.replace(fx.target(client), model=model)
            hub = TurnHub(store, lambda role, tgt=tgt: tgt, Ledger())
            sid = fx.chat_session(store)
            events = asyncio.run(fx.run_turn(hub, sid, "你好"))
            assert events[-1]["reason"] == reason, (model, events[-1])
    assert seen == ["claude-haiku-5-5", "claude-opus-5-5"]
