"""Materials on disk: <data>/materials/<id>/{index.json, meta.json, source, pages/<n>.png}."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from contracts import AnchorIndex

from .index import Built, page_img

REPO = Path(__file__).resolve().parents[3]
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def valid_id(material_id: str) -> bool:
    return _ID.match(material_id) is not None


def data_root() -> Path:
    """LT_DATA_DIR (relative paths are taken from the repo root), default <repo>/data."""
    d = Path(os.environ.get("LT_DATA_DIR") or "data")
    return (d if d.is_absolute() else REPO / d) / "materials"


class Store:
    def __init__(self, root: Path | None = None):
        self.root = root or data_root()

    def dir(self, material_id: str) -> Path:
        if not valid_id(material_id):
            raise KeyError(material_id)
        return self.root / material_id

    def has(self, material_id: str) -> bool:
        return valid_id(material_id) and (self.root / material_id / "index.json").is_file()

    def save(self, built: Built, source: bytes) -> None:
        """Written to a temp dir and renamed, so a reader never sees a half-written material."""
        final = self.dir(built.index.material)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.root))
        try:
            (tmp / "pages").mkdir()
            for n, img in enumerate(built.images):
                img.save(tmp / page_img(n), optimize=True)
            (tmp / "source").write_bytes(source)
            (tmp / "meta.json").write_text(json.dumps({"kind": built.kind}), encoding="utf-8")
            (tmp / "index.json").write_text(built.index.model_dump_json(), encoding="utf-8")
            if final.exists():
                shutil.rmtree(final)
            tmp.rename(final)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def load(self, material_id: str) -> tuple[AnchorIndex, str]:
        """(index, kind). Raises KeyError when the material does not exist."""
        d = self.dir(material_id)
        try:
            index = AnchorIndex.model_validate_json((d / "index.json").read_text(encoding="utf-8"))
            kind = json.loads((d / "meta.json").read_text(encoding="utf-8"))["kind"]
        except FileNotFoundError:
            raise KeyError(material_id) from None
        return index, kind

    def page_path(self, material_id: str, n: int) -> Path:
        p = self.dir(material_id) / page_img(n)
        if not p.is_file():
            raise KeyError(f"{material_id} page {n}")
        return p
