# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/reasoning_params.py, DeepTutor 1.6.15. Replaces the reasoning-parameter module with a
# shim over live-tutor's adapter: only the retry level the question pipeline imports (docs/V14-ARCH.md §2.2, §4.1).
"""The reasoning level a starved step is retried with.

Upstream maps a reasoning effort onto each vendor's request fields here. In live-tutor the turn's adapter
(``runtime.agentic.client``) maps ``reasoning_effort`` onto the provider's thinking level, so this module only keeps
the constant: a plan or repair round that spent its whole budget thinking is asked once more at ``"low"``.
"""

from __future__ import annotations

RETRY_REASONING_EFFORT = "low"

__all__ = ["RETRY_REASONING_EFFORT"]
