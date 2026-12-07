"""The qa matcher (tutor.live.brain). Branches and scores of ``fixtures/qa_vectors.json`` are
shared with the TypeScript mirror (apps/web/src/qaMatch.test.ts)."""

import json
import subprocess
import sys

import pytest
from contracts import Lesson

from tutor.live import THRESHOLD, QaBrain, brain_factory, match_qa, normalize, score
from tutor.live.brain import read
from tutor.prep.config import repo_root

ROOT = repo_root()
VECTORS = json.loads((ROOT / "fixtures" / "qa_vectors.json").read_text(encoding="utf-8"))
LESSONS = {pid: Lesson.model_validate_json((ROOT / "fixtures" / "golden" / f"{pid}.lesson.json").read_text(encoding="utf-8"))
           for pid in VECTORS["lessons"]}
QUESTIONS = [(pid, row["q"], row["qa"], row["score"]) for pid, rows in VECTORS["lessons"].items() for row in rows]


@pytest.mark.parametrize("pid, question, qa, want", QUESTIONS, ids=[f"{p}:{q or '(empty)'}" for p, q, _, _ in QUESTIONS])
def test_shared_vectors_reach_their_branch(pid, question, qa, want):
    m = match_qa(LESSONS[pid], question)
    assert (m.qa, m.hit) == (qa, qa != "_fallback")
    assert m.score == pytest.approx(want, abs=1e-6) and (m.score >= THRESHOLD) == m.hit


@pytest.mark.parametrize("pair", VECTORS["pairs"], ids=[f"{p['q'] or '(empty)'} / {p['t'] or '(empty)'}" for p in VECTORS["pairs"]])
def test_shared_pair_scores(pair):
    assert score(pair["q"], pair["t"]) == pytest.approx(pair["score"], abs=1e-6)


def test_vector_file_is_fresh_and_big_enough():
    assert VECTORS["threshold"] == THRESHOLD
    for pid, rows in VECTORS["lessons"].items():
        misses = [r for r in rows if r["qa"] == "_fallback"]
        assert len(rows) - len(misses) >= 60 and len(misses) >= 20, pid
        asked = {r["qa"] for r in rows}
        assert asked >= {qa.id for qa in LESSONS[pid].qas if qa.triggers}, f"{pid}: a branch has no vector"
    tool = ROOT / "fixtures" / "tools" / "build_qa_vectors.py"
    done = subprocess.run([sys.executable, str(tool), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# every phrasing the v0.1 review saw answered by the wrong branch (defect 1)
@pytest.mark.parametrize("pid, question, qa, not_qa", [
    ("p02", "为什么AM垂直于BB1", "q2", "q1"),  # the wording the board itself writes; q1 answers AM ⊥ BC
    ("p02", "为什么AM垂直于平面BCC1B1", "q7", "q1"),
    ("p02", "第一问没听懂", "q7", "_fallback"),
    ("p01", "第二问没听懂", "q7", "q2"),  # q2 is the part-1 answer
    ("p01", "为什么是钝角", "q10", "q1"),  # used to ride on the 为什么是 of 为什么是BED
    ("p01", "为什么是PC", "q11", "q1"),
    ("p01", "为什么是E", "q9", "q1"),
    ("p01", "BD等于多少", "q8", "q4"),  # q4 is BE
    ("p01", "E点怎么来的", "q9", "q4"),
])
def test_review_phrasings(pid, question, qa, not_qa):
    lesson = LESSONS[pid]
    assert match_qa(lesson, question).qa == qa != not_qa
    wrong = next(b for b in lesson.qas if b.id == not_qa)
    assert all(score(question, t) < THRESHOLD for t in wrong.triggers)


def test_reading_a_phrase():
    r = read("老师，为什么 ＢＤ⊥平面 pac 啊？")
    assert r.names == {"BD", "ACP"} and r.grams == {"为什", "什么", "垂直", "直平", "平面"}
    assert read("DB 垂直于面 APC").names == r.names  # a name is the set of its points
    assert read("二面角 B-PC-D").names == {"BCDP"} == read("二面角b pc d").names
    assert read("a1m 和 B B1").names == {"A1M", "BB1"} and read("A₁M").names == {"A1M"}
    assert [read(s).names for s in ("第一问", "第(2)问", "第二小题", "（1）", "第 2 问")] == [{"#1"}, {"#2"}, {"#2"}, {"#1"}, set()]
    assert read("BE 和 DE").grams == set()  # a lone character between names carries nothing
    assert read("BE咋算").grams == read("BE如何算").grams == {"怎么", "么算"}
    assert read("没听懂").grams == read("我不太明白啊").grams == set()
    assert read("sin∠A1MA=多少").grams == {"正弦", "弦角", "多少"}  # symbols and = are folded into words first


def test_score_rules():
    assert normalize("为什么，角 ＢＥＤ 是平面角？") == "为什么角bed是平面角"
    assert score("为什么角BED是平面角", "为什么角 bed 是平面角") == 1.0
    assert score("这个平面角是什么", "平面角") == pytest.approx(0.6 + 0.4 * 2 / 5)  # keyword: 2 of the question's 5 grams
    assert score("对称性", "对称性是什么意思") == pytest.approx(2 / 7)  # plain Jaccard
    # names: the same → 0.4 + 0.6·J; one side has more → less; each has one the other lacks → × 0.3
    assert score("AM垂直BC吗", "为什么AM垂直于BC") == pytest.approx(0.4 + 0.6 / 3)
    assert score("BE和DE怎么算", "BE怎么算") == pytest.approx(0.4 / 4 + 0.6)  # an extra name counts three times
    assert score("BD为什么垂直于那个平面", "为什么BD垂直于平面PAC") == pytest.approx(0.4 / 2 + 0.6 * 5 / 6)
    assert score("为什么AM垂直于BB1", "为什么AM垂直于BC") == pytest.approx(0.3 * (0.4 / 5 + 0.6))
    assert score("为什么垂直", "为什么DE垂直于PC") == pytest.approx(0.45 * 3 / 4)  # the question names nothing
    assert score("AM为什么垂直于BB1", "侧棱为什么垂直底面") == pytest.approx(0.8 * 4 / 8)  # only the question names something
    assert score("", "平面角") == 0.0 and score("平面角", "") == 0.0 and score("嗯", "啊") == 0.0


def test_reserved_and_empty_branches_are_never_matched():
    lesson = LESSONS["p01"].model_copy(deep=True)
    for qa in lesson.qas:
        if qa.id.startswith("_"):
            qa.triggers = ["平面角"]  # even with a trigger
    assert match_qa(lesson, "平面角").qa == "q1"
    lesson.qas[0].utts = []  # nothing to play
    assert match_qa(lesson, "为什么角BED是平面角").qa == "_fallback"
    lesson.qas = [qa for qa in lesson.qas if qa.id.startswith("_")]
    assert match_qa(lesson, "平面角") == match_qa(lesson, "").__class__("_fallback", 0.0, False)


async def test_brain_answers_with_the_branch_utterances(p01_lesson):
    brain = QaBrain(p01_lesson)
    assert brain.name == "replay" and brain.lesson is p01_lesson
    assert brain.match("为什么是 BED") == "q1"
    assert [u.id async for u in brain.answer("BE 怎么算")] == ["qa.q4.u1", "qa.q4.u2", "qa.q4.u3"]
    fallback = [u async for u in brain.answer("讲个笑话")]
    assert [u.id for u in fallback] == ["qa._fallback.u1"] and "大模型" in fallback[0].say


def test_brain_factory(p01_lesson):
    make = brain_factory({"p01": p01_lesson}.get)
    assert make("p01").lesson is p01_lesson
    with pytest.raises(LookupError):
        make("nope")
