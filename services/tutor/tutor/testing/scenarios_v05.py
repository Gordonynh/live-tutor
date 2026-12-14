"""Scripted model scenarios for v0.5 (docs/V05-ARCH.md §2.6, §2.7, §9.1 acceptance 1–13): what the
``lesson_writer`` "model" answers in each step of the two-tier prep, so routing, the vet loop, the
cut, ``dual@v1`` and the vet's guards against false ticks can be tested with no real model.

    sc = scenario("series")                      # a fresh instance: it counts the requests it got
    chat = FakeChat(sc.chat)                     # in-process (tutor.testing.fakes)
    mock.cfg.reply = sc.reply                    # or through the protocol mock (provider_mock)
    ... prepare(..., text=sc.problem) ...
    assert sc.calls["fig"] == 1 and sc.repairs["fig"] == 0

**How a request is recognised.** The pipeline sends one request per step (``fig@v2``, ``scheme@v1``,
``dual@v1``, ``script@v2``, ``repair@v2``, ``live@v1/v2``); the prompt id is not on the wire, so
``classify`` reads the *system prompt* (the request's own instruction text, not the problem or the
model layer quoted in the user message):

1. the prompt id written in the system text (``fig@v2`` ``scheme@v1`` ``dual@v1`` ``script@v2``
   ``live@v2`` …) wins when there is one;
2. then ``live`` (「讲到一半」), then the fixed phrase of each v0.5 prompt
   (``tutor.prep.prompts.MARKERS``: 「第二次独立读题」「这一步只写课纲」「这一步只做一件事」
   「这一步写**呈现层**」, checked in that order);
3. failing those (an older or a reworded prompt): ``dual`` for the word ``goal`` (the second
   formalisation must name its ask ``goal``, §2.3.1), then the best weighted score of ``MARKS`` among
   ``fig`` / ``scheme`` / ``script`` (ties in that order; ``script`` when nothing matches).

A request is a **repair** when it carries an earlier assistant answer (``repair_request`` sends
[user, assistant, user]) or its last user message has a repair phrase (``REPAIR_MARKS``). A repair
belongs to the step whose system prompt it reuses (a ``fig@v2`` repair round about two different
``calc`` answers is still ``fig``).

**Answers.** Each step has a list of answers, used in order of the requests for that step (repairs
included); the last one repeats. The prep harness (docs/PREP-HARNESS.md, ``stanza@v1`` / ``qa@v1``) asks one stanza
per request and the qa branches in one more: those are cut from the ``script`` answers (``harness_answer``), so every
scenario serves both engines. A stanza request takes the stanza it names from script answer k, k being the number
of requests for that stanza so far or the highest k any stanza has used (a repaired script stays repaired for the
stanzas after it); the qa request takes the qa part of script answer 0, its repairs the next ones. Those requests
count as ``stanza`` / ``qa``, not ``script``. The harness's step A (``analyze@v1``, told by its fixed phrase 「这一步只读题」)
answers with the case's ``analyze`` section (a ProblemCard), or ``DEFAULT_CARD``; step F (``review@v1``, 「这一步只审稿」)
with the scenario's ``review`` answers, or ``DEFAULT_REVIEW`` (no remarks). Counters start again when a request quotes a different problem
(``<problem>…</problem>``) or on ``reset()``, so one long-running mock can serve several lessons.

**What each scenario should produce** is in ``Scenario.expect`` (``Expect``): read it in a test,
do not copy the numbers. The expectations follow V05-ARCH; where the spec leaves the exact count to
the pipeline (WP5-E) the field is None.

Problems never equal a fixture's text (``fixtures/problems``), so ``ReplayFirst`` never replays a
hand-written lesson for them. The base lessons are the evaluation cases in ``fixtures/eval/general``
(``series`` = g01, ``ineq`` = g04, ``prob`` = g07); the other scenarios are variants of g01 written
here, plus ``chain_premise``'s own problem.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

STEPS = ("fig", "scheme", "dual", "script", "live")
HARNESS_STEPS = ("stanza", "qa")  # docs/PREP-HARNESS.md: cut from the script answers
# docs/PREP-HARNESS.md steps A and F (task model): a case's ``analyze`` section, else DEFAULT_CARD; ``review`` answers
# DEFAULT_REVIEW unless a scenario gives its own
TASK_STEPS = ("analyze", "review")
# The card a scenario without an ``analyze`` answer gives: valid (no quote, no number), so step A passes and says nothing.
DEFAULT_CARD = '{"givens": [], "parts": [{"id": "1", "asks": "题目所求", "kind": "value"}], "figure": "general"}'
# Step F's remarks when a scenario gives none: valid, every remark empty (the stanza is fine).
DEFAULT_REVIEW = '{"skip": "", "repeat": "", "off_brief": "", "unclear": ""}'
TASK_DEFAULTS = {"analyze": DEFAULT_CARD, "review": DEFAULT_REVIEW}
_ASKED_STANZA = re.compile(r"请只写 stanza (\S+?)（")
PROMPT_IDS = {"fig": "fig@v", "scheme": "scheme@v", "dual": "dual@v", "script": "script@v", "live": "live@v"}
# (marker, weight) per step, looked up in the system prompt. Written against fig/script/live v1 and the
# v0.5 spec of fig@v2 / scheme@v1 / script@v2; tests/… check them against the prompt files that exist.
MARKS: dict[str, tuple[tuple[str, int], ...]] = {
    "fig": (("!unsupported", 3), ("这一步只做一件事", 3), ("模型层", 1), ("fig 块", 1)),
    "scheme": (("LessonScheme", 3), ("只输出 JSON", 3), ("课纲", 2), ("JSON", 1), ('"parts"', 1)),
    "script": (("呈现层", 3), ("qa _fallback", 3), ("讲稿", 1), ("stanza", 1)),
}
LIVE_MARKS = ("讲到一半",)
REPAIR_MARKS = ("没有通过编译", "没有通过核验", "没有通过校验", "<diagnostics>")
_GOAL = re.compile(r"(?<![A-Za-z_])goal(?![A-Za-z_0-9])")
_PROBLEM = re.compile(r"<problem(?: [^>]*)?>\n?(.*?)\n?</problem>", re.S)

CASES_DIR = Path("fixtures") / "eval" / "general"


def fixed_phrases() -> dict[str, str]:
    """The fixed phrase of each v0.5 prompt (``tutor.prep.prompts.MARKERS``, WP5-E), without ``repair``."""
    try:
        from ..prep.prompts import MARKERS
    except ImportError:
        return {}
    return {k: v for k, v in MARKERS.items() if k in STEPS + HARNESS_STEPS + TASK_STEPS}


def _user_texts(messages: Iterable[Any]) -> list[str]:
    """The user turns of ``messages``: (role, text) pairs, ``ChatMsg`` (``.text``) or ``Msg`` (``.content``)."""
    out: list[str] = []
    for m in messages:
        role, text = m if isinstance(m, tuple) else (getattr(m, "role", ""), getattr(m, "text", None) or
                                                     getattr(m, "content", "") or "")
        if role == "user":
            out.append(text)
    return out


def classify(system: str, messages: Iterable[Any] = ()) -> str:
    """The step of a request, from its system prompt: fig | scheme | dual | script | live (| stanza | qa, the prep
    harness's per-stanza and qa requests, told by their fixed phrases first). The qa request of ``qa@v6``
    (docs/PREP-HARNESS.md §11 item 32) sends the stanza system prompt: it is told by the qa phrase in a user turn of
    ``messages`` (its second one), so pass them to tell it from a stanza."""
    phrases = fixed_phrases()
    if "qa" in phrases and any(phrases["qa"] in text for text in _user_texts(messages)):
        return "qa"
    for step in TASK_STEPS + HARNESS_STEPS:
        if step in phrases and phrases[step] in system:
            return step
    for step, pid in PROMPT_IDS.items():
        if re.search(re.escape(pid) + r"\d", system):
            return step
    if any(m in system for m in LIVE_MARKS):
        return "live"
    for step in ("dual", "scheme", "fig", "script"):
        if step in phrases and phrases[step] in system:
            return step
    if _GOAL.search(system):
        return "dual"
    scores = {step: sum(w for m, w in marks if m in system) for step, marks in MARKS.items()}
    best = max(scores.values())
    if best == 0:
        return "script"
    return next(step for step in ("fig", "scheme", "script") if scores[step] == best)


def is_repair(messages: list[tuple[str, str]]) -> bool:
    """``messages`` as (role, text). True for a repair round."""
    if any(role == "assistant" for role, _ in messages):
        return True
    last = next((text for role, text in reversed(messages) if role == "user"), "")
    return any(m in last for m in REPAIR_MARKS)


def problem_of(messages: list[tuple[str, str]]) -> str | None:
    for _, text in messages:
        m = _PROBLEM.search(text)
        if m:
            return m.group(1).strip()
    return None


def _text(content: Any) -> str:
    """Text of an Anthropic / OpenAI message content (a string or a list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def split_body(body: Mapping[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """(system, [(role, text)]) of an Anthropic Messages or OpenAI chat-completions request body."""
    system = _text(body.get("system", ""))
    msgs: list[tuple[str, str]] = []
    for m in body.get("messages") or []:
        role, text = m.get("role", "user"), _text(m.get("content", ""))
        if role == "system":
            system = (system + "\n" + text).strip()
        else:
            msgs.append((role, text))
    return system, msgs


# ---------------------------------------------------------------- what a scenario should produce


@dataclass(frozen=True)
class Expect:
    """The outcome V05-ARCH asks for. ``None`` = not fixed by the spec (left to the pipeline)."""

    status: str = "ready"  # LessonState.status ("ready" | "failed")
    reason: str | None = None  # LessonState.reason when failed ("script_error")
    tier: str = "general"
    dual: str | None = "agree"  # CalcFig.dual / meta.json dual
    fallback_from: str | None = None  # meta.json: "unsupported" | "fig_failed"
    warnings: tuple[str, ...] = ()  # codes that must appear in Lesson.warnings ("fig_fallback", "vet_cut")
    calls: Mapping[str, int] = field(default_factory=dict)  # requests per step that are certain
    repairs: Mapping[str, int] = field(default_factory=dict)  # repair rounds per step that are certain
    diag: tuple[str, ...] = ()  # substrings of the first script repair prompt ("[核验]")
    ok: tuple[str, ...] = ()  # board snippets (in OpMath.tex or the runs of an OpText) whose block must be vet=ok
    open: tuple[str, ...] = ()  # … must be vet=open
    never_ok: tuple[str, ...] = ()  # … must not be ok (open, or cut)
    absent: tuple[str, ...] = ()  # … must not be in the lesson at all (cut, or repaired away)
    open_utts: tuple[str, ...] = ()  # snippets of Utt.say whose sentence must have Utt.vet = open
    remarks: str = ""


@dataclass
class Scenario:
    name: str
    problem: str
    answers: Mapping[str, tuple[str, ...]]  # step -> answers in request order (the last repeats)
    expect: Expect = field(default_factory=Expect)
    heard: str = ""  # what the mock STT "hears" from a microphone (browser flow test)
    question: str = ""  # a typed question no qa branch covers (goes to the live answerer)
    calls: Counter = field(default_factory=Counter)
    repairs: Counter = field(default_factory=Counter)
    log: list[tuple[str, bool]] = field(default_factory=list)  # (step, repair) per request
    _problem: str | None = None
    _stanza_calls: Counter = field(default_factory=Counter)  # prep harness: requests per stanza id
    _level: int = 0  # prep harness: the highest script answer a stanza has used

    def reset(self) -> None:
        self.calls.clear()
        self.repairs.clear()
        self.log.clear()
        self._problem = None
        self._stanza_calls.clear()
        self._level = 0

    def answer(self, system: str, messages: list[tuple[str, str]]) -> str:
        """The scripted answer to one request (system prompt, [(role, text)])."""
        problem = problem_of(messages)
        if problem is not None and self._problem is not None and problem != self._problem:
            self.reset()
        if problem is not None:
            self._problem = problem
        step = classify(system, messages)
        repair = is_repair(messages)
        n = self.calls[step]
        self.calls[step] += 1
        self.repairs[step] += int(repair)
        self.log.append((step, repair))
        if step in HARNESS_STEPS:
            return self.harness_answer(step, n, messages)
        options = self.answers.get(step) or ((TASK_DEFAULTS[step],) if step in TASK_STEPS else ("好。",))
        return options[min(n, len(options) - 1)]

    def harness_answer(self, step: str, n: int, messages: list[tuple[str, str]]) -> str:
        """A stanza@v1 / qa@v1 answer cut from the script answers (see the module docstring)."""
        from ..prep.stream import Splitter, stanza_id

        scripts = self.answers.get("script") or ("好。",)

        def cut(k: int) -> tuple[list[str], str]:
            sp = Splitter()
            units = sp.feed(scripts[min(k, len(scripts) - 1)] + "\n") + sp.end()
            return units, sp.qa_text

        if step == "qa":
            return cut(n)[1] or "qa _fallback\n> 这个问题我们先记下。\nqa _filler\n> 嗯，我看一下。"
        asked = next((m.group(1) for _, text in reversed(messages) if (m := _ASKED_STANZA.search(text))), None)
        k = max(self._stanza_calls[asked], self._level)
        self._stanza_calls[asked] += 1
        self._level = max(self._level, min(k, len(scripts) - 1))
        units, _ = cut(k)
        return next((u for u in units if stanza_id(u) == asked), "")

    # the three ways a test hands the scenario to a fake model
    def reply(self, body: Mapping[str, Any]) -> str:
        """``MockConfig.reply`` of ``tutor.testing.provider_mock`` (either protocol)."""
        return self.answer(*split_body(body))

    def chat(self, req: Any) -> str:
        """A ``FakeChat`` reply function: ``FakeChat(sc.chat)`` (``req`` is a ``ChatRequest``)."""
        return self.answer(req.system, [(m.role, m.text) for m in req.messages])

    def model(self, req: Any) -> str:
        """For a ``ModelRequest`` (``tutor.modelport``): ``Msg.content``."""
        return self.answer(req.system, [(m.role, m.content) for m in req.messages])


# ---------------------------------------------------------------- evaluation cases (fixtures/eval/general)


@dataclass(frozen=True)
class Case:
    """One problem of ``fixtures/eval/general/<id>.case`` with the scripted answer of every step."""

    id: str
    topic: str
    answer: str  # the slot of what the problem asks for (LessonScheme.answer)
    value: str  # its exact value, SymPy ``str`` (checked independently by the eval tests)
    problem: str
    fig: str  # fig@v2 answer: lesson, use and the calc block
    scheme: str  # scheme@v1 answer: strict JSON (LessonScheme)
    dual: str  # dual@v1 answer: a calc block with ``ask goal``
    script: str  # script@v2 answer: the whole script (tier general, aim, the same calc, stanzas, qa)
    live: str = ""  # live answer (presentation layer, 1–3 sentences)
    heard: str = ""
    analyze: str = ""  # analyze@v1 answer: the ProblemCard JSON (prep harness step A); empty = DEFAULT_CARD
    path: Path | None = None

    @property
    def title(self) -> str:
        return self.fig.splitlines()[0].split(maxsplit=2)[-1]


SECTION = re.compile(r"^=== (\w+)\s*$")


def parse_case(text: str, path: Path | None = None) -> Case:
    """Sections ``=== <name>`` (meta, problem, fig, scheme, dual, script, live, analyze); lines before the first
    section and ``meta`` lines starting with ``#`` are comments; ``meta`` is ``key: value`` lines."""
    parts: dict[str, list[str]] = {}
    cur: str | None = None
    for line in text.splitlines():
        m = SECTION.match(line)
        if m:
            cur = m.group(1)
            if cur in parts:
                raise ValueError(f"{path}: section {cur} twice")
            parts[cur] = []
        elif cur is not None:
            parts[cur].append(line)
    body = {k: "\n".join(v).strip("\n") + "\n" for k, v in parts.items()}
    meta: dict[str, str] = {}
    for line in parts.get("meta", []):
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    missing = {"meta", "problem", "fig", "scheme", "dual", "script"} - set(body)
    if missing:
        raise ValueError(f"{path}: missing sections {sorted(missing)}")
    return Case(id=meta["id"], topic=meta["topic"], answer=meta["answer"], value=meta["value"],
                problem=body["problem"].strip(), fig=body["fig"], scheme=body["scheme"], dual=body["dual"],
                script=body["script"], live=body.get("live", ""), heard=meta.get("heard", ""),
                analyze=body.get("analyze", "").strip(), path=path)


def cases_dir() -> Path:
    from ..prep.config import repo_root

    return repo_root() / CASES_DIR


@cache
def load_cases(folder: str | None = None) -> dict[str, Case]:
    """Every ``*.case`` in ``fixtures/eval/general`` (or ``folder``), by id."""
    root = Path(folder) if folder else cases_dir()
    out: dict[str, Case] = {}
    for path in sorted(root.glob("*.case")):
        case = parse_case(path.read_text(encoding="utf-8"), path)
        if case.id in out:
            raise ValueError(f"{path}: duplicate case id {case.id}")
        out[case.id] = case
    return out


def case_answers(case: Case) -> dict[str, tuple[str, ...]]:
    return {"fig": (case.fig,), "scheme": (case.scheme,), "dual": (case.dual,), "script": (case.script,),
            "live": (case.live or "> 这个问题我们一会儿再细讲。\n",), "analyze": (case.analyze or DEFAULT_CARD,)}


def from_case(case: Case, name: str | None = None, expect: Expect | None = None) -> Scenario:
    """The plain scenario of an evaluation case: every step passes at the first answer."""
    return Scenario(name or case.id, case.problem, case_answers(case), expect or Expect(calls=_FIRST_TRY),
                    heard=case.heard)


_FIRST_TRY = {"fig": 1, "scheme": 1, "dual": 1, "script": 1}


# ---------------------------------------------------------------- variants of g01 (等差数列)


def _swap(text: str, old: str, new: str) -> str:
    if old not in text:
        raise ValueError(f"variant: {old!r} is not in the base script")
    return text.replace(old, new)


UNSUPPORTED = "!unsupported 数列求和\n"
# A template attempt that never compiles (plot2d has no `sum` measure): four answers, then fallback.
FIG_BROKEN = """lesson g01 等差数列求和
use D1

fig G plot2d
  func f(x) = 2 + 3*(x - 1)
  ask a10 = value(f, 10)
  ask s10 = sum(f, 10)
"""
# dual@v1 reading the problem wrong (a geometric sequence with ratio 3): its goal is 59048, not 155.
DUAL_MISREAD = """fig V calc
  var n int > 0
  func b(n) = 2*3^(n - 1)
  ask goal = sum(b(k), k, 1, 10)
"""
# FIX5 #11: the late reading (after !unsupported / a template fallback) is compared with the last check's
# ask only, and g01's calc checks a10: the second reading of those scenarios reads a10 (29).
DUAL_A10 = """fig V calc
  var n int > 0
  func b(n) = 2 + 3*(n - 1)
  ask goal = value(b, 10)
"""
BAD_A10 = ("a_{10}=3\\times10-1=29", "a_{10}=3\\times10-1=28")  # acceptance 6: first answer a_{10}=28
BAD_SUM = ("2+5+8+11+14+17+20+23+26+29=155", "2+5+8+11+14+17+20+23+26+29=154")  # in the verify part
MIXED = ("@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=155\n",
         "@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=155\n"
         "> @1也可以由第十项直接说出前十项和。\n"
         "@1 jot derive := 由 $a_{10}=29$ 得前十项和为 154\n")
# Acceptance 13, for the compiler's tests (not registered as scenarios): a wrong cell in the table whose
# header n | a_n binds to the calc function a, and a spoken 28 that is only on the board somewhere else.
TAB_TYPO = ("> 代入首项和公差，@1通项是三 n 减一。\n@1 eq := a_n=2+3(n-1)=3n-1\n",
            "> 代入首项和公差，@1通项是三 n 减一。\n@1 eq := a_n=2+3(n-1)=3n-1\n"
            "> 列出前几项，@1依次是二、五、八、十一。\n@1 tab #t := n | 1 | 2 | 3 | 4 / a_n | 2 | 5 | 9 | 11\n")
FAR_NUMBER = ("> 结果也是{=W.s10}，和公式算的一样。\n",
              "> 结果也是{=W.s10}，和公式算的一样。\n> 前面算过，a 十等于二十八。\n")


@cache
def g01() -> Case:
    return load_cases()["g01"]


def factless(scheme: str) -> str:
    """A scheme answer for a lesson whose fig step gave no model layer (``!unsupported`` or a template that
    never compiled): the general tier then has no kernel facts yet, so every part's ``facts`` is [] and
    ``answer`` is null (scheme@v1's tier hint); the calc comes with the script."""
    data = json.loads(scheme)
    for part in data["parts"]:
        part["facts"] = []
    data["answer"] = None
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def _answer(scheme: str, slot: str) -> str:
    data = json.loads(scheme)
    data["answer"] = slot
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def _series_like(name: str, expect: Expect, *, fig: tuple[str, ...] | None = None, dual: tuple[str, ...] | None = None,
                 script: tuple[str, ...] | None = None, no_layer: bool = False) -> Scenario:
    case = g01()
    answers = case_answers(case)
    if fig is not None:
        answers["fig"] = fig
    if dual is not None:
        answers["dual"] = dual
    if script is not None:
        answers["script"] = script
    if no_layer:  # the prep harness asks for a general model layer first (phase 5): its scheme sees the calc, and the
        # factless answer fails there (``answer`` null with a calc), so its repair round gets g01's own scheme with the
        # answer these scenarios read twice (a10, the last check's: see DUAL_A10)
        answers["scheme"] = (factless(case.scheme), _answer(case.scheme, "W.a10"))
    return Scenario(name, case.problem, answers, expect, heard=case.heard)


# ---------------------------------------------------------------- chain_premise (acceptance 13)

PREMISE_PROBLEM = "已知x_1,x_2是方程x^2-4x+3=0的两个根，求x_1^2+x_2^2的值。"
PREMISE_FIG = """lesson cp 韦达定理求平方和
use D1

fig W calc
  var x real
  let b = -4
  let c = 3
  ask s = value(-b)
  ask p = value(c)
  ask v = value(s^2 - 2*p)
  check v == 10
"""
PREMISE_SCHEME = json.dumps({
    "aim": "不求两根，怎样算出两根的平方和？",
    "parts": [
        {"id": "b1", "title": "读题", "brief": "已知方程的两根，求两根的平方和", "kind": "read", "facts": []},
        {"id": "b2", "title": "思路", "brief": "用韦达定理把平方和写成两根之和与积", "kind": "idea", "facts": []},
        {"id": "b3", "title": "先试求根", "brief": "直接求根比较麻烦", "kind": "solve", "facts": []},
        {"id": "b4", "title": "用韦达定理", "brief": "代入两根之和与两根之积", "kind": "solve", "facts": ["W.s", "W.p", "W.v"]},
        {"id": "b5", "title": "检验", "brief": "用恒等式核对平方和", "kind": "verify", "facts": ["W.v"]},
        {"id": "b6", "title": "小结", "brief": "平方和等于和的平方减两倍积", "kind": "recap", "facts": ["W.v"]},
    ],
    "answer": "W.v"}, ensure_ascii=False, indent=1) + "\n"
PREMISE_DUAL = """fig V calc
  var x real
  ask goal = value(4^2 - 2*3)
"""
# b3 copies the equation wrong (−3 for +3) and then transforms it correctly: every line of that chain
# must be 「未核验」 (vet_why premise), none ticked; the lesson itself is fine (b4 is the real solution).
PREMISE_SCRIPT = """lesson cp 韦达定理求平方和
tier general
aim 不求两根，怎样算出两根的平方和？
use D1

fig W calc
  var x real
  let b = -4
  let c = 3
  ask s = value(-b)
  ask p = value(c)
  ask v = value(s^2 - 2*p)
  check v == 10

stanza b1 读题
brief 已知方程的两根，求两根的平方和
> 先看题目：@1已知方程有两个根，@2要求这两个根的平方和。
@0 view D1 focus=q1
@1 mark D1.q1.L1 ~"x^2-4x+3=0" ring
@2 mark D1.q1.L1 ~"求x_1^2+x_2^2的值" rule

stanza b2 思路
brief 用韦达定理把平方和写成两根之和与积
> 平方和可以写成@1两根之和的平方，减去两倍的两根之积。
@1 jot headline := 平方和 → 用两根之和与积表示 → 韦达定理

stanza b3 先试求根
brief 直接求根比较麻烦
> 先试试直接求根：@1把方程写下来，@2配方。
@1 eq := x^2-4x-3=0
@2 eq := (x-2)^2=7
> @1再开平方。根带着根号，平方再相加很麻烦，我们换个办法。
@1 eq := x-2=\\pm\\sqrt{7}

stanza b4 用韦达定理
brief 代入两根之和与两根之积
> 由韦达定理，@1两根之和是{=W.s}，两根之积是{=W.p}。
@1 jot derive := 两根之和 {=W.s}，两根之积 {=W.p}
> 平方和等于和的平方减两倍积，@1代进去就是{=W.v}。
@1 eq := x_1^2+x_2^2=(x_1+x_2)^2-2x_1x_2
@1 jot derive := 代入：$4^2-2\\times3=10$

stanza b5 检验
brief 用恒等式核对平方和
> 检验一下这个恒等式：@1展开和的平方，两倍积正好消掉。
@1 eq := (x_1+x_2)^2-2x_1x_2=x_1^2+x_2^2
> @1其实这个方程的两根是一和三，平方和正好也是{=W.v}。
@1 eq := 1^2+3^2=10

stanza b6 小结
brief 平方和等于和的平方减两倍积
> 所以两根的平方和是{=W.v}。@1不用求根，韦达定理一步到位。
@1 jot conclusion := 所求平方和为 $4^2-2\\times3=10$

qa _fallback
> 这个问题我先记下来，我们接着往下讲。

qa _filler
> 嗯，我看一下。
"""


def _chain_premise() -> Scenario:
    answers = {"fig": (PREMISE_FIG,), "scheme": (PREMISE_SCHEME,), "dual": (PREMISE_DUAL,),
               "script": (PREMISE_SCRIPT,), "live": ("> 韦达定理说的是两根之和与两根之积，@1都能从系数读出来。\n"
                                                     "@1 jot remark := 两根之和与两根之积由系数决定\n",)}
    expect = Expect(never_ok=("x^2-4x-3=0", "(x-2)^2=7", "x-2=\\pm\\sqrt{7}"),
                    ok=("4^2-2\\times3=10", "1^2+3^2=10"),
                    remarks="b3 的三行链头抄错了题（-3），之后每步等价变形：全部 open（premise），没有绿勾；"
                          "其余断言够多（open 3/8，不超过 G4 的 40%），课程首答就能 ready。")
    return Scenario("chain_premise", PREMISE_PROBLEM, answers, expect, heard="韦达定理是什么",
                    question="为什么不直接求根")


# ---------------------------------------------------------------- the registry


def _build() -> dict[str, Callable[[], Scenario]]:
    def series() -> Scenario:
        return _series_like("series", Expect(calls=_FIRST_TRY, ok=("a_{10}=3\\times10-1=29", "S_{10}=\\frac{10\\times(2+29)}{2}=155"),
                                             open=("数列是递增的",),
                                             remarks="浏览器流程测试用：至少一个绿勾（b3、b4 的公式）和一个「未核验」（b2 的 remark）。"))

    def ineq() -> Scenario:
        return from_case(load_cases()["g04"], "ineq", Expect(calls=_FIRST_TRY, ok=("(x-2)(x-3)>0",)))

    def prob() -> Scenario:
        return from_case(load_cases()["g07"], "prob", Expect(calls=_FIRST_TRY, ok=("\\binom{5}{2}=10",)))

    def unsupported() -> Scenario:
        return _series_like("unsupported", Expect(dual="agree", fallback_from="unsupported",
                                                  calls={"fig": 1, "scheme": 1, "dual": 1, "script": 1},
                                                  repairs={"fig": 0},
                                                  remarks="acceptance 1：fig 回答 !unsupported → fig 步骤恰好 1 次请求、0 次修复；"
                                                        "通用档 ready。fig 步骤没给模型层，所以课纲不引用事实（factless）；"
                                                        "calc 随讲稿一起写，讲稿编译后再做第二路读题（集成时补的「迟到的 dual」，"
                                                        "goal 29 与最后一条 check 的量 a10 对上 → agree；FIX5 #11 起只和这一个量比）。"
                                                        "若管道再要一次 calc，第二个 fig 回答是 g01 的 calc。"),
                            fig=(UNSUPPORTED, g01().fig), dual=(DUAL_A10,), no_layer=True)

    def unsupported_after_repair() -> Scenario:
        return _series_like("unsupported_after_repair",
                            Expect(dual="agree", fallback_from="unsupported", calls={"fig": 2, "script": 1}, repairs={"fig": 1},
                                   remarks="acceptance 2：首答编译错、修复答 !unsupported → 转通用档，不再修复。"),
                            fig=(FIG_BROKEN, UNSUPPORTED, g01().fig), dual=(DUAL_A10,), no_layer=True)

    def fig_fail() -> Scenario:
        return _series_like("fig_fail", Expect(dual="agree", fallback_from="fig_failed", warnings=("fig_fallback",),
                                               calls={"fig": 4, "script": 1}, repairs={"fig": 3},
                                               remarks="acceptance 3：模板图首答加 3 轮修复都编译不过 → 转通用档、warnings 含 "
                                                     "fig_fallback、ready。第 5 个及以后的 fig 回答是 g01 的 calc；"
                                                     "script 回答带完整的 calc 块，所以管道不再要 calc 也能讲。"),
                            fig=(FIG_BROKEN, FIG_BROKEN, FIG_BROKEN, FIG_BROKEN, g01().fig), dual=(DUAL_A10,), no_layer=True)

    def vet_bad_then_fix() -> Scenario:
        bad = _swap(g01().script, *BAD_A10)
        return _series_like("vet_bad_then_fix",
                            Expect(calls={"script": 2}, repairs={"script": 1}, diag=("[核验]",),
                                   ok=("a_{10}=3\\times10-1=29",), absent=("=28",),
                                   remarks="acceptance 6：首答 a_{10}=28 → 修复诊断含「[核验]」→ 次答通过；"
                                         "lesson.json 里没有 bad，结论那行 ok。"),
                            script=(bad, g01().script))

    def vet_cut() -> Scenario:
        bad = _swap(g01().script, *BAD_SUM)
        return _series_like("vet_cut",
                            Expect(warnings=("vet_cut",), calls={"script": 4}, repairs={"script": 3},
                                   ok=("a_{10}=3\\times10-1=29", "S_{10}=\\frac{10\\times(2+29)}{2}=155"),
                                   absent=("=154",),
                                   remarks="acceptance 7：检验段 b5 的逐项相加写错（154），修 3 轮都不改 → 截掉 b5 及之后依赖它的段，"
                                         "补固定收尾句，notice vet_cut，仍 ready（b3、b4 两个求解段还在）。"),
                            script=(bad,))

    def vet_cut_early() -> Scenario:
        bad = _swap(g01().script, *BAD_A10)
        return _series_like("vet_cut_early",
                            Expect(status="failed", reason="script_error", dual=None, calls={"script": 4},
                                   repairs={"script": 3},
                                   remarks="acceptance 7 第二种：第一个求解段 b3 的 a_{10}=28 一直不改 → 截到第一个 solve 段之前 → "
                                         "script_error。"),
                            script=(bad,))

    def dual_differ() -> Scenario:
        return _series_like("dual_differ",
                            Expect(dual="differ", calls={"fig": 2, "dual": 1, "script": 1}, repairs={"fig": 1},
                                   open=("S_{10}=155",), open_utts=("前十项和等于", "前十项和是"),
                                   remarks="acceptance 13：第二路形式化把题读成公比 3 的等比数列（goal 59048 ≠ 155）。修复轮"
                                         "（fig@v2）给回同一份 calc，仍不等 → dual = differ：答案事实 W.s10 open（model），"
                                         "引用它的块和句子「未核验」，答案行（b6 的结论 S_{10}=155）「未核验」，"
                                         "VetLegend 多一行，不能做 poll 期望。"),
                            dual=(DUAL_MISREAD,))

    def unsupported_differ() -> Scenario:
        return _series_like("unsupported_differ",
                            Expect(dual="differ", fallback_from="unsupported",
                                   calls={"fig": 1, "scheme": 1, "dual": 1, "script": 1}, repairs={"fig": 0, "script": 0},
                                   open=("S_{10}=\\frac{10\\times(2+29)}{2}=155",), open_utts=("前十项和是",),
                                   remarks="集成：!unsupported 之后 calc 随讲稿来，讲稿后的第二路读题读错（goal 59048）→ "
                                         "没有修复轮（讲稿步骤已结束），dual = differ：最后一条 check 的量 a10 标 open（model），"
                                         "写出它的块和说出它的句子「未核验」，课仍 ready。"),
                            fig=(UNSUPPORTED, g01().fig), dual=(DUAL_MISREAD,), no_layer=True)

    def mixed_text() -> Scenario:
        return _series_like("mixed_text",
                            Expect(calls=_FIRST_TRY, open=("得前十项和为 154",), ok=("S_{10}=\\frac{10\\times(2+29)}{2}=155",),
                                   remarks="acceptance 13：「由 $a_{10}=29$ 得前十项和为 154」——数学段对，但正文里的 154 在题目、"
                                         "槽位、断言里都找不到 → 这一块 open（text），不打绿勾。"),
                            script=(_swap(g01().script, *MIXED),))

    return {"series": series, "ineq": ineq, "prob": prob, "unsupported": unsupported,
            "unsupported_after_repair": unsupported_after_repair, "fig_fail": fig_fail,
            "vet_bad_then_fix": vet_bad_then_fix, "vet_cut": vet_cut, "vet_cut_early": vet_cut_early,
            "dual_differ": dual_differ, "chain_premise": _chain_premise, "mixed_text": mixed_text,
            "unsupported_differ": unsupported_differ}


FACTORIES: dict[str, Callable[[], Scenario]] = _build()
NAMES = tuple(FACTORIES)


def scenario(name: str) -> Scenario:
    """A fresh instance of a v0.5 scenario (its request counters start at zero). ``eval:<id>`` gives
    the plain scenario of an evaluation case (``eval:g05``)."""
    if name.startswith("eval:"):
        return from_case(load_cases()[name[5:]])
    if name not in FACTORIES:
        raise KeyError(f"unknown scenario {name!r}; known: {', '.join(NAMES)}")
    return FACTORIES[name]()


def _op_text(op: Mapping[str, Any]) -> str:
    k = op.get("k")
    if k == "text":
        return "".join(r.get("s", "") for r in [*(op.get("runs") or []), *(op.get("gloss") or [])])
    if k == "math":
        return op.get("tex", "")
    if k == "tab":
        return " | ".join("".join(r.get("s", "") for r in cell) for row in op.get("rows") or [] for cell in row)
    return ""


def verify(sc: Scenario, final: Any, meta: Mapping[str, Any] | None = None,
           repair_prompts: list[str] | None = None) -> list[str]:
    """What differs from ``sc.expect`` after ``prepare`` (``final`` is the ``LessonState``; ``meta`` the
    package's meta.json; ``repair_prompts`` the last user message of each script repair request, in
    order). Empty when the scenario came out as V05-ARCH asks."""
    e, out = sc.expect, []
    if final.status != e.status:
        out.append(f"status {final.status} ({final.reason}: {(final.message or '')[:120]}), expected {e.status}")
    if e.reason and final.reason != e.reason:
        out.append(f"reason {final.reason}, expected {e.reason}")
    for step, n in e.calls.items():
        if sc.calls[step] != n:
            out.append(f"{step}: {sc.calls[step]} requests, expected {n}")
    for step, n in e.repairs.items():
        if sc.repairs[step] != n:
            out.append(f"{step}: {sc.repairs[step]} repair rounds, expected {n}")
    if e.diag:
        first = (repair_prompts or [""])[0]
        out += [f"first script repair prompt lacks {d!r}" for d in e.diag if d not in first]
    if final.status != "ready" or final.lesson is None:
        return out
    lesson = final.lesson.model_dump(mode="json")
    if lesson.get("tier", "exact") != e.tier:
        out.append(f"tier {lesson.get('tier', 'exact')}, expected {e.tier}")
    duals = [f.get("dual") for f in (lesson.get("figs") or {}).values() if f.get("kind") == "calc"]
    dual = next((d for d in duals if d), None) or (meta or {}).get("dual") or final.dual
    if dual != e.dual:
        out.append(f"dual {dual}, expected {e.dual}")
    if meta is not None and meta.get("fallback_from") != e.fallback_from:
        out.append(f"fallback_from {meta.get('fallback_from')}, expected {e.fallback_from}")
    warnings = lesson.get("warnings") or []
    out += [f"no warning {code!r}" for code in e.warnings if not any(w.startswith(code) for w in warnings)]
    blocks = [(_op_text(op), op.get("vet")) for sec in [*lesson.get("stanzas", []), *lesson.get("qas", [])]
              for u in sec.get("utts", []) for op in u.get("ops", []) if _op_text(op)]
    for want, label in ((e.ok, "ok"), (e.open, "open")):
        for snip in want:
            got = [v for t, v in blocks if snip in t]
            if not got:
                out.append(f"{snip!r} is not on the board")
            elif any(v != label for v in got):
                out.append(f"{snip!r} is {got}, expected {label}")
    for snip in e.never_ok:
        if any(v == "ok" for t, v in blocks if snip in t):
            out.append(f"{snip!r} is ticked (ok), it must not be")
    for snip in e.absent:
        if any(snip in t for t, _ in blocks):
            out.append(f"{snip!r} is still on the board")
    utts = [u for sec in lesson.get("stanzas", []) for u in sec.get("utts", [])]
    for snip in e.open_utts:
        hit = [u for u in utts if snip in u.get("say", "")]
        if not hit:
            out.append(f"no sentence says {snip!r}")
        elif any(u.get("vet") != "open" for u in hit):
            out.append(f"the sentence with {snip!r} is not Utt.vet = open")
    return out


def variant(script: str, change: tuple[str, str]) -> str:
    """``script`` with one of the module's (old, new) changes applied (``TAB_TYPO``, ``FAR_NUMBER``…)."""
    return _swap(script, *change)


__all__ = ["BAD_A10", "BAD_SUM", "Case", "DUAL_MISREAD", "Expect", "FAR_NUMBER", "FIG_BROKEN", "MIXED", "NAMES",
           "PREMISE_PROBLEM", "Scenario", "TAB_TYPO", "UNSUPPORTED", "case_answers", "classify", "from_case", "g01",
           "factless", "is_repair", "load_cases", "parse_case", "scenario", "split_body", "variant", "verify"]
