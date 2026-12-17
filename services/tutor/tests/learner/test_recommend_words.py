"""COPY-2 (docs/COPY-STYLE.md): a recommendation's reason is read by the student on the home card, so its mastery is in
words (「掌握了六成」) with a plain count, never 「掌握度 0.62（依据 n 条）」."""
from __future__ import annotations

from contracts.learner import TopicStat

from tutor.learner.recommend import _reason


def test_mastery_reason_in_words() -> None:
    s = TopicStat(topic_id="t1", name="二面角", graded=4, mastery=0.62, state="ok")
    text = _reason(s, {}, now=1.0)
    assert text == "『二面角』掌握了六成（做过 4 次）"
    assert "掌握度" not in text and "依据" not in text and "0." not in text
