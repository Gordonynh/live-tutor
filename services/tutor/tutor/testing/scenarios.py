"""Scripted model scenarios for the protocol mock (v0.4; v0.5 adds the two-tier ones of
``scenarios_v05`` to ``SCENARIOS``): what a lesson_writer / answerer "model"
answers, so the whole flow (prepare a new problem, answer a missed question) runs with no real model.

``cube``: a problem none of the fixtures has (template figure, so the exact tier). The first answer of
the fig and script steps is broken on purpose (an undefined point, an untraceable number), the repair
round fixes it; the scheme (v0.5) passes at once; live questions get one grounded sentence. Used by ``tests/prep/test_model_use_e2e.py`` and, through
``python -m tutor.testing.provider_mock --scenario cube``, by the browser flow test
(``apps/web/e2e/v04-flow.spec.ts``).
"""

from __future__ import annotations

import json
import re
from typing import Any

# A problem none of the fixtures has (fixtures/problems has no cube): typed text, so its material is
# the synthetic text material (anchors q1.L1, q1.L2).
PROBLEM = "在正方体 ABCD-A1B1C1D1 中，棱长为 2。\n求直线 A1C 与平面 ABCD 所成角的正切值。"

FIGS_BAD = """lesson x 正方体线面角
use D1

fig F solid3d
  solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1
  seg AC A1C
  ask theta = line_plane(A1C, plane(A,B,C))
  ask t     = tan(theta)
  ask ac    = len(A,Z)
  ask aa1   = len(A,A1)
  prove c1 = perp(AA1, plane(A,B,C))
  check t == sqrt(2)/2
"""
FIGS = FIGS_BAD.replace("len(A,Z)", "len(A,C)")

BODY_BAD = """stanza b1 审题
> 先看题目。@1这是一个正方体，@2棱长是 2。
@0 view D1 focus=q1
@1 mark D1.q1.L1 ~"正方体" rule
@2 mark D1.q1.L1 ~"棱长为2" ring
> 要求的是@1直线 A1C 与底面所成角的正切值。
@1 mark D1.q1.L2 ~"所成角的正切值" rule

stanza b2 找角
> @1先把正方体画出来，@2再连接 AC 和 A1C。
@1 show F.body
@2 show F.AC F.A1C
> 因为 {?F.c1}，@1所以 AC 是 A1C 在底面上的射影。
@1 pulse F.AA1 F.AC
> @1所以角 A1CA 就是所求的线面角。
@1 mark F.ang(A1,C,A)

stanza b3 计算
> @1AA1 等于{=F.aa1}，@2AC 约等于 2.83。
@1 meas F.AA1 = {=F.aa1}
@2 meas F.AC = {=F.ac}
> 所以正切值等于 AA1 除以 AC，@1结果是{=F.t}。
@1 jot conclusion := $\\tan\\theta={=F.t}$

stanza b4 检验
> 回头核对一下：@1因为 {?F.c1}，角 A1CA 确实是线面角。
@1 pulse F.AA1

stanza b5 小结
> 小结一下：先找射影定角，再在直角三角形里算，正切值是{=F.t}。

qa q1 AC怎么算 | AC等于多少 | AC的长度 | 对角线多长
> @1AC 是正方形 ABCD 的对角线，等于{=F.ac}。
@1 meas F.AC = {=F.ac}

qa _fallback
> 这个问题我先记下来，我们接着往下讲。

qa _filler
> 嗯，我看一下。
"""
BODY = BODY_BAD.replace("AC 约等于 2.83", "AC 等于{=F.ac}")
# scheme@v1 (v0.5): five parts, one per stanza of BODY; every ask is used, the verify part cites the proof.
SCHEME = json.dumps({
    "aim": "直线 A1C 与底面所成角的正切值是多少？",
    "parts": [
        {"id": "b1", "title": "审题", "brief": "看清图形和所求", "kind": "read", "facts": [], "poll": None},
        {"id": "b2", "title": "找角", "brief": "找出 A1C 在底面上的射影，定出线面角", "kind": "idea",
         "facts": ["F.c1", "F.theta"], "poll": None},
        {"id": "b3", "title": "计算", "brief": "在直角三角形里算正切值", "kind": "solve",
         "facts": ["F.aa1", "F.ac", "F.t"], "poll": None},
        {"id": "b4", "title": "检验", "brief": "核对射影和角找得对", "kind": "verify", "facts": ["F.c1"], "poll": None},
        {"id": "b5", "title": "小结", "brief": "回顾找角和计算的方法", "kind": "recap", "facts": ["F.t"], "poll": None},
    ],
    "answer": "F.t",
}, ensure_ascii=False)
LIVE_REPLY = "> 正切值是对边比邻边，@1AA1 比 AC，结果是{=F.t}。\n@1 pulse F.AA1 F.AC\n"
QUESTION = "为什么正切值要用AA1除以AC"


def scripted(text: str) -> str:
    """The model, by prompt: the first answer of each step is broken, the repair fixes it."""
    if "讲到一半" in text:  # live@v1
        return LIVE_REPLY
    repair = "没有通过编译" in text
    if "这一步只写课纲" in text:  # scheme@v1 (v0.5)
        return SCHEME
    if "这一步只做一件事" in text:  # fig@v2
        return FIGS if repair else FIGS_BAD
    return BODY if repair else BODY_BAD  # script@v2


# What the mock STT "hears" in the browser flow test: a question no qa branch of the cube lesson has.
SPOKEN_QUESTION = "正切值为什么是对边比邻边"


MEMORY_MARKER = "这一步只整理学习记忆"  # memory@v1 (tutor.learner.consolidate.MARKER)


def memory(body: dict[str, Any]) -> str | None:
    """v1.0: a consolidation request (memory@v1) gets one valid ``add`` citing the first two ``ev:`` refs of the
    request's citation pool (the e2e of 「现在整理」); None for any other request."""
    text = json.dumps(body, ensure_ascii=False)
    if MEMORY_MARKER not in text:
        return None
    m = re.search(r"<pool>\\n(.*?)\\n</pool>", text)
    refs = [r for r in (m.group(1).split("\\n") if m else []) if r.startswith("ev:")][:2]
    ops = [{"op": "add", "section": "habits", "text": f"最近有 {len(refs)} 条新的学习记录", "refs": refs}] if refs else []
    return json.dumps({"ops": ops}, ensure_ascii=False)


def reply(body: dict[str, Any]) -> str:
    """``MockConfig.reply`` for either protocol: the scripted answer for the prompt in ``body``."""
    return memory(body) or scripted(json.dumps(body, ensure_ascii=False))


SCENARIOS: dict[str, dict[str, Any]] = {"cube": {"reply": reply, "heard": SPOKEN_QUESTION, "problem": PROBLEM}}


def _add_v05() -> None:
    """v0.5 scenarios (``tutor.testing.scenarios_v05``): one shared instance each for the command-line
    mock (``python -m tutor.testing.provider_mock --scenario series``); tests take a fresh one with
    ``scenarios_v05.scenario(name)`` (or ``SCENARIOS[name]["make"]()``) so the request counters start at 0."""
    from . import scenarios_v05 as v05

    for name, make in v05.FACTORIES.items():
        try:
            sc = make()
        except (OSError, KeyError, ValueError):  # outside the repository (no fixtures/eval/general)
            continue
        SCENARIOS[name] = {"reply": sc.reply, "heard": sc.heard or SPOKEN_QUESTION, "make": make,
                           "problem": sc.problem, "instance": sc}


_add_v05()


def _add_v06() -> None:
    """v0.6 scenarios (``tutor.testing.scenarios_v06``: polls, rewrites), added the same way."""
    from . import scenarios_v06 as v06

    v06.register(SCENARIOS, SPOKEN_QUESTION)


_add_v06()


def _squash(text: str) -> str:
    return "".join(text.split())


def combined(names: list[str]) -> Any:
    """One reply function for several scenarios at once (``--scenario cube,series``), so one long-running
    mock serves every browser flow test: a request goes to the scenario whose problem's first line it
    quotes (whitespace ignored); a request quoting none (a live question) goes to the scenario that
    answered last, at first to ``names[0]``."""
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        raise KeyError(f"unknown scenario(s): {', '.join(unknown)}")
    keys = [(n, _squash((SCENARIOS[n].get("problem") or "").splitlines()[0] if SCENARIOS[n].get("problem") else ""))
            for n in names]
    last = {"name": names[0]}

    def reply_any(body: dict[str, Any]) -> str:
        if (mem := memory(body)) is not None:  # v1.0 consolidation: not a scenario's prompt
            return mem
        text = _squash(json.dumps(body, ensure_ascii=False).replace("\\n", "\n"))
        hit = next((n for n, k in keys if k and k in text), None)
        if hit is not None:
            last["name"] = hit
        return SCENARIOS[last["name"]]["reply"](body)

    return reply_any


__all__ = ["BODY", "BODY_BAD", "FIGS", "FIGS_BAD", "LIVE_REPLY", "MEMORY_MARKER", "PROBLEM", "QUESTION", "SCENARIOS", "SCHEME",
           "SPOKEN_QUESTION", "combined", "memory", "reply", "scripted"]
