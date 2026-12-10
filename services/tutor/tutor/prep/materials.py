"""Where a lesson's material comes from: the ingest service (HTTP, port 7862), the golden
fixtures (``fixtures/golden/d*.index.json``, used offline and by the demo), or plain typed text.
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path

import httpx
from contracts import AnchorBlock, AnchorChar, AnchorIndex, AnchorLine, Material, MaterialCreated, MaterialDetail

from ..modelport.replay import same_problem

SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")
KIND_ZH = {"photo": "照片", "pdf": "PDF", "text": "文字"}


class MaterialError(Exception):
    """``reason`` is a machine code: material_not_found | ingest_unavailable | ingest_error."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass
class MaterialBundle:
    material: Material
    index: AnchorIndex
    summary: str


def summarize(material: Material, index: AnchorIndex, alias: str = "D1") -> str:
    """The text-only anchor digest a model sees (§4.5): ids and text, never coordinates."""
    pages = f"，{len(material.pages)} 页" if material.pages else ""
    out = [f"材料 {alias}（{KIND_ZH[material.kind]}{pages}）"]
    for block in index.blocks:
        if block.kind == "figure":
            out.append(f"[{alias}.{block.id}] 题图")
        out += [f"[{alias}.{ln.id}] {ln.text}   {ln.conf:.2f}" for ln in block.lines]
    return "\n".join(out)


def text_material(text: str) -> MaterialBundle:
    """Typed text as a material: one block ``q1``, one anchor line per text line, laid out on a
    virtual page (line i of n in the i-th horizontal band, characters evenly spaced)."""
    rows = ["".join(ln.split()) for ln in text.splitlines()]
    rows = [r for r in rows if r] or ["（空）"]
    mid = "t-" + hashlib.sha256("\n".join(rows).encode()).hexdigest()[:10]
    width, n = max(len(r) for r in rows), len(rows)
    lines = []
    for i, row in enumerate(rows):
        y0, y1 = i / n, (i + 1) / n
        chars = [
            AnchorChar(c=c, q=(j / width, y0, (j + 1) / width, y0, (j + 1) / width, y1, j / width, y1), conf=1.0)
            for j, c in enumerate(row)
        ]
        quad = (0.0, y0, len(row) / width, y0, len(row) / width, y1, 0.0, y1)
        lines.append(AnchorLine(id=f"q1.L{i + 1}", text=row, conf=1.0, quad=quad, chars=chars))
    block = AnchorBlock(id="q1", page=0, kind="question", quad=(0, 0, 1, 0, 1, 1, 0, 1), lines=lines)
    material = Material(id=mid, kind="text", pages=[], text="\n".join(rows))
    index = AnchorIndex(material=mid, sha256=hashlib.sha256(text.encode()).hexdigest(), pages=[], blocks=[block])
    return MaterialBundle(material, index, summarize(material, index))


class MaterialSource:
    def __init__(self, ingest_url: str, golden_dir: Path, client: httpx.AsyncClient | None = None):
        self.ingest_url = ingest_url
        self.golden_dir = Path(golden_dir)
        self._client = client

    # ------------------------------------------------------------ golden fixtures

    def fixture(self, material_id: str) -> MaterialDetail | None:
        path = self.golden_dir / f"{material_id}.index.json"
        if not SAFE_NAME.fullmatch(material_id) or not path.is_file():
            return None
        index = AnchorIndex.model_validate_json(path.read_text(encoding="utf-8"))
        text = "\n".join(ln.text for b in index.blocks for ln in b.lines)
        material = Material(id=index.material, kind="photo", pages=index.pages, text=text)
        return MaterialDetail(material=material, index=index, summary=summarize(material, index))

    def fixture_for_text(self, text: str) -> MaterialDetail | None:
        """A golden material showing this very problem text, if there is one. Only the same text
        (``same_problem``: equal up to spacing, width forms and sentence punctuation) counts: the
        picture of a similar problem must never stand in for what the student typed (FIX3 §1)."""
        for path in sorted(self.golden_dir.glob("*.index.json")):
            detail = self.fixture(path.name.removesuffix(".index.json"))
            if detail and same_problem(text, detail.material.text):
                return detail
        return None

    # ------------------------------------------------------------ ingest proxy

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        client = self._client or httpx.AsyncClient(timeout=120)
        try:
            return await client.request(method, f"{self.ingest_url}{path}", **kw)
        except httpx.HTTPError as e:
            raise MaterialError("ingest_unavailable", f"材料服务不可用（{self.ingest_url}）：{e}") from e
        finally:
            if client is not self._client:
                await client.aclose()

    async def upload(self, filename: str, content: bytes, content_type: str | None) -> MaterialCreated:
        files = {"file": (filename, content, content_type or "application/octet-stream")}
        r = await self._request("POST", "/materials", files=files)
        if r.status_code >= 400:
            raise MaterialError("ingest_error", f"材料入库失败（{r.status_code}）：{r.text[:200]}")
        return MaterialCreated.model_validate(r.json())

    async def get(self, material_id: str) -> MaterialDetail:
        """Ingest first, golden fixtures as the offline fallback."""
        if not SAFE_NAME.fullmatch(material_id):
            raise MaterialError("material_not_found", f"没有这份材料：{material_id}")
        try:
            r = await self._request("GET", f"/materials/{material_id}", params={"alias": "D1"})
            if r.status_code == 200:
                return MaterialDetail.model_validate(r.json())
            error = MaterialError("material_not_found", f"没有这份材料：{material_id}")
        except MaterialError as e:
            error = e
        detail = self.fixture(material_id)
        if detail is None:
            raise error
        return detail

    async def file(self, material_id: str, name: str) -> tuple[bytes, str]:
        """A page image of a material (``name`` is its ``Page.img``): ``(bytes, content type)``."""
        if not SAFE_NAME.fullmatch(material_id) or not all(SAFE_NAME.fullmatch(part) for part in name.split("/")):
            raise MaterialError("material_not_found", f"没有这个文件：{material_id}/{name}")
        try:
            r = await self._request("GET", f"/materials/{material_id}/{name}")
            if r.status_code == 200:
                return r.content, r.headers.get("content-type", "application/octet-stream")
            error = MaterialError("material_not_found", f"没有这个文件：{material_id}/{name}")
        except MaterialError as e:
            error = e
        detail = self.fixture(material_id)
        if detail and any(p.img == name for p in detail.material.pages) and (self.golden_dir / name).is_file():
            return (self.golden_dir / name).read_bytes(), mimetypes.guess_type(name)[0] or "image/png"
        raise error

    # ------------------------------------------------------------ for the prep pipeline

    async def resolve(self, material_id: str | None, text: str | None) -> MaterialBundle:
        if material_id:
            d = await self.get(material_id)
        else:
            d = self.fixture_for_text(text or "")
            if d is None:
                return text_material(text or "")
        return MaterialBundle(d.material, d.index, d.summary or summarize(d.material, d.index))
