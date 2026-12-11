"""Pacing check (``boardscript.lint.pacing``; docs/V05-ARCH.md §5.2 step 3, TEACH §7.3 rule 2, §7.5): more than two
writing ops on one cue, three blocks written at once, a board line that would end more than 1.5 s after its
sentence, and a sentence longer than 20 s once baked."""

from __future__ import annotations

import boardscript
from boardscript import compile, parse
from boardscript.errors import Diag
from boardscript.lint import CUE_MAX, LAG_MS, LONG_MS, OVERLAP_MAX, TAG, TOO_FAST, pacing, script_lines
from contracts import Lesson, Poll, TtsResult, TtsWord, Utt
from contracts.lesson import Op
from pydantic import TypeAdapter

OP = TypeAdapter(Op)


def op(k: str, i: int = 1, at: int = 0, uid: str = "b1.u1", **body):
    defaults = {"text": {"role": "derive", "runs": [{"t": "text", "s": "所以"}]}, "math": {"tex": "a+b=c"},
                "fig.pulse": {"fig": "F", "ents": ["P"]}, "wipe": {"tag": "k1"}, "page": {}}[k]
    return OP.validate_python({"id": f"{uid}.{i}", "at": at, "t": 0, "dur": 0, "k": k, **{**defaults, **body}})


def utt(ops, say: str = "这一句话足够长，长到每个动作都能用满它的时间，后面还有很多很多很多字。", uid: str = "b1.u1") -> Utt:
    return Utt(id=uid, say=say, audio=None, dur=0, timing="interp", times=[], ops=list(ops))


def lesson(stanzas=None, polls=None) -> Lesson:
    return Lesson.model_validate({"v": 1, "id": "t", "title": "t", "column_w": 560, "warnings": [], "materials": {},
                                  "figs": {}, "stanzas": stanzas or [], "qas": [{"id": "_fallback", "triggers": [], "utts": []}],
                                  "polls": polls or []})


def poll() -> Poll:
    def group(name: str) -> list[Utt]:
        return [utt([op("math", 1, at=2, uid=f"poll.k1.{name}.u1")], say="对，就是二十九。", uid=f"poll.k1.{name}.u1")]
    return Poll(id="k1", after="b1", kind="open", wait_ms=30000, ask=group("ask"), hint=group("hint"),
                right=group("right"), reveal=group("reveal"))


def stanza(*utts: Utt) -> dict:
    return {"id": "b1", "title": "一", "utts": list(utts)}


def test_constants():
    assert (CUE_MAX, OVERLAP_MAX, LAG_MS, LONG_MS) == (2, 3, 1500, 20000)


def test_the_hand_written_lessons_pass(pid, source, kernel, anchors):
    src = source(pid)
    assert pacing(compile(src, kernel(pid), anchors(pid)), parse(src)) == []


def test_three_writing_ops_on_one_cue_are_an_error_on_the_third_line(source, kernel, anchors, mutate):
    src, line = mutate(source(), "@3 show F.DE", "@2 show F.DE")
    diags = pacing(compile(src, kernel(), anchors()), parse(src))
    assert [(d.line, d.severity) for d in diags] == [(line, "error")]
    assert diags[0].msg.startswith(TAG) and "3 个写字动作" in diags[0].msg and "show F.DE" in diags[0].msg
    soft = pacing(compile(src, kernel(), anchors()), parse(src), strict=False)
    assert [(d.line, d.severity) for d in soft] == [(line, "warning")]


def test_ops_without_the_pen_do_not_count_on_a_cue():
    u = utt([op("text", 1), op("math", 2), op("fig.pulse", 3), op("wipe", 4), op("page", 5)])
    assert pacing(lesson(stanzas=[stanza(u)])) == []


def test_three_blocks_at_once_are_too_fast_for_the_speech():
    say = "我们看这一步，然后马上看下一步，最后再看结论。"
    u = utt([op("math", 1, at=0, tex="x" * 30), op("math", 2, at=2, tex="y" * 30), op("math", 3, at=4, tex="z" * 30)], say=say)
    diags = pacing(lesson(stanzas=[stanza(u)]))
    assert len(diags) >= 1 and all(d.severity == "error" for d in diags)
    assert TOO_FAST in diags[0].msg and "3 块板书同时在写" in diags[0].msg
    two = utt([op("math", 1, at=0, tex="x" * 30), op("math", 2, at=2, tex="y" * 30)], say=say)
    assert not any("同时在写" in d.msg for d in pacing(lesson(stanzas=[stanza(two)])))


def test_a_board_line_far_behind_its_sentence_is_too_fast():
    say = "所以结果是这样。"
    u = utt([op("math", 1, at=2, tex=r"x=\dfrac{a+b+c+d+e+f+g+h+i+j}{k+l+m+n+o+p+q+r+s+t+u+v+w}")], say=say)
    diags = pacing(lesson(stanzas=[stanza(u)]))
    assert len(diags) == 1 and TOO_FAST in diags[0].msg and "说完" in diags[0].msg
    short = utt([op("math", 1, at=2, tex="x=1")], say=say)
    assert pacing(lesson(stanzas=[stanza(short)])) == []


def test_the_lag_counts_the_pen_held_by_the_sentence_before():
    say = "先看这几个点。"
    names = [chr(ord("A") + i) for i in range(15)]  # 15 labels: floor 15 × 60 / 0.3 = 3000 ms
    show = OP.validate_python({"id": "b1.u1.1", "at": len(say) - 1, "t": 0, "dur": 0, "k": "fig.show", "fig": "F",
                               "ents": names})
    second = utt([op("text", 1, at=0, uid="b1.u2")], say="好。", uid="b1.u2")
    diags = pacing(lesson(stanzas=[stanza(utt([show], say=say), second)]))
    assert len(diags) == 1 and TOO_FAST in diags[0].msg and "「所以」" in diags[0].msg  # waits for the pen, ends late
    assert pacing(lesson(stanzas=[stanza(second)])) == []


def test_a_long_sentence_is_a_warning_even_when_strict():
    u = utt([op("text")], say="很长的一句话，" * 20)
    diags = pacing(lesson(stanzas=[stanza(u)]))
    assert len(diags) == 1 and diags[0].severity == "warning" and "超过 20 秒" in diags[0].msg
    assert pacing(lesson(stanzas=[stanza(utt([op("text")], say="很长的一句话，" * 10))])) == []


def test_voiced_timing_is_used_when_given():
    say = "所以结果是这样的一个式子。"
    u = utt([op("math", 1, at=2, tex="x" * 30)], say=say)
    ls = lesson(stanzas=[stanza(u)])
    assert pacing(ls) == []  # silent: 2.7 s of writing from 0.4 s in a 2.9 s sentence
    fast = TtsResult(audio=b"", dur=900, words=[TtsWord(text="所以结果是这样的一个式子", t0=0, t1=900)])
    assert [d for d in pacing(ls, tts={"b1.u1": fast}) if TOO_FAST in d.msg]  # read in 0.9 s


def test_poll_sentences_are_checked_too():
    p = poll()
    crowded = p.ask[0].model_copy(update={"ops": [op("math", i, at=2, uid="poll.k1.ask.u1") for i in (1, 2, 3)]})
    ls = lesson(stanzas=[stanza(utt([op("text")]))], polls=[p.model_copy(update={"ask": [crowded]})])
    diags = pacing(ls)
    assert len(diags) == 1 and "3 个写字动作" in diags[0].msg


def test_script_lines_follow_the_compiler_ids(source):
    src = source()
    lines = script_lines(parse(src))
    text = src.splitlines()
    assert text[lines["b3.u1"] - 1].startswith("> 第二问求二面角")
    assert text[lines["qa.q1.u1"] - 1].startswith(">")
    assert all(text[n - 1].startswith(">") for n in lines.values())
    poll_src = src.replace("\nqa q1 ", "\npoll k1 after=b4 open expect={=F.be}\n> 你来算一下 BE 是多少？\n+ 对。\n- 想想对称性。\n"
                                       "= 是{=F.be}。\n\nqa q1 ", 1)
    plines = script_lines(parse(poll_src))
    ptext = poll_src.splitlines()
    assert [ptext[plines[f"poll.k1.{g}.u1"] - 1][0] for g in ("ask", "right", "hint", "reveal")] == [">", "+", "-", "="]


def test_the_package_name_lint_is_still_the_compiler_function():
    import boardscript.lint  # noqa: F401  (loaded with bake, before the package binds the name to the function)

    assert boardscript.lint.__module__ == "boardscript.compiler"
    from boardscript import lint

    assert lint is boardscript.lint


def test_diagnostics_are_line_ordered_diags(source, kernel, anchors, mutate):
    src, _ = mutate(source(), "@3 show F.DE", "@2 show F.DE")
    src, _ = mutate(src, r"@1 jot derive := $\angle BED$ 是二面角", r"@1 show F.BD" + "\n" + r"@1 jot derive := $\angle BED$ 是二面角")
    diags = pacing(compile(src, kernel(), anchors()), parse(src))
    assert all(isinstance(d, Diag) for d in diags) and [d.line for d in diags] == sorted(d.line for d in diags)
    assert len(diags) == 2
