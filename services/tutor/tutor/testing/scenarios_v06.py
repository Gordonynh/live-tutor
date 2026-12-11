"""Scripted model scenarios for v0.6 (docs/V05-ARCH.md §3.4, §3.5, §4.4, §9.2 acceptance 1, 7, 10): what the
``lesson_writer`` "model" answers when a lesson asks the student (``poll``), rewrites / wipes a block or turns
the page, so the compiler's poll rules, the page copy and the streamed prep can be tested with no real model.

    sc = scenario("series_poll")              # a fresh instance (request counters at zero)
    chat = FakeChat(sc.chat)                  # in-process, as the v0.5 scenarios
    ... prepare(..., text=sc.problem) ...
    assert verify_polls(sc, final) == []      # polls as expected, and the page copy gives nothing away

Same machinery as ``scenarios_v05`` (``Scenario``, ``classify``, ``Expect``): every scenario is a variant of an
evaluation case in ``fixtures/eval/general`` (``g01`` 等差数列, ``g04`` 一元二次不等式) whose scheme answer gives
one part a ``poll`` and whose script answer writes the ``poll`` block **right after** that stanza (revision 11).
``Scenario.expect`` keeps the v0.5 outcome; ``PollScenario.want`` (``PollExpect``) adds what v0.6 asks for. Where
the spec leaves the pipeline's way to the outcome open (repair rounds, streaming), the field says what must come
out, not how.

``register(table)`` adds these scenarios to a registry shaped like ``scenarios.SCENARIOS`` (the command-line
mock's); ``scenarios.py`` itself is not part of WP6-B, so the line that calls it is left to the integration.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .scenarios_v05 import Expect, Scenario, case_answers, load_cases

_FIRST_TRY = {"fig": 1, "scheme": 1, "dual": 1, "script": 1}


@dataclass(frozen=True)
class PollExpect:
    """What a v0.6 scenario must produce besides ``Expect``."""

    polls: tuple[str, ...] = ()  # poll ids of the final lesson, in order
    kinds: Mapping[str, str] = field(default_factory=dict)  # poll id -> open | choice
    slots: Mapping[str, str] = field(default_factory=dict)  # poll id -> slot of the expected answer (server only)
    dropped: tuple[str, ...] = ()  # polls that cannot compile: dropped, Lesson.warnings has poll_dropped
    diag: tuple[str, ...] = ()  # substrings of the first script repair prompt (or of the dropped poll's diagnostics)
    stream: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # stanza -> polls pushed in its stanza.ready
    ops: tuple[str, ...] = ()  # op kinds (Op.k) that must be in the lesson ("swap", "wipe", "page", "poll")
    remarks: str = ""


@dataclass
class PollScenario(Scenario):
    want: PollExpect = field(default_factory=PollExpect)


# ---------------------------------------------------------------- building blocks


def _swap(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"variant: {old!r} must be in the base text exactly once")
    return text.replace(old, new)


def _with_polls(scheme: str, polls: Mapping[str, dict], facts: Mapping[str, list[str]] | None = None) -> str:
    """The scheme answer with ``poll`` on the named parts (and extra facts on some parts)."""
    data = json.loads(scheme)
    for part in data["parts"]:
        part["poll"] = polls.get(part["id"])
        part["facts"] = part["facts"] + list((facts or {}).get(part["id"], []))
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def _after(script: str, stanza_next: str, block: str) -> str:
    """``block`` inserted right before the line ``stanza_next`` (that is: right after the stanza before it)."""
    return _swap(script, f"\n{stanza_next}", f"\n{block.strip()}\n\n{stanza_next}")


# ---------------------------------------------------------------- g01: 等差数列 (open poll on a10 after b2)

POLL_A10 = r"""poll k1 after=b2 open expect={=W.a10} wait=30
> 先自己算一算：第十项是多少？
+ 对，@1第十项就是{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}
- 提示一下：先写出通项，再把 n 换成十。
= 我们一起算：@1三乘十减一，等于{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}
"""
# P2: the question says the answer
POLL_A10_LEAK = POLL_A10.replace("> 先自己算一算：第十项是多少？", "> 第十项是不是{=W.a10}？")
# P3: asked after b3, which already wrote a_{10}=29 (and the scheme wanted it after b2)
POLL_A10_LATE = POLL_A10.replace("after=b2", "after=b3")
# a choice-free poll on s10 for dual_differ: s10 is the answer the second reading did not confirm
POLL_S10 = r"""poll k1 after=b3 open expect={=W.s10} wait=30
> 你来算一算：前十项的和是多少？
+ 对，前十项和就是{=W.s10}。
- 提示一下：首项加末项，乘以项数，再除以二。
= 前十项和等于{=W.s10}。
"""
SCHEME_A10 = {"b2": {"expect": "W.a10", "kind": "open"}}
SCHEME_S10 = {"b3": {"expect": "W.s10", "kind": "open"}}
DUAL_MISREAD = """fig V calc
  var n int > 0
  func b(n) = 2*3^(n - 1)
  ask goal = sum(b(k), k, 1, 10)
"""
# swap / wipe / page in the g01 lesson (V05-ARCH §4.4)
REWRITES = (
    ("@1 jot remark := 公差大于零，数列是递增的\n",
     "@1 jot remark #r1 := 公差大于零，数列是递增的\n> 这一条我们后面再验证，@1先擦掉。\n@1 wipe #r1\n"),
    ("@1 eq #c2 := a_{10}=3\\times10-1=29\n",
     "@1 eq #c2 := a_{10}=3\\times10-1=29\n> 化简以后，@1只留下结果。\n@1 swap #c2 := a_{10}=29\n"),
    ("> 检验一下：@1把这十项一个一个加起来。\n", "> 检验一下：@1把这十项一个一个加起来。\n@0 page\n"),
)


def g01_answers(script_polls: tuple[str, ...], scheme_polls: Mapping[str, dict]) -> dict[str, tuple[str, ...]]:
    """g01's answers with ``scheme_polls`` in the scheme and each script answer carrying one poll block (or none,
    ``""``) right after its stanza."""
    case = load_cases()["g01"]
    answers = case_answers(case)
    answers["scheme"] = (_with_polls(case.scheme, scheme_polls),)
    scripts = []
    for block in script_polls:
        if not block:
            scripts.append(case.script)
            continue
        after = block.split("after=", 1)[1].split()[0]
        nxt = f"stanza b{int(after[1:]) + 1} "
        scripts.append(_after(case.script, nxt, block))
    answers["script"] = tuple(scripts)
    return answers


# ---------------------------------------------------------------- g04: 一元二次不等式 (choice poll after b2)

CHOICE_ASKS = ("  ask s = solve(gt(f(x), 0), x)\n",
               "  ask s = solve(gt(f(x), 0), x)\n  ask s2 = solve(lt(f(x), 0), x)\n  ask s3 = solve(le(f(x), 0), x)\n")
POLL_CHOICE = r"""poll k1 after=b2 choice wait=45
> 那你判断一下：这个不等式的解集是哪一个？
opt A {=W.s}
opt B {=W.s2} why=把不等号的方向弄反了
opt C {=W.s3} why=弄反了方向，还把端点也算了进去
+ 选对了：开口向上，取两根的外侧。
- 再想想开口方向：开口向上时，抛物线在哪边位于横轴上方？
= 正确的是 A，{=W.s}。
"""


def g04_answers() -> dict[str, tuple[str, ...]]:
    case = load_cases()["g04"]
    answers = case_answers(case)
    answers["fig"] = (_swap(case.fig, *CHOICE_ASKS),)
    answers["scheme"] = (_with_polls(case.scheme, {"b2": {"expect": "W.s", "kind": "choice"}},
                                     facts={"b2": ["W.s2", "W.s3"]}),)
    script = _swap(case.script, *CHOICE_ASKS)
    answers["script"] = (_after(script, "stanza b3 ", POLL_CHOICE),)
    return answers


# ---------------------------------------------------------------- the registry


def _build() -> dict[str, Callable[[], PollScenario]]:
    def series_poll() -> PollScenario:
        case = load_cases()["g01"]
        return PollScenario(
            "series_poll", case.problem, g01_answers((POLL_A10,), SCHEME_A10),
            Expect(calls=_FIRST_TRY, ok=("a_{10}=3\\times10-1=29",)), heard=case.heard,
            want=PollExpect(polls=("k1",), kinds={"k1": "open"}, slots={"k1": "W.a10"}, stream={"b2": ("k1",)},
                            remarks="g01 + 一个 open poll：b2（思路）讲完问第十项，期望 W.a10；poll 块紧跟 stanza b2，"
                                    "边备边播时与 b2 同一个 stanza.ready 推出（修订 11）。页面那一份没有 key / right / "
                                    "reveal，b1、b2 与问题、提示里都没有 29。"))

    def choice_poll() -> PollScenario:
        case = load_cases()["g04"]
        return PollScenario(
            "choice_poll", case.problem, g04_answers(), Expect(calls=_FIRST_TRY, ok=("(x-2)(x-3)>0",)),
            heard=case.heard,
            want=PollExpect(polls=("k1",), kinds={"k1": "choice"}, slots={"k1": "W.s"}, ops=("poll",),
                            stream={"b2": ("k1",)},
                            remarks="g04 + 一个 choice poll：b2 讲完问解集，A 对（W.s），B（W.s2，方向弄反）、C（W.s3，"
                                    "方向弄反又含端点）各带 why=；卡片 OpPoll 是 poll.k1.ask.u1 的第一个 op。calc 多了 "
                                    "s2、s3 两个 ask（错项也是内核算的值，规则 P4）。"))

    def poll_leak_then_fix() -> PollScenario:
        case = load_cases()["g01"]
        return PollScenario(
            "poll_leak_then_fix", case.problem, g01_answers((POLL_A10_LEAK, POLL_A10), SCHEME_A10),
            Expect(calls={"script": 2}, repairs={"script": 1}, diag=("[规则P2]",)), heard=case.heard,
            want=PollExpect(polls=("k1",), kinds={"k1": "open"}, slots={"k1": "W.a10"}, diag=("[规则P2]",),
                            remarks="首答的问题句把答案说出来了（「第十项是不是{=W.a10}」）→ [规则P2] → 修复后通过。"
                                    "边备边播时 b2 已推出：只修这一段和它的 poll（≤ 2 次），修好与 b2 一起推出。"))

    def poll_late_then_fix() -> PollScenario:
        case = load_cases()["g01"]
        return PollScenario(
            "poll_late_then_fix", case.problem, g01_answers((POLL_A10_LATE, POLL_A10), SCHEME_A10),
            Expect(calls={"script": 2}, repairs={"script": 1}, diag=("[规则P3]",)), heard=case.heard,
            want=PollExpect(polls=("k1",), kinds={"k1": "open"}, slots={"k1": "W.a10"}, diag=("[规则P3]",),
                            remarks="首答把 poll 放在 b3 后面，可 b3 已经写出 a_{10}=29 → [规则P3]（还有课纲对应的 "
                                    "[规则P]）→ 修复后放回 b2 后面。"))

    def poll_dual_differ() -> PollScenario:
        case = load_cases()["g01"]
        answers = g01_answers((POLL_S10,), SCHEME_S10)
        answers["dual"] = (DUAL_MISREAD,)
        return PollScenario(
            "poll_dual_differ", case.problem, answers,
            Expect(dual="differ", warnings=("poll_dropped",), open=("S_{10}=155",)), heard=case.heard,
            want=PollExpect(polls=(), dropped=("k1",), diag=("[规则P1]",),
                            remarks="验收 1（修订 1）：第二路读题把题读成等比数列，dual = differ，答案 W.s10 显示为"
                                    "「未核验」，它不能做 poll 的期望答案 → [规则P1]。课纲在第二路读题之前就定了，"
                                    "修复轮改不好（课纲要这个 poll，P1 又不许）→ 丢掉这个 poll，warnings 记 "
                                    "poll_dropped，课仍 ready（drop_polls + scheme_without_polls 之后的编译通过）。"))

    def rewrites() -> PollScenario:
        case = load_cases()["g01"]
        answers = case_answers(case)
        script = case.script
        for old, new in REWRITES:
            script = _swap(script, old, new)
        answers["script"] = (script,)
        return PollScenario(
            "rewrites", case.problem, answers,
            Expect(calls=_FIRST_TRY, ok=("a_{10}=29",)), heard=case.heard,
            want=PollExpect(ops=("swap", "wipe", "page"),
                            remarks="g01 + 改写 / 擦除 / 换页：b2 擦掉「未核验」的 remark（wipe #r1），b3 把 "
                                    "a_{10}=3×10-1=29 改写成 a_{10}=29（swap #c2，新内容照样核验，ok），b5 开头换页"
                                    "（@0 page）。"))

    return {"series_poll": series_poll, "choice_poll": choice_poll, "poll_leak_then_fix": poll_leak_then_fix,
            "poll_late_then_fix": poll_late_then_fix, "poll_dual_differ": poll_dual_differ, "rewrites": rewrites}


FACTORIES: dict[str, Callable[[], PollScenario]] = _build()
NAMES = tuple(FACTORIES)


def scenario(name: str) -> PollScenario:
    """A fresh instance of a v0.6 scenario."""
    if name not in FACTORIES:
        raise KeyError(f"unknown scenario {name!r}; known: {', '.join(NAMES)}")
    return FACTORIES[name]()


def register(table: dict[str, dict[str, Any]], fallback_heard: str = "") -> None:
    """Add the v0.6 scenarios to a registry shaped like ``scenarios.SCENARIOS`` (as ``scenarios._add_v05`` does
    for v0.5): ``reply`` / ``heard`` / ``make`` / ``problem`` / ``instance`` per name."""
    for name, make in FACTORIES.items():
        try:
            sc = make()
        except (OSError, KeyError, ValueError):  # outside the repository (no fixtures/eval/general)
            continue
        table[name] = {"reply": sc.reply, "heard": sc.heard or fallback_heard, "make": make, "problem": sc.problem,
                       "instance": sc}


def verify_polls(sc: PollScenario, final: Any, repair_prompts: list[str] | None = None) -> list[str]:
    """What differs from ``sc.want`` (``final``: the ``LessonState`` after prep, its ``lesson`` the server copy).
    Also checks the page copy (``boardscript.poll.trim_answers``) with ``answer_leaks``. Empty = as V05-ARCH asks."""
    from boardscript.poll import answer_leaks, trim_answers

    w, out = sc.want, []
    if w.diag and repair_prompts is not None:
        first = (repair_prompts or [""])[0]
        out += [f"first script repair prompt lacks {d!r}" for d in w.diag if d not in first]
    lesson = getattr(final, "lesson", None)
    if getattr(final, "status", "ready") != "ready" or lesson is None:
        return out
    got = [p.id for p in lesson.polls]
    if got != list(w.polls):
        out.append(f"polls {got}, expected {list(w.polls)}")
    for p in lesson.polls:
        if p.id in w.kinds and p.kind != w.kinds[p.id]:
            out.append(f"poll {p.id} is {p.kind}, expected {w.kinds[p.id]}")
        if p.id in w.slots and (p.key is None or p.key.slot != w.slots[p.id]):
            out.append(f"poll {p.id} expects {p.key.slot if p.key else None}, expected {w.slots[p.id]}")
    if w.dropped and not any(x.startswith("poll_dropped") for x in lesson.warnings):
        out.append("no warning 'poll_dropped'")
    kinds = {op.k for st in [*lesson.stanzas, *lesson.qas] for u in st.utts for op in u.ops}
    kinds |= {op.k for p in lesson.polls for u in p.ask for op in u.ops}
    out += [f"no {k!r} op in the lesson" for k in w.ops if k not in kinds]
    out += answer_leaks(trim_answers(lesson), lesson)
    return out


__all__ = ["CHOICE_ASKS", "FACTORIES", "NAMES", "POLL_A10", "POLL_A10_LATE", "POLL_A10_LEAK", "POLL_CHOICE",
           "POLL_S10", "REWRITES", "PollExpect", "PollScenario", "g01_answers", "g04_answers", "register", "scenario",
           "verify_polls"]
