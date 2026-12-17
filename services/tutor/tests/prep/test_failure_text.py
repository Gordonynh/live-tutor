"""COPY-1: a failed prep says a short sentence; the diagnostics go to the debug view (prep/failure.py)."""
from __future__ import annotations

import re

import pytest

from tutor.prep import failure

RAW = ("讲稿（stanza 和 qa）修复 3 次后仍未通过编译：\n第12行 [规则3] 图 F 里没有点 Z\n"
       "第14行 [规则P2] poll k1 的答案「x = 3」没有写上板\n第15行 [规则2] 数字「已知四棱锥 P-ABCD 的底面」没有来源")
PROBLEM = "已知四棱锥 P-ABCD 的底面是正方形，PA ⊥ 底面"
LEAKS = re.compile(r"规则|stanza|poll|qa|conn-|Error|Traceback|\d+\s*行|127\.0\.0\.1|pnpm|/api/")


@pytest.mark.parametrize("reason", [*failure.STUDENT, "model_not_configured", "unknown_reason", "cancelled"])
def test_every_reason_gets_a_plain_sentence(reason: str) -> None:
    text = failure.student_message(reason, RAW if reason != "cancelled" else "")
    assert text and text.endswith("。") and not LEAKS.search(text)
    assert "失败" not in text and "回合" not in text


def test_script_error_and_exceptions_never_reach_the_message() -> None:
    assert failure.student_message("script_error", RAW) == failure.STUDENT["script_error"]
    assert failure.student_message("internal_error", "ZeroDivisionError: boom") == failure.STUDENT["internal_error"]
    assert failure.student_message("model_error", "TimeoutError()") == "调用模型没成功，去模型设置检查一下，再重新备课。"


def test_a_near_sample_keeps_its_own_sentence() -> None:
    near = "这道题和样例 p01 很像，但不是同一道题（数字不同）：改一个数，答案就不一样，预制的讲解不能照搬；未配置大模型。"
    assert failure.student_message("model_not_configured", near) == near
    assert failure.student_message("model_not_configured", "题目没有匹配到预制脚本；v0.1 未配置大模型。") == failure.NOT_CONFIGURED


def test_debug_detail_drops_the_heading_and_polls_and_masks_the_problem() -> None:
    d = failure.debug_detail(RAW, PROBLEM)
    assert d is not None and d.startswith("第12行 [规则3]")
    assert "poll" not in d and "x = 3" not in d  # a poll diagnostic quotes the answer
    assert "四棱锥 P-ABCD" not in d and "仍未通过编译" not in d
    assert len(failure.debug_detail("x" * 500) or "") == failure.DETAIL_MAX
    assert failure.debug_detail("") is None


def test_the_log_gets_ids_and_counts_only() -> None:
    causes = failure.log_causes(RAW)
    assert causes and all(re.fullmatch(r"[\w:]+", k) for k in causes)
    assert not any("四棱锥" in k for k in causes)
