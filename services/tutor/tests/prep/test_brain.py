import pytest

from tutor.live import THRESHOLD, QaBrain, brain_factory, match_qa, normalize, score


@pytest.mark.parametrize(
    "question, qa",
    [
        ("为什么角 BED 就是平面角？", "q1"),
        ("老师，那个平面角是怎么来的", "q1"),
        ("bed", "q1"),
        ("BD为什么垂直于平面PAC啊", "q2"),
        ("第一问没听懂", "q2"),
        ("为什么由对称性就能得到", "q3"),
        ("DE 为什么垂直", "q3"),
        ("BE 等于多少？", "q4"),
        ("根号六怎么来的", "q4"),
        ("PA 为什么垂直 BD", "q5"),
        ("能用向量法做吗", "q6"),
        ("能不能建系", "q6"),
    ],
)
def test_questions_reach_their_branch(p01_lesson, question, qa):
    m = match_qa(p01_lesson, question)
    assert (m.qa, m.hit) == (qa, True) and m.score >= THRESHOLD


@pytest.mark.parametrize("question", ["今天天气怎么样", "这道题考试会考吗", "嗯", "", "？？？"])
def test_unmatched_questions_fall_back(p01_lesson, question):
    m = match_qa(p01_lesson, question)
    assert (m.qa, m.hit) == ("_fallback", False) and m.score < THRESHOLD


def test_score_rules():
    assert normalize("为什么，角 ＢＥＤ 是平面角？") == "为什么角bed是平面角"
    assert score("为什么角BED是平面角", "为什么角 bed 是平面角") == 1.0  # trigger inside the question
    assert score("这个平面角是什么", "平面角") == pytest.approx(0.6 + 0.4 * 3 / 8)
    assert score("对称性", "对称性是什么意思") == pytest.approx(3 / 8)  # question inside the trigger
    assert score("为什么DE垂直PC", "为什么DE垂直于PC") == pytest.approx(7 / 10)  # bigram Jaccard
    assert score("", "平面角") == 0.0 and score("平面角", "") == 0.0


def test_reserved_branches_are_never_matched(p01_lesson):
    for qa in p01_lesson.qas:
        if qa.id.startswith("_"):
            qa.triggers = ["平面角"]  # even with a trigger
    assert match_qa(p01_lesson, "平面角").qa == "q1"
    p01_lesson.qas = [qa for qa in p01_lesson.qas if qa.id.startswith("_")]
    assert match_qa(p01_lesson, "平面角") == match_qa(p01_lesson, "").__class__("_fallback", 0.0, False)


async def test_brain_answers_with_the_branch_utterances(p01_lesson):
    brain = QaBrain(p01_lesson)
    assert brain.name == "replay" and brain.lesson is p01_lesson
    assert brain.match("为什么是 BED") == "q1"
    assert [u.id async for u in brain.answer("BE 怎么算")] == ["qa.q4.u1", "qa.q4.u2"]
    fallback = [u async for u in brain.answer("讲个笑话")]
    assert [u.id for u in fallback] == ["qa._fallback.u1"] and "大模型" in fallback[0].say


def test_brain_factory(p01_lesson):
    make = brain_factory({"p01": p01_lesson}.get)
    assert make("p01").lesson is p01_lesson
    with pytest.raises(LookupError):
        make("nope")
