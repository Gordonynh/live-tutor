"""Ingest service (port 7862): upload a photo / PDF, get an anchor index, page PNGs and a digest.

    scripts/py-ingest uvicorn ingest.app:app --port 7862

    POST /materials                      multipart `file` (+ optional `material_id`) -> {material_id}
    GET  /materials/{id}?alias=D1        -> MaterialDetail {material, index, summary}
    GET  /materials/{id}/pages/{n}.png   -> page image (Page.img is "pages/<n>.png")
    POST /materials/{id}/resolve         {line, quote} -> {mat, page, quads, src, coarse}

Whole-paper import (V09-ARCH §9.4; only the tutor calls these; files live in data/papers/<pid>/):

    POST /papers/{pid}/files/{k}/pages   RasterRequest{start, max_pages, redact} -> RasterResult  rasterise in/<k>
    POST /papers/{pid}/pages/{n}/layout  LayoutRequest{redact} -> PageLayout              text layer or OCR
    POST /papers/{pid}/split             SplitRequest{pages, rev} -> SplitPlan            deterministic split
    POST /papers/{pid}/crop              SplitQuestion -> CropResult{material_id, text, fig_hash}   question material
    POST /papers/{pid}/edit              SplitEditApply{plan, edits, rev} -> SplitPlan     review edits (v0.9c, edit.py);
                                         422 {reason: bad_edit, message: "edit <i>: …"} when an edit does not apply
    POST /probe                          multipart `file` -> ProbeResult   how one picture splits; no paper is kept

Errors carry ``detail = {reason, message}``; OCR holds its lock for one page at a time, so a chat upload waits for
at most the page being read.
"""

from __future__ import annotations

import hashlib
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from contracts import (CropResult, LayoutRequest, MaterialCreated, MaterialDetail, PageLayout, ProbeResult,
                       RasterRequest, RasterResult, SplitPlan, SplitQuestion, SplitRequest)
from contracts.library import SplitEditApply

from . import accesslog
from . import edit as editor
from . import index as indexer
from . import paper
from .ocr import get_engine
from .render import RenderError
from .resolve import resolve
from .store import PaperStore, Store, valid_id

MAX_BYTES = 40 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=get_engine, daemon=True).start()  # load the OCR models off the request path
    yield


app = FastAPI(title="live-tutor-ingest", lifespan=lifespan)
accesslog.install()  # request lines without query strings (V10-ARCH §15)


def store() -> Store:
    return Store()


def papers() -> PaperStore:
    return PaperStore()


class ResolveRequest(BaseModel):
    line: str  # "q1.L2" or "D1.q1.L2"
    quote: str | None = None


class ResolveResponse(BaseModel):
    mat: str
    page: int
    quads: list[list[float]]
    src: str
    coarse: bool


def _load(material_id: str):
    try:
        return store().load(material_id)
    except KeyError:
        raise HTTPException(404, f"material {material_id!r} not found") from None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "ingest"}


@app.post("/materials")
def create_material(file: UploadFile = File(...), material_id: str | None = Form(None)) -> MaterialCreated:
    """Without `material_id` the id is derived from the file hash, so re-uploads are free."""
    data = file.file.read(MAX_BYTES + 1)
    if not data:
        raise HTTPException(400, "empty upload")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"file larger than {MAX_BYTES // (1024 * 1024)} MB")
    if material_id is not None and not valid_id(material_id):
        raise HTTPException(400, "material_id must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    sha = hashlib.sha256(data).hexdigest()
    mid = material_id or indexer.material_id_for(sha)
    st = store()
    with paper.lock_for("material", mid):  # OCR itself takes its lock per page (ocr.py), not per file
        if st.has(mid) and st.load(mid)[0].sha256 == sha:
            return MaterialCreated(material_id=mid)
        try:
            built = indexer.build(data, mid)
        except RenderError as e:
            raise HTTPException(400, str(e)) from None
        st.save(built, data)
    return MaterialCreated(material_id=mid)


@app.get("/materials/{material_id}")
def get_material(material_id: str, alias: str = "D1") -> MaterialDetail:
    index, kind = _load(material_id)
    return MaterialDetail(material=indexer.material(index, kind), index=index,
                          summary=indexer.summary(index, kind, alias))


@app.get("/materials/{material_id}/pages/{n}.png")
def get_page(material_id: str, n: int) -> FileResponse:
    try:
        return FileResponse(store().page_path(material_id, n), media_type="image/png")
    except KeyError:
        raise HTTPException(404, f"page {n} of material {material_id!r} not found") from None


@app.post("/materials/{material_id}/resolve")
def resolve_quote(material_id: str, req: ResolveRequest) -> ResolveResponse:
    index, _ = _load(material_id)
    try:
        return ResolveResponse(**asdict(resolve(index, req.line, req.quote)))
    except KeyError:
        raise HTTPException(404, f"line {req.line!r} not found in material {material_id!r}") from None


def _paper_call(fn, *args):
    try:
        return fn(*args)
    except paper.PaperError as e:
        raise HTTPException(e.status, {"reason": e.reason, "message": e.reason.replace("_", " ")}) from None


@app.post("/papers/{pid}/files/{k}/pages")
def raster_pages(pid: str, k: str, req: RasterRequest) -> RasterResult:
    if not valid_id(pid) or not valid_id(k):
        raise HTTPException(404, {"reason": "file_not_found", "message": "file not found"})
    return _paper_call(paper.raster, papers(), pid, k, req.start, req.max_pages, req.redact)


@app.post("/papers/{pid}/pages/{n}/layout")
def page_layout(pid: str, n: int, req: LayoutRequest | None = None) -> PageLayout:
    if not valid_id(pid) or n < 0:
        raise HTTPException(404, {"reason": "page_not_found", "message": "page not found"})
    return _paper_call(paper.layout, papers(), pid, n, (req or LayoutRequest()).redact)


@app.post("/papers/{pid}/split")
def split_paper(pid: str, req: SplitRequest) -> SplitPlan:
    if not valid_id(pid):
        raise HTTPException(404, {"reason": "paper_not_found", "message": "paper not found"})
    return _paper_call(paper.split, papers(), pid, req.pages, req.rev)


@app.post("/papers/{pid}/crop")
def crop_question(pid: str, q: SplitQuestion) -> CropResult:
    if not valid_id(pid):
        raise HTTPException(404, {"reason": "paper_not_found", "message": "paper not found"})
    return _paper_call(paper.crop, papers(), store(), pid, q)


@app.post("/papers/{pid}/edit")
def edit_split(pid: str, body: SplitEditApply) -> SplitPlan:
    if not valid_id(pid):
        raise HTTPException(404, {"reason": "paper_not_found", "message": "paper not found"})
    try:
        return _paper_call(editor.edit_paper, papers(), pid, body)
    except editor.EditError as e:
        raise HTTPException(422, {"reason": "bad_edit", "message": str(e), "index": e.index}) from None


@app.post("/probe")
def probe_picture(file: UploadFile = File(...), redact: bool = Form(True)) -> ProbeResult:
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, {"reason": "too_large", "message": "too large"})
    return _paper_call(paper.probe, store(), data, redact)
