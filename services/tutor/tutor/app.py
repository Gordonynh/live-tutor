"""Tutor service entry point (port 7860): REST (§5), prep jobs, the voice WebSocket.

    scripts/py uvicorn tutor.app:app --port 7860
"""

from __future__ import annotations

from functools import cache
from typing import Callable

from fastapi import FastAPI

from . import accesslog
from .api import build_router
from .guard import LocalOnly
from .learner import DB_NAME as LEARNER_DB, LearnerDB
from .learner.api import LearnerMount, build_learner_router, mount_extras
from .learner.evidence import QuestionLookup
from .learner.learners import LearnerService
from .learner.recall import LearnerRecall, who_from_sink
from .learner.retention_policy import RetentionClock
from .learner.sink import EvidenceSink
from .library.api import LibraryService, build_library_router
from .library.api_meta import build_meta_router
from .library.api_prep import build_prep_router
from .library.assist import assist_hook
from .library.imports import IngestClient
from .library.queue import PrepQueue
from .library.store import CHAT_PAPER_ID
from .library.spend import Spend
from .live.chain import brain_factory
from .prep.config import Settings, load_settings
from .prep.pictures import build_pic_router, prefs_path
from .prep.pipeline import PrepDeps
from .prep.runner import PrepRunner
from .prep.store import LessonStore
from .prep.tts import load_tts
from .prep.wiring import default_deps
from .providers import ProviderHub
from .providers.api import build_settings_router
from .sessions import SessionStore, build_session_router
from .sessions.store import REQUEST_LEARNER
from .voice import create_router
from .voice.api import build_voice_router
from .voice.clips import SessionClips


class LearnerHeader:
    """ASGI middleware (v1.0, WP10-A): the ``X-Learner`` header of an HTTP request into ``REQUEST_LEARNER`` for the
    request's handlers (at most 40 characters; resolved, and unknown ids sent to the default learner, where used)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = next((v for k, v in scope.get("headers") or () if k == b"x-learner"), None)
        token = REQUEST_LEARNER.set(raw.decode("latin-1")[:40] if raw else None)
        try:
            await self.app(scope, receive, send)
        finally:
            REQUEST_LEARNER.reset(token)


def create_app(settings: Settings | None = None, get_deps: Callable[[], PrepDeps] | None = None, *,
               ingest: IngestClient | None = None) -> FastAPI:
    """``ingest``: the client of ingest's page-level routes for the question library (tests pass a fake)."""
    settings = settings or load_settings()
    accesslog.install()  # uvicorn's request lines without query strings: search words travel there (V10-ARCH §15)
    hub = ProviderHub.from_settings(settings)  # v0.4 provider layer (docs/V04-ARCH.md §2)
    clips = SessionClips()  # v0.4: audio of live model answers, in memory
    get_deps = get_deps or cache(lambda: default_deps(settings, hub=hub))
    store = LessonStore(settings.lessons_dir)

    app = FastAPI(title="live-tutor")
    app.add_middleware(LocalOnly)  # FIX4 #3: loopback Host only; no cross-site Origin on writes / WebSockets
    app.state.settings, app.state.store, app.state.providers, app.state.clips = settings, store, hub, clips

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "tutor"}

    # chat sessions (docs/handoff/CHAT.md): data/sessions.db, opened (and the earlier lessons imported once) at startup;
    # their lessons are kept by the TTL prune
    sessions = SessionStore(settings.data_dir / "sessions.db", settings.lessons_dir)
    sessions.open()
    app.state.sessions = sessions
    # v0.9 question library (docs/V09-ARCH.md §4, WP9-B): data/library.db, data/papers/; the chat's problems go into
    # its paper 「零散题目」 (sessions.on_create); the lessons it links are kept by the TTL prune too (§4.2 清理)
    library = LibraryService(settings.data_dir, store, sessions, ingest or IngestClient(settings.ingest_url),
                             golden_dir=settings.golden_dir)
    sessions.on_create = library.chat_hook
    app.state.library = library
    # v0.9c (WP9-J, §3.6): after the first rule split, low-confidence pages go through the model pass (vision only)
    library.runner.assist = assist_hook(library.store, hub, library.review)  # V09-FIX2: + resume after a crash, tagging
    runner = PrepRunner(store, get_deps)  # v0.9b (WP9-G): the chat's prep jobs and the batch queue's share it
    app.state.runner = runner
    app.include_router(build_router(get_deps, store, keep=lambda: sessions.lesson_ids() | library.lesson_ids(),
                                    runner=runner))
    # v1.0 (docs/V10-ARCH.md §3.3, §7, §8.1; WP10-A): data/learner.db (migrated on first use), the learners and their
    # evidence; the lesson session records into the sink (a background writer; it never touches the lesson)
    learners = LearnerService(LearnerDB(settings.data_dir / LEARNER_DB), QuestionLookup(library.db, sessions,
                                                                                       CHAT_PAPER_ID), sessions)
    sink = EvidenceSink(learners, on_idle=RetentionClock(learners))
    app.state.learners, app.state.learner_sink = learners, sink
    app.include_router(build_session_router(sessions, store, learners))
    app.include_router(build_learner_router(learners, sink))  # /api/learners
    app.add_middleware(LearnerHeader)  # X-Learner → REQUEST_LEARNER: sessions made by any route record their learner
    sessions.learner_of = lambda: learners.resolve(raw) if (raw := REQUEST_LEARNER.get()) else None
    app.include_router(build_library_router(library))  # /api/library (v0.9a)
    app.include_router(build_meta_router(library))  # v0.9b (WP9-F): /topics, PATCH /questions/{id}, /questions/{id}/similar
    # v0.9b (WP9-G): the batch prep queue, /api/library/{prep,queue}*. Included after the routers above: its lifespan
    # starts once the runner has resumed the jobs of the last process (and the library is open).
    def price_of(label: str | None):
        conn_id, _, model = (label or "").partition(":")
        return hub.model_price(conn_id, model) if model else None

    prep_spend = Spend(library.db, current_price=hub.writer_price, price_of=price_of)  # v1.3: start_lesson reads its cap
    queue = PrepQueue(library, runner, prep_spend)
    queue.attach()
    library.queue = queue
    app.state.queue = queue
    app.include_router(build_prep_router(library, queue))
    # v1.0: the routers of the other packages under /api/learners (WP10-B stats, WP10-C entries), each from its factory
    # when its module is there and imports (tutor.learner.api.mount_extras); after the queue: stats prices with it
    mount_extras(app, LearnerMount(service=learners, db=learners.db, library=library, sessions=sessions, hub=hub,
                                   settings=settings, sink=sink))
    tts_name = "none" if settings.tts in ("silent", "none") else f"edge-tts:{settings.tts_voice}"
    engine: list = []  # v0.3 engine for live answers when no tts role is set; built from these settings on first use

    def answer_tts():
        if not engine:
            engine.append(load_tts(settings.tts, settings.tts_voice, settings.data_dir / "cache" / "tts"))
        return engine[0]

    # v1.0 (docs/V10-ARCH.md §5.1; WP10-D): model answers carry the <learner> block of the session's learner (read
    # from learner.db per answer; the learner comes from the sink's record of the connection's greet)
    recall = LearnerRecall(learners.db, who=who_from_sink(sink), lookup=learners.lookup)
    brains = brain_factory(store.lesson, hub, settings.lessons_dir, clips, tts=answer_tts, learner=recall)
    # WS /ws/session; its answer audio goes with it. v0.8: a page with caps.tts = "stream" gets the live answers'
    # audio streamed when the brain's engine can stream (LiveBrain.stream_tts: the tts role on an OpenAI-compatible
    # connection; edge-tts and silent stay whole-sentence)
    app.include_router(create_router(brains, tts_name=tts_name, stt=hub.stt, on_close=clips.drop, learner_sink=sink))
    # v1.3 (docs/V13-ARCH.md §4.2, §4.4; WP13-5): agent turns, /api/sessions/{sid}/turns*; spend goes to the
    # library ledger's chat / mastery scopes under the tutoring cap
    from .agentic import judging
    from .agentic.api.lessons import build_lesson_router
    from .agentic.api.turns import build_turn_router
    from .agentic.evidence import AgentEvidence
    from .agentic.learning.seams import set_assessment_sink
    from .agentic.session_store import AgentSessionStore
    from .agentic.tools.start_lesson import AgentDeps, env_factory
    from .agentic.turns import TurnHub, hub_resolver
    from .agentic.vetmarks import LeakGuard, VetMarker

    # v1.3 (WP13-6): the project's tools and guards (start_lesson / library_questions / check_question, vet marks,
    # the leak guard, deterministic grading, evidence, the <learner> and <lesson> blocks)
    agent_store, agent_spend, resolve = AgentSessionStore(sessions), Spend(library.db), hub_resolver(hub)
    agent_deps = AgentDeps(sessions=sessions, agent=agent_store, lessons=store, runner=runner, spend=prep_spend,
                           library=library, learners=learners)
    leak_guard = LeakGuard(store, learners)
    agent_evidence = AgentEvidence(learners, sessions, store, leak_guard)
    judging.install()
    set_assessment_sink(agent_evidence.assessment_sink)
    # v1.3 (WP13-7): guided learning's seams (learner scope, session store, task-role aux model charged to mastery)
    # and the turn hook (scope, path binding and lease, mode, topic brief, rule tags); /api/mastery
    from .agentic import mastery_wiring
    from .agentic.api.mastery import MasteryApi, build_mastery_router

    hub_ref: list[TurnHub] = []
    mastery = mastery_wiring.install(learners=learners, sessions=sessions, resolve=resolve, spend=agent_spend,
                                     running=lambda sid: hub_ref[0].running.get(sid) if hub_ref else None,
                                     library=library)
    turns = TurnHub(agent_store, resolve, agent_spend, guard=leak_guard, vet=VetMarker(store),
                    memory_of=agent_evidence.memory_of, memory_reader=agent_evidence.memory_reader,
                    quiz_grader=judging.CheckGrader(agent_store, aux=judging.task_model(resolve, agent_spend),
                                                    record=agent_evidence.record_check),
                    tool_env=env_factory(agent_deps), around=mastery.around)
    hub_ref.append(turns)
    app.state.turns = turns
    app.include_router(build_mastery_router(MasteryApi(learners, sessions, mastery,
                                                       learner_of_request=REQUEST_LEARNER.get)))
    app.include_router(build_turn_router(turns))
    app.include_router(build_lesson_router(agent_deps))  # /api/sessions/{sid}/lessons, …/offers/{mid}/dismiss
    app.include_router(build_settings_router(hub))  # /api/settings/* (v0.4)
    app.include_router(build_voice_router(hub, clips))  # /api/settings/voice*, /api/sessions/{sid}/audio (v0.4)
    # v0.8 (WP8-G): /api/settings/pictures (the switch, default off) and /api/lessons/{id}/pics/{name}
    app.include_router(build_pic_router(prefs_path(settings.providers_file), hub, store.folder))
    return app


app = create_app()
