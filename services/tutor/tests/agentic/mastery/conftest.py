"""Shared setup for the ported guided-learning tests (docs/V13-ARCH.md §9.2 WP13-3).

Every test gets its own ``learner.db`` (``LearningStore()`` without arguments resolves to it through
``learning.seams``), and the process-wide seams (session store, auxiliary model, assessment sink, value judge,
quiz verifier) and loop registries are reset between tests.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


@pytest.fixture(autouse=True)
def _fresh_learning_globals(tmp_path_factory):
    from tutor.agentic.learning import grading, seams
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    db = tmp_path_factory.mktemp("learner") / "learner.db"
    seams.configure_learner_db(db)
    seams.set_session_store(None)
    seams.set_aux_completion(None)
    seams.set_assessment_sink(None)
    grading.set_value_judge(None)
    grading.set_quiz_verifier(None)
    reset_tool_registry()
    get_prompt_manager().clear_cache()
    yield db
    seams.configure_learner_db(None)
    seams.set_session_store(None)
    seams.set_aux_completion(None)
    seams.set_assessment_sink(None)
    grading.set_value_judge(None)
    grading.set_quiz_verifier(None)
    reset_tool_registry()
