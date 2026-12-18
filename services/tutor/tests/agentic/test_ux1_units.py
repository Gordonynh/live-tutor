"""V13-UX1 (docs/handoff/V13-UX1.md): the pure parts of the answering tools (``tutor/agentic/answering.py``), the
contract fields and the v4 prompt pack."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from contracts import AgentAsk, AskReply, TurnCreate
from tutor.agentic import answering as A


@pytest.mark.parametrize("text", ["不会", "我不会", "不会，先讲给我听", "不知道。", "我还不懂", "讲一下", "没学过这个",
                                  "不确定", "教教我吧"])
def test_teach_words(text: str) -> None:
    assert A.teach_words(text)


@pytest.mark.parametrize("text", ["", "二分之根号二", "为什么这里不会是 90 度？我觉得应该是直角才对", "B",
                                  "我觉得是 AC，因为垂足是 A，这个不会错吧，你看看对不对呢"])
def test_not_teach_words(text: str) -> None:
    assert not A.teach_words(text)


def test_intent_of() -> None:
    assert A.intent_of("hint", "不会") == "hint"  # the flag wins
    assert A.intent_of(None, "我不会") == "teach"
    assert A.intent_of(None, "二分之根号二") is None
    assert A.intent_of("bogus", "B") is None
    assert A.intent_of(None, "", [{"mark": None, "text": "x"}, {"mark": "unsure", "text": "不确定"}]) == "teach"
    assert A.intent_of(None, "", [{"mark": None, "text": "x"}]) is None


def test_form_items_message_and_seed() -> None:
    card = {"questions": [{"id": "a", "prompt": "定义？"}, {"id": "b", "prompt": "范围？"}, {"id": "c", "prompt": "例子？"}]}
    items = A.form_items(card, [{"question_id": "a", "text": "", "mark": "dont_know"},
                                {"question_id": "b", "text": " 0 到 90 度 "}])
    assert [i["text"] for i in items] == ["不会", "0 到 90 度", "不会"]  # c was left empty: counts as 不会
    assert [i["mark"] for i in items] == ["dont_know", None, "dont_know"]
    assert A.form_message(items) == "我的回答：\n1. 不会\n2. 0 到 90 度\n3. 不会"
    assert A.form_message(items[1:2]) == "我的回答：0 到 90 度"
    assert A.stored_answers(items)[1] == {"question_id": "b", "text": "0 到 90 度"}
    assert "- 定义？\n  -> 不会 [dont_know]" in A.form_seed(items)
    unsure = A.form_items(card, [{"question_id": "a", "text": "不确定", "mark": "unsure"}])
    assert unsure[0]["text"] == "不确定" and unsure[0]["mark"] == "unsure"


QUOTED = "好，先回忆一下：\n\n> 用你自己的话回答：\n> 1. 什么是射影？\n> 2. 角怎么找？\n> 3. 垂直时是多少度？"


def test_split_questions_quoted_numbered_list() -> None:
    para = QUOTED.split("\n\n")[1]
    rest, qs = A.split_questions(para)
    assert qs == ["什么是射影？", "角怎么找？", "垂直时是多少度？"]
    assert rest == "> 用你自己的话回答："
    assert A.lead_of(rest) == "用你自己的话回答"


@pytest.mark.parametrize("para, n", [
    ("1. 直线 $l$ 与平面 $\\alpha$ 所成的角是什么？\n2. 范围是多少？（用区间写）", 2),
    ("（1）什么是二面角？\n（2）平面角怎么作？", 2),
    ("① 定义是什么?\n② 举个例子?", 2),
    ("- 射影是什么？\n- 怎么找垂足？", 2),
    ("1. 什么是射影\n   （写一句话）？\n2. 怎么找？", 2),  # an item continues on the next line
])
def test_split_questions_forms(para: str, n: int) -> None:
    assert len(A.split_questions(para)[1]) == n


@pytest.mark.parametrize("para", [
    "1. 先找垂足。\n2. 连接斜足和垂足。\n3. 这个角就是所求的角。",  # steps, not questions
    "1. 为什么要作垂线？因为要找射影。\n2. 射影找到了吗？",  # one item is answered in place
    "什么是射影？",  # one line, no list
    "1. 只有一问？",
])
def test_split_questions_leaves_other_text(para: str) -> None:
    assert A.split_questions(para) == (para, [])


def test_last_question() -> None:
    assert A.last_question("试着说说：直线与平面所成的角的范围是多少？") is not None
    assert A.last_question("> 你能说出射影的定义吗？") == "你能说出射影的定义吗？"
    for check_in in ("明白了吗？", "有什么问题吗？", "准备好了吗？", "你觉得呢？"):
        assert A.last_question(check_in) is None
    assert A.last_question("这就是线面角。") is None
    assert A.last_question("第一行？\n第二行？") is None


def test_prose_form_card_reads_as_an_ask_card() -> None:
    card = A.prose_form(["定义？", "范围？"], "用你自己的话回答")
    model = AgentAsk.model_validate(card)
    assert model.form is True and model.intro == "用你自己的话回答" and [q.id for q in model.questions] == ["q1", "q2"]
    assert card["call_id"].startswith("prose-")
    assert len(A.prose_form([f"问{i}？" for i in range(6)])["questions"]) == 4


def test_next_action_from_the_snapshot() -> None:
    snap = "[Current-turn mastery_status snapshot]\n" + json.dumps(
        {"status": "active", "next": {"action": "probe", "knowledge_point_id": "k"}, "map": {"next": "x"}})
    assert A.next_action(snap) == "probe"
    assert A.next_action(None) is None and A.next_action("{}") is None


def test_teach_gate() -> None:
    gate = A.TeachGate(teach=True)
    quiz = json.dumps({"question": "?", "options": []})
    assert gate.check("mastery_quiz", quiz, 10) == A.TEACH_FIRST_REMARK
    assert gate.check("ask_user", {"questions": [{"prompt": "?"}]}, 10) == A.TEACH_FIRST_REMARK
    assert gate.check("mastery_status", {}, 0) is None  # reading state is never held back
    assert gate.check("mastery_skip_question", {}, 0) is None
    assert gate.check("mastery_quiz", quiz, A.TEACH_MIN_CHARS) is None
    two = {"questions": [{"prompt": "a"}, {"prompt": "b"}]}
    assert gate.check("ask_user", two, 500) == A.ONE_AT_A_TIME_REMARK
    assert gate.check("mastery_quiz", two, 500) == A.ONE_AT_A_TIME_REMARK
    assert gate.refused == {"mastery_quiz": 2, "ask_user": 2}

    probe = A.TeachGate(probe=True)
    assert probe.check("mastery_quiz", quiz, 0) is None  # one probe question is allowed
    assert probe.check("ask_user", two, 0) == A.ONE_AT_A_TIME_REMARK
    assert A.TeachGate().check("ask_user", two, 0) is None  # an ordinary turn


def test_contract_fields() -> None:
    body = TurnCreate.model_validate({"text": "不会，先讲给我听", "intent": "teach"})
    assert body.intent == "teach"
    form = TurnCreate.model_validate({"form": {"call_id": "c", "answers": [{"question_id": "q1", "text": "不会",
                                                                           "mark": "dont_know"}]}})
    assert form.form is not None and form.form.answers[0].mark == "dont_know"
    with pytest.raises(ValidationError):
        TurnCreate.model_validate({"intent": "skip"})
    with pytest.raises(ValidationError):
        TurnCreate.model_validate({"form": {"answers": []}, "quiz": {"question_id": "x", "answer": "B"}})
    # old bodies and cards keep their bytes
    assert TurnCreate.model_validate({"text": "hi"}).model_dump(mode="json") == {"text": "hi"}
    ask = {"kind": "ask", "call_id": "c", "questions": [{"id": "q", "prompt": "?"}]}
    assert "form" not in AgentAsk.model_validate(ask).model_dump(mode="json")
    assert "mark" not in AskReply.model_validate({"answers": [{"question_id": "q", "text": "x"}]}).model_dump(
        mode="json")["answers"][0]


def test_v4_prompt_pack() -> None:
    from pathlib import Path

    from tutor.agentic.services.prompt.manager import get_prompt_manager

    pm = get_prompt_manager()
    assert pm.resolve("mastery_loop").name == "mastery_loop.v5.yaml"  # V13-UX2 (v4 plus the check rule)
    loop = pm.load_prompts("capabilities.mastery", "mastery_loop", "zh")
    assert set(loop["intents"]) == {"form", "teach", "hint", "example", "next"}
    assert all(v.startswith("[导学 · ") for v in loop["intents"].values())
    assert "前置知识或直觉" in loop["playbook"] and "不能引入新的知识点" in loop["playbook"]
    assert "作答单" in loop["loop"]["system"]
    root = Path(pm.resolve("mastery_loop")).parent
    v3 = (root / "mastery_loop.v3.yaml").read_text(encoding="utf-8")
    assert "intents:" not in v3 and "ask_user` 在这里只用于真正的澄清" in v3  # v3 stays as it was
