"""Test helpers shipped with the package so every test directory (and a person checking the
settings page by hand) can use them: the provider protocol mock (v0.4)."""

from .provider_mock import KEY, MockConfig, MockServer

__all__ = ["KEY", "MockConfig", "MockServer"]
