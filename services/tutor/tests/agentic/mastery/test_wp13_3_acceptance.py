"""WP13-3 acceptance checks that upstream's tests do not cover (docs/V13-ARCH.md §9.2 WP13-3).

* compare-and-swap: of two writers holding the same snapshot, exactly one commits;
* mastery rows are isolated by learner_id;
* ``mastery_prepare_lesson`` is in no tool table;
* the session mode is read when a tool is called, not when the turn's tools were mounted;
* the grading seams WP13-6 fills (value judge, quiz verifier, assessment sink) are honoured, and who graded an
  attempt travels with it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading

import pytest

from mastery_fakes import install_session_store
from tutor.agentic.learning import grading, seams
from tutor.agentic.learning.models import LearningProgress
from tutor.agentic.learning.storage import (
    LearningConflictError,
    LearningStore,
    LearningStoreError,
    PathOwnedElsewhereError,
)
from tutor.learner.db import insert_learner


def _second_learner(db) -> str:
    LearningStore(db)  # migrate and make the default learner first
    conn = sqlite3.connect(db)
    try:
        with conn:
            return insert_learner(conn, "第二个学生")
    finally:
        conn.close()


# ── compare-and-swap ──────────────────────────────────────────────────────────────────────────────────────────────


def test_two_writers_of_one_snapshot_have_exactly_one_winner(_fresh_learning_globals):
    db = _fresh_learning_globals
    LearningStore(db).save(LearningProgress(book_id="path"))
    snapshots = [LearningStore(db).load("path") for _ in range(2)]
    snapshots[0].mastery_levels = {"kp": 0.5}
    snapshots[1].mastery_levels = {"kp": 0.9}
    barrier = threading.Barrier(2)

    def write(progress):
        barrier.wait()
        try:
            LearningStore(db).save(progress)
            return "ok"
        except LearningConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(write, snapshots))

    assert outcomes == ["conflict", "ok"]
    final = LearningStore(db).load("path")
    assert final.version == 2
    assert final.mastery_levels in ({"kp": 0.5}, {"kp": 0.9})


def test_a_stale_snapshot_never_overwrites_a_newer_revision(_fresh_learning_globals):
    store = LearningStore(_fresh_learning_globals)
    store.save(LearningProgress(book_id="path"))
    stale = store.load("path")
    fresh = store.load("path")
    fresh.mastery_levels = {"kp": 1.0}
    store.save(fresh)
    stale.mastery_levels = {"kp": 0.0}
    with pytest.raises(LearningConflictError):
        store.save(stale)
    assert store.load("path").mastery_levels == {"kp": 1.0}


# ── learner isolation ─────────────────────────────────────────────────────────────────────────────────────────────


def test_mastery_rows_are_isolated_by_learner(_fresh_learning_globals):
    db = _fresh_learning_globals
    other = _second_learner(db)
    mine = LearningStore(db)
    theirs = LearningStore(db, learner_id=other)
    assert mine.learner_id != theirs.learner_id

    mine.save(LearningProgress(book_id="path", name="函数"))
    mine.bind_session("path", "session-1")

    assert theirs.load("path") is None
    assert theirs.exists("path") is False
    assert theirs.list_all() == []
    assert theirs.list_session_ids("path") == []
    assert theirs.path_id_for_session("session-1") == ""
    # A path id belongs to one learner: the other cannot take it over or write into it.
    with pytest.raises(PathOwnedElsewhereError):
        theirs.save(LearningProgress(book_id="path"))
    with pytest.raises(PathOwnedElsewhereError):
        with theirs.transaction("path", create=True):
            pass
    with pytest.raises(LearningStoreError):
        theirs.bind_session("their-path", "session-1")
    theirs.delete("path")
    assert mine.load("path") is not None


def test_scope_selects_the_learner_for_argument_free_stores(_fresh_learning_globals):
    db = _fresh_learning_globals
    other = _second_learner(db)
    LearningStore().save(LearningProgress(book_id="mine"))
    with seams.learner_scope(db, other):
        assert LearningStore().learner_id == other
        assert LearningStore().list_all() == []
        LearningStore().save(LearningProgress(book_id="theirs"))
    assert LearningStore().list_all() == ["mine"]


def test_an_unknown_learner_is_refused(_fresh_learning_globals):
    with pytest.raises(ValueError):
        LearningStore(_fresh_learning_globals, learner_id="nobody")


# ── tool table ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_prepare_lesson_is_in_no_tool_table():
    from tutor.agentic.capabilities.mastery import tools
    from tutor.agentic.capabilities.mastery.capability import MasteryPathCapability
    from tutor.agentic.capabilities.mastery.loop import MasteryLoopCapability
    from tutor.agentic.runtime.registry.tool_registry import get_tool_registry
    from tutor.agentic.tools.builtin_specs import BUILTIN_TOOL_SPECS

    assert "mastery_prepare_lesson" not in tools.MASTERY_TOOL_NAMES
    assert not hasattr(tools, "MasteryPrepareLessonTool")
    assert all(tool().name != "mastery_prepare_lesson" for tool in tools.MASTERY_TOOL_TYPES)
    assert "mastery_prepare_lesson" not in {spec.name for spec in BUILTIN_TOOL_SPECS}
    assert "mastery_prepare_lesson" not in get_tool_registry().list_tools()
    assert "mastery_prepare_lesson" not in MasteryPathCapability.manifest.tools_used
    assert "mastery_prepare_lesson" not in MasteryLoopCapability().owned_tools
    assert set(tools.MASTERY_TOOL_NAMES) == {tool().name for tool in tools.MASTERY_TOOL_TYPES}


# ── mode is checked when the tool runs ────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_mode_is_read_at_call_time_not_at_mount_time():
    from tutor.agentic.capabilities.mastery.loop import MasteryLoopCapability
    from tutor.agentic.capabilities.mastery.tools import MasteryBuildTool, MasteryQuizTool, MasteryStatusTool
    from tutor.agentic.core.context import UnifiedContext

    context = UnifiedContext(
        user_message="开始吧",
        session_id="session-1",
        metadata={"mastery_mode": True, "mastery_path_id": "path", "mastery_session_mode": "outline"},
    )
    capability = MasteryLoopCapability()
    build_kwargs = capability.augment_kwargs(
        "mastery_build",
        {"modules": [{"name": "单调性", "knowledge_points": [{"name": "定义", "type": "memory"}]}]},
        context,
    )
    built = await MasteryBuildTool().execute(**build_kwargs)
    assert built.success, built.content

    quiz_args = {"knowledge_point_id": "x", "question": "1+1=?", "expected_answer": "2"}
    refused = await MasteryQuizTool().execute(**capability.augment_kwargs("mastery_quiz", quiz_args, context))
    assert refused.success is False
    assert "outline" in refused.content

    # The mode changes inside the turn (the learner pressed 学习, or mastery_mode ran): the same mounted tool is
    # now admitted, because the bind reads the mode from the context on every call.
    context.metadata["mastery_session_mode"] = "study"
    rebuilt = await MasteryBuildTool().execute(**capability.augment_kwargs("mastery_build", {}, context))
    assert rebuilt.success is False
    status_result = await MasteryStatusTool().execute(**capability.augment_kwargs("mastery_status", {}, context))
    status = json.loads(status_result.content)
    quiz_args["knowledge_point_id"] = status["next"]["knowledge_point_id"]
    admitted = await MasteryQuizTool().execute(**capability.augment_kwargs("mastery_quiz", quiz_args, context))
    assert admitted.success, admitted.content


# ── grading seams (WP13-6) ────────────────────────────────────────────────────────────────────────────────────────


async def _posed(path_id: str, **quiz):
    from tutor.agentic.tools.mastery_tool import MasteryBuildTool, MasteryQuizTool, MasteryStatusTool

    await MasteryBuildTool().execute(
        _mastery_path_id=path_id,
        mode="replace",
        modules=[{"name": "模块一", "knowledge_points": [{"name": "求值", "type": "memory"}]}],
    )
    status = json.loads((await MasteryStatusTool().execute(_mastery_path_id=path_id)).content)
    return await MasteryQuizTool().execute(
        _mastery_path_id=path_id, knowledge_point_id=status["next"]["knowledge_point_id"], **quiz
    )


@pytest.mark.asyncio
async def test_value_judge_grades_value_answers_and_the_receipt_says_kernel():
    from tutor.agentic.tools.mastery_tool import MasteryGradeTool

    sessions = install_session_store()
    session = await sessions.create_session(title="导学")
    seen = []

    def judge(question, answer):
        seen.append((question.expected_answer, answer))
        return grading.ValueVerdict(result="right" if answer.strip() == "0.5" else "wrong")

    grading.set_value_judge(judge)
    await _posed("p", question="$\\sin 30^\\circ$ 等于多少？", expected_answer="\\frac{1}{2}", question_type="short")
    graded = json.loads(
        (
            await MasteryGradeTool().execute(
                _mastery_path_id="p", _session_id=session["id"], _turn_id="t1", answer="0.5"
            )
        ).content
    )
    assert graded["is_correct"] is True
    assert seen == [("\\frac{1}{2}", "0.5")]
    (record,) = sessions.records
    assert record.grader == "kernel"
    assert record.result == "correct"


@pytest.mark.asyncio
async def test_an_unclear_value_verdict_is_ungraded_not_wrong():
    from tutor.agentic.tools.mastery_tool import MasteryGradeTool

    sessions = install_session_store()
    session = await sessions.create_session(title="导学")
    grading.set_value_judge(lambda _q, _a: grading.ValueVerdict(result="unclear"))
    await _posed("p", question="化简 $x^2-1$", expected_answer="(x-1)(x+1)", question_type="short")
    graded = json.loads(
        (
            await MasteryGradeTool().execute(
                _mastery_path_id="p", _session_id=session["id"], _turn_id="t1", answer="看不清"
            )
        ).content
    )
    assert graded["is_correct"] is None  # ungraded is not wrong
    assert graded["mastered"] is False
    (record,) = sessions.records
    assert record.result == "ungraded"
    assert record.grader == "kernel"


@pytest.mark.asyncio
async def test_exact_and_choice_matches_are_graded_by_rule():
    from tutor.agentic.tools.mastery_tool import MasteryGradeTool

    sessions = install_session_store()
    session = await sessions.create_session(title="导学")
    await _posed("p", question="2+2=?", expected_answer="4", question_type="short")
    await MasteryGradeTool().execute(_mastery_path_id="p", _session_id=session["id"], _turn_id="t1", answer="4")
    (record,) = sessions.records
    assert record.grader == "rule" and record.result == "correct"


@pytest.mark.asyncio
async def test_quiz_verifier_rejects_a_bad_answer_key_and_marks_a_checked_one():
    calls = []

    def verifier(question):
        calls.append(question.verify)
        return "bad" if "=3" in question.verify else "ok"

    grading.set_quiz_verifier(verifier)
    rejected = await _posed("p", question="1+1=?", expected_answer="3", question_type="short", verify="1+1=3")
    assert rejected.success is False
    accepted = await _posed("q", question="1+1=?", expected_answer="2", question_type="short", verify="1+1=2")
    assert accepted.success, accepted.content
    assert accepted.metadata["mastery_question"]["answer_checked"] is True
    assert calls == ["1+1=3", "1+1=2"]


@pytest.mark.asyncio
async def test_without_a_verifier_nothing_claims_the_key_was_checked():
    posed = await _posed("p", question="1+1=?", expected_answer="2", question_type="short", verify="1+1=2")
    assert posed.success, posed.content
    assert posed.metadata["mastery_question"]["answer_checked"] is False
