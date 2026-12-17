"""V13-EVAL2: the leak guard reads ± with both polarities.

In the real-model recheck after V13-FIX2, chat-lesson turn 1 said 「$f'(x)=0$ 的解一眼就能看出来（$x=\\pm1$）」 while
k1 (the smaller zero, -1) was pending. Neither the answerer's blunt test nor the clause check read -1 in ``\\pm1``, so
the answer went through. The guard now also tests the paragraph with each ± read as + and as −."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tutor.agentic.vetmarks import POLL_LEAK_SAY

_spec = importlib.util.spec_from_file_location("_fix2_leak_guard_e2", Path(__file__).with_name("test_fix2_leak_guard.py"))
_lg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_lg)  # type: ignore[union-attr]
guard, SESSION = _lg.guard, _lg.SESSION  # noqa: F811 - fixture

# the recheck's own paragraph (chat-lesson turn 1)
RECHECK = "1. **找零点。** 因式分解后，$f'(x)=0$ 的解一眼就能看出来（$x=\\pm1$）。直接解二次方程也能得到，但分解后的形式更直观。"


@pytest.mark.parametrize("paragraph", [RECHECK, "零点是 $x=\\pm1$。", "零点是 x=±1。", "解得 $x=\\pm 1$。", "所以根是 ±1。",
                                       "$x_{1,2}=\\pm1$"])
def test_plus_minus_one_states_the_pending_minus_one(guard, paragraph: str) -> None:
    assert guard.check(paragraph, SESSION) == POLL_LEAK_SAY


@pytest.mark.parametrize("paragraph", [
    "因式分解成 $3(x-1)(x+1)$ 以后，零点一眼就能看出来。",
    "求根公式是 $x=\\frac{-b\\pm\\sqrt{b^2-4ac}}{2a}$。",
    "误差范围写成 $\\pm 0.5$ 厘米。",
    "设 $h(x)=x^2-4$，令 $h'(x)=0$；它的零点是 $x=\\pm2$。",
])
def test_plus_minus_without_the_pending_value_is_kept(guard, paragraph: str) -> None:
    assert guard.check(paragraph, SESSION) == paragraph


def test_once_k1_is_closed_plus_minus_one_is_free(guard) -> None:
    guard.closed = {"k1"}
    assert guard.check(RECHECK, SESSION) == RECHECK
