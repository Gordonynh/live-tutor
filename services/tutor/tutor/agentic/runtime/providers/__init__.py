# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/runtime/providers/__init__.py, DeepTutor 1.6.15. Only the text helpers are ported;
# external tool providers (MCP, CLI apps, allowlists, scoped views) are not.
"""External tool-provider helpers. live-tutor has no external providers; only :mod:`text` remains,
because the deferred-tool manifest sanitises through it."""
