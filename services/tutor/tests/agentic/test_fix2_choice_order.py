"""V13-FIX2 item 3: a shuffled choice card's order reaches the tutor (docs/handoff/V13-FIX2.md §3).

``mastery_quiz`` shuffles the options after the tutor wrote them. V13-EVAL (mastery-quad #5) saw the tutor ask the
learner what option A said, because it only knew its own order. Now the quiz's tool result lists the card's order and
the right option's label on the card, and ``mastery_grade``'s result carries the card's order and the option the
learner picked, by the card's labels. A scripted mastery turn (``TurnHub`` + ``FakeChatClient``, the fixtures of
``test_mastery_api.py``) checks what the model is shown."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from contracts import TurnCreate
from tutor.testing.agent_script import Call, Round

_spec = importlib.util.spec_from_file_location("_mastery_api_fixtures", Path(__file__).with_name("test_mastery_api.py"))
_api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_api)  # type: ignore[union-attr]
_seams, world, client, tutor = _api._seams, _api.world, _api.client, _api.tutor  # noqa: F811 - fixtures
API, play, cards, store_of = _api.API, _api.play, _api._cards, _api.store_of

OPTIONS = [{"label": "A", "body": "开口向上，对称轴为 $x=-1$"}, {"label": "B", "body": "开口向下，对称轴为 $x=-1$"},
           {"label": "C", "body": "开口向上，对称轴为 $x=1$"}, {"label": "D", "body": "开口向下，对称轴为 $x=1$"}]


def _tool_texts(request) -> list[str]:
    return [m.text for m in request.messages if m.role == "tool"]


def test_the_tutor_sees_the_cards_order_after_the_quiz_and_after_the_grade(world, client, tutor) -> None:
    import dataclasses

    # a model name with a large window, so the loop's context guard keeps every tool result (m-1 gets 16k)
    world.targets["answerer"] = dataclasses.replace(world.targets["answerer"], model="claude-fake")
    out = client.post(f"{API}/from-library", json={"topic_id": "math.ineq.quad"}).json()
    sid, path_id = out["session_id"], out["topic"]["path_id"]
    build = Call("mastery_build", {"path_name": "二次函数", "modules": [
        {"name": "图像", "objective": "读懂二次函数的图像",
         "knowledge_points": [{"name": "开口方向与对称轴", "type": "procedure"}]}]})
    play(tutor, sid, [Round(text="先定大纲。", calls=(build,)), Round(text="好了。")], TurnCreate(text="带我学"))
    [kp] = [kp.id for m in store_of(world).load(path_id).modules for kp in m.knowledge_points]

    quiz = Call("mastery_quiz", {"knowledge_point_id": kp, "question": "$y=x^2+2x$ 的图像？", "question_type": "choice",
                                 "options": OPTIONS, "expected_answer": "A", "explanation": "a>0，x=-b/2a。"})
    events = play(tutor, sid, [Round(text="来一道。", calls=(quiz,))], TurnCreate(text="开始学", stage="learn"))
    [card] = [c for c in cards(events) if c.get("kind") == "quiz"]
    shown = [(o["label"], o["body"]) for o in card["options"]]
    right = next(label for label, body in shown if body == OPTIONS[0]["body"])
    wrong = next(label for label, body in shown if body == OPTIONS[1]["body"])
    order = "\n".join(f"{label}. {body}" for label, body in shown)

    # the learner picks the card's "开口向下" option; the tutor grades it, then explains
    grade = Call("mastery_grade", {"question_id": card["question_id"], "answer": wrong})
    events = play(tutor, sid, [Round(calls=(grade,)), Round(text="我们看看哪里错了。")], TurnCreate(text=wrong))
    result = next(c for c in cards(events) if c.get("result"))["result"]
    assert result["outcome"] == "wrong" and result["correct_label"] == right

    first, second = tutor.answerer.calls[-2], tutor.answerer.calls[-1]
    # 1. the quiz's tool result (replayed in this turn's history) lists the card's order and the right label on it
    quiz_result = next(t for t in _tool_texts(first) if "answer card" in t)
    assert order in quiz_result and f"Your expected answer is option {right} on the card." in quiz_result
    # 2. the grade's result names the card's order and what the learner picked, by the card's labels
    graded = json.loads(next(t for t in _tool_texts(second) if '"options_on_card"' in t))
    assert order in graded["options_on_card"]
    assert graded["learner_picked"] == f"{wrong}. {OPTIONS[1]['body']}"
    assert graded["result"]["correct_label"] == right and graded["result"]["correct_body"] == OPTIONS[0]["body"]
    # nothing of the key reaches the learner's page before the grade
    assert "Your expected answer" not in json.dumps(events, ensure_ascii=False)
