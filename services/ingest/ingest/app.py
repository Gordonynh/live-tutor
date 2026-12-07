"""Ingest service (port 7862): upload a photo / PDF, get an anchor index, page PNGs and a digest.

    scripts/py-ingest uvicorn ingest.app:app --port 7862

    POST /materials                      multipart `file` (+ optional `material_id`) -> {material_id}
    GET  /materials/{id}?alias=D1        -> MaterialDetail {material, index, summary}
    GET  /materials/{id}/pages/{n}.png   -> page image (Page.img is "pages/<n>.png")
    POST /materials/{id}/resolve         {line, quote} -> {mat, page, quads, src, coarse}
"""

from __future__ import annotations

import hashlib
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from contracts import MaterialCreated, MaterialDetail

from . import index as indexer
from .ocr import get_engine
from .render import RenderError
from .resolve import resolve
from .store import Store, valid_id

MAX_BYTES = 40 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=get_engine, daemon=True).start()  # load the OCR models off the request path
    yield


app = FastAPI(title="live-tutor-ingest", lifespan=lifespan)
_building = threading.Lock()  # one upload at a time: OCR is CPU-bound and uploads are rare


def store() -> Store:
    return Store()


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
    with _building:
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
