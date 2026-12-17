"""Where guided learning meets the rest of live-tutor (docs/V13-ARCH.md §3.2, §4.3, §4.5, §6.3).

Upstream DeepTutor reached its host through module-level services (a workspace path service, a SQLite session
store, an LLM factory, a question notebook). Here each of those is one replaceable hook, installed by the code that
owns the real thing; the guided-learning engine never imports the host directly:

- **learner scope** — which ``learner.db`` file and which learner a ``LearningStore()`` without arguments means.
  The turn runtime (WP13-5) and the mastery routes (WP13-7) wrap their work in :func:`learner_scope`. Without a
  scope the configured default file and its default learner are used (:func:`configure_learner_db`).
- **session store** — the few session-store calls the engine makes (session summaries for navigation, session
  preferences for the path binding, recovering choice options from an old turn). Installed by WP13-5
  (``agentic/session_store.py``) with :func:`set_session_store`; missing means "no session data".
- **auxiliary model call** — open-answer assessment and path naming, under the ``task`` role (request name
  ``agent_aux``, §4.1). Installed with :func:`set_aux_completion`; missing means those calls are unavailable and
  the engine says so instead of grading.
- **assessment sink** — every graded mastery attempt, for our learner evidence (§4.3: ``check`` with
  ``origin=mastery``; only deterministically judged attempts count). Installed by WP13-6 with
  :func:`set_assessment_sink`; missing means nothing is recorded outside the path.
- the **value-answer judge** (§6.3) is a hook of :mod:`tutor.agentic.learning.grading`.

Hooks are process-wide (set once at start-up); the learner scope is a context variable, so concurrent turns of
different learners do not see each other's scope. Nothing here logs question or answer text.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class LearnerScope:
    """One learner in one ``learner.db``. ``learner_id`` ``None``: that file's default learner."""

    db_path: Path
    learner_id: str | None = None


_scope: ContextVar[LearnerScope | None] = ContextVar("tutor_agentic_learner_scope", default=None)
_default_db_path: Path | None = None


def configure_learner_db(path: Path | str | None) -> None:
    """The ``learner.db`` used when no :func:`learner_scope` is active (the app's ``data/learner.db``)."""
    global _default_db_path
    _default_db_path = Path(path) if path is not None else None


@contextmanager
def learner_scope(db_path: Path | str, learner_id: str | None = None) -> Iterator[LearnerScope]:
    """Make ``LearningStore()`` mean this learner in this file for the duration of the block."""
    scope = LearnerScope(Path(db_path), learner_id)
    token = _scope.set(scope)
    try:
        yield scope
    finally:
        _scope.reset(token)


def current_scope() -> LearnerScope:
    """The active scope, else the configured default file. Raises when neither exists."""
    scope = _scope.get()
    if scope is not None:
        return scope
    if _default_db_path is not None:
        return LearnerScope(_default_db_path, None)
    raise LookupError("guided learning has no learner.db: use learner_scope() or configure_learner_db()")


def has_scope() -> bool:
    return _scope.get() is not None or _default_db_path is not None


# ---- session store -------------------------------------------------------------------------------------------


class SessionStoreSeam(Protocol):
    """The session-store methods guided learning calls (a subset of upstream's ``SessionStoreProtocol``)."""

    async def get_session_summaries(self, session_ids: list[str]) -> list[dict[str, Any]]: ...

    async def update_session_preferences(self, session_id: str, preferences: dict[str, Any]) -> Any: ...

    async def get_turn_events(self, turn_id: str) -> list[dict[str, Any]]: ...


_session_store: Callable[[], SessionStoreSeam | None] | None = None


def set_session_store(getter: Callable[[], SessionStoreSeam | None] | None) -> None:
    global _session_store
    _session_store = getter


def get_session_store() -> SessionStoreSeam | None:
    """The installed session store, or ``None`` (callers treat that as "no session data")."""
    return _session_store() if _session_store is not None else None


# ---- auxiliary model call ------------------------------------------------------------------------------------


class AuxUnavailable(RuntimeError):
    """No auxiliary model is installed, or the call failed."""


AuxCompletion = Callable[..., Awaitable[str]]
_aux: AuxCompletion | None = None


def set_aux_completion(fn: AuxCompletion | None) -> None:
    """``await fn(messages, max_tokens=..., purpose=...) -> str``; ``purpose`` is ``assessment`` or ``naming``."""
    global _aux
    _aux = fn


def has_aux_completion() -> bool:
    return _aux is not None


async def complete_aux(messages: list[dict[str, Any]], *, max_tokens: int, purpose: str) -> str:
    if _aux is None:
        raise AuxUnavailable("no auxiliary model is configured")
    return await _aux(messages, max_tokens=max_tokens, purpose=purpose)


# ---- assessment sink -----------------------------------------------------------------------------------------

AssessmentSink = Callable[[Any, dict[str, Any]], Awaitable[Any]]
_sink: AssessmentSink | None = None


def set_assessment_sink(fn: AssessmentSink | None) -> None:
    """``await fn(record, item)`` for every graded attempt: ``record`` is an
    :class:`~tutor.agentic.learning.assessment.AssessmentRecord`, ``item`` its flat projection (with ``result``).
    May return an :class:`~tutor.agentic.learning.assessment.AssessmentOutcome`."""
    global _sink
    _sink = fn


def get_assessment_sink() -> AssessmentSink | None:
    return _sink


__all__ = [
    "AssessmentSink",
    "AuxCompletion",
    "AuxUnavailable",
    "LearnerScope",
    "SessionStoreSeam",
    "complete_aux",
    "configure_learner_db",
    "current_scope",
    "get_assessment_sink",
    "get_session_store",
    "has_aux_completion",
    "has_scope",
    "learner_scope",
    "set_assessment_sink",
    "set_aux_completion",
    "set_session_store",
]
