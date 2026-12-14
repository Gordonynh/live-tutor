import pytest

from tutor.modelport import (
    FakeModel,
    ModelNotConfigured,
    ModelPort,
    ModelRequest,
    Msg,
    ReplayModel,
    load_model,
    problem_body,
    problem_key,
    same_problem,
    text_similarity,
)
from tutor.prep.pipeline import script_request


def test_replay_matches_by_id(replay):
    assert replay.match("anything", hint="p02") == "p02"
    assert replay.match("anything", hint="p02_prism_line_plane") == "p02"
    assert replay.match("anything", hint="nope") is None


def test_replay_matches_the_same_problem_text(replay, p01_text):
    # an OCR-like rendering: no spaces, half-width punctuation, heading and answer absent
    ocr = "如图,在四棱锥P-ABCD中,底面ABCD是边长为2的正方形,\nPA⊥底面ABCD,PA=2。\n(1)求证:BD⊥平面PAC;\n(2)求二面角B-PC-D的大小。"
    assert replay.match(ocr) == "p01"
    assert replay.match(p01_text) == "p01"  # the whole fixture file, heading and answer included
    assert replay.match(ocr.replace("P-ABCD", "Ｐ－ＡＢＣＤ").replace(",", " ， ")) == "p01"  # width forms, spacing
    assert replay.match("已知数列 {an} 满足 a1=1，an+1=2an+1，求通项公式。") is None
    assert replay.match("") is None


# FIX3 §1: a problem that resembles a fixture is not that fixture. Every one of these scored 0.87 to
# 0.99 on the old similarity test and got the fixture's lecture and the fixture's answer.
NEAR = [
    ("p01", "PA=2", "PA=3"),
    ("p01", "PA=2", "PA=Z"),  # a misread character: refused too, there is no telling it from a real change
    ("p01", "四棱锥", "四凌锥"),
    ("p01", "正方形", "菱形"),
    ("p01", "B-PC-D", "B-PD-C"),
    ("p02", "AA1=2", "AA1=3"),
    ("p02", "M 为 BC 的中点", "M 为 B1C1 的中点"),
    ("p03", "[-2,2]", "[2,2]"),  # a minus
    ("p03", "[-2,2]", "(-2,2)"),  # an open interval
    ("p03", "-3x", "+3x"),
    ("p03", "最大值和最小值", "最小值"),
    ("p04", "KMnO4", "K2MnO4"),
    ("p04", "HCl", "HBr"),
    ("p05", "基因型为 Aa 的正常女性", "基因型为 aa 的患病女性"),  # the reviewer's case: 1/3, not 1/6
    ("p05", "基因型为 Aa", "基因型为 AA"),
    ("p05", "常染色体隐性", "伴 X 染色体隐性"),
    ("p05", "隐性", "显性"),
    ("p05", "患病女儿", "患病儿子"),
    ("p06", "H2O", "H2S"),
    ("p06", "CO2", "CS2"),
    ("p06", "CH4、NH3", "CH4NH3"),  # token boundaries count
    ("p06", "107°", "170°"),
]


@pytest.mark.parametrize("fid, old, new", NEAR)
def test_a_near_duplicate_is_not_the_fixture(replay, fid, old, new):
    body = replay.problems[fid]
    assert old in body, "the fixture text changed: update this case"
    variant = body.replace(old, new)
    assert replay.match(body) == fid
    assert replay.match(variant) is None
    assert not same_problem(variant, body)
    assert text_similarity(variant, body) > 0.8  # the old test would have replayed it
    with pytest.raises(ModelNotConfigured) as e:
        replay.script_for(variant)
    assert f"样例 {fid} 很像，但不是同一道题" in str(e.value) and "未配置大模型" in str(e.value)


def test_problem_key_is_strict_where_it_matters():
    same = [("ＰＡ ⊥ 底面 ABCD，", "PA⊥底面ABCD"), ("f(x)=x³-3x+1", "f(x) = x^3 − 3x + 1"), ("CO₂ 分子", "CO2分子"),
            ("Ⅰ-1 与 Ⅰ-2", "I-1与I-2"), ("109°28′、107°", "109°28'、 107°"), ("（1）求证：", "(1)求证:")]
    for a, b in same:
        assert problem_key(a) == problem_key(b), (a, b)
    different = [("Aa", "aa"), ("Aa", "AA"), ("x³", "x3"), ("[-2,2]", "[2,2]"), ("1.5", "15"), ("1/3", "13"),
                 ("CH4、NH3", "CH4NH3"), ("PA=2", "PA=3"), ("A1", "A 1"), ("50%", "50")]
    for a, b in different:
        assert problem_key(a) != problem_key(b), (a, b)
    assert not same_problem("", "") and not same_problem("，。", "；")  # nothing to compare is not "the same"


def test_a_printed_question_label_is_not_part_of_the_problem(replay, p01_text):
    """V09: a question cut from a paper starts with its printed number and score (``7．（18分）``); it is still the
    fixture problem (sample replay, the library's ``qkey``). Numbers that are the problem itself stay."""
    body = "如图，在四棱锥 P-ABCD 中，PA=2。"
    for label in ("7．（18分）", "7.", "17、", "3. ", "第5题 ", "18.(本小题满分12分)", "  12 ．（ 12 分 ）"):
        assert problem_key(label + body) == problem_key(body), label
    for a, b in [("3.5 kg 的物体", "5 kg 的物体"), ("1、2、3 三个数", "2、3 三个数"), ("1. 5 mol", "5 mol"),
                 ("(1)求证", "求证"), ("12分", "")]:
        assert problem_key(a) != problem_key(b), (a, b)
    assert problem_key("7．（18分）（12分）" + body) != problem_key(body)  # only one label and one score
    assert replay.match("7．（18分）" + problem_body(p01_text)) == "p01"


def test_similarity_is_normalised():
    assert text_similarity("ＰＡ ⊥ 底面 ABCD，", "pa⊥底面abcd") == 1.0
    assert text_similarity("", "abc") == 0.0


async def test_replay_returns_the_fixture_script(replay, p01_script):
    assert isinstance(replay, ModelPort)
    req = script_request("如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。"
                         "(1) 求证：BD⊥平面 PAC；(2) 求二面角 B-PC-D 的大小。", "材料 D1")
    assert await replay.complete(req) == p01_script
    assert "".join([chunk async for chunk in replay.stream(req)]) == p01_script
    by_id = script_request("???", "", hint="p02")
    assert (await replay.complete(by_id)).splitlines()[2].startswith("lesson p02")


async def test_replay_unknown_problem_is_not_configured(replay):
    with pytest.raises(ModelNotConfigured):
        await replay.complete(script_request("已知数列 {an} 满足 a1=1，求通项公式。", ""))
    with pytest.raises(ModelNotConfigured):  # a known problem without a hand-written script
        await replay.complete(script_request("x", "", hint="p07"))
    with pytest.raises(ModelNotConfigured):  # no live model in v0.1
        await replay.complete(ModelRequest(role="live", system="", messages=[Msg(role="user", content="为什么")]))


async def test_fake_model_scripts_responses_and_records_calls():
    fake = FakeModel(["one", "two"])
    req = ModelRequest(role="script", system="s", messages=[Msg(role="user", content="q")])
    assert [await fake.complete(req) for _ in range(3)] == ["one", "two", "two"]
    assert len(fake.calls) == 3 and isinstance(fake, ModelPort)
    assert await FakeModel(lambda r: r.role).complete(req) == "script"
    with pytest.raises(ModelNotConfigured):
        await FakeModel([ModelNotConfigured("no")]).complete(req)


def test_load_model_reads_the_config(root, tmp_path):
    model = load_model(root)
    assert isinstance(model, ReplayModel) and model.name == "replay" and model.near == 0.8
    assert {"p01", "p02"} <= set(model.problems)
    other = tmp_path / "models.toml"
    other.write_text('[default]\nadapter = "claude-cli"\n')
    with pytest.raises(ModelNotConfigured):
        load_model(root, other)
