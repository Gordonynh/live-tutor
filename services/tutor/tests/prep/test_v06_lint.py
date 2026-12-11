"""WP6-M boardLint through the toolchain (V05-ARCH §9.2 acceptance 8): an overlong formula in a mock script goes
into the repair loop with its script line; the real compiler, kernel, vet layer and Node lint."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from contracts import Lesson
from tutor.modelport.provider import ProviderModel
from tutor.prep.materials import MaterialSource, text_material
from tutor.prep.pipeline import PrepDeps, prepare
from tutor.prep.toolchain import (BoardLint, BoardProblem, BoardScriptToolchain, ScriptError, lint_diagnostics,
                                  load_toolchain, op_lines)
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import SilentTts

import boardscript

G01 = v05.load_cases()["g01"]
C4 = "@1 eq #c4 := 2+5+8+11+14+17+20+23+26+29=155"
LONG = ("@1 eq #c4 := 2+(2+3)+(2+2\\times3)+(2+3\\times3)+(2+4\\times3)+(2+5\\times3)+(2+6\\times3)"
        "+(2+7\\times3)+(2+8\\times3)+(2+9\\times3)=155")
REPO = Path(__file__).resolve()


def long_script() -> str:
    assert C4 in G01.script
    return G01.script.replace(C4, LONG)


def line_of(src: str, text: str) -> int:
    return next(i for i, ln in enumerate(src.splitlines(), 1) if ln.strip() == text.strip())


@pytest.fixture(scope="module")
def tc():
    t = load_toolchain()
    if not t.board_lint.available:  # type: ignore[attr-defined]
        pytest.skip("node not found")
    return t


def bundle():
    return {"D1": text_material(G01.problem)}


def test_the_good_script_passes_the_lint(tc):
    tc.compile(G01.script, bundle(), problem_text=G01.problem, strict=True)


def test_an_overlong_formula_is_a_script_error_on_its_line(tc):
    src = long_script()
    with pytest.raises(ScriptError) as e:
        tc.compile(src, bundle(), problem_text=G01.problem, strict=True)
    n = line_of(src, LONG)
    # the integration also runs the pacing check (§5.2): the same long line is reported as [节奏] too
    board = [d for d in e.value.diagnostics if "[版面]" in d]
    assert len(board) == 1 and all("[版面]" in d or "[节奏]" in d for d in e.value.diagnostics)
    d = board[0]
    assert d.startswith(f"第{n}行 [版面] 这个公式太长，要缩到 0."), d
    assert "拆成几行 eq" in d


def test_a_non_strict_compile_is_not_linted(tc):
    tc.compile(long_script(), bundle(), problem_text=G01.problem, strict=False)


def test_without_node_the_lesson_passes(tc):
    quiet = BoardScriptToolchain(tc.kernel, BoardLint(node="/nonexistent/node"))
    quiet.pacing = lambda src, lesson: []  # the long line also fails the pacing check; this test is about the lint
    quiet.compile(long_script(), bundle(), problem_text=G01.problem, strict=True)
    assert quiet.board_lint.failures == 1


def test_results_are_kept_per_lesson(tc):
    lint = BoardLint()
    out = tc.compile(G01.script, bundle(), problem_text=G01.problem, strict=False)
    assert lint.run(out.lesson) == [] and lint.run(out.lesson) == []
    assert (lint.runs, lint.hits) == (1, 1)


def test_the_payload_has_no_answer_key():
    root = REPO.parents[4]
    script = (root / "fixtures/scripts/p03-poll.bs").read_text()
    from kernel import Kernel
    from tutor.prep.toolchain import MemoKernel
    import contracts  # noqa: F401
    t = BoardScriptToolchain(MemoKernel(Kernel()), BoardLint())
    try:
        out = t.compile(script, {}, strict=False)
    except ScriptError:
        pytest.skip("p03-poll needs its material")
    assert out.lesson.polls and all(p.key is not None for p in out.lesson.polls)
    data = json.loads(BoardLint.payload(out.lesson))
    assert data["polls"] and all("key" not in p for p in data["polls"])


def test_op_lines_maps_actions_cards_and_options():
    src = """lesson x 测试
tier general
use D1

stanza b1 一
> 先看@1这个，@2再看那个。
@1 jot derive := 甲
@2 eq := x=1

qa _fallback
> 没听清。
"""
    script = boardscript.parse(src)
    lesson = Lesson.model_validate({
        "v": 1, "id": "x", "title": "t", "column_w": 560, "warnings": [], "materials": {}, "figs": {},
        "stanzas": [{"id": "b1", "title": "一", "utts": [{"id": "b1.u1", "say": "", "audio": None, "dur": 0,
                     "timing": "interp", "times": [], "ops": [
                         {"id": "b1.u1.1", "at": 0, "t": 0, "dur": 0, "k": "text", "role": "derive", "runs": [{"t": "text", "s": "甲"}]},
                         {"id": "b1.u1.2", "at": 0, "t": 0, "dur": 0, "k": "math", "tex": "x=1"}]}]}],
        "qas": []})
    lines, _ = op_lines(script, lesson)
    assert lines == {"b1.u1.1": 7, "b1.u1.2": 8}
    diags = lint_diagnostics(script, lesson, [BoardProblem("b1.u1.2", "math_failed", 0, 0, "x=1"),
                                              BoardProblem("nope", "unit_wide", 600, 508, "xxxx")])
    assert diags[0].startswith("第1行 [版面] 「xxxx」") and diags[1].startswith("第8行 [版面] 公式排不出来")


def offline(folder: Path) -> MaterialSource:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    return MaterialSource("http://ingest.invalid", folder, client=httpx.AsyncClient(transport=httpx.MockTransport(down)))


def test_acceptance_8_an_overlong_formula_goes_into_repair(tmp_path, tc):
    answers = dict(v05.case_answers(G01))
    answers["script"] = (long_script(), G01.script)
    sc = v05.Scenario("lint8", G01.problem, answers)
    seen: list[str] = []

    def chat(req):
        seen.append("\n".join(m.text for m in req.messages))
        return sc.chat(req)

    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=FakeChat(chat))
    deps = PrepDeps(model=ProviderModel(hub), toolchain=tc, tts=SilentTts(), materials=offline(tmp_path),
                    lessons_dir=tmp_path, package_meta=True)
    asyncio.run(prepare("lint8", deps, text=G01.problem))
    assert sc.repairs["script"] == 1
    n = line_of(long_script(), LONG)
    assert any(f"第{n}行 [版面] 这个公式太长" in s for s in seen)
    lesson = json.loads((tmp_path / "lint8" / "lesson.json").read_text())
    texes = [op.get("tex") for st in lesson["stanzas"] for u in st["utts"] for op in u["ops"]]
    assert "2+5+8+11+14+17+20+23+26+29=155" in texes
