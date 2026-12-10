"""Shared for every tutor test: no test may reach a real model service, whatever the shell exports.

Connections from the environment (ANTHROPIC_API_KEY, OPENAI_API_KEY, LT_LLM_*) and role overrides
(LT_ROLE_*) are removed for the duration of each test; the live smoke tests read their own LT_LIVE_*
variables and are not affected.
"""

from __future__ import annotations

import os

import pytest

_PROVIDER_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL",
                 "LT_PROVIDERS_FILE")


@pytest.fixture(autouse=True)
def _no_provider_env(monkeypatch):
    for name in list(os.environ):
        if name in _PROVIDER_ENV or name.startswith(("LT_LLM_", "LT_ROLE_")):
            monkeypatch.delenv(name, raising=False)
