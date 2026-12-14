"""The prep harness's critical path to the first model-written stanza (docs/PREP-HARNESS.md §11 item 30).

With injected per-call latencies (a scripted FakeChat that sleeps per step), the first stanza's request goes out as soon
as the scheme passed, beside the second reading (dual), instead of after it; the lesson written is the same. The
critical path is analyze → fig → scheme → b1 (dual runs beside b1, only b1's check waits for its mark).
"""

from __future__ import annotations

import asyncio
import time

import pytest

from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat

from .test_v06_stream import G01, Run

H = {"engine": "harness"}
# seconds per request; dual is longer than a stanza here so that the overlap shows in the timing too
LATENCY = {"analyze": 0.15, "fig": 0.6, "scheme": 0.5, "dual": 0.8, "stanza": 0.7, "qa": 0.3, "review": 0.05}


class LatencyChat(FakeChat):
    """``FakeChat(sc.chat)`` that waits ``LATENCY[step]`` before each answer and records (step, stanza, start, end)
    in seconds since it was made."""

    def __init__(self, sc: v05.Scenario) -> None:
        super().__init__(sc.chat)
        self.t0 = time.monotonic()
        self.rows: list[tuple[str, str | None, float, float]] = []

    async def _wait(self, req) -> tuple[str, str | None, float]:
        step = v05.classify(req.system, req.messages)
        asked = next((m.group(1) for msg in reversed(req.messages) if (m := v05._ASKED_STANZA.search(msg.text))), None)
        start = time.monotonic() - self.t0
        await asyncio.sleep(LATENCY.get(step, 0.0))
        return step, asked, start

    async def chat(self, req):
        step, asked, start = await self._wait(req)
        try:
            return await super().chat(req)
        finally:
            self.rows.append((step, asked, start, time.monotonic() - self.t0))

    async def stream(self, req):
        step, asked, start = await self._wait(req)
        try:
            async for delta in super().stream(req):
                yield delta
        finally:
            self.rows.append((step, asked, start, time.monotonic() - self.t0))

    def row(self, step: str, unit: str | None = None) -> tuple[float, float]:
        return next((s, e) for st, u, s, e in self.rows if st == step and (unit is None or u == unit))


def _prep(tmp_path, toolchain) -> tuple[Run, LatencyChat, v05.Scenario]:
    sc = v05.from_case(G01)
    chat = LatencyChat(sc)
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    assert run.final.status == "ready" and run.ids[0] == "b0" and run.ids[1] == "b1"
    return run, chat, sc


def _first(run: Run) -> float:
    return next(t for t, sid, _ in run.events if sid != "b0")


@pytest.fixture(scope="module")
def toolchain():
    from tutor.prep.toolchain import load_toolchain

    return load_toolchain()


def test_the_first_stanza_is_asked_beside_the_second_reading_not_after_it(tmp_path, toolchain, monkeypatch):
    monkeypatch.delenv("LT_PREP_EARLY_STANZA", raising=False)
    run, chat, sc = _prep(tmp_path / "on", toolchain)
    monkeypatch.setenv("LT_PREP_EARLY_STANZA", "off")
    off, chat_off, sc_off = _prep(tmp_path / "off", toolchain)

    # the order of the serial chain: analyze → fig → scheme, then b1 and dual together
    a, f, s = chat.row("analyze"), chat.row("fig"), chat.row("scheme")
    dual, b1 = chat.row("dual"), chat.row("stanza", "b1")
    assert a[1] <= f[0] and f[1] <= s[0] and s[1] <= dual[0] and s[1] <= b1[0]
    assert b1[0] < dual[1], "b1 must be asked before the second reading is back"
    # switched off: as before, b1 waits for the second reading
    assert chat_off.row("stanza", "b1")[0] >= chat_off.row("dual")[1]

    # the same lesson, the same requests
    assert dict(sc.calls) == dict(sc_off.calls)
    assert (run.folder / "script.bs").read_text() == (off.folder / "script.bs").read_text()
    assert run.ids == off.ids

    # the first stanza comes sooner than the serial sum of the requests before it, and sooner than with the switch off
    serial = sum(LATENCY[k] for k in ("analyze", "fig", "scheme", "dual", "stanza"))
    assert _first(run) < serial
    assert _first(off) - _first(run) > 0.4  # ≈ min(dual, b1 + its check); dual 0.8 s, b1 0.7 s here


@pytest.mark.parametrize("early", ["on", "off"])
def test_qa_is_asked_once_the_first_stanza_is_back_and_b1_is_not_slower(tmp_path, toolchain, monkeypatch, early):
    """§11 item 32: qa reads the prefix the first stanza request wrote to the provider cache, so it goes out only after
    that request is back, never beside it. b1 is asked exactly as before (as soon as the scheme passed, beside the
    second reading), the first push is not later, and qa is still back long before the last stanza."""
    monkeypatch.setenv("LT_PREP_EARLY_STANZA", early)
    monkeypatch.delenv("LT_PREP_QA_SHARED", raising=False)
    run, chat, sc = _prep(tmp_path / "shared", toolchain)
    monkeypatch.setenv("LT_PREP_QA_SHARED", "off")
    old, chat_old, sc_old = _prep(tmp_path / "old", toolchain)

    b1, qa = chat.row("stanza", "b1"), chat.row("qa")
    assert qa[0] >= b1[1], "qa must not be sent before the first stanza's answer is back"
    old_b1, old_qa = chat_old.row("stanza", "b1"), chat_old.row("qa")
    if early == "off":  # the qa@v5 layout: asked with b1, so it could not read b1's cache entry
        assert old_qa[0] < old_b1[1]

    # b1 is asked when it was asked before: right after the scheme (beside dual when early, after it when not)
    for c in (chat, chat_old):
        after = c.row("dual")[1] if early == "off" else c.row("scheme")[1]
        assert 0 <= c.row("stanza", "b1")[0] - after < 0.15
    assert abs(b1[0] - chat.row("scheme")[1] - (old_b1[0] - chat_old.row("scheme")[1])) < 0.15
    assert _first(run) < _first(old) + 0.2  # the first push is not later

    # qa is off the whole-lesson path: back before the last stanza is asked; same requests, same lesson
    last = max(s for st, _, s, _ in chat.rows if st == "stanza")
    assert qa[1] < last
    assert dict(sc.calls) == dict(sc_old.calls) and run.ids == old.ids
    assert (run.folder / "script.bs").read_text() == (old.folder / "script.bs").read_text()


def test_a_second_reading_that_repairs_the_model_layer_asks_the_first_stanza_again(tmp_path, toolchain, monkeypatch):
    """The head start was asked with the first model layer; a second reading that comes back with another one (a dual
    repair round that was kept) drops that draft and asks b1 again with the new layer."""
    import json

    from tutor.prep import generate

    real = generate.second_reading

    async def repaired(job, fig, scheme, answer):
        dual, src, results = await real(job, fig, scheme, answer)
        return dual, src + "\n", results  # another model layer (same facts)

    monkeypatch.setattr(generate, "second_reading", repaired)
    sc = v05.from_case(G01)
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    meta = json.loads((run.folder / "meta.json").read_text())
    asked = [r["unit"] for r in meta["calls"] if r["step"] == "stanza"]
    assert asked.count("b1") == 2 and sc.calls["stanza"] == 7  # the dropped head start and b1 again
    b1 = next(u for u in meta["harness"]["units"] if u["id"] == "b1")
    assert b1["status"] == "done" and b1["calls"] == 1  # the writer that pushed it asked once


def test_the_switch_reads_off_values():
    from tutor.prep.harness.pipeline import early_stanza

    assert early_stanza({}) and early_stanza({"LT_PREP_EARLY_STANZA": "on"})
    assert not any(early_stanza({"LT_PREP_EARLY_STANZA": v}) for v in ("off", "0", "no", "false", " OFF "))
