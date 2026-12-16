"""WP6-K: live answers v2 (docs/V05-ARCH.md §3.3, §2.4.4, §2.7, §9.2 acceptance 4; docs/handoff/V06-K.md).

The model is ``tutor.testing.FakeChat``; the compiler and the kernel are the real ones (with the vet layer), against
three lesson packages: p01 (exact tier), p08 (general tier) and p03-poll (exact tier with two polls, compiled here
by WP6-B's compiler). Nothing is logged of a question or an answer; no key is read."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from contracts import Lesson, TtsResult, Utt
from contracts.session import DownMsg
from tutor.live import strict
from tutor.live.answerer import (
    Fallback, LiveAnswerer, calc_lines, classify, load_package, needed_calc, quote_line, splice, without_polls,
)
from tutor.live.board import Sentence
from tutor.live.chain import LIVE_QA, NEUTRAL_FALLBACK, LiveBrain, brain_factory
from tutor.live.vetlive import BudgetKernel, LIVE_SENTENCE_MS, live_toolchain, pending_polls, poll_leak
from tutor.prep.prompts import LIVE_MODE, MARKERS, cheatsheet, prompt
from tutor.prep.toolchain import BoardScriptToolchain, MemoKernel, load_toolchain
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import SilentTts
from tutor.voice import create_router
from tutor.voice.brain import AskContext
from tutor.voice.clips import SessionClips

MISS = "这条高为什么在三角形外面不会出现"  # matches no qa branch of p01
DOWN = TypeAdapter(DownMsg)


# ------------------------------------------------------------------ packages


def _package(dst, root, script: str, lesson: Lesson, kernel: dict | None = None):
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy(root / "fixtures" / "scripts" / script, dst / "script.bs")
    (dst / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    if kernel is not None:
        (dst / "kernel.json").write_text(json.dumps(kernel, ensure_ascii=False), encoding="utf-8")
    return dst


def _compiled(lesson: Lesson, folder):
    """The server lesson and kernel results of a package's script, with the real compiler."""
    pkg = load_package(lesson, folder)
    out = load_toolchain(memo=False).compile(pkg.script, {"D1": pkg.bundle}, problem_text=pkg.problem, strict=False)
    return out.lesson, {name: r.model_dump(mode="json") for name, r in out.kernel.items()}


@pytest.fixture
def p01(tmp_path, root, p01_lesson):
    d = _package(tmp_path / "p01", root, "p01.bs", p01_lesson)
    shutil.copy(root / "fixtures" / "golden" / "p01.kernel.json", d / "kernel.json")
    return p01_lesson, d


@pytest.fixture(scope="module")
def p08(tmp_path_factory, request):
    from tutor.prep.config import repo_root

    root = repo_root()
    base = Lesson.model_validate_json((root / "fixtures" / "golden" / "p08.lesson.json").read_text(encoding="utf-8"))
    d = _package(tmp_path_factory.mktemp("p08") / "p08", root, "p08.bs", base)
    lesson, kernel = _compiled(base, d)
    _package(d, root, "p08.bs", lesson, kernel)
    return lesson, d


@pytest.fixture(scope="module")
def p03poll(tmp_path_factory):
    from tutor.prep.config import repo_root

    root = repo_root()
    base = Lesson.model_validate_json((root / "fixtures" / "golden" / "p03.lesson.json").read_text(encoding="utf-8"))
    d = _package(tmp_path_factory.mktemp("p03poll") / "p03poll", root, "p03-poll.bs", base)
    lesson, kernel = _compiled(base, d)
    assert [p.id for p in lesson.polls] == ["k1", "k2"] and lesson.polls[0].key is not None
    _package(d, root, "p03-poll.bs", lesson, kernel)
    return lesson, d


def ctx(stanza="b4", utt="b4.u2", **kw) -> AskContext:
    return AskContext(session="s", lesson_id="x", via="typed", stanza=stanza, utt=utt, ms=500, **kw)


def brain(pkg, reply, **kw) -> LiveBrain:
    lesson, folder = pkg
    chat = reply if isinstance(reply, FakeChat) else FakeChat(reply)
    return LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=chat), folder, **kw)


async def utts(b: LiveBrain, question: str = MISS, c: AskContext | None = None) -> list[Utt]:
    return [u async for u in b.answer(question, c or ctx())]


def fell_back(got: list[Utt]) -> bool:
    return bool(got) and all(u.id.startswith("qa._fallback.") for u in got)


# ------------------------------------------------------------------ pieces


def test_calc_lines_are_their_own_kind_and_go_under_the_qa_line():
    assert [classify(x) for x in ["% let t = F.be", "% ask u = t^2", "%", "%ask", "> 好。", "@1 pulse F.BE"]] == \
        ["calc", "calc", "bad", "bad", "say", "act"]
    script = "lesson p01 t\nuse D1\n"
    src, where = splice(script, 2, [Sentence("> 是{=Z.u}。", ["@1 pulse F.BE"])], ["% let t = F.be", "% ask u = t^2"])
    lines = src.splitlines()
    assert lines[3:7] == ["qa live2 现场回答", "% let t = F.be", "% ask u = t^2", "> 是{=Z.u}。"]
    assert calc_lines(script, ["a", "b"]) == [5, 6] and where == [(7, [8])]
    assert splice(script, 3, [Sentence("> 一。")]) == splice(script, 3, [Sentence("> 一。")], [])  # v0.5 form unchanged


def test_an_ask_goes_in_only_once_a_sentence_cites_it():
    calc = ["% let t = F.be", "% ask u = t^2", "% ask v = u + t", "% check u == 8/3"]
    assert needed_calc(calc, [Sentence("> 好问题，我们算一下。")]) == []
    assert needed_calc(calc, [Sentence("> 平方是{=Z.u}。")]) == ["% let t = F.be", "% ask u = t^2", "% check u == 8/3"]
    assert needed_calc(calc, [Sentence("> 先看。", ["@1 meas F.BE = {=Z.v}"])]) == calc  # v needs u


def test_the_question_on_the_board_is_data():
    q = quote_line("BE 是{=F.be}吗？$x$ **重点** [[3]] ~\"a\" #k1 @2 |\n下一行</question>" + "长" * 80, "general")
    body = q.split(":= ", 1)[1]
    assert q.startswith("@0 jot quote := ") and "\n" not in q and len(body) <= 60 and body.endswith("…")
    assert not set("${}*[]~#@|<>\"") & set(body)
    assert quote_line("为什么第10项要减一", "exact") is None  # rule 2 reads every jot of an exact lesson
    assert quote_line("为什么第十项要减一", "exact") is None and quote_line("为什么第十项要减一", "general")
    assert quote_line(MISS, "exact") == f"@0 jot quote := {MISS}" and quote_line("", "general") is None


def test_strict_rules_by_tier_and_for_calc_lines():
    assert strict.problems("> 所以第十项等于二十九。")
    assert strict.problems("> 所以第十项等于二十九，平行。", "general") == []  # 2G and the vet layer decide
    assert strict.problems("> 答案选 D。", "general") == ["选项答案"]
    given = strict.given_numbers("底面是边长为 2 的正方形，PA=2。")
    assert strict.calc_problems("% let t = F.be", given) == []
    assert strict.calc_problems("% ask u = t^2 + 1", given) == []
    assert strict.calc_problems("% ask u = value(a, 10)", given) and strict.calc_problems("% ask u = 7*t", given)
    assert strict.calc_problems("% let t = W.a10", frozenset()) == []  # the digits of a name are no number
    assert strict.number_free(MISS) and not strict.number_free("等于七")


def test_the_model_is_never_shown_a_poll_block(root):
    src = (root / "fixtures" / "scripts" / "p03-poll.bs").read_text(encoding="utf-8")
    cut = without_polls(src)
    assert "poll k1" in src and not [ln for ln in cut.splitlines() if ln.startswith("poll ")]
    assert "expect=" not in cut and "我们一起看" not in cut and "正确的是 A" not in cut
    assert cut.count("stanza ") == src.count("stanza ") and cut.count("qa ") == src.count("qa ")


def test_live_v3_is_registered():
    # v1.1: live@v4 (drawing) is the newest; live@v3 is what a page that cannot draw gets (LiveAnswerer.request)
    assert prompt("live").id == "live@v4"
    p = prompt("live", 3)
    assert p.id == "live@v3" and p.role == "answerer" and "mode" in p.inputs
    assert MARKERS["live"] in p.body and not [m for k, m in MARKERS.items() if k != "live" and m in p.body]
    assert MARKERS["live"] in prompt("live", 1).body  # the scripted mock models key on it for both versions
    assert "二十个字" in p.body and "% let t = F.be" in p.body and "绝不说出这道小题的答案" in p.body
    sheet = cheatsheet("live")
    assert "% let t = F.be" in sheet and "choose" in sheet and "quote 由系统写" in sheet and "stanza" not in sheet
    assert "槽位" in LIVE_MODE["exact"] and "核验" in LIVE_MODE["general"]


# ------------------------------------------------------------------ exact tier: calc on the spot, re-ask


async def test_a_new_number_computed_on_the_spot_is_read_as_a_slot(p01):
    b = brain(p01, "% let t = F.be\n% ask u = t^2\n> 好问题，我们算一下。\n> 它的平方是{=Z.u}。\n")
    got = await utts(b)
    assert [u.say for u in got] == ["好问题，我们算一下。", "它的平方是三分之八。"]
    assert [u.id for u in got] == ["qa.live1.u1", "qa.live1.u2"] and len(b.hub.chat.calls) == 1


async def test_a_made_up_constant_in_a_calc_line_is_re_asked_once(p01):
    b = brain(p01, "% let t = F.be\n% ask u = 7*t\n> 它是{=Z.u}。\n")
    got = await utts(b)
    assert fell_back(got) and [u.say for u in got] == [NEUTRAL_FALLBACK]
    calls = b.hub.chat.calls
    assert len(calls) == 2 and [m.role for m in calls[1].messages] == ["user", "assistant", "user"]
    assert "% ask u = 7*t" in calls[1].messages[1].text and "演算里的数不在题目原文里" in calls[1].messages[2].text
    assert b.live.last_reason == "compile"


async def test_one_re_ask_with_diagnostics_can_fix_the_answer(p01):
    b = brain(p01, FakeChat(["> 所以 BE 等于 7。\n", "> 它的长是{=F.be}。\n"]))
    got = await utts(b)
    assert [u.say for u in got] == ["它的长是三分之二倍根号六。"] and got[0].id == "qa.live1.u1"
    fix = b.hub.chat.calls[1].messages[-1].text
    assert "<diagnostics>" in fix and "「> 所以 BE 等于 7。」" in fix and "数字" in fix
    assert b.live.reasks == 1 and b.live.last_reason is None


async def test_one_re_ask_after_the_first_sentence_and_none_when_the_model_declines(p01):
    # V11-FIX1 (§15 item 1): only the first sentence went out, so the second one's failure asks once more to go on
    # from the second sentence (before: no re-ask once a sentence went out). The same reply again fails again: the
    # answer stops there (one re-ask per answer) and the fallback plays; the repeated first sentence is not said twice.
    b = brain(p01, "> 先看 BE，它的长是{=F.be}。\n> 所以 BD 等于 9。\n")
    got = await utts(b)
    assert [u.say for u in got] == ["先看 BE，它的长是三分之二倍根号六。", NEUTRAL_FALLBACK]
    assert len(b.hub.chat.calls) == 2 and b.live.last_reason == "number"
    assert "第一句已经说给学生听了，不要重复" in b.hub.chat.calls[1].messages[-1].text
    declined = brain(p01, "!fallback\n")
    assert fell_back(await utts(declined)) and len(declined.hub.chat.calls) == 1


async def test_a_dropped_answer_leaves_its_reason_code_for_the_next_prompt(p01):
    chat = FakeChat(["> 所以 BE 等于 7。\n", "> 所以 BE 等于 7。\n", "> 它的长是{=F.be}。\n", "> 好。\n"])
    b = brain(p01, chat)
    await utts(b)
    await utts(b, "那BD呢", ctx(history=[(MISS, LIVE_QA)]))
    assert "<last>\nnumber\n</last>" in chat.calls[2].messages[0].text  # turn 2's first request
    await utts(b, "那PC呢", ctx(history=[(MISS, LIVE_QA), ("那BD呢", LIVE_QA)]))
    assert "<last>\n（没有）\n</last>" in chat.calls[3].messages[0].text


async def test_the_v2_prompt_has_the_brief_the_mode_and_no_poll(p01):
    b = brain(p01, "> 好。\n")
    await utts(b)
    req = b.hub.chat.calls[0]
    user, system = req.messages[0].text, req.system
    brief = next(s for s in p01[0].stanzas if s.id == "b4")
    assert f"<brief>\n{brief.brief or brief.title}\n</brief>" in user
    assert "<poll>\n（学生没有在作答）\n</poll>" in user and "第一句不超过二十个字" in user
    assert LIVE_MODE["exact"] in system and MARKERS["live"] in system and "{=F.be}" in system
    assert "% let t = F.be" in system  # the live cheat sheet


async def test_the_question_is_quoted_on_the_board_of_the_first_sentence(p01):
    b = brain(p01, "> 好问题。\n> 它的长是{=F.be}。\n", quote=True)
    got = await utts(b)
    quote = [op for op in got[0].ops if op.k == "text" and op.role == "quote"]
    assert len(quote) == 1 and "".join(r.s for r in quote[0].runs) == MISS
    assert not [op for op in got[1].ops if op.k == "text"]
    numbered = brain(p01, "> 好问题。\n", quote=True)
    (one,) = await utts(numbered, "为什么PA等于2")  # a number in the question: no quote in the exact tier
    assert one.ops == [] and one.say == "好问题。"
    assert brain_factory(lambda i: p01[0], FakeHub({}), p01[1].parent, tts=None)("p01").live.quote is True


# ------------------------------------------------------------------ general tier: vetting on the spot


async def test_a_literal_formula_is_vetted_on_the_spot(p08):
    b = brain(p08, "> 第十项@1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=29$\n")
    (u,) = await utts(b, "第十项为什么是三乘十减一", ctx("b3", "b3.u3"))
    assert [(op.k, op.vet) for op in u.ops] == [("text", "ok")]
    assert b.hub.chat.calls[0].system.count(LIVE_MODE["general"]) == 1


async def test_a_bad_formula_is_re_asked_once_then_the_fallback(p08):
    """Acceptance 4: a vet `bad` → one re-ask → still `bad` → `_fallback` (the session adds notice model_fallback)."""
    b = brain(p08, "> 第十项@1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=28$\n")
    got = await utts(b, "第十项为什么是三乘十减一", ctx("b3", "b3.u3"))
    own = next(q for q in p08[0].qas if q.id == "_fallback")
    assert [u.say for u in got] == [u.say for u in own.utts] and fell_back(got)
    calls = b.hub.chat.calls
    assert len(calls) == 2 and "[核验]" in calls[1].messages[-1].text and "28" in calls[1].messages[-1].text
    assert "第103行" not in calls[1].messages[-1].text  # addressed by the answer's own line, not the spliced script
    assert b.live.last_reason == "vet"


async def test_a_bad_formula_fixed_by_the_re_ask_plays(p08):
    chat = FakeChat(["> 第十项@1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=28$\n",
                     "> 第十项@1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=29$\n"])
    (u,) = await utts(brain(p08, chat), "第十项为什么是三乘十减一", ctx("b3", "b3.u3"))
    assert u.say == "第十项这样算。" and [op.vet for op in u.ops] == ["ok"]


async def test_calc_lines_work_in_the_general_tier_too(p08):
    b = brain(p08, "% let t = W.a10\n% ask u = t + 1\n> 再加一就是{=Z.u}。\n")
    (u,) = await utts(b, "第十项再加一是多少", ctx("b3", "b3.u3"))
    assert u.say == "再加一就是三十。"


class Recorder:
    """A kernel that records the vet budgets it is given."""

    def __init__(self, inner):
        self.inner, self.budgets = inner, []

    def evaluate(self, scene):
        return self.inner.evaluate(scene)

    def holds(self, scene, rel):
        return self.inner.holds(scene, rel)

    def vet(self, basis, claims, budget_ms):
        self.budgets.append(budget_ms)
        return self.inner.vet(basis, claims, budget_ms)


async def test_the_live_vet_budget_is_800_ms_a_sentence(p08):
    from kernel import Kernel

    rec = Recorder(Kernel())
    tc = BoardScriptToolchain(MemoKernel(rec))
    lesson, folder = p08
    live = LiveAnswerer(lesson, folder, toolchain=lambda: tc)
    b = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(
        "> 第二十项@1这样算。\n@1 jot derive := $a_{20}=3\\times20-1=59$\n")), folder, answerer=live)
    await asyncio.to_thread(live.warm)
    assert rec.budgets and set(rec.budgets) == {20000}  # warm-up: the prep budget, so the lesson's claims are cached
    rec.budgets.clear()
    t0 = time.perf_counter()
    (u,) = await utts(b, "第二十项是多少", ctx("b3", "b3.u3"))
    took = time.perf_counter() - t0
    assert rec.budgets == [LIVE_SENTENCE_MS] and [op.vet for op in u.ops] == ["ok"] and took < 5


def test_live_toolchain_caps_the_budget_whatever_the_toolchain():
    class Inner:
        def evaluate(self, scene):
            return scene

        def holds(self, scene, rel):
            return True

        def vet(self, basis, claims, budget_ms):
            return budget_ms

    k = BudgetKernel(Inner())
    assert k.vet(None, [], 20000) == LIVE_SENTENCE_MS and k.vet(None, [], 300) == 300 and k.calls == [800, 300]
    no_vet = BudgetKernel(type("K", (), {"evaluate": lambda s, x: x, "holds": lambda s, a, b: True})())
    assert not hasattr(no_vet, "vet")
    twin = live_toolchain(BoardScriptToolchain(Inner()))  # WP6-M's compile takes vet_budget_ms; before, a kernel twin
    assert getattr(twin, "budget_ms", None) == LIVE_SENTENCE_MS or isinstance(twin.kernel, BudgetKernel)

    class Takes:
        name = "takes"

        def compile(self, src, materials, *, problem_text=None, strict=True, vet_budget_ms=20000):
            return vet_budget_ms

    assert live_toolchain(Takes()).compile("", {}) == LIVE_SENTENCE_MS
    plain = type("Plain", (), {"compile": lambda self, src, materials, **kw: kw})()
    assert live_toolchain(plain) is plain


# ------------------------------------------------------------------ polls: the answer is never said


def polling(stanza="b2", poll="k1", tries=1) -> AskContext:
    return AskContext(session="s", lesson_id="p03poll", via="speech", stanza=stanza, utt=f"{stanza}.u2", ms=0,
                      state="polling", poll=poll, tries=tries)


async def test_the_answer_of_the_waiting_poll_is_never_said(p03poll):
    b = brain(p03poll, "> 你看导数的因式。\n> 较小的根是{=G.x1}。\n")
    got = await utts(b, "为什么要令导数等于零", polling())
    assert [u.say for u in got] == ["你看导数的因式。", *[u.say for u in got[1:]]] and fell_back(got[1:])
    assert all("负一" not in u.say for u in got)
    first = brain(p03poll, "> 较小的根是{=G.x1}。\n")
    assert fell_back(await utts(first, "为什么要令导数等于零", polling()))
    assert len(first.hub.chat.calls) == 2 and "小题 k1" in first.hub.chat.calls[1].messages[-1].text
    assert "负一" not in first.hub.chat.calls[1].messages[-1].text


async def test_the_prompt_knows_the_poll_but_not_its_answer(p03poll):
    b = brain(p03poll, "> 先看看导数分解成的因式。\n")
    (u,) = await utts(b, "为什么要令导数等于零", polling(tries=1))
    assert u.say == "先看看导数分解成的因式。"
    req = b.hub.chat.calls[0]
    user = req.messages[0].text
    k1 = p03poll[0].polls[0]
    assert "学生正在作答小题 k1" in user and "已经答错或超时 1 次" in user and k1.ask[0].say in user
    assert k1.hint[0].say in user
    for secret in [*(x.say for x in k1.right + k1.reveal), "expect="]:
        assert secret not in user and secret not in req.system


async def test_once_the_poll_is_over_its_value_may_be_said(p03poll):
    lesson = p03poll[0]
    assert [p.id for p in pending_polls(lesson, "b2", None)] == ["k1", "k2"]
    assert [p.id for p in pending_polls(lesson, "b4", None)] == [] and pending_polls(lesson, None, None)
    (u,) = await utts(brain(p03poll, "> 较小的根是{=G.x1}。\n"), "那个根是多少", ctx("b4", "b4.u1"))
    assert u.say == "较小的根是负一。"
    leaked = Utt(id="x", say="答案是负一。", audio=None, dur=0, timing="interp", times=[], ops=[])
    assert poll_leak(leaked, pending_polls(lesson, "b2", "k1")) == "k1" and poll_leak(leaked, []) is None


def test_fix6_the_right_letter_of_a_waiting_choice_poll_is_never_said(p03poll):
    """FIX6 #9: 「正确的是 A」 at k2 compiled and would have been voiced; the poll guard now names the letter too."""
    lesson, folder = p03poll
    a = LiveAnswerer(lesson, folder)
    for src in ("> 正确的是 A。", "> 应该选 A。"):
        with pytest.raises(Fallback) as e:
            a.compile_sentence(1, [], Sentence(src), at=("b3", "k2", ("k1",)))
        assert e.value.reason in ("poll", "relation"), src
    leaked = Utt(id="x", say="正确的是 A。", audio=None, dur=0, timing="interp", times=[], ops=[])
    assert poll_leak(leaked, pending_polls(lesson, "b3", "k2", ("k1",))) == "k2"
    point = Utt(id="y", say="A 点在 D 点的左边。", audio=None, dur=0, timing="interp", times=[], ops=[])
    assert poll_leak(point, pending_polls(lesson, "b3", "k2", ("k1",))) is None


def test_fix6_a_signed_numeral_is_a_number(p03poll):
    """FIX6 #10: 「极大值是负一」 (false) and 「较小的根是负壹」 passed the strict rules of the exact tier."""
    lesson, folder = p03poll
    a = LiveAnswerer(lesson, folder)
    for src, at in (("> 极大值是负一。", ("b6", None)), ("> 函数在负一处取极小值。", ("b6", None)),
                    ("> 较小的根是负壹。", ("b2", "k1"))):
        assert strict.problems(src[2:]), src
        with pytest.raises(Fallback):
            a.compile_sentence(1, [], Sentence(src), at=at)


def test_fix6_a_closed_poll_is_not_pending(p03poll):
    lesson = p03poll[0]
    assert [p.id for p in pending_polls(lesson, "b1", None, ("k1",))] == ["k2"]
    assert [p.id for p in pending_polls(lesson, "b2", "k1", ("k1",))] == ["k1", "k2"]  # the one being answered stays


# ------------------------------------------------------------------ the session, the hooks, the log


def test_the_session_reports_model_fallback_and_numbers_the_turn(p01, monkeypatch):
    lesson, folder = p01
    hub = FakeHub({"answerer": ("conn", "m")}, chat=FakeChat("> 所以 BE 等于 7。\n"))
    make = brain_factory(lambda i: lesson if i == "p01" else None, hub, folder.parent, SessionClips(), tts=None)
    app = FastAPI()
    app.include_router(create_router(make))
    with TestClient(app).websocket_connect("/ws/session") as ws:
        ws.send_json({"t": "greet", "lesson_id": "p01",
                      "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}})
        assert DOWN.validate_python(ws.receive_json()).t == "ready"
        ws.send_json({"t": "ask", "text": MISS, "via": "typed"})
        frames = []
        while not frames or frames[-1].t != "turn.end":
            frames.append(DOWN.validate_python(ws.receive_json()))
    kinds = [f.t for f in frames if f.t != "tutor.state"]
    assert kinds == ["ruling", "live.utt", "notice", "turn.end"]
    ruling, utt, notice, end = (f for f in frames if f.t != "tutor.state")
    assert ruling.turn == utt.turn == end.turn == 1 and ruling.qa == LIVE_QA
    assert utt.utt.say == NEUTRAL_FALLBACK and notice.code == "model_fallback" and "7" not in notice.text
    assert len(hub.chat.calls) == 2  # the one re-ask happened before the fallback


async def test_the_unclear_line_hook_voices_into_the_session_clips(p01):
    class Voiced:
        name = "fake:tts:v"

        async def synthesize(self, say: str) -> TtsResult:
            res = await SilentTts(words=True).synthesize(say)
            return TtsResult(audio=b"ID3" + say.encode(), mime="audio/mpeg", dur=res.dur, words=res.words)

    clips = SessionClips()
    lesson, folder = p01
    b = LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}), folder, clips, tts=Voiced())
    silent = Utt(id="poll.k1.unclear.u1", say="你能说一下算出来的数吗？", audio=None, dur=0, timing="interp", times=[], ops=[])
    got = await b.voice(silent, "s")
    assert got.audio == "/api/sessions/s/audio/poll.k1.unclear.u1.mp3" and got.timing == "tts"
    assert b.tts_degraded is False and LiveBrain(lesson, None, folder).tts_degraded is False


async def test_nothing_of_the_question_or_the_answer_is_logged(p08, caplog):
    caplog.set_level(logging.DEBUG)
    question = "第十项为什么是三乘十减一秘问"
    b = brain(p08, "> 第十项@1这样算秘答。\n@1 jot derive := $a_{10}=3\\times10-1=28$\n", quote=True)
    await utts(b, question, ctx("b3", "b3.u3"))
    text = caplog.text
    assert "秘问" not in text and "秘答" not in text and "28" not in text and "re-ask" in text


# ------------------------------------------------------------------ measured numbers (printed with -s)


async def test_measured_live_numbers(p01, p08, capsys):
    rows = []
    for name, pkg, reply, q, c in (
        ("p01 exact, slot", p01, "> 它的长是{=F.be}。\n", MISS, ctx()),
        ("p01 exact, % calc", p01, "% let t = F.be\n% ask u = t^2\n> 它的平方是{=Z.u}。\n", MISS, ctx()),
        ("p08 general, vetted jot", p08, "> @1这样算。\n@1 jot derive := $a_{20}=3\\times20-1=59$\n", "第二十项", ctx("b3", "b3.u3")),
        ("p08 general, bad → re-ask → fallback", p08, "> @1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=28$\n", "第十项", ctx("b3", "b3.u3")),
    ):
        b = brain(pkg, reply)
        await asyncio.to_thread(b.live.warm)
        t0 = time.perf_counter()
        got = await utts(b, q, c)
        rows.append((name, (time.perf_counter() - t0) * 1000, len(b.hub.chat.calls), fell_back(got)))
    with capsys.disabled():
        print("\n[live v2] " + "; ".join(f"{n}: {ms:.0f} ms, {k} request(s), fallback={f}" for n, ms, k, f in rows))
    assert all(ms < 5000 for _, ms, _, _ in rows)
