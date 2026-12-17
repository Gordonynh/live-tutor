"""ModelPort (MVP-ARCH §6, §9.1): the only seam between the tutor and a language model.

v0.1 ships no LLM adapter. ``ReplayModel`` returns hand-written lesson scripts for known
problems; ``FakeModel`` is the scripted test double. Everything downstream (compile, kernel,
TTS, bake) is the real pipeline, so a real adapter only has to implement ``ModelPort``.
"""

from __future__ import annotations

from typing import AsyncIterator, Literal, Protocol, runtime_checkable

from pydantic import BaseModel


class Image(BaseModel):
    """v0.4: a problem photo for the ``vision`` role. Never logged or stored; the answer cache keys on its sha256."""

    mime: Literal["image/png", "image/jpeg"]
    data_b64: str


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    images: list[Image] = []  # v0.4, user messages of role="vision" only


class ModelRequest(BaseModel):
    # v0.4 adds "vision" (read a problem image); the prep harness (docs/PREP-HARNESS.md §4.1) adds "analyze" and
    # "review", small calls served by the ``task`` provider role; v1.0 adds "memory" (the optional consolidation of
    # learner memory, docs/V10-ARCH.md §6.1, also ``task``); v0.9c adds "split" (the model pass over a paper page,
    # ``vision``) and "tag" (topic tagging, ``task``), docs/V09-ARCH.md §3.6, §4.4.
    # v1.3 adds "agent_chat" / "agent_mastery" (agent loop rounds, ``answerer``) and "agent_aux" (its side calls,
    # ``task``), docs/V13-ARCH.md §4.1; the loop calls providers directly, eval scripts use these names.
    # v1.4 adds "agent_practice" (the question pipeline) and "agent_practice_followup" (a follow-up on one question),
    # both ``answerer``, docs/V14-ARCH.md §4.1.
    # Provider role: tutor.providers.REQUEST_ROLE.
    role: Literal["model", "script", "repair", "live", "vision", "analyze", "review", "memory", "split", "tag",
                  "agent_chat", "agent_mastery", "agent_aux", "agent_practice", "agent_practice_followup"]
    system: str
    messages: list[Msg]
    max_tokens: int = 4096
    effort: Literal["low", "medium", "high"] | None = None
    timeout_s: float = 300
    prompt: str | None = None  # v0.4: "<prompt file>@<version>", part of the response cache key
    # Per-call accounting only (docs/PREP-HARNESS.md §8, meta.json ``calls``); never part of the cache key.
    step: str | None = None  # fig | scheme | dual | stanza | qa | … (default: the prompt's name)
    unit: str | None = None  # the stanza id a stanza / qa call writes or repairs
    causes: dict[str, int] | None = None  # a repair: rule ids / categories of the diagnostics sent back (prep.causes)


@runtime_checkable
class ModelPort(Protocol):
    name: str

    async def complete(self, req: ModelRequest) -> str: ...

    def stream(self, req: ModelRequest) -> AsyncIterator[str]: ...


class ModelNotConfigured(Exception):
    """No model can answer this request (v0.1: the problem has no hand-written script)."""


from .fake import FakeModel  # noqa: E402
from .replay import (  # noqa: E402
    ReplayModel, key_difference, normalize_text, problem_body, problem_key, same_problem, text_similarity,
)
from .registry import load_model  # noqa: E402

__all__ = [
    "FakeModel",
    "Image",
    "ModelNotConfigured",
    "ModelPort",
    "ModelRequest",
    "Msg",
    "ReplayModel",
    "key_difference",
    "load_model",
    "normalize_text",
    "problem_body",
    "problem_key",
    "same_problem",
    "text_similarity",
]
