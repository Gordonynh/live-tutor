"""FIX5 (v0.5 review) #1 and #9: what the problem text may anchor, a wrong chain step is bad before any
re-anchoring, and the numeric identity test samples far outside [-7.3, 7.3]."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from contracts import Claim, VetBasis
from kernel.vet import run
from kernel.vet.binds import _premise_spans

DOC = json.loads((Path(__file__).resolve().parents[3] / "fixtures" / "vet_vectors.json").read_text(encoding="utf-8"))


def basis(name: str, problem: str | None = None) -> VetBasis:
    b = copy.deepcopy(DOC["bases"][name])
    if problem is not None:
        b["problem"] = problem
    return VetBasis.model_validate(b)


def one(b: VetBasis, part: str):
    (v,) = run(b, [Claim(id="c", line=1, kind="rel", parts=[part])], 20000)
    return v


def chain(b: VetBasis, *steps: str) -> list[str]:
    got = run(b, [Claim(id=str(k), line=1, kind="rel", parts=[s], prev=str(k - 1) if k else None)
                  for k, s in enumerate(steps)], 20000)
    return [v.state for v in got]


# the quad basis: calc solves x^2-4x+3=0 → {1, 3} and x^2-3x-4<0 → (-1, 4)
CHOICE = "方程 $x^2-4x+3=0$ 的解是（ ） A. $x=1$ B. $x=2$ C. $x=4$ D. $x=1$ 或 $x=3$；并解不等式 $x^2-3x-4<0$。"
WHEN = "已知 $f(x)=x^2-4x+3$。(1) 解方程 $x^2-4x+3=0$；(2) 当 $x=4$ 时，求 $f(x)$ 的值；并解不等式 $x^2-3x-4<0$。"
IF = "若 $x>5$，解方程 $x^2-4x+3=0$，并解不等式 $x^2-3x-4<0$。"


def test_choice_options_and_conditional_clauses_are_not_anchors():
    assert [CHOICE[a:b][:2] for a, b in _premise_spans(CHOICE)][:1] == ["A."]
    assert any("当 $x=4$ 时" == WHEN[a:b] for a, b in _premise_spans(WHEN))
    assert any(IF[a:b].startswith("若 $x>5$") for a, b in _premise_spans(IF))
    for problem in (CHOICE, WHEN):
        v = one(basis("quad", problem), "x=4")
        assert v.state == "bad" and "x=1 或 x=3" in v.counter
    assert one(basis("quad", CHOICE), "x=2").state == "bad"


def test_a_wrong_last_step_is_bad_even_when_it_matches_the_problem_text():
    for problem in (CHOICE, WHEN):
        assert chain(basis("quad", problem), "x^2-4x+3=0", "(x-1)(x-3)=0", "x=4") == ["ok", "ok", "bad"]
    assert chain(basis("quad", IF), "x^2-3x-4<0", "(x-4)(x+1)<0", "x>5") == ["ok", "ok", "bad"]


def test_a_step_equal_to_another_asks_solution_does_not_re_anchor():
    assert chain(basis("quad"), "x^2-3x-4<0", "(x-4)(x+1)<0", "x=1 \\text{ 或 } x=3") == ["ok", "ok", "bad"]


def test_a_problem_relation_still_anchors_a_chain_head_that_is_not_a_conclusion():
    # the quad basis has no calc ask of 2x+1=7: only the problem text can anchor it
    b = basis("quad", "解方程 $2x+1=7$，再解方程 $x^2-4x+3=0$ 和不等式 $x^2-3x-4<0$。")
    assert chain(b, "2x+1=7", "2x=6") == ["ok", "ok"]
    # …but a bare conclusion that only repeats the problem text is not ticked
    assert one(basis("quad", "已知 $x=4$，解方程 $x^2-4x+3=0$。"), "x=4").state != "ok"


def test_the_correct_chain_and_answer_are_still_ok():
    assert chain(basis("quad", CHOICE), "x^2-4x+3=0", "(x-1)(x-3)=0", "x=1 \\text{ 或 } x=3") == ["ok"] * 3
    assert one(basis("quad", CHOICE), "x=1 \\text{ 或 } x=3").state == "ok"


@pytest.mark.parametrize("tex", [r"|x-10|=10-x", r"\sqrt{(x-10)^2}=10-x", r"\frac{|x-9|}{9-x}=1",
                                 r"|x|+|x-20|=20"])
def test_non_identities_that_hold_on_the_small_window_are_not_ok(tex):
    assert one(basis("none"), tex).state != "ok"


def test_integer_non_identity_beyond_twenty_is_not_ok():
    assert one(basis("seq"), r"\lfloor n/21 \rfloor = 0").state != "ok"


@pytest.mark.parametrize("tex", [r"x^2-4x+3=(x-1)(x-3)", r"\sqrt{x^2}=|x|", r"\frac{x^2-1}{x-1}=x+1",
                                 r"\sin^2 x+\cos^2 x=1", r"(x+1)^3=x^3+3x^2+3x+1"])
def test_real_identities_stay_ok(tex):
    assert one(basis("none"), tex).state == "ok"
