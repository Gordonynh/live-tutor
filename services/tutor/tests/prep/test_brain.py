"""The qa matcher (tutor.live.brain). Branches, scores and rules of ``fixtures/qa_vectors.json`` are
shared with the TypeScript mirror (apps/web/src/qaMatch.test.ts); ``fixtures/qa_heldout.json`` is
the question set nobody tuned on."""

import json
import subprocess
import sys

import pytest
from contracts import Lesson

from tutor.live import THRESHOLD, QaBrain, brain_factory, match_qa, normalize, score
from tutor.live.brain import NO_CONTENT, _score, _similar, lexicon, read, zh_number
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


# ---- v0.3: people and genotypes of a pedigree lesson, molecules and hybridisations of a mol3d lesson ----


def test_pedigree_people_and_genotypes_are_names():
    lex = lexicon(LESSONS["p05"])
    for text in ("Ⅱ-2", "II-2", "II2", "II 2", "二代二号", "第二代2号", "二代的二号"):
        assert lex.read(text + "的基因型").names == {"II2"}, text
    assert lex.read("三号是谁").names == {"II3"}  # the only person numbered 3
    assert lex.read("一号是谁").names == set() and lex.read("二号是谁").names == set()  # I-1, II-1, III-1: not guessed
    assert lex.read("Ⅲ-2是谁").names == {"?III2"} and not lex.entities.has("?III2") and lex.entities.has("III1")
    assert lex.read("Ⅰ-1为什么是Aa").names == {"I1", "g:Aa"}
    # the case of a genotype is kept; the spoken form is the same name
    assert [lex.read(t).names for t in ("AA", "Aa", "aa", "aA")] == [{"g:AA"}, {"g:Aa"}, {"g:aa"}, {"g:Aa"}]
    assert lex.read("大 A 小 a").names == {"g:Aa"} == lex.read("大A小a").names and lex.read("小 a 小 a").names == {"g:aa"}
    assert lex.read("两个小 a 分别来自父母").names == {"g:a"} and lex.read("大A是什么").names == {"g:A"}
    assert lex.read("XAXa和XaY").names == {"g:XAXa", "g:XaY"} == lex.read("X 大 A X 小 a 和 X 小 a Y").names
    assert lex.read("2/3是怎么来的").nums == {"三", "二"} == lex.read("三分之二是怎么来的").nums
    assert lex.read("2/3是怎么来的").grams == lex.read("三分之二是怎么来的").grams
    # none of this is read in a lesson without a chart
    assert read("II-2是Aa").names == {"I", "A"} and lexicon(LESSONS["p01"]).read("二代二号").names == set()
    assert lexicon(LESSONS["p02"]).read("正弦值是√6/3吗").grams == read("正弦值是√6/3吗").grams


def test_mol3d_molecules_and_hybridisations_are_names():
    lex = lexicon(LESSONS["p06"])
    assert lex.read("NH3").names == {"NH3"} == lex.read("氨气").names == lex.read("氨分子").names
    assert lex.read("二氧化碳分子").names == {"CO2"} and lex.read("水分子和甲烷").names == {"H2O", "CH4"}
    assert lex.read("碳原子").names == {"C"} and lex.read("氧化").names == set()
    assert lex.read("二氧化硫").names == {"?SO2"} == lex.read("SO2").names and not lex.entities.has("?SO2")
    assert lex.read("氨水").names != {"NH3"}  # the solution is not the molecule
    for text, name in (("sp3", "h:sp3"), ("sp³", "h:sp3"), ("SP3", "h:sp3"), ("s p 三", "h:sp3"), ("sp2", "h:sp2"), ("s p 二", "h:sp2"),
                       ("sp", "h:sp"), ("s p ", "h:sp"), ("sp3d2", "h:sp3d2")):
        assert lex.read(text + "杂化").names == {name}, text
    assert lex.entities.has("V") and lex.entities.has("h:sp2")
    assert lexicon(LESSONS["p04"]).read("sp3杂化").names == read("sp3杂化").names  # only in a mol3d lesson


@pytest.mark.parametrize("pid, question, qa", [
    # docs/V03-ARCH.md §7: these used to go to a wrong branch
    ("p05", "Ⅱ-1为什么是aa", "q4"),  # was q3 (the parents): every person read as the point I, every genotype as A
    ("p05", "I-1的基因型", "q3"), ("p05", "为什么是Aa", "q3"),  # were q4 (Ⅱ-1 is aa)
    ("p06", "二氧化硫为什么是V形", "_fallback"),  # was q9 (water)
    ("p06", "二氧化硫是什么形状", "_fallback"),  # was q20
    ("p06", "二氧化碳为什么是气体", "_fallback"),  # was q14 (why it is linear)
    # the same person / genotype / molecule written another way
    ("p05", "II-2是Aa的概率为什么是三分之二", "q5"), ("p05", "二代二号是Aa的概率为什么是2/3", "q5"),
    ("p05", "Ⅰ-2为什么是大A小a", "q3"), ("p05", "二代1号为什么是小a小a", "q4"), ("p05", "Ⅲ-2是谁", "_fallback"),
    ("p06", "NH3为什么是三角锥形", "q8"), ("p06", "氨为什么是三角锥形", "q8"), ("p06", "二氧化碳为什么是s p杂化", "q15"),
    ("p06", "为什么都是sp³杂化", "q5"), ("p06", "SO2是什么杂化", "_fallback"),
])
def test_v03_phrasings(pid, question, qa):
    assert match_qa(LESSONS[pid], question).qa == qa


def test_kinship_words_of_a_pedigree_lesson():
    """FIX3 §3: after a person a role is looked up on the chart; said alone it is a role of the phrase."""
    lex = lexicon(LESSONS["p05"])
    assert lex.read("Ⅱ-2 的父母是什么基因型").names == {"I1", "I2"} == lex.read("二代二号的爸爸妈妈").names
    assert lex.read("Ⅱ-2的父亲").names == {"I1"} and lex.read("II-2的妈妈").names == {"I2"}
    assert lex.read("Ⅱ-2 的妻子").names == {"II3"} == lex.read("二代二号的老婆").names and lex.read("Ⅱ-3的丈夫").names == {"II2"}
    assert lex.read("Ⅰ-1的孩子").names == {"II1", "II2"} and lex.read("Ⅰ-2 的女儿").names == {"II1"} and lex.read("Ⅰ-1的儿子").names == {"II2"}
    # nobody on the chart: a name no branch knows, also at the end of a chain
    for text, name in (("Ⅰ-1 的父母", "?I1.父母"), ("Ⅱ-2 的妻子的父母", "?II3.父母"), ("Ⅱ-1 的孩子", "?II1.孩子"),
                       ("Ⅲ-2的父母", "?III2.父母"), ("Ⅱ-1的丈夫", "?II1.丈夫")):
        got = lex.read(text + "是什么基因型")
        assert got.names == {name} and not lex.entities.has(name) and not got.roles, text
    # said alone: p05 has two couples, so 父母 / 妻子 stay words, in one wording, and are noted as roles
    both = lex.read("爸爸妈妈为什么都是杂合的")
    assert both.roles == {"父母"} and not both.names and both.grams == lex.read("父母为什么都是杂合的").grams
    assert lex.read("孩子是AA的概率").roles == {"孩子"} == lex.read("小孩是AA的概率").roles
    assert lex.read("妻子的基因型").roles == {"妻子"} and lex.read("生一个患病女儿的概率").roles == {"女儿"}
    assert not lex.read("患病男孩子的概率").roles and not lex.read("祖父母").roles  # 男孩子, 祖父母 are other words
    assert lex.read("Ⅱ-2是Aa").people == {"II2"} and not lex.read("孩子是Aa").people
    # one couple on the chart: the role said alone is that person
    one = Lesson.model_validate(LESSONS["p05"].model_dump())
    one.id = "p05-one-couple"  # the lexicon is kept per lesson id
    fig = one.figs["G"]
    fig.unions = fig.unions[:1]
    fig.inds = [i for i in fig.inds if i.id in ("I1", "I2", "II1", "II2")]
    solo = lexicon(one)
    assert solo.read("父母为什么都是Aa").names == {"I1", "I2", "g:Aa"} and not solo.read("父母为什么都是Aa").roles
    assert solo.read("母亲的基因型").names == {"I2"} and solo.read("妻子").names == {"I2"} and solo.read("丈夫").names == {"I1"}
    assert solo.read("孩子的基因型").roles == {"孩子"}  # a child's role alone is never read as someone
    # none of this in a lesson without a chart
    assert not lexicon(LESSONS["p01"]).read("父母和孩子").roles and not read("Ⅱ-2 的父母").roles


@pytest.mark.parametrize("pid, question, qa", [
    # FIX3 §2: a lone character (比) is not shared content
    ("p06", "水的沸点为什么比氨气高", "_fallback"), ("p06", "水为什么比氨气稳定", "_fallback"),
    ("p06", "氨气的沸点为什么比甲烷高", "_fallback"), ("p06", "二氧化碳的密度为什么比甲烷大", "_fallback"),
    ("p06", "水的键角为什么比氨气小", "q12"), ("p06", "氨气的键角为什么比甲烷小", "q12"),  # the real ones still answer
    ("p01", "BE和DE为什么不平行", "_fallback"), ("p01", "BE和DE为什么相等", "q3"), ("p01", "DE和BE为啥一样长", "q3"),
    ("p02", "角A1MA为什么是所求的角", "q3"),
    # FIX3 §3: roles and people
    ("p05", "孩子是 AA 的概率是多少", "_fallback"),  # was q5, which says Ⅱ-2 is AA with 1/3
    ("p05", "Ⅰ-1 的父母是什么基因型", "_fallback"), ("p05", "一代一号的父母是什么基因型", "_fallback"),  # were q3
    ("p05", "Ⅱ-2 的父母是什么基因型", "q3"),  # was q5
    ("p05", "Ⅱ-2 的妻子的父母是什么基因型", "_fallback"), ("p05", "Ⅱ-1 的孩子患病的概率", "_fallback"),
    ("p05", "Ⅱ-1 是携带者吗", "_fallback"),  # was q3: its answer mentions Ⅱ-1, its triggers never ask about her
    ("p05", "爸爸妈妈为什么都是Aa", "q3"), ("p05", "Ⅱ-2的妻子是什么基因型", "q16"),
    # FIX3 §4: the lesson's own questions asked by individual id / per molecule
    ("p05", "Ⅲ-1 患病的概率", "q9"), ("p05", "Ⅲ-1 为什么是 1/6", "q9"), ("p05", "Ⅲ-1 是男孩的概率", "q10"),
    ("p05", "Ⅰ-1 为什么不是 AA", "q3"), ("p05", "为什么Ⅱ-2不可能是aa", "q5"), ("p05", "三代一号是携带者的概率", "q13"),
    ("p06", "水是什么杂化", "q5"), ("p06", "氨气的杂化类型", "q5"), ("p06", "NH3 是 sp2 杂化吗", "q5"),
    ("p06", "CO2 是 sp2 杂化吗", "q15"), ("p06", "氨气的价层电子对数是多少", "q5"),
])
def test_fix3_phrasings(pid, question, qa):
    assert match_qa(LESSONS[pid], question).qa == qa


def test_a_lone_shared_character_is_not_shared_content():
    """FIX3 §2, stage 1: both phrases have a two-character topic and share only 比."""
    lex = lexicon(LESSONS["p06"])
    q, t = lex.read("水的沸点为什么比氨气高"), lex.read("水的键角为什么比氨气小")
    assert q.names == t.names and q.topics & t.topics == {"比"}
    assert _score(q, t) == pytest.approx(NO_CONTENT * _similar(q, t, False)) and _score(q, t) < THRESHOLD <= _similar(q, t, False)
    same = lex.read("为什么水的键角比氨气小")
    assert _score(same, t) >= THRESHOLD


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


V02_LESSONS = ("p01", "p02", "p03", "p04")


def test_heldout_set():
    """Questions written before their author read the triggers. Floors, not targets:
    ``fixtures/tools/qa_heldout_report.py`` prints the measured rates.

    The floors are counted on the four v0.2 lessons. The p05 / p06 sets mostly repeat trigger
    phrases (docs/handoff/V03-DESIGN.md §6: their branches were written by the author of the
    questions), so a floor on them would say nothing; for them only the shape of the set and
    "no question is sent to a wrong branch" are held."""
    held = json.loads((ROOT / "fixtures" / "qa_heldout.json").read_text(encoding="utf-8"))
    hit = wrong = answerable = total = 0
    for pid, rows in held["lessons"].items():
        assert len(rows) == 40 == len({r["q"] for r in rows})
        ids = {qa.id for qa in LESSONS[pid].qas}
        for row in rows:
            assert set(row["ok"]) <= ids
            m = match_qa(LESSONS[pid], row["q"])
            if pid not in V02_LESSONS:
                assert not (m.hit and m.qa not in row["ok"]), (pid, row["q"], m.qa)
                continue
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
