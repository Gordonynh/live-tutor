"""HTTP surface, storage, and the PDF path (rasterised with pypdfium2, then the same OCR)."""

import hashlib
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from contracts import MaterialDetail
from ingest import app as app_module
from ingest.render import MAX_SIDE, RenderError, load_pages

GOLDEN = Path(__file__).resolve().parents[3] / "fixtures" / "golden"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("LT_DATA_DIR", str(tmp_path_factory.mktemp("data")))
    with TestClient(app_module.app) as c:
        yield c
    mp.undo()


@pytest.fixture(scope="module")
def d1_png() -> bytes:
    return (GOLDEN / "d1.png").read_bytes()


@pytest.fixture(scope="module")
def two_page_pdf() -> bytes:
    """d1 and d2 as a 2-page PDF whose pages are 8 x 4.5 inches (1600 x 900 at 200 dpi)."""
    pages = [Image.open(GOLDEN / f"{m}.png").convert("RGB") for m in ("d1", "d2")]
    buf = BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=200, quality=95)
    return buf.getvalue()


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "service": "ingest"}


def test_upload_photo_then_read_everything(client, d1_png):
    r = client.post("/materials", files={"file": ("photo.png", d1_png, "image/png")})
    assert r.status_code == 200, r.text
    mid = r.json()["material_id"]
    assert r.json() == {"material_id": mid} and mid == "m" + hashlib.sha256(d1_png).hexdigest()[:12]

    detail = MaterialDetail.model_validate(client.get(f"/materials/{mid}", params={"alias": "D1"}).json())
    assert (detail.material.id, detail.material.kind, detail.index.material) == (mid, "photo", mid)
    assert any("PA⊥底面ABCD" in ln.text for b in detail.index.blocks for ln in b.lines)
    assert "[D1.q1.L2] PA⊥底面ABCD，PA=2。" in detail.summary
    assert detail.material.text.split("\n")[1] == "PA⊥底面ABCD，PA=2。"

    page = detail.material.pages[0]
    png = client.get(f"/materials/{mid}/{page.img}")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert Image.open(BytesIO(png.content)).size == (page.w, page.h) == (1600, 900)

    hit = client.post(f"/materials/{mid}/resolve", json={"line": "D1.q1.L2", "quote": "PA=2"}).json()
    assert (hit["mat"], hit["page"], hit["src"], hit["coarse"]) == (mid, 0, "q1.L2[10:14]", False)
    assert len(hit["quads"]) == 1 and len(hit["quads"][0]) == 8
    miss = client.post(f"/materials/{mid}/resolve", json={"line": "q1.L2", "quote": "PA=3"}).json()
    assert miss["coarse"] is True and miss["src"] == "q1.L2"


def test_reupload_is_served_from_disk(client, d1_png, monkeypatch):
    mid = client.post("/materials", files={"file": ("a.png", d1_png, "image/png")}).json()["material_id"]

    def boom(*a, **k):
        raise AssertionError("OCR ran again")

    monkeypatch.setattr(app_module.indexer, "build", boom)
    again = client.post("/materials", files={"file": ("b.png", d1_png, "image/png")})
    assert again.json() == {"material_id": mid}


def test_caller_chosen_id(client, d1_png):
    r = client.post("/materials", files={"file": ("d1.png", d1_png, "image/png")}, data={"material_id": "d1"})
    assert r.json() == {"material_id": "d1"}
    assert client.get("/materials/d1").json()["index"]["material"] == "d1"
    bad = client.post("/materials", files={"file": ("d1.png", d1_png, "image/png")}, data={"material_id": "../x"})
    assert bad.status_code == 400


def test_pdf_is_rasterised_and_indexed(client, two_page_pdf):
    r = client.post("/materials", files={"file": ("exam.pdf", two_page_pdf, "application/pdf")})
    assert r.status_code == 200, r.text
    mid = r.json()["material_id"]
    detail = MaterialDetail.model_validate(client.get(f"/materials/{mid}").json())
    assert detail.material.kind == "pdf"
    assert [(p.n, p.w, p.h, p.img) for p in detail.index.pages] == [(0, 1600, 900, "pages/0.png"),
                                                                     (1, 1600, 900, "pages/1.png")]
    assert [(b.id, b.page) for b in detail.index.blocks] == [("q1", 0), ("q1.fig1", 0), ("q2", 1), ("q2.fig1", 1)]
    assert detail.index.blocks[0].lines[1].text == "PA⊥底面ABCD，PA=2。"
    assert detail.index.blocks[2].lines[1].text == "M为BC的中点。"
    assert detail.summary.split("\n")[0] == "材料 D1（PDF，2 页）"
    assert "[D1.q2.L2] M为BC的中点。" in detail.summary
    assert client.get(f"/materials/{mid}/pages/1.png").status_code == 200
    hit = client.post(f"/materials/{mid}/resolve", json={"line": "q2.L4", "quote": "直线A1M"}).json()
    assert (hit["page"], hit["src"], hit["coarse"]) == (1, "q2.L4[4:9]", False)


def test_errors(client):
    assert client.get("/materials/nope").status_code == 404
    assert client.get("/materials/nope/pages/0.png").status_code == 404
    assert client.get("/materials/..%2F..%2Fetc/pages/0.png").status_code == 404
    assert client.post("/materials/nope/resolve", json={"line": "q1.L1", "quote": "x"}).status_code == 404
    assert client.post("/materials", files={"file": ("x.png", b"not an image", "image/png")}).status_code == 400
    assert client.post("/materials", files={"file": ("x.pdf", b"%PDF-1.7 garbage", "application/pdf")}).status_code == 400
    assert client.post("/materials", files={"file": ("x.png", b"", "image/png")}).status_code == 400
    assert client.post("/materials").status_code == 422


def test_missing_page_and_line(client, d1_png):
    mid = client.post("/materials", files={"file": ("a.png", d1_png, "image/png")}).json()["material_id"]
    assert client.get(f"/materials/{mid}/pages/7.png").status_code == 404
    assert client.post(f"/materials/{mid}/resolve", json={"line": "q9.L1", "quote": "x"}).status_code == 404


def test_big_photo_is_scaled_and_exif_rotated():
    big = Image.new("RGB", (4000, 3000), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # camera held sideways: rotate 90 degrees clockwise to view
    buf = BytesIO()
    big.save(buf, format="JPEG", exif=exif)
    kind, pages = load_pages(buf.getvalue())
    assert kind == "photo" and pages[0].size == (MAX_SIDE * 3 // 4, MAX_SIDE) and pages[0].mode == "RGB"
    with pytest.raises(RenderError):
        load_pages(b"greet")
