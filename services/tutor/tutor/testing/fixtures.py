"""pytest fixtures for the v0.4 tests. Import them into a conftest.py:

    from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401

``mock_server`` is one server per test session; ``provider_mock`` resets its config for each test.
``live_env`` holds the real keys for the optional live smoke tests and skips when there are none.
"""

from __future__ import annotations

import os

import pytest

from .provider_mock import MockServer


@pytest.fixture(scope="session")
def mock_server():
    srv = MockServer().start()
    yield srv
    srv.stop()


@pytest.fixture
def provider_mock(mock_server: MockServer) -> MockServer:
    mock_server.reset()
    return mock_server


LIVE_VARS = ("LT_LIVE_ANTHROPIC_KEY", "LT_LIVE_OPENAI_KEY")


@pytest.fixture
def live_env() -> dict[str, str]:
    """Only with ``LT_LIVE_SMOKE=1`` and at least one key (docs/V04-ARCH.md §8.4). Real, billable."""
    if os.environ.get("LT_LIVE_SMOKE") != "1":
        pytest.skip("live smoke tests run only with LT_LIVE_SMOKE=1")
    env = {k: os.environ[k] for k in (*LIVE_VARS, "LT_LIVE_ANTHROPIC_BASE_URL", "LT_LIVE_OPENAI_BASE_URL",
                                       "LT_LIVE_OPENAI_MODEL", "LT_LIVE_ANTHROPIC_MODEL") if os.environ.get(k)}
    if not any(k in env for k in LIVE_VARS):
        pytest.skip("no LT_LIVE_*_KEY set")
    return env
