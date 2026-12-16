"""Default wiring of the pipeline from settings (used by the app and by ``tutor-prep``).

v0.4 (docs/V04-ARCH.md §4.1): the model is ``ReplayFirst(ReplayModel, ProviderModel(hub))``: the
hand-written fixtures replay as in v0.3, anything else goes to the ``lesson_writer`` role when it
has a model (and fails with ``model_not_configured`` when it does not, as in v0.3). The TTS is the
``tts`` role when it is set, else ``LT_TTS`` (edge-tts / silent); it is looked up for every
sentence, so a voice chosen on the settings page applies to the next lesson without a restart.
"""

from __future__ import annotations

from contracts import TtsPort, TtsResult

from ..modelport import ReplayModel, load_model
from ..modelport.provider import ProviderModel, ReplayFirst
from ..providers import ProviderHub
from .config import Settings, exemplar_mode
from .materials import MaterialSource
from .pipeline import PrepDeps
from .toolchain import load_toolchain
from .tts import CachedTts, load_tts


class RoleTts:
    """The ``tts`` role of the hub when it has a model, else ``fallback`` (v0.3's engine). Voiced
    results of the role are cached on disk like edge-tts ones (key: engine name + text)."""

    def __init__(self, hub: ProviderHub, fallback: TtsPort, cache_dir=None) -> None:
        self.hub, self.fallback, self.cache_dir = hub, fallback, cache_dir

    def _engine(self) -> TtsPort:
        tts = self.hub.tts() if self.hub is not None else None
        if tts is None:
            return self.fallback
        return CachedTts(tts, self.cache_dir) if self.cache_dir else tts

    @property
    def name(self) -> str:
        return self._engine().name

    @property
    def align_name(self) -> str | None:
        aligner = self.hub.aligner() if self.hub is not None and self.hub.tts() is not None else None
        return getattr(aligner, "name", None)

    async def synthesize(self, say: str) -> TtsResult:
        return await self._engine().synthesize(say)

    def reset(self) -> None:
        reset = getattr(self.fallback, "reset", None)
        if callable(reset):
            reset()


def default_deps(settings: Settings, tts: str | None = None, hub: ProviderHub | None = None) -> PrepDeps:
    """``tts``: force an engine ("edge" / "silent", the CLI's ``--tts``); then the hub's tts role is
    not used. ``hub``: the app's ProviderHub; None builds one from ``settings`` (``tutor-prep``)."""
    hub = hub if hub is not None else ProviderHub.from_settings(settings)
    replay = load_model(settings.root)
    cache = settings.data_dir / "cache"
    provider = ProviderModel(hub, cache_dir=cache / "model")
    model = ReplayFirst(replay, provider) if isinstance(replay, ReplayModel) else replay
    v03 = load_tts(tts or settings.tts, settings.tts_voice, cache / "tts")
    from .harness.cache import StepCache
    from .pictures import image_port, load_prefs, prefs_path

    prefs_file = prefs_path(settings.providers_file)
    toolchain = load_toolchain()
    if hasattr(toolchain, "pic_gen"):  # v0.8: the settings switch (default off) decides whether `pic gen` lines stay
        toolchain.pic_gen = lambda: load_prefs(prefs_file).on  # type: ignore[attr-defined]

    def pictures() -> tuple[bool, object | None]:
        prefs = load_prefs(prefs_file)
        return prefs.on, (image_port(hub, prefs) if prefs.on else None)

    return PrepDeps(
        model=model,
        toolchain=toolchain,
        pictures=pictures,
        tts=v03 if tts else RoleTts(hub, v03, cache / "tts"),
        materials=MaterialSource(settings.ingest_url, settings.golden_dir),
        lessons_dir=settings.lessons_dir,
        package_meta=True,
        examples_dir=settings.root / "fixtures" / "scripts",
        engine=settings.prep_engine,
        step_cache=StepCache(cache / "prep", settings.lesson_ttl_days),
        exemplars=library_exemplars(settings),
    )


def library_exemplars(settings: Settings) -> object | None:
    """docs/V12-ARCH.md §9.3: the question library's exemplar index (``LibraryExemplars``) as ``PrepDeps.exemplars``
    while ``LT_PREP_EXEMPLARS`` is not ``off`` and ``library.db`` exists (never created here); else None. Imported
    here, not at module level: prep does not import the library package."""
    if exemplar_mode() == "off":
        return None
    from ..library.db import DB_NAME
    from ..library.exemplars import LibraryExemplars

    db = settings.data_dir / DB_NAME
    return LibraryExemplars(db, settings.lessons_dir) if db.is_file() else None
