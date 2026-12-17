# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/session/__init__.py, DeepTutor 1.6.15. Store backends and the turn runtime
# manager removed: live-tutor implements SessionStoreProtocol over sessions.db (agentic/session_store.py).
"""Session protocol, model-history replay and context building used by the agent loop."""

from .protocol import SessionStoreProtocol

__all__ = ["SessionStoreProtocol"]
