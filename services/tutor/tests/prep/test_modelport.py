import pytest

from tutor.modelport import (
    FakeModel,
    ModelNotConfigured,
    ModelPort,
    ModelRequest,
    Msg,
    ReplayModel,
    load_model,
    text_similarity,
)
from tutor.prep.pipeline import script_request


def test_replay_matches_by_id(replay):
    assert replay.match("anything", hint="p02") == "p02"
    assert replay.match("anything", hint="p02_prism_line_plane") == "p02"
    assert replay.match("anything", hint="nope") is None


def test_replay_matches_by_text_similarity(replay, p01_text):
    # an OCR-like rendering: no spaces, half-width punctuation, heading and answer absent
    ocr = "如图,在四棱锥P-ABCD中,底面ABCD是边长为2的正方形,\nPA⊥底面ABCD,PA=2。\n(1)求证:BD⊥平面PAC;\n(2)求二面角B-PC-D的大小。"
    assert replay.match(ocr) == "p01"
    assert replay.match(p01_text) == "p01"  # the whole fixture file, heading and answer included
    # a few wrong characters still clear 0.8, a different problem does not
    assert replay.match(ocr.replace("四棱锥", "四凌锥").replace("PA=2", "PA=Z")) == "p01"
    assert replay.match("已知数列 {an} 满足 a1=1，an+1=2an+1，求通项公式。") is None
    assert replay.match("") is None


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
        await replay.complete(script_request("x", "", hint="p03"))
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
    assert isinstance(model, ReplayModel) and model.name == "replay" and model.threshold == 0.8
    assert {"p01", "p02"} <= set(model.problems)
    other = tmp_path / "models.toml"
    other.write_text('[default]\nadapter = "claude-cli"\n')
    with pytest.raises(ModelNotConfigured):
        load_model(root, other)
