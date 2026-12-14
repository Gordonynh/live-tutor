"""WP9-B fixtures: a fake ingest (the page-level routes of docs/V09-ARCH.md §9.4 behind an httpx MockTransport,
answering contract-valid ``RasterResult`` / ``PageLayout`` / ``SplitPlan`` / ``CropResult``) and the library pieces
wired on a temporary data directory. Nothing here reaches the network or a model.

A fake source file is a PDF or PNG signature followed by JSON: ``{"pages": [page, …]}`` for a PDF, one ``page`` for a
photo. A page is ``{"title": str?, "questions": [{"label", "text", "answer"?, "figure"?}], "bad": bool?,
"badraster": bool?, "conf": float?}``: ``badraster`` fails that page when rasterising, ``bad`` when reading it.
The fake keeps what it needs on disk under ``data/papers/<pid>/`` like the real ingest, so a second fake (a
"restarted" ingest) carries on from the first one's files.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import httpx
import pytest
from contracts import AnchorChar
from contracts.library import (CropResult, ProbeQuestion, ProbeResult, LayoutLine, PageLayout, PageSplitInfo, RasterPage, RasterResult,
                               SplitAnswer, SplitPlan, SplitQuestion, SplitRegion, SplitRequest)

from tutor.library.db import LibraryDB
from tutor.library.events import LibraryEvents
from tutor.library.imports import ImportRunner, IngestClient
from tutor.library.store import LibraryStore
from tutor.prep.config import load_settings, repo_root

ROOT = repo_root()
GOLDEN = ROOT / "fixtures" / "golden"


class Killed(BaseException):
    """Raised inside the fake ingest to stop the runner like a dying process (nothing gets to clean up)."""


def pdf(*pages: dict) -> bytes:
    return b"%PDF-1.7\n" + json.dumps({"pages": list(pages)}, ensure_ascii=False).encode()


def photo(page: dict, salt: str = "") -> bytes:
    return b"\x89PNG\r\n\x1a\n" + json.dumps({**page, "salt": salt}, ensure_ascii=False).encode()


def _line(n: int, k: int, text: str, y: float, kind: str) -> LayoutLine:
    w = 0.8 / max(len(text), 1)
    chars = [AnchorChar(c=c, q=(0.1 + i * w, y, 0.1 + (i + 1) * w, y, 0.1 + (i + 1) * w, y + 0.02, 0.1 + i * w,
                                y + 0.02), conf=0.99) for i, c in enumerate(text)]
    x1 = 0.1 + len(text) * w
    return LayoutLine(id=f"p{n}.L{k}", text=text, quad=(0.1, y, x1, y, x1, y + 0.02, 0.1, y + 0.02), chars=chars,
                      conf=0.99, column=None, kind=kind)


class FakeIngest:
    def __init__(self, data_dir: Path) -> None:
        self.papers = Path(data_dir) / "papers"
        self.calls: Counter = Counter()
        self.kill: set[tuple[str, int | str]] = set()  # ("layout", n) / ("crop", label) / ("raster", k)
        self.fig_hashes: dict[str, str] = {}  # question text -> the dHash the crop reports for its figure

    def _spec(self, pid: str, n: int) -> dict:
        return json.loads((self.papers / pid / "pages" / f"{n}.json").read_text(encoding="utf-8"))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/probe" and request.method == "POST":
            return self.probe(request.content)
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if m := re.fullmatch(r"/papers/(pp[0-9a-f]{12})/files/(\d+)/pages", path):
            return self.raster(m.group(1), int(m.group(2)), body.get("start", 0))
        if m := re.fullmatch(r"/papers/(pp[0-9a-f]{12})/pages/(\d+)/layout", path):
            return self.layout(m.group(1), int(m.group(2)))
        if m := re.fullmatch(r"/papers/(pp[0-9a-f]{12})/split", path):
            return self.split(m.group(1), SplitRequest.model_validate(body))
        if m := re.fullmatch(r"/papers/(pp[0-9a-f]{12})/crop", path):
            return self.crop(m.group(1), SplitQuestion.model_validate(body))
        if m := re.fullmatch(r"/materials/([A-Za-z0-9_-]+)", path):
            self.calls["material"] += 1
            return httpx.Response(404, json={"detail": "no such material"})
        return httpx.Response(404, json={"detail": "not found"})

    def raster(self, pid: str, k: int, start: int) -> httpx.Response:
        self.calls[("raster", pid, k)] += 1
        if ("raster", k) in self.kill:
            raise Killed
        src = self.papers / pid / "in" / str(k)
        if not src.is_file():
            return httpx.Response(404, json={"detail": {"reason": "source_missing", "message": "x"}})
        raw = src.read_bytes()
        payload = json.loads(raw[raw.index(b"\n") + 1:] if raw.startswith(b"%PDF") else raw[8:])
        specs = payload["pages"] if raw.startswith(b"%PDF") else [payload]
        out = []
        folder = self.papers / pid / "pages"
        folder.mkdir(parents=True, exist_ok=True)
        for i, spec in enumerate(specs):
            n = start + i
            if spec.get("badraster"):
                out.append(RasterPage(n=n, file_page=i, w=0, h=0, text_layer=False, reason="render_failed"))
                continue
            (folder / f"{n}.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
            (folder / f"{n}.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            out.append(RasterPage(n=n, file_page=i, w=1240, h=1754, text_layer=raw.startswith(b"%PDF")))
        return httpx.Response(200, content=RasterResult(pages=out).model_dump_json())

    def layout(self, pid: str, n: int) -> httpx.Response:
        self.calls[("layout", pid, n)] += 1
        if ("layout", n) in self.kill:
            raise Killed
        spec = self._spec(pid, n)
        if spec.get("bad"):
            return httpx.Response(500, json={"detail": {"reason": "ocr_failed", "message": "unreadable"}})
        lines, k = [], 0
        if spec.get("title"):
            k += 1
            lines.append(_line(n, k, spec["title"], 0.05, "title"))
        for q in spec.get("questions", []):
            k += 1
            lines.append(_line(n, k, q["text"], 0.1 + 0.05 * k, "qstart"))
        layout = PageLayout(page=n, w=1240, h=1754, source="pdf_text", skew=0.0, columns=[(0.05, 0.05, 0.95, 0.95)],
                            lines=lines, figures=[], redacted=0, confidence=1.0)
        return httpx.Response(200, content=layout.model_dump_json())

    def split(self, pid: str, req: SplitRequest) -> httpx.Response:
        self.calls[("split", pid)] += 1
        questions, pages = [], []
        for n in req.pages:
            spec = self._spec(pid, n)
            pages.append(PageSplitInfo(n=n, confidence=spec.get("conf", 0.95)))
            k = 1 if spec.get("title") else 0
            for q in spec.get("questions", []):
                k += 1
                answer = SplitAnswer(text=q["answer"], source="key_section", lines=[]) if q.get("answer") else None
                questions.append(SplitQuestion(
                    key=f"q{len(questions) + 1}", label=q["label"], qtype=q.get("qtype", "answer"), text=q["text"],
                    regions=[SplitRegion(page=n, rect=(0.05, 0.1, 0.95, 0.3), lines=[f"p{n}.L{k}"])],
                    figures=[f"p{n}.fig1"] if q.get("figure") else [], answer=answer, confidence=0.95))
        plan = SplitPlan(paper_id=pid, rev=req.rev, author="rule", pages=pages, sections=[], questions=questions)
        return httpx.Response(200, content=plan.model_dump_json())

    def crop(self, pid: str, q: SplitQuestion) -> httpx.Response:
        self.calls[("crop", pid, q.label)] += 1
        if ("crop", q.label) in self.kill:
            raise Killed
        if "裁不了" in q.text:
            return httpx.Response(500, json={"detail": {"reason": "crop_failed", "message": "x"}})
        mid = "m" + hashlib.sha256(q.text.encode()).hexdigest()[:12]
        fig = self.fig_hashes.get(q.text) if q.figures else None
        return httpx.Response(200, content=CropResult(material_id=mid, text=q.text, fig_hash=fig).model_dump_json())

    def probe(self, raw: bytes) -> httpx.Response:
        """A photo (the fake photo format) split without a paper: nothing goes to disk."""
        self.calls["probe"] += 1
        start = raw.find(b"\x89PNG\r\n\x1a\n")
        if start < 0:
            return httpx.Response(422, json={"detail": {"reason": "unreadable", "message": "x"}})
        spec = json.loads(raw[start + 8:raw.index(b"\r\n--", start)])
        qs = [ProbeQuestion(label=q["label"], text=q["text"], confidence=0.95,
                            material_id="m" + hashlib.sha256(q["text"].encode()).hexdigest()[:12])
              for q in spec.get("questions", [])]
        return httpx.Response(200, content=ProbeResult(questions=qs, pages=1, confidence=spec.get("conf", 0.95))
                              .model_dump_json())

    def count(self, kind: str, pid: str | None = None) -> int:
        return sum(v for key, v in self.calls.items() if key[0] == kind and (pid is None or key[1] == pid))

    def client(self) -> IngestClient:
        return IngestClient("http://ingest.test", client=httpx.AsyncClient(transport=httpx.MockTransport(self)))


class Parts:
    """The library pieces on one data directory, made again by ``restart()`` (new objects, same files)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.restart()

    def restart(self) -> "Parts":
        self.ingest = FakeIngest(self.data_dir)
        self.db = LibraryDB(self.data_dir / "library.db")
        self.store = LibraryStore(self.db)
        self.events = LibraryEvents()
        self.runner = ImportRunner(self.store, self.ingest.client(), self.events, self.data_dir / "papers")
        return self

    def upload(self, bid: str, kind: str, name: str, content: bytes, group: str | None = None):
        sha = hashlib.sha256(content).hexdigest()
        item = self.store.add_item(bid, kind, name, len(content), group, sha)
        if item.state != "duplicate":
            self.runner.stage(bid, item.ord, content)
        return item


@pytest.fixture
def data_dir(tmp_path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def parts(data_dir) -> Parts:
    return Parts(data_dir)


@pytest.fixture
def lib_settings(data_dir):
    return load_settings(data_dir=data_dir, tts="silent")


@pytest.fixture
def golden_lesson():
    """``golden_lesson(lessons_dir, lesson_id)``: a ready lesson folder (the p01 sample's package)."""

    def make(lessons_dir: Path, lesson_id: str) -> Path:
        folder = Path(lessons_dir) / lesson_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "lesson.json").write_text((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"),
                                            encoding="utf-8")
        return folder

    return make


# pytest runs with --import-mode=importlib: tests reach these through fixtures


@pytest.fixture
def make_pdf():
    return pdf


@pytest.fixture
def make_photo():
    return photo


@pytest.fixture
def killed():
    return Killed


@pytest.fixture
def fake_ingest_cls():
    return FakeIngest
