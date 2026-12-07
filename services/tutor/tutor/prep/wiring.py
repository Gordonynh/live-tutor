"""Default wiring of the pipeline from settings (used by the app and by ``tutor-prep``)."""

from __future__ import annotations

from ..modelport import load_model
from .config import Settings
from .materials import MaterialSource
from .pipeline import PrepDeps
from .toolchain import load_toolchain
from .tts import load_tts


def default_deps(settings: Settings, tts: str | None = None) -> PrepDeps:
    return PrepDeps(
        model=load_model(settings.root),
        toolchain=load_toolchain(),
        tts=load_tts(tts or settings.tts, settings.tts_voice, settings.data_dir / "cache" / "tts"),
        materials=MaterialSource(settings.ingest_url, settings.golden_dir),
        lessons_dir=settings.lessons_dir,
    )
