"""Shared setup for the ported agent-loop tests (docs/V13-ARCH.md §9.2 WP13-2).

Puts this directory on ``sys.path`` so the tests can import ``agentic_loop_fakes`` (pytest runs with
``--import-mode=importlib``), and resets the process-wide registries the loop reads between tests.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


@pytest.fixture(autouse=True)
def _fresh_loop_globals():
    from tutor.agentic.runtime.agentic.client import set_client_factory
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    reset_tool_registry()
    clear_capability_overrides()
    get_prompt_manager().clear_cache()
    yield
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()
