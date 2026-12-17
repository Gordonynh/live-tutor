"""WP5-E: prep routing, the scheme, the second reading and vet_cut (docs/V05-ARCH.md §2.6, §2.7, §3.2;
acceptance 1–3, 6, 7 of §9.1, plus dual_differ of 13).

Everything runs on mocks. The model is a scripted function of the request (it tells the steps apart by
the fixed phrases of the prompts, ``prompts.MARKERS``); test 1 goes through the real ProviderHub against
the protocol mock (``tutor.testing.provider_mock``) and counts the requests in the mock's log.

The compiler, kernel and vet layer are a stub (``StubToolchain``) that keeps the contract of
``prep.toolchain.Toolchain`` as v0.5 defines it: ``compile`` raises ScriptError with line-numbered
diagnostics (``[核验]`` for a claim the vet layer shows to be wrong), writes ``Op.vet`` in the general tier,
reads ``Fact.vet`` of the calc answer (set from ``dual=DualMark``) and solves calc blocks from a value
table. The real compiler and kernel (WP5-B/C/D) are tested in their own packages; the scenario names
follow WP5-H (series, unsupported, fig_fail, vet_bad_then_fix, vet_cut, dual_differ) with the scripted
answers kept inline here, since ``testing/scenarios_v05.py`` is not there yet.
"""

from __future__ import annotations

import json
import re

import pytest

from contracts import (CalcFig, Claim, ConnectionIn, Fact, KernelResult, Lesson, LessonScheme, LessonState, OpMath,
                       OpText, Qa, RoleAssign, RoleBinding, Run, Stanza, Utt, VetBasis, VetPort, VetVerdict)
from contracts.kernel import CheckResult
from tutor.modelport.provider import ProviderModel
from tutor.prep import generate
from tutor.prep.pipeline import all_utts, prepare
from tutor.prep.prompts import MARKERS, cheatsheet, prompt
from tutor.prep.scheme import apply_scheme, check_scheme, read_scheme, script_diagnostics, SchemeError
from tutor.prep.toolchain import Compiled, DualKernel, DualMark, MemoKernel, ScriptError, mark_dual
from tutor.providers import ProviderHub
from tutor.testing import KEY
from tutor.testing.fakes import FakeChat, FakeHub

# ------------------------------------------------------------------ the problem and the scripted answers

PROBLEM = "已知等差数列 {a_n} 的首项 a_1=2，公差 d=3。\n求 a_10 和前 10 项的和 S_10。"

FIG_CALC = """lesson s 等差数列
use D1

fig W calc
  var n int > 0
  func a(n) = 2 + 3*(n - 1)
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  check s10 == 155
"""
FIG_BROKEN = """lesson s 正方体
use D1

fig F solid3d
  solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1
  ask t = len(A,Z)  # BROKEN
"""
DUAL_GOOD = "fig Z calc\n  var k int > 0\n  ask goal = sum(2 + 3*(k - 1), k, 1, 10)\n  check goal == 155\n"
DUAL_BAD = "fig Z calc\n  var k int > 0\n  ask goal = sum(2 + 3*k, k, 1, 10)\n"
VALUES = {
    "value(a, 10)": "29",
    "sum(a(k), k, 1, 10)": "155",
    "sum(2 + 3*(k - 1), k, 1, 10)": "155",
    "sum(2 + 3*k, k, 1, 10)": "185",
}

SCHEME = {
    "aim": "已知首项和公差，求第十项和前十项的和",
    "parts": [
        {"id": "b1", "title": "审题", "brief": "读出首项和公差", "kind": "read", "facts": [], "poll": None},
        {"id": "b2", "title": "思路", "brief": "先写通项再求和", "kind": "idea", "facts": [], "poll": None},
        {"id": "b3", "title": "求第十项", "brief": "由通项求出第十项", "kind": "solve", "facts": ["W.a10"], "poll": None},
        {"id": "b4", "title": "求和", "brief": "用求和公式算前十项的和", "kind": "verify", "facts": ["W.s10"], "poll": None},
        {"id": "b5", "title": "小结", "brief": "回顾答案", "kind": "recap", "facts": ["W.s10"], "poll": None},
    ],
    "answer": "W.s10",
}
SCHEME_NO_CALC = {**SCHEME, "parts": [{**p, "facts": []} for p in SCHEME["parts"]], "answer": None}

B3_GOOD, B3_BAD = r"a_{10}=3\times10-1={=W.a10}", r"a_{10}=28"
B4_GOOD, B4_BAD = r"S_{10}=\frac{10(a_1+a_{10})}{2}", r"S_{10}=154"
BODY = r"""stanza b1 随便写的标题
> 题目给了首项和公差。
@0 jot derive #k1 := 已知 $a_1=2$，$d=3$
stanza b2 思路
> 先写通项，再求和。
@0 jot remark := 先求通项公式
stanza b3 求通项
> 通项是三 n 减一，@1第十项是{=W.a10}。
@0 eq #c1 := a_n=2+3(n-1)
@1 eq := <B3>
stanza b4 求和
> 前十项的和@1是{=W.s10}。
@0 eq #v1 := <B4>
@1 eq := S_{10}={=W.s10}
stanza b5 小结
> 所以答案是{=W.s10}。
@0 mark #v1 ~"S" ring
@0 jot conclusion := $S_{10}={=W.s10}$

qa q1 公差是什么 | 什么叫公差
> 公差是相邻两项的差。
@0 jot term := 公差 | 相邻两项的差

qa _fallback
> 这个问题我先记下来，我们接着往下讲。

qa _filler
> 嗯，我看一下。
"""
BODY_NO_CALC = r"""stanza b1 审题
> 题目给了首项和公差。
@0 jot derive := 已知 $a_1=2$，$d=3$
stanza b2 思路
> 先写通项。
@0 eq := a_n=a_1+(n-1)d
stanza b3 求解
> 代进去。
@0 eq := a_n=2+3(n-1)
stanza b4 检验
> 对一下首项。
@0 eq := a_1=2
stanza b5 小结
> 这就是通项。
@0 jot conclusion := $a_n=2+3(n-1)$

qa _fallback
> 这个问题我先记下来，我们接着往下讲。
"""


def body(b3: str = B3_GOOD, b4: str = B4_GOOD) -> str:
    return BODY.replace("<B3>", b3).replace("<B4>", b4)


def step_of(text: str) -> str:
    """Which step a request belongs to, by the fixed phrase of its system prompt."""
    for name in ("scheme", "dual", "fig", "script"):
        if MARKERS[name] in text:
            return name
    raise AssertionError("unknown request")


class Scripted:
    """The scripted lesson_writer: ``answers[step]`` is a list (one per request of that step, the last
    repeats) or a function of the request text. Keeps every (step, is_repair) it saw."""

    def __init__(self, **answers):
        self.answers = answers
        self.seen: list[tuple[str, bool]] = []
        self.texts: list[str] = []

    def __call__(self, system: str, messages: list[str]) -> str:
        step, repair = step_of(system), len(messages) > 1
        self.seen.append((step, repair))
        self.texts.append(messages[-1])
        got = self.answers[step]
        if callable(got):
            return got(messages[-1])
        n = sum(1 for s, _ in self.seen if s == step)
        return got[min(n, len(got)) - 1]

    def count(self, step: str, repair: bool | None = None) -> int:
        return sum(1 for s, r in self.seen if s == step and (repair is None or r == repair))


def series(**over) -> Scripted:
    answers = {"fig": [FIG_CALC], "scheme": [json.dumps(SCHEME, ensure_ascii=False)], "dual": [DUAL_GOOD],
               "script": [body()]}
    answers.update(over)
    return Scripted(**answers)


# ------------------------------------------------------------------ the stub compiler + kernel + vet layer

TEMPLATES = {"solid3d", "plot2d", "chem", "pedigree", "mol3d"}
_ACTION = re.compile(r"^@(\d+)\s+(\S+)\s*(.*)$")
_SLOT = re.compile(r"\{=(\w+)\.(\w+)\}")


class StubToolchain:
    """Contract stand-in for boardscript + kernel + vet (see the module docstring)."""

    name = "stub"

    def __init__(self, values: dict[str, str] | None = None, bad: tuple[str, ...] = (), opened: tuple[str, ...] = ()):
        self.values = VALUES if values is None else values
        self.bad, self.opened = set(bad), set(opened)
        self.calls: list[tuple[str, bool, DualMark | None]] = []

    def _calc(self, name: str, block: list[tuple[int, str]], diags: list[str]) -> KernelResult:
        facts, checks = {}, {}
        for no, ln in block:
            head, _, rest = ln.strip().partition(" ")
            if head == "ask":
                fname, _, rhs = rest.partition("=")
                fname, rhs = fname.strip(), rhs.strip()
                if rhs not in self.values:
                    diags.append(f"第{no}行 这一步内核算不出来，请拆小")
                    continue
                v = self.values[rhs]
                facts[fname] = Fact(name=fname, kind="set" if rhs.startswith("solve") else "scalar", expr=rhs,
                                    deg=None, exact=v, latex=v, spoken=v, float=float(v))
            elif head == "check":
                cname, _, want = rest.partition("==")
                got = facts.get(cname.strip())
                checks[cname.strip()] = CheckResult(name=cname.strip(), expected=want.strip(),
                                                    got=got.exact if got else "?",
                                                    ok=bool(got) and got.exact == want.strip())
        return KernelResult(name=name, fig=CalcFig(kind="calc"), pts_exact={}, params={}, facts=facts, proofs={},
                            checks=checks, warnings=[], elapsed_ms=0)

    def compile(self, src, materials, *, problem_text=None, strict=True, dual: DualMark | None = None) -> Compiled:
        self.calls.append((src, strict, dual))
        assert "!unsupported" not in src, "prep must route !unsupported before compiling"
        lines = src.splitlines()
        diags: list[str] = []
        results: dict[str, KernelResult] = {}
        head = {"id": "gen", "title": "", "tier": "exact", "aim": None}
        i = 0
        while i < len(lines):
            ln, no = lines[i], i + 1
            if m := re.match(r"^fig\s+(\S+)\s+(\S+)", ln):
                block = []
                i += 1
                while i < len(lines) and (not lines[i].strip() or lines[i][0].isspace()):
                    if lines[i].strip():
                        block.append((i + 1, lines[i]))
                    i += 1
                if m.group(2) in TEMPLATES:
                    bad = [n for n, b in block if "BROKEN" in b]
                    diags += [f"第{n}行 [规则1] 点 Z 不存在" for n in bad] or [f"第{no}行 桩不会解模板图"]
                elif m.group(2) == "calc":
                    r = self._calc(m.group(1), block, diags)
                    results[r.name] = mark_dual(r, dual) if dual else r
                continue
            if m := re.match(r"^lesson\s+(\S+)\s*(.*)$", ln):
                head["id"], head["title"] = m.group(1), m.group(2)
            elif m := re.match(r"^(tier|aim)\s+(.*)$", ln):
                head[m.group(1)] = m.group(2)
            i += 1
        general = head["tier"] == "general"

        def slots(text: str, no: int) -> tuple[str, list[Fact]]:
            used = []

            def one(m):
                f = results.get(m.group(1), None)
                fact = f.facts.get(m.group(2)) if f else None
                if fact is None:
                    diags.append(f"第{no}行 [规则1] 没有事实 {m.group(1)}.{m.group(2)}")
                    return "?"
                used.append(fact)
                return fact.exact
            return _SLOT.sub(one, text), used

        stanzas: list[Stanza] = []
        qas: list[Qa] = []
        sec = None
        for no, ln in enumerate(lines, 1):
            if m := re.match(r"^(stanza|qa)\s+(\S+)\s*(.*)$", ln):
                sec = {"kind": m.group(1), "id": m.group(2), "title": m.group(3), "brief": None, "utts": []}
                (stanzas if sec["kind"] == "stanza" else qas).append(sec)  # type: ignore[arg-type]
            elif sec is None:
                continue
            elif ln.startswith("brief "):
                sec["brief"] = ln[6:].strip()
            elif ln.startswith(">"):
                say, _ = slots(re.sub(r"@\d+", "", ln[1:]).strip(), no)
                prefix = sec["id"] if sec["kind"] == "stanza" else f"qa.{sec['id']}"
                uid = f"{prefix}.u{len(sec['utts']) + 1}"
                sec["utts"].append(Utt(id=uid, say=say, audio=None, dur=100 * len(say), timing="interp", times=[],
                                       ops=[]))
            elif m := _ACTION.match(ln):
                utt = sec["utts"][-1]
                verb, rest = m.group(2), m.group(3)
                text = rest.split(":=", 1)[1].strip() if ":=" in rest else ""
                shown, used = slots(text, no)
                vet = why = None
                if general and verb in ("eq", "jot"):
                    if text in self.bad:
                        diags.append(f"第{no}行 [核验] {text} 不成立：左边 29，右边 28")
                    elif any(f.vet == "open" for f in used):
                        vet, why = "open", "model"
                    elif text in self.opened:
                        vet, why = "open", "text"
                    else:
                        vet = "ok"
                oid = f"{utt.id}.{len(utt.ops) + 1}"
                if verb == "eq":
                    utt.ops.append(OpMath(id=oid, at=0, t=0, dur=0, k="math", tex=shown, vet=vet, vet_why=why))
                elif verb == "jot":
                    utt.ops.append(OpText(id=oid, at=0, t=0, dur=0, k="text", role="derive", runs=[Run(t="text", s=shown)],
                                          vet=vet, vet_why=why))
        if not any(q["id"] == "_fallback" for q in qas):
            diags.append(f"第{len(lines)}行 缺少 qa _fallback")
        if not stanzas:
            diags.append("第1行 脚本里没有任何 stanza")
        if diags:
            raise ScriptError(diags)
        lesson = Lesson(v=1, id=head["id"], title=head["title"], column_w=560, warnings=[], materials={},
                        figs={n: r.fig for n, r in results.items()},
                        stanzas=[Stanza(id=s["id"], title=s["title"], utts=s["utts"], brief=s["brief"]) for s in stanzas],
                        qas=[Qa(id=q["id"], triggers=[], utts=q["utts"]) for q in qas],
                        tier=head["tier"], aim=head["aim"])
        return Compiled(lesson, results)

    def bake(self, lesson, voiced) -> Lesson:
        return lesson


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def v05(deps):
    deps.toolchain = StubToolchain()
    deps.package_meta = True
    deps.materials.golden_dir = deps.lessons_dir  # typed text: the synthetic text material
    return deps


def use(deps, model: Scripted) -> FakeChat:
    chat = FakeChat(lambda req: model(req.system, [m.text for m in req.messages]))
    deps.model = ProviderModel(FakeHub({"lesson_writer": ("conn", "m")}, chat=chat))
    return chat


async def run(deps, lesson_id: str = "g5") -> tuple[LessonState, list[LessonState], dict]:
    states: list[LessonState] = []
    final = await prepare(lesson_id, deps, text=PROBLEM, on_state=states.append)
    meta_path = deps.lessons_dir / lesson_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    return final, states, meta


def ops(lesson: Lesson, kind: str | None = None):
    return [op for st in lesson.stanzas for u in st.utts for op in u.ops if kind is None or op.k == kind]


# ------------------------------------------------------------------ acceptance 1–3: routing


async def test_unsupported_routes_without_repair(v05, provider_mock, tmp_path):
    """§9.1 acceptance 1, through the real ProviderHub and the protocol mock."""
    model = series(fig=["!unsupported 数列求和"], scheme=[json.dumps(SCHEME_NO_CALC, ensure_ascii=False)],
                   script=[BODY_NO_CALC])
    provider_mock.cfg.reply = lambda b: model(json.dumps(b.get("system", ""), ensure_ascii=False),
                                              [json.dumps(m, ensure_ascii=False) for m in b.get("messages", [])])
    hub = ProviderHub(tmp_path / "settings" / "providers.json", env={})
    a = hub.upsert(None, ConnectionIn(name="A", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY))
    await hub.detect(a.id)
    hub.assign([RoleAssign(role="lesson_writer", binding=RoleBinding(connection=a.id, model="claude-opus-5-5"))])
    try:
        v05.model = ProviderModel(hub)
        final, states, meta = await run(v05)
    finally:
        await hub.aclose()
    assert final.status == "ready", final.message
    calls = [e for e in provider_mock.cfg.log if e["path"].endswith("/v1/messages")]
    figs = [e for e in calls if MARKERS["fig"] in json.dumps(e["body"].get("system", ""), ensure_ascii=False)]
    assert len(figs) == 1 and len(figs[0]["body"]["messages"]) == 1  # exactly one fig request, no repair
    assert model.count("fig") == 1 and model.count("fig", repair=True) == 0
    assert final.tier == "general" and final.lesson.tier == "general"
    assert meta["tier"] == "general" and meta["fallback_from"] == "unsupported" and meta["dual"] is None
    assert "数列求和" not in json.dumps(meta, ensure_ascii=False)  # the reason is never stored
    assert not any(w.startswith("fig_fallback") for w in final.lesson.warnings)
    assert all(s.tier == "general" for s in states if s.progress and s.progress.step in ("scheme", "script", "vet"))
    assert final.vet is not None and final.vet.ok == len(ops(final.lesson)) and final.vet.open == 0
    compiled = v05.toolchain.calls[-1][0]
    assert "tier general" in compiled and compiled.count("brief ") == 5 and "aim 已知首项和公差" in compiled


async def test_unsupported_after_a_repair(v05):
    """§9.1 acceptance 2: a broken first fig answer, a repair answer that says unsupported."""
    model = series(fig=[FIG_BROKEN, "!unsupported 模板画不出来"],
                   scheme=[json.dumps(SCHEME_NO_CALC, ensure_ascii=False)], script=[BODY_NO_CALC])
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert model.count("fig") == 2 and model.count("fig", repair=True) == 1  # no further repair after it
    assert "[规则1]" in model.texts[1]  # the one repair carried the compiler's diagnostic
    assert final.tier == "general" and meta["fallback_from"] == "unsupported"
    assert meta["prompts"]["fig"] == "fig@v7" and meta["prompts"]["repair"] == "repair@v2"


async def test_template_failure_falls_back_to_general(v05):
    """§9.1 acceptance 3: the template fig still fails after three repairs."""
    model = series(fig=[FIG_BROKEN], scheme=[json.dumps(SCHEME_NO_CALC, ensure_ascii=False)], script=[BODY_NO_CALC])
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert model.count("fig") == generate.MAX_ATTEMPTS == 4
    assert final.tier == "general" and final.lesson.tier == "general"
    assert any(w.startswith("fig_fallback") for w in final.lesson.warnings)
    assert meta["fallback_from"] == "fig_failed" and meta["tier"] == "general"
    repairs = [s.progress.attempt for s in states if s.progress and s.progress.step == "repair"]
    assert repairs == [2, 3, 4]


async def test_a_calc_only_model_layer_is_the_general_tier_with_scheme_and_dual(v05):
    """Route (b) of §2.6.3 (scenario series): scheme, the second reading agrees, ready."""
    model = series()
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert [s for s, _ in model.seen] == ["fig", "scheme", "dual", "script"]
    steps = [s.progress.step for s in states if s.progress and s.status == "model"]
    assert steps == ["fig", "scheme", "vet", "script"]
    assert final.tier == "general" and final.dual == "agree" and meta["dual"] == "agree"
    assert meta["prompts"] == {"fig": "fig@v7", "scheme": "scheme@v9", "dual": "dual@v1", "script": "script@v8"}
    dual_req = model.texts[2]
    assert "fig W calc" not in dual_req and "a10" not in dual_req  # never the first calc
    # FIX5 #12: the goal is one sentence about the answer ask itself, not the lesson's aim (two quantities)
    assert "记作 s10" in dual_req and "已知首项和公差" not in dual_req
    lesson = final.lesson
    assert lesson.aim == SCHEME["aim"] and [(s.id, s.title, s.brief) for s in lesson.stanzas] == [
        (p["id"], p["title"], p["brief"]) for p in SCHEME["parts"]]
    assert lesson.figs["W"].dual == "agree"
    assert v05.toolchain.calls[-1][2] == DualMark("W", "s10", "agree", "155")  # FIX5 #3: the agreed value
    kernel = json.loads((v05.lessons_dir / "g5" / "kernel.json").read_text(encoding="utf-8"))
    assert kernel["W"]["fig"]["dual"] == "agree" and "vet" not in kernel["W"]["facts"]["s10"]


# ------------------------------------------------------------------ acceptance 6, 7: vet repair and vet_cut


async def test_vet_bad_then_fix(v05):
    """§9.1 acceptance 6 (scenario vet_bad_then_fix)."""
    v05.toolchain = StubToolchain(bad=(B3_BAD,))
    model = series(script=[body(b3=B3_BAD), body()])
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert model.count("script") == 2 and model.count("script", repair=True) == 1
    assert "[核验]" in model.texts[-1] and "a_{10}=28" in model.texts[-1]
    assert MARKERS["repair"] in model.texts[-1]
    eqs = ops(final.lesson, "math")
    assert eqs and all(op.vet in ("ok", "open") for op in eqs)
    conclusion = [op for op in ops(final.lesson, "text") if "S_{10}=155" in op.runs[0].s]
    assert conclusion and conclusion[-1].vet == "ok"
    detail = [s.progress.detail for s in states if s.progress and s.progress.step == "repair"]
    assert detail and "[核验]" in detail[0]
    assert meta["vet"]["ok"] == final.vet.ok and meta["vet"]["cut"] == 0


async def test_vet_cut_keeps_what_was_checked(v05):
    """§9.1 acceptance 7, first half (scenario vet_cut): the bad claim in b4 never gets fixed."""
    v05.toolchain = StubToolchain(bad=(B4_BAD,))
    model = series(script=[body(b4=B4_BAD)])
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert model.count("script") == generate.MAX_ATTEMPTS
    lesson = final.lesson
    assert [s.id for s in lesson.stanzas] == ["b1", "b2", "b3"]  # b4 and b5 (it marks #v1 of b4) are cut
    assert lesson.stanzas[-1].utts[-1].say == generate.CLOSING
    assert any(w.startswith("vet_cut") for w in lesson.warnings)
    assert final.vet.cut == 2 and meta["vet"]["cut"] == 2
    assert all(op.vet in ("ok", "open") for op in ops(lesson))
    assert "154" not in json.dumps(lesson.model_dump(mode="json"), ensure_ascii=False)  # the bad claim never shows
    assert v05.toolchain.calls[-1][1] is False  # the cut lesson is compiled leniently


async def test_vet_cut_before_the_first_solving_stanza_is_a_script_error(v05):
    """§9.1 acceptance 7, second half: the claim that stays bad is in b3, the first solve part."""
    v05.toolchain = StubToolchain(bad=(B3_BAD,))
    use(v05, series(script=[body(b3=B3_BAD)]))
    final, states, meta = await run(v05)
    assert (final.status, final.reason) == ("failed", "script_error")
    assert "[核验]" in final.progress.detail and final.tier == "general" and "[核验]" not in final.message


async def test_dual_differ_marks_the_answer_open(v05):
    """Scenario dual_differ (§9.1 acceptance 13): the second reading's answer differs, the fig repair
    round keeps the formalisation, the answer and every block that cites it are 未核验."""
    model = series(dual=[DUAL_BAD], fig=[FIG_CALC, FIG_CALC])
    use(v05, model)
    final, states, meta = await run(v05)
    assert final.status == "ready", final.message
    assert [s for s, _ in model.seen] == ["fig", "scheme", "dual", "fig", "script"]
    # FIX5 #5: the repair round is told the readings differ, never what the other reading wrote or found
    assert "[双路]" in model.texts[3] and "185" not in model.texts[3] and "155" in model.texts[3]
    assert "fig V calc" not in model.texts[3] and "goal" not in model.texts[3].split("<compiled>")[-1].split("</compiled>")[-1]
    assert final.dual == "differ" and meta["dual"] == "differ" and final.lesson.figs["W"].dual == "differ"
    assert v05.toolchain.calls[-1][2] == DualMark("W", "s10", "differ")
    kernel = json.loads((v05.lessons_dir / "g5" / "kernel.json").read_text(encoding="utf-8"))
    assert kernel["W"]["facts"]["s10"]["vet"] == "open" and kernel["W"]["facts"]["s10"]["vet_why"] == "model"
    cited = [op for op in ops(final.lesson) if "155" in (getattr(op, "tex", "") or op.runs[0].s)]
    assert cited and all((op.vet, op.vet_why) == ("open", "model") for op in cited)
    script_req = model.texts[-1]
    assert "没有被第二次独立读题确认" not in script_req and "留余地" not in script_req  # no hedging instruction


async def test_a_second_reading_that_does_not_compile_is_skipped(v05):
    model = series(dual=["这道题我不会"])
    use(v05, model)
    final, _, meta = await run(v05)
    assert final.status == "ready" and final.dual == "skipped" and meta["dual"] == "skipped"
    assert model.count("fig") == 1  # skipped is not a reason for a fig repair


async def test_a_scheme_that_never_passes_is_dropped(v05):
    model = series(scheme=["不是 JSON"])
    use(v05, model)
    final, _, meta = await run(v05)
    assert final.status == "ready", final.message
    assert model.count("scheme") == 1 + generate.MAX_SCHEME_FIXES
    assert any(w.startswith("scheme_dropped") for w in final.lesson.warnings)
    assert final.dual == "agree"  # no scheme: the answer is the ask of the last check
    assert final.lesson.aim is None


# ------------------------------------------------------------------ units


def results_of(fig: str = FIG_CALC) -> dict[str, KernelResult]:
    return dict(StubToolchain().compile(fig + "\nstanza s0 x\n> x\nqa _fallback\n> x\n", {}).kernel)


def test_check_figs_raises_unsupported_and_keeps_only_a_short_reason():
    with pytest.raises(generate.Unsupported) as e:
        generate.check_figs(StubToolchain(), "lesson x\nuse D1\n!unsupported " + "很长" * 80, None, PROBLEM, True)
    assert len(e.value.reason) == 80
    with pytest.raises(ScriptError):
        generate.check_figs(StubToolchain(), "lesson x\nuse D1\n", None, PROBLEM, True)


def test_scheme_checks():
    r = results_of()
    assert read_scheme(json.dumps(SCHEME, ensure_ascii=False), r, PROBLEM, "general").answer == "W.s10"
    bad = {**SCHEME, "aim": "答案是 155", "parts": SCHEME["parts"][:2], "answer": None}
    d = check_scheme(LessonScheme.model_validate(bad), r, PROBLEM)
    joined = "\n".join(d)
    assert "3 到 6 段" in joined and "155" in joined and "缺 solve recap" in joined  # scheme@v2: verify is optional
    assert "没有被任何一段用到" in joined and "answer 不能是 null" in joined
    wrong = {**SCHEME, "parts": [{**p, "facts": ["W.nope"]} if p["id"] == "b3" else p for p in SCHEME["parts"]]}
    assert any("W.nope" in x for x in check_scheme(LessonScheme.model_validate(wrong), r, PROBLEM))
    with pytest.raises(SchemeError) as e:
        read_scheme('{"aim": "x", "parts": [], "extra": 1}', r, PROBLEM)
    assert any("extra" in x for x in e.value.diagnostics)


def test_tidy_scheme_fixes_what_is_unambiguous_before_the_check():
    """2026-12-13 (lb85c40b0f2: the scheme went back twice for asks no part cited): renumbered ids, a slot naming the
    one figure that has the name, an unknown slot dropped, an uncited ask added to the solve part that cites its figure
    (never read / idea). Counts only; the text is untouched when nothing changed."""
    from tutor.prep.scheme import tidy_scheme

    r = results_of()
    good = json.dumps(SCHEME, ensure_ascii=False)
    assert tidy_scheme(good, r) == (good, {})
    assert tidy_scheme("not json", r) == ("not json", {})
    parts = [dict(p) for p in SCHEME["parts"]]
    parts[0]["id"] = "b0"
    parts[2]["facts"] = ["V.a10", "W.nope"]  # V does not exist; W has no nope
    parts[3]["kind"], parts[3]["facts"], parts[4]["facts"] = "solve", [], []  # W.s10 cited by nobody
    text, n = tidy_scheme(json.dumps({**SCHEME, "parts": parts, "answer": "V.s10"}, ensure_ascii=False), r)
    assert n == {"scheme:ids": 1, "scheme:slot_fig": 2, "scheme:slot_dropped": 1, "scheme:ask_added": 1}
    fixed = read_scheme(text, r, PROBLEM, "general")
    assert [p.id for p in fixed.parts][:2] == ["b1", "b2"] and fixed.answer == "W.s10"
    assert fixed.parts[2].facts == ["W.a10", "W.s10"]  # the solve part that already cites W
    # a net's ask goes to the solve part that unfolds when no part cites the net yet
    unfold = [dict(p) for p in SCHEME["parts"]]
    unfold[3] = {**unfold[3], "kind": "solve", "brief": "把侧面展开成平面图求和", "facts": []}
    unfold[2], unfold[4] = {**unfold[2], "facts": []}, {**unfold[4], "facts": []}
    text, n = tidy_scheme(json.dumps({**SCHEME, "parts": unfold}, ensure_ascii=False), r, net={"W"})
    got = json.loads(text)["parts"]
    assert got[3]["facts"] == ["W.a10", "W.s10"] and got[2]["facts"] == [] and n == {"scheme:ask_added": 2}


def test_brief_may_run_to_eighty_characters_and_general_tier_briefs_may_say_0_and_1():
    r = results_of()
    long = {**SCHEME, "parts": [{**p, "brief": "由" * 75} if p["id"] == "b3" else p for p in SCHEME["parts"]]}
    assert check_scheme(LessonScheme.model_validate(long), r, PROBLEM, "general") == []
    longer = {**SCHEME, "parts": [{**p, "brief": "由" * 81} if p["id"] == "b3" else p for p in SCHEME["parts"]]}
    assert any("不能超过 80 个字" in x for x in check_scheme(LessonScheme.model_validate(longer), r, PROBLEM, "general"))
    one = {**SCHEME, "parts": [{**p, "brief": "化成 n-1 的式子"} if p["id"] == "b3" else p for p in SCHEME["parts"]]}
    assert check_scheme(LessonScheme.model_validate(one), r, PROBLEM, "general") == []
    assert any("题目原文没有的数 1" in x for x in check_scheme(LessonScheme.model_validate(one), r, PROBLEM, "exact"))


def _parts(**kinds_facts):
    """SCHEME with the kind / facts of some parts replaced: b4=("solve", ["W.s10"])."""
    parts = [{**p, "kind": kinds_facts[p["id"]][0], "facts": kinds_facts[p["id"]][1]} if p["id"] in kinds_facts else p
             for p in SCHEME["parts"]]
    return LessonScheme.model_validate({**SCHEME, "parts": parts})


def test_a_read_or_idea_part_may_not_cite_the_net():
    """展开图太早 (scheme@v5): the facts of an unfolded net (and what its net line folds in, h=W.hc) belong to the solve
    part that unfolds; a read / idea part citing them is sent back. ``net`` is ``teaching.net_keys`` of the model layer."""
    r = results_of()
    early = _parts(b2=("idea", ["W.a10"]), b3=("solve", ["W.a10"]))
    assert check_scheme(early, r, PROBLEM) == []  # no net in the model layer
    d = check_scheme(early, r, PROBLEM, net={"W"})  # W stands in for a net figure N
    assert len(d) == 1 and d[0].startswith("[课纲] parts[1].facts：W.a10 是展开图里的量")
    assert check_scheme(early, r, PROBLEM, net={"W.a10"})  # a folded fact (h=W.hc) counts too
    assert check_scheme(_parts(b3=("solve", ["W.a10"])), r, PROBLEM, net={"W"}) == []  # the solve part may


def test_verify_is_optional_but_must_cite_a_checked_fact():
    """scheme@v2 (讲法修订): read / idea / solve / recap are required; a verify part only when there is a real check,
    and then it cites a checked ask or a proof, as in scheme@v1."""
    r = results_of()
    assert check_scheme(_parts(b4=("solve", ["W.s10"])), r, PROBLEM) == []  # no verify part: fine
    assert check_scheme(_parts(b4=("verify", ["W.s10"])), r, PROBLEM) == []  # W.s10 has a check
    d = check_scheme(_parts(b4=("verify", ["W.a10"]), b5=("recap", ["W.s10"])), r, PROBLEM)
    assert len(d) == 1 and "parts[3]（verify）" in d[0] and "W.s10" in d[0]
    # two solve parts (an option that needs real calculation gets its own part) and no verify
    assert check_scheme(_parts(b3=("solve", ["W.a10"]), b4=("solve", ["W.s10"])), r, PROBLEM) == []
    missing = check_scheme(_parts(b3=("verify", ["W.s10"]), b4=("verify", ["W.s10"])), r, PROBLEM)
    assert any("缺 solve" in x and "verify 只在有真正的检验时才写" in x for x in missing)
    # exact tier, nothing checked in the kernel: a verify part has nothing to cite and is refused
    calc = results_of(FIG_CALC.replace("  check s10 == 155\n", ""))
    plain = {**SCHEME, "answer": None}
    with_verify = LessonScheme.model_validate(plain)
    d = check_scheme(with_verify, calc, PROBLEM, "exact")
    assert len(d) == 1 and "parts[3] 是 verify 段" in d[0] and "删掉这一段" in d[0]
    without = LessonScheme.model_validate({**plain, "parts": [{**p, "kind": "solve"} if p["kind"] == "verify" else p
                                                              for p in SCHEME["parts"]]})
    assert check_scheme(without, calc, PROBLEM, "exact") == []
    # general tier: the vet layer checks what the verify part writes, so it may stand without a checked fact
    assert check_scheme(LessonScheme.model_validate(SCHEME_NO_CALC), {}, PROBLEM, "general") == []


def test_apply_scheme_writes_aim_titles_and_briefs():
    scheme = LessonScheme.model_validate(SCHEME)
    src = generate.finish(generate.assemble(FIG_CALC, "aim 别的\n" + body()), "general", scheme)
    lines = src.splitlines()
    assert lines[2] == "tier general" and "aim 已知首项和公差，求第十项和前十项的和" in lines
    assert "stanza b1 审题" in lines and lines[lines.index("stanza b1 审题") + 1] == "brief 读出首项和公差"
    assert "aim 别的" not in src and script_diagnostics(src, scheme) == []
    swapped = src.replace("stanza b2 ", "stanza b9 ")
    assert any("b2" in d and "b9" in d for d in script_diagnostics(swapped, scheme))
    assert "tier" not in generate.with_tier(src, "exact")


def test_plan_cut_follows_tags_and_numbers():
    src = generate.finish(generate.assemble(FIG_CALC, body(b4=B4_BAD)), "general", LessonScheme.model_validate(SCHEME))
    line = next(i for i, ln in enumerate(src.splitlines(), 1) if B4_BAD in ln)
    kinds = {p["id"]: p["kind"] for p in SCHEME["parts"]}
    cut, n = generate.plan_cut(src, [f"第{line}行 [核验] 不成立"], PROBLEM, kinds)
    assert n == 2 and "stanza b4" not in cut and "stanza b5" not in cut and "qa _fallback" in cut
    assert cut.count(generate.CLOSING) == 1
    # a compile error outside what the cut removes: no cut
    assert generate.plan_cut(src, [f"第{line}行 [核验] 不成立", "第3行 [规则1] 别的错"], PROBLEM, kinds) is None
    # no scheme: a stanza with an eq is a solving one
    assert generate.plan_cut(src, [f"第{line}行 [核验] 不成立"], PROBLEM, {})[1] == 2


def test_dual_part_keeps_only_var_func_let_ask():
    src = generate.dual_part("```\n" + DUAL_GOOD + "```")
    assert "check" not in src and "ask goal" in src and src.startswith("lesson gen")
    with pytest.raises(ScriptError):
        generate.dual_part("fig Z solid3d\n  solid cube\n")
    with pytest.raises(ScriptError):
        generate.dual_part("fig Z calc\n  prove q = holds(gt(1, 0))\n  span [1, 2]\n")


class _VetKernel:
    def __init__(self):
        self.asked: list[list[str]] = []

    def evaluate(self, scene):
        raise AssertionError

    def holds(self, scene, rel):
        return None

    def vet(self, basis, claims, budget_ms):
        self.asked.append([c.id for c in claims])
        return [VetVerdict(claim=c.id, state="open", why="timeout") if "slow" in c.parts[0]
                else VetVerdict(claim=c.id, state="ok", sides=[c.parts[0]]) for c in claims]


def test_memo_kernel_passes_vet_through_and_keeps_verdicts_per_claim():
    inner = _VetKernel()
    memo = MemoKernel(inner)
    assert isinstance(memo, VetPort) and not isinstance(MemoKernel(object()), VetPort)  # type: ignore[arg-type]
    basis = VetBasis(problem="p", numbers=[], scenes=[], facts={})
    claims = [Claim(id="c1", line=3, kind="rel", parts=["1+1=2"]), Claim(id="c2", line=4, kind="rel", parts=["2=2"], prev="c1"),
              Claim(id="c3", line=5, kind="rel", parts=["slow"])]
    first = memo.vet(basis, claims, 1000)
    assert [v.claim for v in first] == ["c1", "c2", "c3"] and inner.asked == [["c1", "c2", "c3"]]
    again = [Claim(id="x1", line=9, kind="rel", parts=["1 + 1 = 2"]), Claim(id="x2", line=10, kind="rel", parts=["2=2"], prev="x1"),
             Claim(id="x3", line=11, kind="rel", parts=["slow"])]
    second = memo.vet(basis, again, 1000)
    assert [v.claim for v in second] == ["x1", "x2", "x3"] and inner.asked[-1] == ["x3"]  # timeouts are not kept
    alone = memo.vet(basis, [Claim(id="y", line=1, kind="rel", parts=["2=2"])], 1000)  # no prev: another claim
    assert inner.asked[-1] == ["y"] and alone[0].claim == "y"


def test_dual_kernel_marks_only_the_answer_of_its_block():
    r = results_of()["W"]
    marked = mark_dual(r, DualMark("W", "s10", "differ"))
    assert marked.fig.dual == "differ" and (marked.facts["s10"].vet, marked.facts["s10"].vet_why) == ("open", "model")
    assert marked.facts["a10"].vet is None and r.facts["s10"].vet is None  # the original is not changed
    agree = mark_dual(r, DualMark("W", "s10", "agree"))
    assert agree.fig.dual == "agree" and agree.facts["s10"].vet is None
    assert mark_dual(r, DualMark("V", "s10", "differ")) is r

    class Inner:
        def evaluate(self, scene):
            return r

        def holds(self, scene, rel):
            return True

    k = DualKernel(Inner(), DualMark("W", "s10", "skipped"))
    assert k.evaluate(type("S", (), {"name": "W"})()).facts["s10"].vet == "open"
    assert not isinstance(k, VetPort) and k.holds(None, None) is True


def test_prompts_v05_load_and_carry_their_markers():
    # 展开图: fig@v3; 讲法 2026-12: scheme@v5 script@v6; 题目卡片 (harness phase 2): fig@v4 scheme@v6
    # 修复原因 2026-12-13: scheme@v7, script@v7; 2026-12-13 item 20: fig@v5 (an ask for every intermediate quantity)
    # 圆柱、圆锥 (2026-12): fig@v6, scheme@v8, script@v8
    for name, version in (("fig", 7), ("scheme", 9), ("dual", 1), ("script", 8), ("repair", 2)):
        p = prompt(name)
        assert p.id == f"{name}@v{version}" and p.role == "lesson_writer" and MARKERS[name] in p.body
        assert not [m for k, m in MARKERS.items() if k != name and m in p.body]
    assert "!unsupported" in prompt("fig").body and "[核验]" in prompt("repair").body
    sheet = cheatsheet()
    assert "（PC、A1M）；没有坐标字面量" not in sheet and "坐标字面量只许写在 diagram 块里" in sheet
    assert "choose" in cheatsheet("calc") and "【呈现层】" not in cheatsheet("calc")


def test_public_state_names_the_tier(p01_lesson):
    from tutor.api.routes import public_state

    state = public_state(LessonState(id="p01", status="ready", lesson=p01_lesson))
    assert state.tier == "exact" and json.loads(state.model_dump_json())["tier"] == "exact"
    assert public_state(LessonState(id="x", status="ocr")).tier is None


def test_the_store_reads_tier_vet_and_dual_from_meta(tmp_path, p01_lesson):
    from tutor.prep.store import LessonStore

    folder = tmp_path / "lgen"
    folder.mkdir()
    lesson = p01_lesson.model_copy(update={"tier": "general"})
    (folder / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps({"model": "c:m", "tier": "general", "vet": {"ok": 3, "open": 1, "cut": 0},
                                                  "dual": "differ"}), encoding="utf-8")
    state = LessonStore(tmp_path).get("lgen")
    assert (state.tier, state.vet.ok, state.vet.open, state.dual, state.model) == ("general", 3, 1, "differ", "c:m")
    (folder / "meta.json").unlink()
    (folder / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
    import os
    os.utime(folder / "lesson.json", ns=(1, 1))
    state = LessonStore(tmp_path).get("lgen")
    assert state.tier == "exact" and state.vet is None and state.dual is None
