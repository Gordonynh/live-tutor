"""Pick the model adapter from ``config/models.toml`` (§6). v0.1 knows only ``replay``."""

from __future__ import annotations

import tomllib
from pathlib import Path

from . import ModelNotConfigured, ModelPort
from .replay import ReplayModel


def load_model(root: Path, config: Path | None = None) -> ModelPort:
    """``root`` is the repository root; relative paths in the config resolve against it."""
    config = config or root / "config" / "models.toml"
    cfg = tomllib.loads(config.read_text(encoding="utf-8")).get("default", {}) if config.is_file() else {}
    adapter = cfg.get("adapter", "replay")
    if adapter != "replay":
        raise ModelNotConfigured(f"adapter {adapter!r} is not implemented in v0.1 (only 'replay')")
    return ReplayModel(
        scripts_dir=root / cfg.get("scripts_dir", "fixtures/scripts"),
        problems_dir=root / cfg.get("problems_dir", "fixtures/problems"),
        threshold=float(cfg.get("match_threshold", 0.8)),
    )
