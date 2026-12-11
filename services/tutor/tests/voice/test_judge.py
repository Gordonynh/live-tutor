"""The poll judge (docs/V05-ARCH.md §3.4 steps 1–5, WP6-C): fixtures/poll_vectors.json all pass, plus the
rules around it (tap, trimmed polls, privacy of the log, hostile input)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest

from contracts import Poll, PollKey, PollOpt, PollValue, Reply
from tutor.live.judge import UNCLEAR_SAY, Judged, judge, judge_reply

ROOT = Path(__file__).resolve().parents[4]
DOC = json.loads((ROOT / "fixtures" / "poll_vectors.json").read_text(encoding="utf-8"))


def make_poll(base: dict, pid: str = "k1") -> Poll:
    key = PollKey(expect=PollValue.model_validate(base["expect"]), letter=base.get("letter"),
                  opts={k: PollValue.model_validate(v) for k, v in base.get("opts", {}).items()},
                  slot="W.x")
    opts = [PollOpt(letter=k, tex=v["latex"], spoken=v["spoken"]) for k, v in base.get("opts", {}).items()]
    return Poll(id=pid, after="b1", kind=base["kind"], wait_ms=30000, ask=[], hint=[], opts=opts, key=key)


POLLS = {name: make_poll(base) for name, base in DOC["bases"].items()}


def run(vec: dict) -> Judged:
    poll = POLLS[vec["base"]]
    if "tap" in vec:
        return judge(poll, pick=vec["tap"])
    return judge(poll, text=vec["text"])


@pytest.mark.parametrize("vec", DOC["vectors"], ids=[v["id"] for v in DOC["vectors"]])
def test_vector(vec: dict) -> None:
    got = run(vec)
    assert got.outcome == vec["outcome"], (vec, got)
    if POLLS[vec["base"]].kind == "choice":
        assert got.pick == vec.get("pick"), (vec, got)
    else:
        assert got.pick is None


def test_fixture_size_and_coverage() -> None:
    vecs = DOC["vectors"]
    assert len(vecs) >= 200
    assert len({v["id"] for v in vecs}) == len(vecs)
    texts = {v.get("text") for v in vecs}
    # the phrases V05-ARCH §9.2 acceptance item 2 names
    for phrase in ("三分之二", "零点八二", "二倍根号六", "选B", "第二个", "x大于一小于三"):
        assert phrase in texts, phrase
    outcomes = {v["outcome"] for v in vecs}
    assert outcomes == {"right", "wrong", "unclear", "question"}
    assert {v["base"] for v in vecs} == set(DOC["bases"])


def test_vectors_measured() -> None:
    """Every vector passes, and the whole set runs in well under a second per answer."""
    t0 = time.perf_counter()
    bad = [v["id"] for v in DOC["vectors"] if run(v).outcome != v["outcome"]]
    per = (time.perf_counter() - t0) / len(DOC["vectors"])
    assert bad == []
    assert per < 0.25, per


def test_trimmed_poll_cannot_be_judged() -> None:
    trimmed = POLLS["a10"].model_copy(update={"key": None, "right": [], "reveal": []})
    with pytest.raises(ValueError):
        judge(trimmed, text="二十九")


def test_judge_reply() -> None:
    assert judge_reply(POLLS["a10"], Reply(t="reply", poll="k1", text="二十九", via="speech")).outcome == "right"
    assert judge_reply(POLLS["a10"], Reply(t="reply", poll="k1", text="29", via="typed")).outcome == "right"
    got = judge_reply(POLLS["choice_iv"], Reply(t="reply", poll="k1", pick="B", via="tap"))
    assert (got.outcome, got.pick, got.rule) == ("wrong", "B", "tap")


def test_tap_on_an_open_poll_is_ignored() -> None:
    assert judge(POLLS["a10"], pick="A").outcome == "unclear"


def test_unclear_never_counts_as_wrong_for_unreadable_input() -> None:
    for text in ("", "嗯嗯", "二十八还是二十九", "十几", "a十等于", "二九", "( ( (", "根号", "分之", "二十九加"):
        assert judge(POLLS["a10"], text=text).outcome == "unclear", text


def test_log_has_poll_id_and_outcome_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="tutor.live.judge")
    secret = "我觉得是二十九吧"
    judge(POLLS["a10"], text=secret)
    judge(POLLS["choice_iv"], text="选B，x小于一或x大于三")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "k1" in logged and "right" in logged
    for leak in ("二十九", "29", "觉得", "x小于一", "大于三"):
        assert leak not in logged


@pytest.mark.parametrize("text", [
    "9^9^9^9^9^9", "二的一万次方", "1" * 500, "根号" * 120 + "二", "(" * 150 + "1" + ")" * 150, "零点" + "一" * 300,
    "__import__('os')", "\\frac{\\frac{\\frac{1}{2}}{3}}{4}", "∞", "负无穷", "1/0", "零分之一", "根号负一",
])
def test_hostile_or_odd_input_is_fast_and_never_raises(text: str) -> None:
    t0 = time.perf_counter()
    for poll in (POLLS["a10"], POLLS["iv13"], POLLS["choice_num"], POLLS["sys"], POLLS["expr"]):
        got = judge(poll, text=text)
        assert got.outcome in ("right", "wrong", "unclear", "question")
    assert time.perf_counter() - t0 < 2.0


def test_expected_value_string_is_whitelisted() -> None:
    poll = make_poll({"kind": "open", "expect": {"kind": "scalar", "exact": "__import__('os').getcwd()", "latex": "",
                                                 "spoken": ""}})
    with pytest.raises(ValueError):
        judge(poll, text="二十九")


def test_unclear_sentence() -> None:
    assert UNCLEAR_SAY == "你能说一下算出来的数吗？"


def test_degrees_only_when_the_slot_is_in_degrees() -> None:
    # an angle kept in radians: 一百二十 (no 度) may be degrees said without the unit (FIX6 #8): 2π/3; 六十 is not
    assert judge(POLLS["rad2pi3"], text="一百二十").outcome == "right"
    assert judge(POLLS["rad2pi3"], text="六十").outcome == "wrong"
    assert judge(POLLS["deg120"], text="一百二十").outcome == "right"
