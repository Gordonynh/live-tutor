"""ModelPort (MVP-ARCH §6, §9.1): the only seam between the tutor and a language model.

v0.1 ships no LLM adapter. ``ReplayModel`` returns hand-written lesson scripts for known
problems; ``FakeModel`` is the scripted test double. Everything downstream (compile, kernel,
TTS, bake) is the real pipeline, so a real adapter only has to implement ``ModelPort``.
"""

from __future__ import annotations

from typing import AsyncIterator, Literal, Protocol, runtime_checkable

from pydantic import BaseModel


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ModelRequest(BaseModel):
    role: Literal["model", "script", "repair", "live"]
    system: str
    messages: list[Msg]  # v0.1: text only
    max_tokens: int = 4096
    effort: Literal["low", "medium", "high"] | None = None
    timeout_s: float = 300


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
