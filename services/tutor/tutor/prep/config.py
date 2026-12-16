"""Runtime settings: repository root, data directory, ingest URL, TTS choice.

Environment variables win over ``config/dev.env`` (plain ``KEY=VALUE`` lines), which wins over
the built-in defaults.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def repo_root() -> Path:
    if os.environ.get("LT_ROOT"):
        return Path(os.environ["LT_ROOT"]).resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "pnpm-workspace.yaml").is_file():
            return parent
    return Path.cwd()


def _dev_env(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    path = root / "config" / "dev.env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                out[key.strip()] = value.strip()
    return out


@dataclass(frozen=True)
class Settings:
    root: Path
    data_dir: Path
    ingest_url: str
    tts: str  # "edge" | "silent"
    tts_voice: str
    lesson_ttl_days: float = 7.0  # uploaded lessons (generated ids) unused this long are deleted; 0 = keep
    # docs/PREP-HARNESS.md §9: which writer prepares a streamed lesson (LT_PREP_ENGINE): "legacy" (one streamed
    # script request), "harness" (one request per stanza), "harness+fallback" (harness; a crash before the first
    # model-written stanza is pushed reruns the legacy writer)
    prep_engine: str = "harness+fallback"  # default since 2026-12-12 (eval-2026-12-12-2: complete, ≤ legacy cost)

    @property
    def lessons_dir(self) -> Path:
        return self.data_dir / "lessons"

    @property
    def providers_file(self) -> Path:
        """v0.4 provider settings (connections, keys, role choices): mode 600, under the gitignored
        data dir. ``LT_PROVIDERS_FILE`` overrides it (docs/V04-ARCH.md §2.3)."""
        override = os.environ.get("LT_PROVIDERS_FILE")
        return Path(override).resolve() if override else self.data_dir / "settings" / "providers.json"

    @property
    def golden_dir(self) -> Path:
        return self.root / "fixtures" / "golden"


PREP_ENGINES = ("legacy", "harness", "harness+fallback")


def prep_engine(value: str | None) -> str:
    """``LT_PREP_ENGINE`` normalised; unset or unknown is the default, harness+fallback."""
    v = (value or "").strip().lower()
    return v if v in PREP_ENGINES else "harness+fallback"


EXEMPLAR_ENV = "LT_PREP_EXEMPLARS"
EXEMPLAR_MODES = ("off", "stanza", "all")


def exemplar_mode(value: str | None = None) -> str:
    """``LT_PREP_EXEMPLARS`` normalised (docs/V12-ARCH.md §0 decisions 2, 8, §13): ``off`` (default until the experiment
    decides, §14), ``stanza`` (an exemplar lesson in the stanza / qa shared prefix) or ``all`` (also the fig and outline
    blocks). ``value`` None reads the environment now (the prep reads it per lesson, like ``LT_PREP_REVIEW``); unset or
    unknown is ``off``."""
    v = (os.environ.get(EXEMPLAR_ENV) if value is None else value) or ""
    v = v.strip().lower()
    return v if v in EXEMPLAR_MODES else "off"


def load_settings(**overrides) -> Settings:
    root = repo_root()
    env = {**_dev_env(root), **os.environ}
    values = dict(
        root=root,
        data_dir=(root / env.get("LT_DATA_DIR", "data")).resolve(),
        ingest_url=env.get("LT_INGEST_URL", "http://127.0.0.1:7862").rstrip("/"),
        tts=env.get("LT_TTS", "edge"),
        tts_voice=env.get("LT_TTS_VOICE", "zh-CN-XiaoxiaoNeural"),
        lesson_ttl_days=float(env.get("LT_LESSON_TTL_DAYS", "7")),
        prep_engine=prep_engine(env.get("LT_PREP_ENGINE")),
    )
    values.update(overrides)
    return Settings(**values)
