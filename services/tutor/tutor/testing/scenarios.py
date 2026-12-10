"""Scripted model scenarios for the protocol mock (v0.4): what a lesson_writer / answerer "model"
answers, so the whole flow (prepare a new problem, answer a missed question) runs with no real model.

``cube``: a problem none of the fixtures has. The first answer of each prep step is broken on
purpose (an undefined point, an untraceable number), the repair round fixes it; live questions get
one grounded sentence. Used by ``tests/prep/test_model_use_e2e.py`` and, through
``python -m tutor.testing.provider_mock --scenario cube``, by the browser flow test
(``apps/web/e2e/v04-flow.spec.ts``).
"""

from __future__ import annotations

import json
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

qa q1 AC怎么算 | AC等于多少 | AC的长度 | 对角线多长
> @1AC 是正方形 ABCD 的对角线，等于{=F.ac}。
@1 meas F.AC = {=F.ac}

qa _fallback
> 这个问题我先记下来，我们接着往下讲。

qa _filler
> 嗯，我看一下。
"""
BODY = BODY_BAD.replace("AC 约等于 2.83", "AC 等于{=F.ac}")
LIVE_REPLY = "> 正切值是对边比邻边，@1AA1 比 AC，结果是{=F.t}。\n@1 pulse F.AA1 F.AC\n"
QUESTION = "为什么正切值要用AA1除以AC"


def scripted(text: str) -> str:
    """The model, by prompt: the first answer of each step is broken, the repair fixes it."""
    if "讲到一半" in text:  # live@v1
        return LIVE_REPLY
    repair = "没有通过编译" in text
    if "这一步只做一件事" in text:  # fig@v1
        return FIGS if repair else FIGS_BAD
    return BODY if repair else BODY_BAD  # script@v1


# What the mock STT "hears" in the browser flow test: a question no qa branch of the cube lesson has.
SPOKEN_QUESTION = "正切值为什么是对边比邻边"


def reply(body: dict[str, Any]) -> str:
    """``MockConfig.reply`` for either protocol: the scripted answer for the prompt in ``body``."""
    return scripted(json.dumps(body, ensure_ascii=False))


SCENARIOS = {"cube": {"reply": reply, "heard": SPOKEN_QUESTION}}

__all__ = ["BODY", "BODY_BAD", "FIGS", "FIGS_BAD", "LIVE_REPLY", "PROBLEM", "QUESTION", "SCENARIOS",
           "SPOKEN_QUESTION", "reply", "scripted"]
