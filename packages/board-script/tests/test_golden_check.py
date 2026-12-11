"""Exact-tier regression (docs/V05-ARCH.md §2.2, revision 15): p01–p06 ``lesson.json`` against
the v0.4 baseline ``fixtures/golden/v04.sha256``, through ``fixtures/tools/golden_check.py``.

v0.5: byte for byte. From v0.6 on (WP6-I) the unmasked check moves to the new timing baseline and
the masked check below keeps holding against v0.4."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[3] / "fixtures" / "tools" / "golden_check.py"
_spec = importlib.util.spec_from_file_location("golden_check", _TOOL)
gc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gc)


@pytest.mark.parametrize("source", gc.SOURCES)
def test_byte_for_byte_against_v04(source):
    assert gc.check(mask=False, sources=(source,)) == []


@pytest.mark.parametrize("source", gc.SOURCES)
def test_content_against_v04_with_timing_masked(source):
    assert gc.check(mask=True, sources=(source,)) == []


def test_baseline_covers_every_lesson_and_view():
    want = gc.read_baseline()
    views = ("bytes", "masked", "compiled", "compiled-masked")
    assert set(want) == {f"{v}/{pid}.lesson.json" for v in views for pid in gc.PIDS}


def test_mask_touches_only_op_timing():
    lesson = json.loads((gc.GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"))
    key = lambda o: gc.canonical(gc.mask_timing(o))  # noqa: E731
    base = key(lesson)
    utt = lesson["stanzas"][2]["utts"][0]
    text_op = next(op for sec in lesson["stanzas"] for u in sec["utts"] for op in u["ops"] if op["k"] == "text")

    shifted = copy.deepcopy(lesson)
    shifted["stanzas"][2]["utts"][0]["ops"][0]["t"] += 120
    shifted["stanzas"][2]["utts"][0]["ops"][0]["dur"] += 300
    assert gc.canonical(shifted) != gc.canonical(lesson) and key(shifted) == base

    for edit in (
        lambda o: o["stanzas"][2]["utts"][0].__setitem__("dur", utt["dur"] + 1),        # Utt.dur counts
        lambda o: o["stanzas"][2]["utts"][0]["ops"][0].__setitem__("at", utt["ops"][0]["at"] + 1),
        lambda o: o["stanzas"][2]["utts"][0].__setitem__("say", utt["say"] + "。"),
    ):
        other = copy.deepcopy(lesson)
        edit(other)
        assert key(other) != base
    run = copy.deepcopy(text_op)
    run["runs"][0]["t"] = "math" if run["runs"][0]["t"] == "text" else "text"  # Run.t is not timing
    assert gc.mask_timing({"ops": [run]})["ops"][0]["runs"][0]["t"] == run["runs"][0]["t"]
