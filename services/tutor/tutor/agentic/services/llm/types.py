# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/llm/types.py, DeepTutor 1.6.15. Only the finish-reason helpers are kept; response models removed.
"""Shared LLM response data models."""

from dataclasses import dataclass, field

#: Terminal reasons that mean "the provider stopped because output hit a cap",
#: i.e. the response is incomplete rather than finished. One table: the agent
#: loop, the research pipeline and the streaming callers all read this.
TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


def finish_was_truncated(reason: str | None) -> bool:
    """Return whether a provider ended generation because output hit a cap."""
    return str(reason or "").strip().lower() in TRUNCATED_FINISH_REASONS


@dataclass
class StreamOutcome:
    """How a streamed call ended, for callers that only see text chunks.

    :func:`stream` (upstream's text-only streaming call) yields strings, so a caller
    parsing the result could not tell a complete response from one the provider
    cut off at ``max_tokens`` — which is how a reasoning model's truncated JSON
    surfaced as an undiagnosable parse error (#1545, #1547). Pass one of these
    in and the stream fills it once the provider reports the finish.
    """

    finish_reason: str = ""
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def truncated(self) -> bool:
        """Whether the provider stopped at an output cap."""
        return finish_was_truncated(self.finish_reason)


__all__ = ["TRUNCATED_FINISH_REASONS", "StreamOutcome", "finish_was_truncated"]
