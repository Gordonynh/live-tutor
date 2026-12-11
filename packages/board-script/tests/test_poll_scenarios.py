"""WP6-B with the real kernel and vet layer: the hand-written sample ``p03-poll`` and the scripted v0.6 model scenarios
(``tutor.testing.scenarios_v06``) compile as the scenarios say; the dual-differ poll is refused (P1, revision 1)
and compiles once dropped. Skipped when the kernel or the tutor package is not importable."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from contracts import AnchorIndex, LessonScheme

from boardscript import ScriptError, compile_detailed, parse
from boardscript.poll import answer_leaks, drop_polls, scheme_without_polls, trim_answers
from boardscript_testkit import GOLDEN, SCRIPTS

kernel_mod = pytest.importorskip("kernel")
v06 = pytest.importorskip("tutor.testing.scenarios_v06")


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


def compile_case(sc, src: str, real, **kw):
    scheme = LessonScheme.model_validate_json(sc.answers["scheme"][0])
    return compile_detailed(src, real, problem_text=sc.problem, scheme=scheme, **kw)


def test_p03_poll_with_the_real_kernel(real):
    a = AnchorIndex.model_validate(json.loads((GOLDEN / "d3.index.json").read_text(encoding="utf-8")))
    out = compile_detailed((SCRIPTS / "p03-poll.bs").read_text(encoding="utf-8"), real, a)
    assert [(p.id, p.key.slot) for p in out.lesson.polls] == [("k1", "G.x1"), ("k2", "G.down")]
    assert answer_leaks(trim_answers(out.lesson), out.lesson) == []


@pytest.mark.parametrize("name", ["series_poll", "choice_poll", "rewrites"])
def test_scenarios_that_pass_at_once(name, real):
    sc = v06.scenario(name)
    out = compile_case(sc, sc.answers["script"][0], real)
    final = SimpleNamespace(status="ready", lesson=out.lesson)
    assert v06.verify_polls(sc, final) == []


@pytest.mark.parametrize("name", ["poll_leak_then_fix", "poll_late_then_fix"])
def test_scenarios_whose_first_script_is_repaired(name, real):
    sc = v06.scenario(name)
    first, second = sc.answers["script"]
    with pytest.raises(ScriptError) as e:
        compile_case(sc, first, real)
    text = str(e.value)
    assert all(d in text for d in sc.want.diag)
    out = compile_case(sc, second, real)
    assert v06.verify_polls(sc, SimpleNamespace(status="ready", lesson=out.lesson)) == []


def test_the_dual_differ_poll_is_refused_then_dropped(real):
    toolchain = pytest.importorskip("tutor.prep.toolchain")
    sc = v06.scenario("poll_dual_differ")
    src = sc.answers["script"][0]
    marked = toolchain.DualKernel(real, toolchain.DualMark(fig="W", fact="s10", result="differ"))
    with pytest.raises(ScriptError) as e:
        compile_case(sc, src, marked)
    assert "[规则P1]" in str(e.value) and "W.s10 没有被独立确认" in str(e.value)
    scheme = LessonScheme.model_validate_json(sc.answers["scheme"][0])
    out = compile_detailed(drop_polls(parse(src), ["k1"]), marked, problem_text=sc.problem,
                           scheme=scheme_without_polls(scheme, ["b3"]))
    assert out.lesson.polls == []


def test_streamed_compile_of_the_poll_stanza(real):
    sc = v06.scenario("series_poll")
    src = sc.answers["script"][0]
    cut = src[:src.index("stanza b3 ")] + "qa _fallback\n> 这个问题我先记下来，我们接着往下讲。\n"
    out = compile_case(sc, cut, real, partial=True)
    assert [st.id for st in out.lesson.stanzas] == ["b1", "b2"] and [p.id for p in out.lesson.polls] == ["k1"]
    assert dict(sc.want.stream) == {"b2": ("k1",)}


def test_registering_the_scenarios():
    table: dict = {}
    v06.register(table, "默认的问题")
    assert set(v06.NAMES) <= set(table)
    assert table["series_poll"]["problem"].startswith("已知等差数列")


def test_the_script_prompt_teaches_polls_and_rewrites():
    prompts = pytest.importorskip("tutor.prep.prompts")
    from tutor.testing.scenarios_v05 import classify

    text = prompts.prompt("script").render(mode="M", cheatsheet="C", rules="R", example="E")
    for want in ("poll k1 after=b2 open expect=", "opt B {=W.s2} why=", "**紧接着**", "**P1**", "**P2**", "**P3**",
                 "**P4**", "@n swap #标签 := 新内容", "@n wipe #标签", "@0 page"):
        assert want in text
    assert classify(text) == "script"  # the mock still recognises the step
