# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/_shared/__init__.py, DeepTutor 1.6.15. Copied unchanged apart from the import prefix.
"""Helpers shared by capability pipelines (chat, solve, quiz, ...).

Cross-pipeline policy that doesn't belong on the generic ``core.agentic``
engine (which stays capability-agnostic) and doesn't belong on a single
pipeline either. Each module here documents the contract its consumers
must hold to.
"""
