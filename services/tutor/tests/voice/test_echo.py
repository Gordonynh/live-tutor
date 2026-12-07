import pytest

from tutor.voice import ECHO_THRESHOLD, echo_similarity, is_echo, normalize

SAY = "由对称性，DE 垂直于 PC，所以角 BED 就是这个二面角的平面角。"
PREV = "第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。"


def test_normalize():
    assert normalize(" ＰＡ＝2，底面 ABCD。") == "pa2底面abcd"


@pytest.mark.parametrize("heard", [
    "所以角bed就是这个二面角",  # a stretch of the sentence, as ASR would write it
    "由对称性DE垂直与PC所以角BD就是这个二面角的平面角",  # with recognition errors
    "垂直于 PC，",
])
def test_echo_scores_high(heard):
    assert echo_similarity(heard, SAY) >= ECHO_THRESHOLD
    assert is_echo(heard, [PREV, SAY])


@pytest.mark.parametrize("heard", [
    "为什么角BED是平面角",  # shares words with the sentence, not a stretch of it
    "为什么DE垂直于PC",  # quotes the sentence, but asks
    "等一下没听懂",
    "能不能用向量法",
])
def test_questions_are_not_echo(heard):
    assert not is_echo(heard, [PREV, SAY])


def test_echo_across_the_sentence_boundary():
    heard = "垂足记为E再连接DE由对称性DE垂直于PC"
    assert echo_similarity(heard, SAY) < ECHO_THRESHOLD
    assert is_echo(heard, [PREV, SAY])


def test_nothing_playing_is_never_echo():
    assert not is_echo("所以角BED就是这个二面角", [])
    assert echo_similarity("", SAY) == 0.0
