"""The qa matcher (tutor.live.brain). Branches, scores and rules of ``fixtures/qa_vectors.json`` are
shared with the TypeScript mirror (apps/web/src/qaMatch.test.ts); ``fixtures/qa_heldout.json`` is
the question set nobody tuned on."""

import json
import subprocess
import sys

import pytest
from contracts import Lesson

from tutor.live import THRESHOLD, QaBrain, brain_factory, match_qa, normalize, score
from tutor.live.brain import _score, lexicon, read, zh_number
from tutor.prep.config import repo_root

ROOT = repo_root()
VECTORS = json.loads((ROOT / "fixtures" / "qa_vectors.json").read_text(encoding="utf-8"))
LESSONS = {pid: Lesson.model_validate_json((ROOT / "fixtures" / "golden" / f"{pid}.lesson.json").read_text(encoding="utf-8"))
           for pid in VECTORS["lessons"]}
QUESTIONS = [(pid, row["q"], row["qa"], row["score"], row["via"]) for pid, rows in VECTORS["lessons"].items() for row in rows]


@pytest.mark.parametrize("pid, question, qa, want, via", QUESTIONS, ids=[f"{p}:{q or '(empty)'}" for p, q, *_ in QUESTIONS])
def test_shared_vectors_reach_their_branch(pid, question, qa, want, via):
    m = match_qa(LESSONS[pid], question)
    assert (m.qa, m.hit, m.via) == (qa, qa != "_fallback", via)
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
    assert read("没听懂").grams == read("我不太明白啊").grams == read("我没跟上").grams == set()
    assert read("sin∠A1MA=多少").grams == {"正弦", "弦角", "多少"}  # symbols and = are folded into words first


# ---- v0.2 review, defect 1: digits and Chinese numerals are the same thing ----


def test_digits_are_read_out():
    assert [zh_number(d) for d in ("0", "5", "10", "16", "20", "60", "105", "120", "1000", "1010", "2026", "007", "12345")] == [
        "零", "五", "十", "十六", "二十", "六十", "一百零五", "一百二十", "一千", "一千零一十", "二千零二十六", "零零七", "一二三四五"]
    assert read("盐酸为什么配16") == read("盐酸为什么配十六")
    assert read("为什么是120°").grams == read("为什么是一百二十度").grams
    assert read("余弦是-1/2吗").nums == {"一", "二"} and "负一" in read("余弦等于-1").grams
    assert read("锰为什么是+7价").grams == read("锰为什么是正七价").grams
    assert read("生成1mol氯气") == read("生成一摩尔氯气") and read("0.5摩尔").grams >= {"零点", "点五"}
    assert read("两个电子") == read("2个电子") == read("二个电子")
    assert read("导数为什么是3x²-3").grams == read("导数为什么是三x的平方-3").grams
    # digits that belong to a name stay: A1M, 第2问
    assert read("A1M多长").names == {"A1M"} and read("第2问").names == {"#2"} and read("第2问").nums == set()


@pytest.mark.parametrize("pid, question, qa", [
    ("p04", "盐酸为什么配16", "q4"),  # the README's showcase question, as speech recognition writes it
    ("p04", "为什么氯气是0价", "q2"),
    ("p04", "转移了10个电子吗", "q9"),
    ("p01", "为什么不是60°", "q10"),
    ("p01", "角BED是120度吗", "q10"),
    ("p02", "A1M=√6怎么来的", "q4"),
])
def test_digit_phrasings(pid, question, qa):
    assert match_qa(LESSONS[pid], question).qa == qa


# ---- defect 2: f(2) is a function value, not part (2) ----


def test_function_values_are_names_not_parts():
    assert read("f(2)怎么做").names == {"F(2)"} and read("f（－2）等于多少").names == {"F(-2)"}
    assert read("f(负二)怎么算").names == {"F(-2)"} == read("f( -2 )").names and read("f(十二)").names == {"F(12)"}
    assert read("f'(1)等于多少").names == {"F'(1)"} and read("f(x)的导数").names == {"F(X)"}
    assert read("f'(x)怎么求").grams == read("导数怎么求").grams and read("f'(x)怎么求").names == set()
    assert [read(s).names for s in ("(2)怎么做", "第(2)问", "（2）小题")] == [{"#2"}] * 3  # still parts


@pytest.mark.parametrize("question, qa", [
    ("f(2)怎么做", "q10"), ("f(2)没看懂", "q10"), ("f(1)怎么做", "q11"),  # used to be the part-2 / part-1 walkthroughs
    ("f(0)是多少", "_fallback"), ("f(0)等于多少", "_fallback"), ("f(3)等于多少", "_fallback"),  # no branch computes these
    ("(2)怎么做", "q8"), ("第(2)问怎么做", "q8"),
])
def test_function_value_phrasings(question, qa):
    assert match_qa(LESSONS["p03"], question).qa == qa


# ---- defect 3: formulas and substance names are the lesson's entities ----


def test_lexicon_of_a_chem_lesson():
    lex = lexicon(LESSONS["p04"])
    names = lambda s: lex.read(s).names  # noqa: E731
    assert names("KMnO4") == names("高锰酸钾") == names("kmno₄") == {"KMNO4"}
    assert names("HCl") == names("盐酸") == names("浓盐酸") == names("氯化氢") == {"HCL"} and names("稀盐酸") == {"稀HCL"}
    assert names("Cl2") == names("氯气") == {"CL2"} and names("氯") == names("Cl") == names("氯元素") == {"CL"}
    assert names("2KMnO4 + 16HCl") == {"KMNO4", "HCL"} and names("H2O") == names("水") == {"H2O"}
    assert names("氧化剂") == names("被氧化") == set() and names("氧原子") == {"O"}  # 氧 inside 氧化 is not the element
    assert names("ClH") == {"CHL"} and not lex.entities.has("CHL")  # not a formula: a point run nobody has
    assert names("二氧化锰") == names("MnO2") == {"?MNO2"} and not lex.entities.has("?MNO2")  # a substance, but not here
    assert lex.read("为什么用浓盐酸").grams == {"为什", "什么", "么用", "用浓"}  # the lesson's own 浓 stays a word
    q4 = next(b for b in lex.branches if b.id == "q4")
    assert q4.names == {"HCL"} and {"CL2", "KCL", "MNCL2"} <= q4.said_names and "十六" in q4.nums
    assert 0 < lex.weights["电子"] < lex.weights["配十"] <= 1  # a topic many branches have weighs less


def test_lexicon_of_the_other_lessons():
    p01, p03 = lexicon(LESSONS["p01"]), lexicon(LESSONS["p03"])
    assert p01.entities.has("BDE") and p01.entities.has("#3") and not p01.entities.has("BF")  # F is not in the figure
    assert p03.entities.has("F(2)") and p03.entities.has("A") and not p03.entities.has("E") and p03.entities.loose == {"X", "Y"}
    assert p01.read("高锰酸钾").names == set()  # no chem figure, no substances
    assert next(b for b in p01.branches if b.id == "q7").part == "#2"
    assert [b.id for b in p01.branches] == [qa.id for qa in LESSONS["p01"].qas if not qa.id.startswith("_")]


@pytest.mark.parametrize("question, qa", [
    ("Cl2为什么配5", "q3"),  # used to go to q2 (氯气为什么是零价)
    ("KMnO4为什么配2", "q3"), ("H2O前面为什么是8", "q10"), ("Mn为什么是+7价", "q1"), ("HCl是还原剂吗", "q8"),
    ("ClH为什么配16", "_fallback"),  # used to match as HCl
    ("二氧化锰是氧化剂吗", "_fallback"), ("硫酸为什么配十六", "_fallback"), ("MnO2是什么", "_fallback"),
    ("稀盐酸", "q12"), ("用稀盐酸能反应吗", "q12"), ("盐酸", "_fallback"), ("浓盐酸", "_fallback"),
])
def test_formula_phrasings(question, qa):
    assert match_qa(LESSONS["p04"], question).qa == qa


# ---- stage 2: notions, when no trigger phrase is close enough ----


@pytest.mark.parametrize("pid, question, qa, via", [
    ("p04", "氧是负二价吗", "q1", "notion"),  # a fact one clause of the answer states
    ("p04", "钾为什么是正一价", "_fallback", ""),  # the answer says it, no trigger asks why
    ("p04", "氧为什么是负二价", "_fallback", ""),
    ("p04", "锰为什么是正二价", "_fallback", ""),  # no branch that asks about 锰 says 正二价 where it is asked
    ("p04", "氯化锰配几", "q17", "notion"),  # a name and a kind of question: the trigger 氯化锰的系数怎么配
    ("p04", "MnCl2配多少", "q17", "notion"),
    ("p04", "KCl是什么", "_fallback", ""),
    ("p04", "为什么要用浓的", "q12", "notion"),
    ("p04", "氯气是什么颜色", "_fallback", ""),  # the name is known, the topic is not
    ("p04", "水是氧化产物吗", "_fallback", ""),  # q8 never mentions water
    ("p03", "f(-1)没听懂", "q11", "notion"),  # "lost" about one name
    ("p01", "BE没听懂", "q4", "notion"),
    ("p01", "PC没懂", "_fallback", ""),  # two branches are about PC: not guessed
    ("p01", "二面角是120度吗", "q10", "notion"),
    ("p01", "AC等于多少", "_fallback", ""),  # the only trigger with AC asks why BD ⊥ AC
    ("p01", "E", "_fallback", ""),  # a name alone is not a question
    ("p01", "BED的面积", "_fallback", ""),
    ("p02", "sin是多少", "q9", "notion"),
    ("p02", "AM是√2吗", "q5", "notion"),
    ("p02", "AM和BC谁长", "_fallback", ""),
    ("p03", "这道题多少分", "_fallback", ""),
    ("p03", "三是怎么算出来的", "_fallback", ""),
    ("p03", "第二问答案是多少", "q8", "part"),  # names the part and nothing else
    ("p01", "第一问用了什么定理", "q2", "part"),
    ("p01", "第三问怎么做", "_fallback", ""),
])
def test_notion_stage(pid, question, qa, via):
    m = match_qa(LESSONS[pid], question)
    assert (m.qa, m.via, m.hit) == (qa, via, qa != "_fallback")
    assert (m.score >= THRESHOLD) == m.hit


def test_a_trigger_hit_needs_shared_content_and_the_numeral():
    lesson = LESSONS["p04"]
    # 为什么锰配二 shares only 锰 and 为什么 with the question: q16 (得失电子) answers it, not q3
    assert match_qa(lesson, "为什么锰得5个电子").qa != "q3"
    # 氯气为什么是零价 shares 氯气 and 为什么是: the branch never says 五
    assert match_qa(lesson, "Cl2前面为什么是5").qa == "q3"
    assert score("f(2)怎么做", "f(2)怎么算") == pytest.approx(0.6)  # lone 做 / 算 are not compared
    lex = lexicon(lesson)
    pair = lambda q, t: _score(lex.read(q), lex.read(t))  # noqa: E731
    assert pair("为什么锰得5个电子", "为什么锰配二") == pytest.approx(0.3 * (0.4 + 0.6 * 2 / 7))
    assert pair("为什么锰配2", "为什么锰配二") == 1.0


def test_heldout_set():
    """Questions written before their author read the triggers. Floors, not targets:
    ``fixtures/tools/qa_heldout_report.py`` prints the measured rates."""
    held = json.loads((ROOT / "fixtures" / "qa_heldout.json").read_text(encoding="utf-8"))
    hit = wrong = answerable = total = 0
    for pid, rows in held["lessons"].items():
        assert len(rows) == 40 == len({r["q"] for r in rows})
        ids = {qa.id for qa in LESSONS[pid].qas}
        for row in rows:
            assert set(row["ok"]) <= ids
            m = match_qa(LESSONS[pid], row["q"])
            total += 1
            answerable += bool(row["ok"])
            hit += m.qa in row["ok"]
            wrong += m.hit and m.qa not in row["ok"]
    assert (total, answerable) == (160, 153)
    assert hit >= 118 and wrong <= 2, (hit, wrong)  # v0.2 was 104 and 2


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
