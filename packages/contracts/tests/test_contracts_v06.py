"""v0.6 contracts (docs/V05-ARCH.md §3.4, §3.5, §4.4, §5.4, §7; handoff docs/handoff/V06-A.md): polls and the
answer that never leaves the server, the choice card and the board rewrites, the new session messages and
``turn``, the prep event ``stanza.ready``. New fields are left out of the JSON at their default, so every
earlier lesson and message keeps its bytes."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "golden"
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"

UP = TypeAdapter(c.UpMsg)
DOWN = TypeAdapter(c.DownMsg)
OP = TypeAdapter(c.Op)


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def utt(uid: str, say: str, ops: list | None = None) -> dict:
    return {"id": uid, "say": say, "audio": None, "dur": 1200, "timing": "interp", "times": [[0, len(say), 0, 1200]],
            "ops": ops or []}


def lesson(**kw) -> dict:
    return {"v": 1, "id": "x", "title": "t", "column_w": 560, "warnings": [], "materials": {}, "figs": {},
            "stanzas": [{"id": "b4", "title": "通项", "utts": [utt("b4.u1", "通项是三n减一。")]}], "qas": [], **kw}


VALUE_29 = {"kind": "scalar", "exact": "29", "latex": "29", "spoken": "二十九"}

OPEN_POLL = {  # the server's copy: everything filled
    "id": "k1", "after": "b4", "kind": "open", "wait_ms": 30000,
    "ask": [utt("poll.k1.ask.u1", "那你来算一下，第十项是多少？")],
    "hint": [utt("poll.k1.hint.u1", "提示一下：把十代进通项公式。")],
    "right": [utt("poll.k1.right.u1", "对，就是二十九。",
                  [{"id": "poll.k1.right.u1.1", "at": 2, "t": 300, "dur": 900, "k": "math", "tex": "a_{10}=29"}])],
    "reveal": [utt("poll.k1.reveal.u1", "我们一起算：三乘十减一，等于二十九。")],
    "key": {"expect": VALUE_29, "slot": "W.a10"},
}

OPTS = [{"letter": "A", "tex": "(1,3)", "spoken": "一到三的开区间"},
        {"letter": "B", "tex": "(-\\infty,1)\\cup(3,+\\infty)", "spoken": "负无穷到一并三到正无穷"},
        {"letter": "C", "tex": "(-1,4)", "spoken": "负一到四的开区间"}]
CARD = {"id": "poll.k2.ask.u1.1", "at": 0, "t": 0, "dur": 2400, "k": "poll", "poll": "k2",
        "stem": [{"t": "text", "s": "解集是？"}], "opts": OPTS}
CHOICE_POLL = {
    "id": "k2", "after": "b4", "kind": "choice", "wait_ms": 45000,
    "ask": [utt("poll.k2.ask.u1", "这个不等式的解集是哪一个？", [CARD])],
    "hint": [utt("poll.k2.hint.u1", "再看看开口方向。")],
    "opts": OPTS,
    "right": [utt("poll.k2.right.u1", "选对了。")],
    "reveal": [utt("poll.k2.reveal.u1", "正确的是 A。")],
    "key": {"expect": {"kind": "interval", "exact": "Interval.open(1, 3)", "latex": "(1,3)", "spoken": "一到三的开区间"},
            "slot": "W.s", "letter": "A",
            "opts": {"A": {"kind": "interval", "exact": "Interval.open(1, 3)", "latex": "(1,3)", "spoken": "…"},
                     "B": {"kind": "interval", "exact": "Union(…)", "latex": "…", "spoken": "…"},
                     "C": {"kind": "interval", "exact": "Interval.open(-1, 4)", "latex": "(-1,4)", "spoken": "…"}},
            "why": {"B": "把不等号方向弄反了", "C": "忘了开口方向"}},
}


def trimmed(raw: dict) -> dict:
    """What GET /api/lessons/{id} serves (WP6-B's export does this; here only to test the contract allows it)."""
    out = json.loads(json.dumps(raw))
    for p in out.get("polls", []):
        for secret in ("key", "right", "reveal"):
            p.pop(secret, None)
    return out


# ------------------------------------------------------------------ defaults keep the old bytes


@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04", "p05", "p06", "p08", "p09"])
def test_golden_lessons_round_trip_unchanged(pid):
    text = (GOLDEN / f"{pid}.lesson.json").read_text(encoding="utf-8")
    raw = json.loads(text)
    les = c.Lesson.model_validate(raw)
    assert les.polls == [] and les.speed is None
    assert les.model_dump(mode="json") == raw
    dumped = les.model_dump_json()
    for key in ('"polls"', '"speed"', '"k":"poll"', '"k":"swap"', '"k":"wipe"', '"k":"page"'):
        assert key not in dumped, key


def test_messages_without_turn_keep_their_bytes():
    for raw in ({"t": "ruling", "verdict": "commit", "text": "为什么", "reason": None, "qa": "q1"},
                {"t": "turn.end", "resume": {"stanza": "b2", "utt": "b2.u3"}},
                {"t": "live.utt", "seq": 0, "utt": utt("qa.live1.u1", "因为……")}):
        msg = DOWN.validate_python(raw)
        assert msg.turn is None
        assert msg.model_dump(mode="json") == raw


# ------------------------------------------------------------------ polls


def test_server_copy_of_a_lesson_with_polls():
    les = c.Lesson.model_validate(lesson(polls=[OPEN_POLL, CHOICE_POLL]))
    k1, k2 = les.polls
    assert k1.key.expect.exact == "29" and k1.key.slot == "W.a10" and k1.key.letter is None
    assert k2.key.letter == "A" and k2.key.why == {"B": "把不等号方向弄反了", "C": "忘了开口方向"}
    assert [o.letter for o in k2.opts] == ["A", "B", "C"]
    assert isinstance(k2.ask[0].ops[0], c.OpPoll)
    assert les.model_dump(mode="json")["polls"][0] == OPEN_POLL  # round trip, nothing lost
    assert "opts" not in les.model_dump(mode="json")["polls"][0]  # open poll: no options key


def test_the_page_copy_validates_and_holds_no_answer():
    raw = trimmed(lesson(polls=[OPEN_POLL, CHOICE_POLL]))
    les = c.Lesson.model_validate(raw)
    assert all(p.key is None and p.right == [] and p.reveal == [] for p in les.polls)
    text = les.model_dump_json()
    assert les.model_dump(mode="json") == raw
    for secret in ('"key"', '"right"', '"reveal"', '"expect"', '"letter":"A","tex":"(1,3)","spoken":"一到三的开区间","right"',
                   "二十九", "29", "把不等号方向弄反了", "poll.k1.right", "poll.k1.reveal"):
        assert secret not in text, secret
    jsonschema.validate(raw, schema("lesson"))


def test_option_and_card_carry_no_right_flag():
    assert set(c.PollOpt.model_fields) == {"letter", "tex", "spoken"}
    assert set(c.OpPoll.model_fields) - set(c.OpBase.model_fields) == {"k", "poll", "stem", "opts"}
    with pytest.raises(ValidationError):
        c.PollOpt.model_validate({"letter": "A", "tex": "1", "spoken": "一", "right": True})


def test_poll_value_degrees_flag_is_left_out_when_false():
    assert "deg" not in c.PollValue.model_validate(VALUE_29).model_dump()
    assert c.PollValue.model_validate({**VALUE_29, "deg": True}).model_dump()["deg"] is True


def test_poll_kind_is_open_or_choice():
    with pytest.raises(ValidationError):
        c.Poll.model_validate({**OPEN_POLL, "kind": "free"})


# ------------------------------------------------------------------ ops


def op(**kw) -> dict:
    return {"id": "b4.u1.2", "at": 3, "t": 400, "dur": 900, **kw}


def test_swap_wipe_page():
    swap = OP.validate_python(op(k="swap", tag="k1", tex="a_n=3n-1", vet="ok"))
    assert isinstance(swap, c.OpSwap) and swap.runs is None
    assert swap.model_dump(mode="json") == op(k="swap", tag="k1", tex="a_n=3n-1", vet="ok")
    text = OP.validate_python(op(k="swap", tag="k2", runs=[{"t": "text", "s": "所以"}, {"t": "math", "s": "d=3"}]))
    assert text.tex is None and "tex" not in text.model_dump()
    wipe = OP.validate_python(op(k="wipe", tag="k1"))
    assert isinstance(wipe, c.OpWipe) and wipe.model_dump(mode="json") == op(k="wipe", tag="k1")
    page = OP.validate_python(op(k="page"))
    assert isinstance(page, c.OpPage) and page.model_dump(mode="json") == op(k="page")
    with pytest.raises(ValidationError):
        OP.validate_python(op(k="wipe"))  # a wipe names its block


def test_card_round_trips_through_the_union():
    card = OP.validate_python(CARD)
    assert isinstance(card, c.OpPoll) and card.poll == "k2" and card.opts[1].letter == "B"
    assert OP.validate_json(card.model_dump_json()) == card


# ------------------------------------------------------------------ session


def test_up_messages():
    said = UP.validate_python({"t": "reply", "poll": "k1", "text": "二十九", "via": "speech"})
    assert isinstance(said, c.Reply) and said.pick is None
    assert said.model_dump(mode="json") == {"t": "reply", "poll": "k1", "text": "二十九", "via": "speech"}
    tap = UP.validate_python({"t": "reply", "poll": "k2", "pick": "B", "via": "tap"})
    assert tap.text is None and "text" not in tap.model_dump()
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "reply", "poll": "k2", "pick": "B", "via": "click"})
    late = UP.validate_python({"t": "poll.timeout", "poll": "k1", "n": 2})
    assert isinstance(late, c.PollTimeout) and late.n == 2
    pos = UP.validate_python({"t": "pos", "stanza": "b4", "utt": "poll.k1.ask.u1", "ms": 2100, "state": "polling"})
    assert pos.state == "polling"


def test_poll_result():
    hint = DOWN.validate_python({"t": "poll.result", "poll": "k1", "outcome": "wrong", "play": "hint", "tries": 1})
    assert isinstance(hint, c.PollResult) and hint.utts is None and hint.pick is None
    assert set(hint.model_dump()) == {"t", "poll", "outcome", "play", "tries"}
    reveal = DOWN.validate_python({"t": "poll.result", "poll": "k2", "outcome": "wrong", "play": "reveal", "tries": 2,
                                   "pick": "C", "utts": [CHOICE_POLL["reveal"][0]]})
    assert reveal.utts[0].id == "poll.k2.reveal.u1" and reveal.pick == "C"
    for outcome in ("right", "wrong", "unclear", "question", "skipped", "timeout"):
        DOWN.validate_python({"t": "poll.result", "poll": "k1", "outcome": outcome, "play": "none", "tries": 0})
    with pytest.raises(ValidationError):
        DOWN.validate_python({"t": "poll.result", "poll": "k1", "outcome": "late", "play": "none", "tries": 0})


def test_tutor_state_notice_and_turns():
    assert DOWN.validate_python({"t": "tutor.state", "state": "thinking"}).state == "thinking"
    with pytest.raises(ValidationError):
        DOWN.validate_python({"t": "tutor.state", "state": "listening"})
    for code in ("model_fallback", "vet_cut", "tts_silent", "stt_degraded", "prep_tail"):
        assert DOWN.validate_python({"t": "notice", "code": code, "text": "这一句换成了预备好的回答"}).code == code
    with pytest.raises(ValidationError):
        DOWN.validate_python({"t": "notice", "code": "other", "text": "x"})
    ruling = DOWN.validate_python({"t": "ruling", "verdict": "commit", "text": "为什么", "qa": None, "turn": 3})
    assert ruling.turn == 3
    assert DOWN.validate_python({"t": "live.utt", "seq": 1, "utt": utt("qa.live3.u2", "所以"), "turn": 3}).turn == 3
    assert DOWN.validate_python({"t": "turn.end", "resume": None, "turn": 3}).model_dump()["turn"] == 3


def test_no_session_message_can_carry_a_poll_answer():
    for stem in ("up-msg", "down-msg"):
        text = json.dumps(schema(stem))
        assert "PollKey" not in text and "PollValue" not in text and '"expect"' not in text, stem


def test_brain_context_has_poll_fields():
    pytest.importorskip("tutor")
    from tutor.voice.brain import AskContext

    ctx = AskContext(session="s", lesson_id="p03", via="typed")
    assert ctx.poll is None and ctx.tries == 0
    assert AskContext(session="s", lesson_id="p03", via="speech", poll="k1", tries=1).poll == "k1"


# ------------------------------------------------------------------ rest


def test_stanza_ready_carries_a_page_copy():
    raw = {"stanza": "b4", "lesson": trimmed(lesson(polls=[OPEN_POLL]))}
    ev = c.StanzaReady.model_validate(raw)
    assert ev.stanza == "b4" and ev.lesson.polls[0].key is None
    jsonschema.validate(raw, schema("stanza-ready"))


def test_speed_package():
    les = c.Lesson.model_validate(lesson(speed=1.25))
    assert les.model_dump()["speed"] == 1.25


# ------------------------------------------------------------------ generated files


def test_generated_files_are_fresh():
    assert gen.main(["--check"]) == 0


def test_ts_has_the_new_types():
    ts = TS.read_text(encoding="utf-8")
    for name in ("Poll", "PollOpt", "PollKey", "PollValue", "OpPoll", "OpSwap", "OpWipe", "OpPage", "Reply",
                 "PollTimeout", "PollResult", "TutorState", "Notice", "StanzaReady"):
        assert f"export interface {name} {{" in ts, name
    for alias in ("PollKind", "PollOutcome", "PollPlay", "NoticeCode"):
        assert f"export type {alias} = " in ts, alias
    assert '"polling"' in ts.split("export type PlayState = ", 1)[1].split(";", 1)[0]
    down = ts.split("export type DownMsg = ", 1)[1].split(";", 1)[0]
    assert all(n in down for n in ("PollResult", "TutorState", "Notice"))
    up = ts.split("export type UpMsg = ", 1)[1].split(";", 1)[0]
    assert "Reply" in up and "PollTimeout" in up


def test_schemas_accept_examples():
    jsonschema.validate({"t": "reply", "poll": "k2", "pick": "B", "via": "tap"}, schema("up-msg"))
    jsonschema.validate({"t": "poll.timeout", "poll": "k1", "n": 1}, schema("up-msg"))
    jsonschema.validate({"t": "poll.result", "poll": "k1", "outcome": "right", "play": "right", "tries": 0,
                         "utts": [OPEN_POLL["right"][0]]}, schema("down-msg"))
    jsonschema.validate({"t": "notice", "code": "prep_tail", "text": "这节课先讲到这里"}, schema("down-msg"))
    jsonschema.validate(lesson(polls=[OPEN_POLL, CHOICE_POLL]), schema("lesson"))
