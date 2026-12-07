"""Tutor service entry point (port 7860): REST (§5), prep jobs, the voice WebSocket.

    scripts/py uvicorn tutor.app:app --port 7860
"""

from __future__ import annotations

from functools import cache
from typing import Callable

from fastapi import FastAPI

from .api import build_router
from .live import brain_factory
from .prep.config import Settings, load_settings
from .prep.pipeline import PrepDeps
from .prep.store import LessonStore
from .prep.wiring import default_deps
from .voice import create_router


def create_app(settings: Settings | None = None, get_deps: Callable[[], PrepDeps] | None = None) -> FastAPI:
    settings = settings or load_settings()
    get_deps = get_deps or cache(lambda: default_deps(settings))
    store = LessonStore(settings.lessons_dir)

    app = FastAPI(title="live-tutor")
    app.state.settings, app.state.store = settings, store

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "tutor"}

    app.include_router(build_router(get_deps, store))
    tts_name = "none" if settings.tts in ("silent", "none") else f"edge-tts:{settings.tts_voice}"
    app.include_router(create_router(brain_factory(store.lesson), tts_name=tts_name))  # WS /ws/session
    return app


app = create_app()
