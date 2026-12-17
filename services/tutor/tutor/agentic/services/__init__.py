# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/__init__.py, DeepTutor 1.6.15. Only the services the loop needs are ported;
# lazy exports of the rest removed.
"""Service layer of the agent loop: ``prompt`` (prompt packs), ``session`` (history and context),
``llm`` and ``config`` (shims over live-tutor's providers and settings)."""
