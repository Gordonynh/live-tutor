"""Shared setup for the ported question-pipeline tests (docs/V14-ARCH.md §9.2 WP14-1).

Puts this directory and the loop tests' directory on ``sys.path`` (pytest runs with ``--import-mode=importlib``)
so the tests can import ``question_fakes`` and the loop's scripted client, stubs the LLM configuration the
pipeline reads, and resets the process-wide registries between tests.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_HERE = Path(__file__).resolve().parent
for _dir in (_HERE, _HERE.parent / "loop"):
    if str(_dir) not in sys.path:
        sys.path.insert(0, str(_dir))


@pytest.fixture(autouse=True)
def _fresh_question_globals(monkeypatch):
    from tutor.agentic.runtime.agentic.client import set_client_factory
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.services.llm.config import LLMConfig
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    cfg = LLMConfig(binding="openai", model="test-model", api_key="test-key")
    # Pipeline unit tests must not depend on a configured model.
    monkeypatch.setattr("tutor.agentic.agents.question.pipeline.get_llm_config", lambda: cfg)
    monkeypatch.setattr("tutor.agentic.agents.question.agents.followup_agent.get_llm_config", lambda: cfg)
    reset_tool_registry()
    clear_capability_overrides()
    get_prompt_manager().clear_cache()
    yield
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()
