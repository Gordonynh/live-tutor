"""WP5-H's own tests (docs/V05-ARCH.md §9.1): the hand-written general-tier lessons p08 / p09, the twelve
evaluation cases of this folder, the v0.5 mock scenarios (``tutor.testing.scenarios_v05``) and
``fixtures/tools/vet_report.py``. Not under ``pnpm test`` (its pytest paths are the four packages):

    scripts/py pytest fixtures/eval/general -q            # everything (a few minutes: real compiler + SymPy)
    scripts/py pytest fixtures/eval/general -q -m "not slow"

Three layers: static checks of the fixtures (parse, scheme, numbers worked out independently with
SymPy, every pure-arithmetic claim on the boards); the real compiler and kernel on every script; the
real prep pipeline (``tutor.prep.pipeline.prepare``) with each scenario's scripted model, checked
against ``Scenario.expect`` (``scenarios_v05.verify``).
"""

from __future__ import annotations

import asyncio
import importlib.util
import itertools
import json
import re
import sys
import tempfile
from pathlib import Path

import pytest
import sympy as sp

from boardscript import ScriptError, parse
from contracts import LessonScheme
from tutor.modelport.replay import problem_body, problem_key
from tutor.prep.materials import text_material
from tutor.testing import scenarios_v05 as v05
from tutor.testing.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
CASES = v05.load_cases(str(HERE))
PROBE = "\n\nstanza s0 检查\n> 检查。\n\nqa _fallback\n> 好。\n"
FIXTURES = {"p08": ("p08.bs", "p08_arith_series.md"), "p09": ("p09.bs", "p09_quad_ineq.md")}


def _tool():
    spec = importlib.util.spec_from_file_location("_vet_report", ROOT / "fixtures" / "tools" / "vet_report.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up while the class is built
    spec.loader.exec_module(mod)
    return mod


VR = _tool()


def fixture(pid: str) -> tuple[str, str]:
    script, problem = FIXTURES[pid]
    return ((ROOT / "fixtures" / "scripts" / script).read_text(encoding="utf-8"),
            problem_body((ROOT / "fixtures" / "problems" / problem).read_text(encoding="utf-8")))


def fig_lines(src: str) -> list[str]:
    """The fig blocks of a script, line by line, comments and blank lines dropped."""
    out, inside = [], False
    for ln in src.splitlines():
        if ln.startswith("fig "):
            inside = True
        elif ln and not ln[0].isspace():
            inside = False
        if inside and ln.strip():
            out.append(ln.split(" #")[0].rstrip())
    return out


# ================================================================ the evaluation set


def test_twelve_cases_three_per_topic():
    assert len(CASES) == 12
    topics = sorted(c.topic for c in CASES.values())
    assert {t: topics.count(t) for t in topics} == {"数列": 3, "不等式": 3, "概率计数": 3, "三角恒等": 3}


@pytest.mark.parametrize("cid", sorted(CASES))
def test_every_answer_parses(cid):
    c = CASES[cid]
    s = parse(c.script)
    assert s.tier == "general" and s.aim
    assert [f.scene.kind for f in parse(c.fig + PROBE).figs] == [f.scene.kind for f in s.figs]
    assert fig_lines(c.script) == fig_lines(c.fig), "the script must repeat the checked fig block"
    dual = parse("lesson x t\nuse D1\n\n" + c.dual + PROBE).figs
    assert len(dual) == 1 and dual[0].scene.kind == "calc"


@pytest.mark.parametrize("cid", sorted(CASES))
def test_dual_is_a_bare_second_reading(cid):
    """dual@v1: only var / func / let / ask, one ask named goal, and nothing copied from the first calc's
    names except what the problem itself names (§2.3.1)."""
    scene = parse("lesson x t\nuse D1\n\n" + CASES[cid].dual + PROBE).figs[0].scene
    assert not scene.proves and not scene.checks
    assert "goal" in [a.name for a in scene.asks]


@pytest.mark.parametrize("cid", sorted(CASES))
def test_scheme_matches_the_script(cid):
    c = CASES[cid]
    scheme = LessonScheme.model_validate_json(c.scheme)
    script = parse(c.script)
    assert 3 <= len(scheme.parts) <= 6 and scheme.aim == script.aim
    assert [(p.id, p.title, p.brief) for p in scheme.parts] == [(s.id, s.title, s.brief) for s in script.stanzas]
    assert all(len(p.title) <= 16 for p in scheme.parts)
    assert {"read", "idea", "solve", "verify", "recap"} == {p.kind for p in scheme.parts}
    calc = next(f for f in script.figs if f.scene.kind == "calc")
    asks = {f"{calc.scene.name}.{a.name}" for a in calc.scene.asks}
    proves = {f"{calc.scene.name}.{p.name}" for p in calc.scene.proves}
    checked = {f"{calc.scene.name}.{k.name}" for k in calc.scene.checks}
    used = {f for p in scheme.parts for f in p.facts}
    assert used <= asks | proves and asks <= used, "every ask in some part, nothing that is not a fact"
    assert scheme.answer == c.answer and c.answer in asks
    verify = [p for p in scheme.parts if p.kind == "verify"]
    assert any(set(p.facts) & (checked | proves) for p in verify) or not (checked | proves)


def test_problems_are_new_problems():
    """No case or scenario problem is a fixture's problem (ReplayFirst would replay a hand-written
    lesson instead of asking the model), and no two are the same."""
    fixtures = {problem_key(problem_body(p.read_text(encoding="utf-8"))) for p in (ROOT / "fixtures" / "problems").glob("*.md")}
    mine = [c.problem for c in CASES.values()] + [v05.PREMISE_PROBLEM]
    keys = [problem_key(p) for p in mine]
    assert len(set(keys)) == len(keys) and not set(keys) & fixtures


# Independent of the case files: the answers worked out another way (brute force where possible).
n, x = sp.symbols("n x")
INDEPENDENT = {
    "g01": lambda: sum(2 + 3 * (k - 1) for k in range(1, 11)),
    "g02": lambda: sum(3 * 2 ** (k - 1) for k in range(1, 7)),
    "g03": lambda: sp.expand((n ** 2 + 2 * n) - ((n - 1) ** 2 + 2 * (n - 1))),
    "g04": lambda: sp.solveset(x ** 2 - 5 * x + 6 > 0, x, sp.S.Reals),
    "g05": lambda: sp.solveset((x - 1) / (x + 2) <= 0, x, sp.S.Reals),
    "g06": lambda: sp.solveset(sp.Abs(2 * x - 1) < 3, x, sp.S.Reals),
    "g07": lambda: sp.Rational(sum((a + b) % 2 == 0 for a, b in itertools.combinations(range(1, 6), 2)), 10),
    "g08": lambda: sum(abs(p.index(0) - p.index(1)) == 1 for p in itertools.permutations(range(5))),
    "g09": lambda: sp.Rational(sum(sum(t) == 3 for t in itertools.product((0, 1), repeat=5)), 32),
    "g10": lambda: sp.nsimplify(sp.N((sp.sin(sp.atan(2)) + sp.cos(sp.atan(2))) / (sp.sin(sp.atan(2)) - sp.cos(sp.atan(2))), 30)),
    "g11": lambda: sp.nsimplify(sp.N(sp.sin(2 * sp.asin(sp.Rational(3, 5))), 30)),
    "g12": lambda: sp.nsimplify(sp.N(sp.cos(sp.pi / 8) ** 2 - sp.sin(sp.pi / 8) ** 2, 30), [sp.sqrt(2)]),
}


@pytest.mark.parametrize("cid", sorted(CASES))
def test_answers_worked_out_independently(cid):
    declared = sp.sympify(CASES[cid].value, locals={"n": n, "x": x})  # our own fixture text, not model output
    got = sp.sympify(INDEPENDENT[cid]())
    assert sp.simplify(got - declared) == 0 if not isinstance(got, sp.Set) else got == declared


# ---------------------------------------------------------------- pure arithmetic on the boards

_REL = re.compile(r"\\leq?|\\geq?|\\approx|\\neq?|=|<|>")


def math_segments(src: str) -> list[tuple[int, str]]:
    """(line, LaTeX) of every eq line and every $…$ of a jot / tab line without a slot."""
    out = []
    for no, ln in enumerate(src.splitlines(), 1):
        m = re.match(r"^@\d+ (eq|jot|tab)\b.*?:= ?(.*)$", ln)
        if not m:
            continue
        verb, body = m.groups()
        parts = [body] if verb == "eq" else re.findall(r"\$([^$]+)\$", body)
        out += [(no, p) for p in parts if "{=" not in p and "{?" not in p]
    return out


def _top_split(tex: str) -> list[str]:
    """Sides and relation symbols at brace depth 0: ["1", "<", "x", "<", "3"]."""
    out, depth, cur, i = [], 0, "", 0
    while i < len(tex):
        ch = tex[i]
        depth += ch in "{" and 1 or (-1 if ch == "}" else 0)
        m = _REL.match(tex, i) if depth == 0 else None
        if m and not tex[i:].startswith("\\left") and not tex[i:].startswith("\\le\\"):
            out += [cur, m.group()]
            cur, i = "", m.end()
            continue
        cur += ch
        i += 1
    return out + [cur]


def _value(side: str):
    from sympy.parsing.latex import parse_latex

    side = side.strip()
    if not side or "\\pm" in side or "\\in" in side or "\\cup" in side:
        return None
    try:
        e = parse_latex(side, backend="lark")
    except Exception:  # noqa: BLE001 - a side the plain LaTeX parser cannot read is just not checked here
        return None
    if not isinstance(e, sp.Expr) or e.free_symbols:
        return None
    return sp.nsimplify(e) if e.is_Float else e


def arithmetic_errors(src: str) -> tuple[int, list[str]]:
    """(relations checked, the false ones) among neighbouring sides that are both plain numbers."""
    checked, bad = 0, []
    for no, tex in math_segments(src):
        parts = _top_split(tex)
        for i in range(0, len(parts) - 2, 2):
            a, rel, b = _value(parts[i]), parts[i + 1], _value(parts[i + 2])
            if a is None or b is None:
                continue
            checked += 1
            if rel == "\\approx":
                places = len(parts[i + 2].split(".")[1]) if "." in parts[i + 2] else 0
                ok = round(float(a), places) == float(b)
            else:
                d = sp.simplify(a - b)
                ok = {"=": d == 0, "<": d < 0, ">": d > 0, "\\le": d <= 0, "\\leq": d <= 0, "\\ge": d >= 0,
                      "\\geq": d >= 0, "\\ne": d != 0, "\\neq": d != 0}[rel]
            if not ok:
                bad.append(f"line {no}: {tex}")
    return checked, bad


def test_every_pure_arithmetic_claim_holds():
    scripts = {cid: c.script for cid, c in CASES.items()} | {pid: fixture(pid)[0] for pid in FIXTURES}
    scripts["chain_premise"] = v05.PREMISE_SCRIPT
    total = 0
    for name, src in scripts.items():
        checked, bad = arithmetic_errors(src)
        total += checked
        assert not bad, f"{name}: {bad}"
    assert total >= 40  # the check really looked at the boards


def test_the_deliberate_mistakes_are_mistakes():
    base = v05.g01().script
    for change in (v05.BAD_A10, v05.BAD_SUM):
        assert arithmetic_errors(v05.variant(base, change))[1]
    assert "154" in v05.variant(base, v05.MIXED) and "| 9 |" in v05.variant(base, v05.TAB_TYPO)


# ================================================================ scenarios


def test_registry_has_every_scenario():
    want = {"series", "ineq", "prob", "unsupported", "fig_fail", "vet_bad_then_fix", "vet_cut", "dual_differ",
            "chain_premise", "mixed_text"}
    assert want <= set(v05.NAMES) and want <= set(SCENARIOS) and "cube" in SCENARIOS
    for name in v05.NAMES:
        sc = SCENARIOS[name]["make"]()
        assert sc.name == name and sc.problem and sc.answers["script"]
        LessonScheme.model_validate_json(sc.answers["scheme"][0])
        for src in sc.answers["script"]:
            parse(src)
    assert v05.scenario("eval:g05").problem == CASES["g05"].problem


def _prompt(name: str, version: int) -> str | None:
    from tutor.prep.prompts import prompt

    try:
        return prompt(name, version).body
    except FileNotFoundError:
        return None


@pytest.mark.parametrize("name,version,step", [("fig", 1, "fig"), ("fig", 2, "fig"), ("scheme", 1, "scheme"),
                                               ("dual", 1, "dual"), ("script", 1, "script"), ("script", 2, "script"),
                                               ("live", 1, "live")])  # live@v2 is v0.6
def test_classify_the_real_prompts(name, version, step):
    body = _prompt(name, version)
    if body is None:
        pytest.skip(f"{name}.v{version}.md does not exist yet")
    assert v05.classify(body) == step


def test_repairs_and_both_protocols():
    first = [("user", "<problem>\n题\n</problem>")]
    assert not v05.is_repair(first)
    assert v05.is_repair([*first, ("assistant", "x"), ("user", "上面的输出没有通过编译或检查。")])
    assert v05.is_repair([("user", "…<diagnostics>\n第3行 …\n</diagnostics>")])
    anthropic = {"system": [{"type": "text", "text": "这一步只做一件事：!unsupported"}],
                 "messages": [{"role": "user", "content": [{"type": "text", "text": "<problem>\nP\n</problem>"}]}]}
    openai = {"messages": [{"role": "system", "content": "只输出 JSON。课纲 LessonScheme"},
                           {"role": "user", "content": "<problem>\nP\n</problem>"}]}
    assert v05.split_body(anthropic) == ("这一步只做一件事：!unsupported", [("user", "<problem>\nP\n</problem>")])
    assert v05.classify(v05.split_body(openai)[0]) == "scheme"


def test_answers_in_request_order_and_reset_on_a_new_problem():
    sc = v05.scenario("unsupported")
    fig_sys = "这一步只做一件事。模板表达不了就输出 !unsupported <原因>"
    ask = [("user", f"<problem>\n{sc.problem}\n</problem>")]
    assert sc.answer(fig_sys, ask) == v05.UNSUPPORTED
    assert sc.answer(fig_sys, ask).startswith("lesson g01")  # a second fig request: the calc
    assert sc.calls["fig"] == 2 and sc.repairs["fig"] == 0
    assert sc.answer(fig_sys, [("user", "<problem>\n另一道题\n</problem>")]) == v05.UNSUPPORTED  # counters reset
    assert sc.calls["fig"] == 1 and sc.log == [("fig", False)]


def test_factless_scheme_for_a_lesson_without_model_layer():
    data = json.loads(v05.scenario("fig_fail").answers["scheme"][0])
    assert data["answer"] is None and all(p["facts"] == [] for p in data["parts"])


# ================================================================ vet_report


def _lesson() -> dict:
    run = lambda s, t="text": {"t": t, "s": s}  # noqa: E731
    op = lambda k, vet=None, why=None, **kw: {"id": "x", "at": 0, "t": 0, "dur": 0, "k": k, **kw,  # noqa: E731
                                               **({"vet": vet} if vet else {}), **({"vet_why": why} if why else {})}
    utt = lambda uid, say, ops, vet=None: {"id": uid, "say": say, "audio": None, "dur": 0, "timing": "interp",  # noqa: E731
                                           "times": [], "ops": ops, **({"vet": vet} if vet else {})}
    return {"id": "t", "tier": "general", "warnings": ["vet_cut: 截掉 1 段"], "materials": {}, "figs": {},
            "stanzas": [
                {"id": "b1", "title": "一", "utts": [
                    utt("b1.u1", "首项是二，公差是三。", [op("text", "ok", runs=[run("已知 "), run("a_1=2", "math")])]),
                    utt("b1.u2", "前四项是二、五、八、十一。", [op("tab", "ok", rows=[[[run("n")], [run("2")]], [[run("a_n")], [run("5")]]])]),
                ]},
                {"id": "b2", "title": "二", "utts": [
                    utt("b2.u1", "所以等于八。", [op("math", "open", "premise", tex="(x-2)^2=7")]),
                    utt("b2.u2", "答案是九十九。", [], vet="open"),
                    utt("b2.u3", "再说一次七十，还有七。", [op("math", tex="70")]),
                ]}],
            "qas": []}


def test_vet_report_counts_and_number_sources():
    rep = VR.report_lesson(_lesson(), problem="首项a_1=2，公差d=3，求a_4。", kernel={"W": {"facts": {"a8": {
        "exact": "8", "latex": "8", "spoken": "八"}}}})
    assert dict(rep.blocks) == {"ok": 2, "open": 1} and dict(rep.open_why) == {"premise": 1}
    assert rep.open_ratio == round(1 / 3, 3) and (rep.utts, rep.utts_open) == (5, 1)
    # 二 三: problem; 五: board_ok (the table cell, same sentence); 八: slot; 十一 九十九: unsourced;
    # 七十: board (written in the same sentence, no mark); 七: board_open (only inside the open claim)
    assert dict(rep.numbers) == {"problem": 3, "slot": 2, "board_ok": 1, "unsourced": 2, "board": 1, "board_open": 1}
    assert any("十一" in u for u in rep.unsourced) and any("九十九" in u for u in rep.unsourced)
    assert rep.g2_unflagged == ["b2.u3"]  # a board_open number in a sentence without the faint dot
    assert VR.warning_codes(rep.warnings) == ["vet_cut"] and VR.warning_codes(["第2行 [规则G4] …"]) == ["G4"]


def test_vet_report_reads_diagnostics_only():
    prompt = "上面…\n<diagnostics>\n第39行 [核验] eq 不成立\n第40行 [规则2] …\n</diagnostics>\n- 带 [核验] 的诊断：…"
    assert VR.vet_lines(prompt) == ["第39行 [核验] eq 不成立"]
    assert [VR._canon(s) for s in ("3.0", "0.50", "007", "0.707", "10")] == ["3", "0.5", "7", "0.707", "10"]


def test_vet_report_problem_numbers_said_in_words_are_problem_numbers():
    assert {"20", "3", "5"} <= VR.problem_numbers("首项为二十，公差为三，求第5项")


# ================================================================ the real compiler and kernel


_G02_CHECK = "> 检验一下：@1把六项一个一个加起来，也是{=W.s6}。\n@1 eq := 3+6+12+24+48+96=189"


@pytest.mark.slow
@pytest.mark.parametrize("variant, flagged", [
    # the block is open for its words (相等), its claim 3+…+48+96=189 is ok: 四十八 is backed, no dot (eval-2026-12-13-6 g02)
    ("> 检验一下：第五项是四十八，@1把六项一个一个加起来，也是{=W.s6}。\n"
     "@1 jot derive := 逐项相加 $3+6+12+24+48+96=189$，与公式结果相等", False),
    # 48 only in words of an open block (no claim states it): the sentence gets the dot, and the report wants it
    ("> 检验一下：@1第五项是四十八，加起来也是{=W.s6}。\n@1 jot derive := 第五项是 48，六项相加与公式结果相等", True),
])
def test_vet_report_g2_reads_claims_like_the_compiler(variant, flagged):
    """Rule G2 is per claim: the report and the compiler agree on a number from an ok claim inside an open block."""
    from boardscript import compile
    from kernel import Kernel

    case = CASES["g02"]
    assert _G02_CHECK in case.script
    src = case.script.replace(_G02_CHECK, variant)
    kernel = Kernel()
    data = compile(src, kernel, text_material(case.problem).index, problem_text=case.problem).model_dump(mode="json")
    utt = next(u for st in data["stanzas"] if st["id"] == "b5" for u in st["utts"])
    assert (utt.get("vet") == "open") is flagged
    facts = VR._solve_facts(src, kernel)
    rep = VR.report_lesson(data, problem=case.problem, kernel=facts, claims_ok=VR.ok_claim_numbers(src, case.problem))
    assert rep.g2_unflagged == [] and rep.numbers["board_open" if flagged else "board_ok"] >= 1
    if not flagged:  # the block marks alone (a bare lesson.json) cannot tell: they report one more, never one fewer
        assert VR.report_lesson(data, problem=case.problem, kernel=facts).g2_unflagged == ["b5.u1"]



@pytest.mark.slow
@pytest.mark.parametrize("pid", sorted(FIXTURES))
def test_demo_lessons_compile(pid):
    from boardscript import compile
    from kernel import Kernel

    src, problem = fixture(pid)
    lesson = compile(src, Kernel(), text_material(problem).index, problem_text=problem)
    rep = VR.report_lesson(lesson.model_dump(mode="json"), problem=problem)
    assert lesson.tier == "general" and lesson.aim and all(s.brief for s in lesson.stanzas)
    assert not rep.unsourced and not rep.g2_unflagged and not lesson.warnings
    kinds = {op.k for st in lesson.stanzas for u in st.utts for op in u.ops}
    if pid == "p08":  # calc + tab, everything verified
        assert {"tab", "math", "line.mark"} <= kinds
        assert rep.blocks["ok"] >= 10 and rep.blocks["open"] == 0 and rep.utts_open == 0
    else:  # calc + line1d + exactly one deliberate open line
        assert "fig.show" in kinds and lesson.figs["N"].kind == "line1d"
        assert rep.blocks["open"] == 1 and dict(rep.open_why) == {"text": 1} and rep.utts_open == 1
        opened = [op for st in lesson.stanzas for u in st.utts for op in u.ops if op.vet == "open"]
        assert "最小值" in "".join(r.s for r in opened[0].runs)


@pytest.mark.slow
@pytest.mark.parametrize("cid", sorted(CASES))
def test_case_compiles_with_its_scheme(cid):
    from boardscript import compile
    from kernel import Kernel

    c = CASES[cid]
    scheme = LessonScheme.model_validate_json(c.scheme)
    try:
        lesson = compile(c.script, Kernel(), text_material(c.problem).index, problem_text=c.problem, scheme=scheme,
                         open_rule="error", strict_quotes=True)
    except ScriptError as e:
        pytest.fail("\n".join(str(d) for d in e.diags))
    rep = VR.report_lesson(lesson.model_dump(mode="json"), problem=c.problem)
    assert not lesson.warnings, lesson.warnings  # prep turns rule-2 warnings into errors
    assert not rep.unsourced and not rep.g2_unflagged
    assert rep.open_ratio is not None and rep.open_ratio <= 0.4


# ================================================================ the real prep pipeline


async def _prepare(sc: v05.Scenario):
    from tutor.modelport.provider import ProviderModel
    from tutor.prep.pipeline import PrepDeps, prepare
    from tutor.prep.toolchain import load_toolchain
    from tutor.testing.fakes import FakeChat, FakeHub
    from tutor.tts import SilentTts

    chat = FakeChat(sc.chat)
    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=chat)
    tmp = Path(tempfile.mkdtemp(prefix="lt-wp5h-"))
    deps = PrepDeps(model=ProviderModel(hub), toolchain=load_toolchain(), tts=SilentTts(),
                    materials=VR._offline_materials(tmp), lessons_dir=tmp, package_meta=True)
    lid = sc.name.replace(":", "_")
    final = await prepare(lid, deps, text=sc.problem)
    meta_file = tmp / lid / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.is_file() else None
    repairs = [r.messages[-1].text for r in chat.calls
               if any(m.role == "assistant" for m in r.messages) and v05.classify(r.system) == "script"]
    return final, meta, repairs


KNOWN: dict[str, str] = {}  # scenarios with a known gap (none since the v0.5 integration; see docs/handoff/V05.md)


@pytest.mark.slow
@pytest.mark.parametrize("name", v05.NAMES)
def test_scenario_through_prep(name):
    sc = v05.scenario(name)
    final, meta, repairs = asyncio.run(_prepare(sc))
    problems = v05.verify(sc, final, meta, repairs)
    if problems and name in KNOWN:
        pytest.xfail(KNOWN[name] + " | " + "; ".join(problems))
    assert not problems, problems


@pytest.mark.slow
def test_eval_run_all_ready_and_sourced():
    reports = VR.run_cases()
    failed = {r.name: r.message for r in reports if r.status != "ready"}
    assert not failed, failed
    for r in reports:
        assert not r.unsourced and not r.g2_unflagged and not r.blocks.get("invalid:bad"), r.name
