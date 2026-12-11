"""FIX5 (v0.5 review) through the real prep pipeline (``prepare``) with scripted model answers, the real
compiler, kernel and vet layer: the script step cannot rewrite the agreed calc (#3), there is always a
second reading when there is a calc (#4), a repair round never makes the readings "agree" by copying (#5),
the late reading compares one answer (#11), ``!unsupported`` in any spelling (#15) and the cut path keeps
the rule-2 checks (#13)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from tutor.modelport.provider import ProviderModel
from tutor.prep.generate import StepFailed, Unsupported, assemble, check_figs, cut_script
from tutor.prep.materials import MaterialSource, text_material
from tutor.prep.pipeline import PrepDeps, prepare
from tutor.prep.toolchain import DualMark, ScriptError, load_toolchain, mark_dual
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import SilentTts

G01 = v05.load_cases()["g01"]
WRONG_FIG = G01.fig.replace("func a(n) = 2 + 3*(n - 1)", "func a(n) = 2 + 3*n").replace("  check a10 == 29\n", "")
GOOD_DUAL = G01.dual
MISREAD = "fig V calc\n  var n int > 0\n  func b(n) = 2 + 3*n\n  ask goal = sum(b(k), k, 1, 10)\n"  # 185


def wrong_script() -> str:
    """g01's script for the misread calc a(n) = 2 + 3n (a_10 = 32, S_10 = 185), fig block included."""
    s = G01.script
    for old, new in [
        ("func a(n) = 2 + 3*(n - 1)", "func a(n) = 2 + 3*n"), ("  check a10 == 29\n", ""),
        ("@1 eq := a_n=2+3(n-1)=3n-1", "@1 eq := a_n=2+3n"),
        ("> 代入首项和公差，@1通项是三 n 减一。", "> 代入首项和公差，@1通项是二加三 n。"),
        ("@1 eq #c2 := a_{10}=3\\times10-1=29", "@1 eq #c2 := a_{10}=2+3\\times10=32"),
        ("@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=155", "@1 eq #c3 := S_{10}=\\frac{10\\times(5+32)}{2}=185"),
        ("@1 eq #c4 := 2+5+8+11+14+17+20+23+26+29=155", "@1 eq #c4 := 5+8+11+14+17+20+23+26+29+32=185"),
        ("@1 jot conclusion := $a_{10}=29$，$S_{10}=155$", "@1 jot conclusion := $a_{10}=32$，$S_{10}=185$"),
        ("@1 eq := S_n=\\frac{n(a_1+a_n)}{2}", "@1 eq := S_n=\\frac{n(a(1)+a_n)}{2}"),
        ("@1 eq #c1 := a_n=a_1+(n-1)d", "@1 eq #c1 := a_n=2+nd"),
        ("@1 jot derive := 已知 $a_1=2$，**公差** $d=3$", "@1 jot derive := 已知首项是 2，**公差** $d=3$"),
    ]:
        assert old in s, old
        s = s.replace(old, new)
    return s


def offline(folder: Path) -> MaterialSource:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    return MaterialSource("http://ingest.invalid", folder, client=httpx.AsyncClient(transport=httpx.MockTransport(down)))


def run(tmp_path: Path, answers: dict, problem: str = G01.problem, name: str = "fx5"):
    sc = v05.Scenario(name, problem, answers)
    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=FakeChat(sc.chat))
    deps = PrepDeps(model=ProviderModel(hub), toolchain=load_toolchain(), tts=SilentTts(), materials=offline(tmp_path),
                    lessons_dir=tmp_path, package_meta=True)
    final = asyncio.run(prepare(name, deps, text=problem))
    folder = tmp_path / name
    lesson = json.loads((folder / "lesson.json").read_text()) if (folder / "lesson.json").is_file() else None
    meta = json.loads((folder / "meta.json").read_text()) if (folder / "meta.json").is_file() else {}
    return final, lesson, meta, sc


def ticked(lesson: dict | None) -> list[str]:
    out = []
    for st in (lesson or {}).get("stanzas", []):
        for u in st["utts"]:
            for op in u["ops"]:
                if op.get("vet") == "ok":
                    out.append(op.get("tex") or "".join(r["s"] for r in op.get("runs") or []))
    return out


# ---------------------------------------------------------------- #3


def test_assemble_drops_the_models_fig_blocks_when_asked():
    head = "lesson g 讲题\nuse D1\n\nfig W calc\n  var n int > 0\n  ask a = value(1)\n"
    out = "lesson x\nuse D1\nfig W calc\n  var n int > 0\n  ask a = value(2)\n\nstanza b1 读题\n> 好。\n"
    got = assemble(head, out, keep_figs=False)
    assert "value(1)" in got and "value(2)" not in got and got.count("fig W calc") == 1 and "stanza b1" in got
    assert "value(2)" in assemble(head, out)  # the exact tier keeps the old behaviour


def test_a_compiled_answer_other_than_the_agreed_one_is_differ():
    res = load_toolchain().evaluate_figs(G01.fig)["W"]
    same = mark_dual(res, DualMark("W", "s10", "agree", "155"))
    assert same.fig.dual == "agree" and same.facts["s10"].vet != "open"
    other = mark_dual(res, DualMark("W", "s10", "agree", "185"))
    assert other.fig.dual == "differ" and (other.facts["s10"].vet, other.facts["s10"].vet_why) == ("open", "model")


def test_the_script_step_cannot_rewrite_the_calc_the_readings_agreed_on(tmp_path):
    answers = dict(v05.case_answers(G01))
    answers["script"] = (wrong_script(),)
    final, lesson, meta, sc = run(tmp_path, answers)
    # the checked calc (155) stays; the board's 32 / 185 lines are bad against it: never a tick for 185
    assert not any("185" in t or "32" in t for t in ticked(lesson))
    if lesson is not None:
        assert "2 + 3*(n - 1)" in json.dumps(lesson["figs"]["W"]) or lesson["figs"]["W"].get("dual") == "agree"
    assert sc.repairs["script"] >= 1


# ---------------------------------------------------------------- #4


def test_a_null_answer_is_a_scheme_error_in_the_general_tier_with_a_calc():
    from tutor.prep.scheme import check_scheme
    from contracts import LessonScheme

    results = load_toolchain().evaluate_figs(WRONG_FIG)
    scheme = LessonScheme.model_validate_json(G01.scheme.replace('"answer": "W.s10"', '"answer": null'))
    assert any("answer 不能是 null" in d for d in check_scheme(scheme, results, G01.problem, "general"))
    assert not any("answer 不能是 null" in d for d in check_scheme(scheme, {}, G01.problem, "general"))


@pytest.mark.parametrize("scheme", ["null_answer", "dropped"])
def test_a_calc_without_check_and_without_a_scheme_answer_is_still_read_twice(tmp_path, scheme):
    answers = dict(v05.case_answers(G01))
    answers["fig"] = (WRONG_FIG,)
    answers["scheme"] = ("not json",) if scheme == "dropped" else (G01.scheme.replace('"answer": "W.s10"', '"answer": null'),)
    answers["script"] = (wrong_script(),)
    final, lesson, meta, sc = run(tmp_path, answers)
    assert sc.calls["dual"] >= 1
    assert meta.get("dual") == "differ" and final.dual == "differ"
    assert not any("185" in t for t in ticked(lesson))  # the misread answer is never ticked


# ---------------------------------------------------------------- #5


def test_a_repair_that_copies_the_second_reading_is_confirmed_by_a_fresh_one(tmp_path):
    answers = dict(v05.case_answers(G01))
    answers["fig"] = (G01.fig, WRONG_FIG)  # correct first, then the repair writes the misread calc
    answers["dual"] = (MISREAD, GOOD_DUAL)  # the first reading misreads; a fresh, independent one does not
    answers["script"] = (wrong_script(),)
    final, lesson, meta, sc = run(tmp_path, answers)
    assert sc.calls["dual"] == 2 and sc.repairs["fig"] == 1
    assert meta.get("dual") == "differ"
    assert not any("185" in t for t in ticked(lesson))
    repair = [m for m in sc.log if m == ("fig", True)]
    assert repair


def test_the_repair_round_does_not_see_the_second_reading(tmp_path):
    answers = dict(v05.case_answers(G01))
    answers["dual"] = (MISREAD,)
    answers["fig"] = (G01.fig, G01.fig)
    seen: list[str] = []
    sc = v05.Scenario("fx5", G01.problem, answers)

    def chat(req):
        if any(m.role == "assistant" for m in req.messages):
            seen.append(req.messages[-1].text)
        return sc.chat(req)

    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=FakeChat(chat))
    deps = PrepDeps(model=ProviderModel(hub), toolchain=load_toolchain(), tts=SilentTts(), materials=offline(tmp_path),
                    lessons_dir=tmp_path, package_meta=True)
    final = asyncio.run(prepare("fx5", deps, text=G01.problem))
    assert final.status == "ready" and final.dual == "differ"
    fig_repair = next(t for t in seen if "[双路]" in t)
    assert "185" not in fig_repair and "fig V calc" not in fig_repair and "b(n)" not in fig_repair


# ---------------------------------------------------------------- #11


def test_the_late_reading_is_compared_with_the_checked_answer_only(tmp_path):
    case = v05.FACTORIES["unsupported"]()
    answers = dict(case.answers)
    answers["dual"] = (GOOD_DUAL,)  # reads S_10 = 155; the script's calc checks a10 = 29
    final, lesson, meta, sc = run(tmp_path, answers)
    assert final.status == "ready" and meta.get("dual") == "differ"  # 155 is another ask, not the answer
    answers["dual"] = (v05.DUAL_A10,)
    final, lesson, meta, sc = run(tmp_path, answers, name="fx5b")
    assert final.status == "ready" and meta.get("dual") == "agree"


# ---------------------------------------------------------------- #15


@pytest.mark.parametrize("line", ["！unsupported 数列求和", "`!unsupported 数列求和`", "  ！ｕｎｓｕｐｐｏｒｔｅｄ 数列求和",
                                  "!unsupported 数列求和"])
def test_unsupported_in_any_spelling_routes_without_repair(line):
    with pytest.raises(Unsupported) as e:
        check_figs(load_toolchain(), line + "\n", text_material(G01.problem), G01.problem, True)
    assert e.value.reason == "数列求和"


# ---------------------------------------------------------------- #13


def test_the_cut_path_keeps_the_rule_2_checks():
    bad = G01.script.replace("2+5+8+11+14+17+20+23+26+29=155", "2+5+8+11+14+17+20+23+26+29=154")
    bad = bad.replace("brief 代入通项公式求第十项", "brief 第十项是28")
    tc = load_toolchain()
    bundle = text_material(G01.problem)
    with pytest.raises(ScriptError) as e:
        tc.compile(bad, {"D1": bundle}, problem_text=G01.problem, strict=True)
    failed = StepFailed("script", e.value.diagnostics, bad)
    with pytest.raises(StepFailed):
        cut_script(tc, failed, bundle, G01.problem, None, None)
    ok = bad.replace("brief 第十项是28", "brief 代入通项公式求第十项")
    with pytest.raises(ScriptError) as e:
        tc.compile(ok, {"D1": bundle}, problem_text=G01.problem, strict=True)
    src, compiled, cut = cut_script(tc, StepFailed("script", e.value.diagnostics, ok), bundle, G01.problem, None, None)
    assert cut >= 1
