"""Materials on disk: <data>/materials/<id>/{index.json, meta.json, source, pages/<n>.png}.

Papers of a library import (V09-ARCH §3.1): <data>/papers/<pid>/ with ``in/<k>`` (source files, written and deleted
by the tutor), ``pages/<n>.webp`` (page images, names painted white once the page's layout ran), ``pages/<n>.json``
(raster sidecar: source file and page, size, text-layer lines), ``layout/<n>.json`` (``PageLayout``) and
``split.json`` (``SplitPlan``). Directories under papers/ are mode 700.
"""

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


def data_dir() -> Path:
    """LT_DATA_DIR (relative paths are taken from the repo root), default <repo>/data."""
    d = Path(os.environ.get("LT_DATA_DIR") or "data")
    return d if d.is_absolute() else REPO / d


def data_root() -> Path:
    return data_dir() / "materials"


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

    def save_png(self, index: AnchorIndex, png: bytes, meta: dict) -> None:
        """A one-page material whose page image is exactly ``png`` (a question material: its id is derived from
        these bytes, so they are written as they are, not re-encoded). ``meta`` must carry ``kind``."""
        final = self.dir(index.material)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.root))
        try:
            (tmp / "pages").mkdir()
            (tmp / page_img(0)).write_bytes(png)
            (tmp / "source").write_bytes(png)
            (tmp / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            (tmp / "index.json").write_text(index.model_dump_json(), encoding="utf-8")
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


def _mkdir(p: Path) -> Path:
    """mkdir -p with mode 700 on every directory created (and on ``p`` itself)."""
    if not p.is_dir():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.mkdir(mode=0o700, exist_ok=True)
    if p.stat().st_mode & 0o777 != 0o700:
        os.chmod(p, 0o700)
    return p


def write_atomic(path: Path, data: bytes) -> None:
    """Write to a temp file next to ``path`` and rename it into place (mode 600)."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class PaperStore:
    """data/papers/<pid>/…; ids are checked with ``valid_id`` (KeyError otherwise)."""

    def __init__(self, root: Path | None = None):
        self.root = root or data_dir() / "papers"

    def dir(self, pid: str, create: bool = False) -> Path:
        if not valid_id(pid):
            raise KeyError(pid)
        d = self.root / pid
        if create:
            _mkdir(self.root)
            _mkdir(d)
        return d

    def sub(self, pid: str, name: str) -> Path:
        return _mkdir(self.dir(pid, create=True) / name)

    def source(self, pid: str, k: str) -> Path:
        if not valid_id(k):
            raise KeyError(k)
        p = self.dir(pid) / "in" / k
        if not p.is_file():
            raise KeyError(f"{pid} in/{k}")
        return p

    def page_image(self, pid: str, n: int) -> Path:
        return self.dir(pid) / "pages" / f"{n}.webp"

    def page_meta(self, pid: str, n: int) -> Path:
        return self.dir(pid) / "pages" / f"{n}.json"

    def layout(self, pid: str, n: int) -> Path:
        return self.dir(pid) / "layout" / f"{n}.json"

    def split(self, pid: str) -> Path:
        return self.dir(pid) / "split.json"
