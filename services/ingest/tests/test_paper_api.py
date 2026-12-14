"""The page-level ingest routes (V09-ARCH §9.4; acceptance item 7): shapes, errors, a photo group, and the OCR lock
taken per page — a chat upload during a long scanned import waits for one page at most."""

from __future__ import annotations

import importlib.util
import statistics
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from contracts import CropResult, MaterialDetail, PageLayout, ProbeResult, RasterResult, SplitPlan
from ingest import app as app_module

GOLDEN = Path(__file__).resolve().parents[3] / "fixtures" / "golden"
PID = "pp00000000a001"


def _synth():
    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return tmp_path_factory.mktemp("data")


@pytest.fixture(scope="module")
def client(data):
    mp = pytest.MonkeyPatch()
    mp.setenv("LT_DATA_DIR", str(data))
    with TestClient(app_module.app) as c:
        yield c
    mp.undo()


def put(data: Path, pid: str, k: str, raw: bytes) -> None:
    """What the tutor does: write the upload to data/papers/<pid>/in/<k>."""
    d = data / "papers" / pid / "in"
    d.mkdir(parents=True, exist_ok=True)
    (d / k).write_bytes(raw)


def sample_pdf() -> bytes:
    d = _synth().Doc()
    d.line("2025年高一数学期中考试", size=16)
    d.line("一、选择题：本题共2小题，每小题5分。")
    d.line("1. 已知集合A={1,2,3}，B={2,3,4}，则A∩B=（ ）")
    d.line("A. {2,3}   B. {1,4}   C. {2}   D. {3}")
    d.line("2. 函数f(x)=x^2-1的零点是（ ）")
    d.line("A. ±1   B. 1   C. -1   D. 0")
    d.line("【答案】A")
    d.new_page()
    d.line("二、解答题：本题共1小题。")
    d.line("3.（10分）已知数列{a_n}满足a_1=1，a_{n+1}=a_n+2，")
    d.line("(1) 求a_n；")
    d.line("(2) 求前n项和S_n。")
    return d.pdf()


def test_raster_layout_split_crop_shapes(client, data):
    put(data, PID, "0", sample_pdf())
    r = client.post(f"/papers/{PID}/files/0/pages", json={"start": 0, "max_pages": 200})
    assert r.status_code == 200, r.text
    res = RasterResult.model_validate(r.json())
    assert [(p.n, p.file_page, p.text_layer, p.reason) for p in res.pages] == [(0, 0, True, None), (1, 1, True, None)]
    assert all(p.w > 1000 and p.h > 1000 for p in res.pages)
    assert (data / "papers" / PID / "pages" / "0.webp").is_file()
    with Image.open(data / "papers" / PID / "pages" / "1.webp") as im:
        assert im.format == "WEBP" and im.size == (res.pages[1].w, res.pages[1].h)

    lays = []
    for n in (0, 1):
        r = client.post(f"/papers/{PID}/pages/{n}/layout", json={"redact": True})
        assert r.status_code == 200, r.text
        lay = PageLayout.model_validate(r.json())
        assert lay.page == n and lay.source == "pdf_text" and lay.confidence == 1.0
        assert all(ln.id.startswith(f"p{n}.L") for ln in lay.lines)
        assert (data / "papers" / PID / "layout" / f"{n}.json").is_file()
        lays.append(lay)
    assert client.post(f"/papers/{PID}/pages/0/layout").status_code == 200  # body is optional

    r = client.post(f"/papers/{PID}/split", json={"pages": [0, 1], "rev": 3})
    assert r.status_code == 200, r.text
    plan = SplitPlan.model_validate(r.json())
    assert (plan.paper_id, plan.rev, plan.author) == (PID, 3, "rule")
    assert [q.label for q in plan.questions] == ["1", "2", "3"]
    assert SplitPlan.model_validate_json((data / "papers" / PID / "split.json").read_text()) == plan

    q2 = plan.questions[1]
    r = client.post(f"/papers/{PID}/crop", json=q2.model_dump())
    assert r.status_code == 200, r.text
    crop = CropResult.model_validate(r.json())
    assert crop.text == q2.text and "答案" not in crop.text
    detail = MaterialDetail.model_validate(client.get(f"/materials/{crop.material_id}").json())
    assert detail.material.text == q2.text and detail.material.kind == "photo"
    png = client.get(f"/materials/{crop.material_id}/pages/0.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    hit = client.post(f"/materials/{crop.material_id}/resolve", json={"line": "q1.L1", "quote": "x^2-1"}).json()
    assert hit["coarse"] is False and hit["src"].startswith("q1.L1[")


def test_probe_splits_one_picture_and_keeps_no_paper(client, data):
    before = {p.name for p in (data / "papers").iterdir()} if (data / "papers").is_dir() else set()
    d = _synth().Doc()
    for line in ("1. 已知集合A={1,2,3}，B={2,3,4}，则A∩B=（ ）", "A. {2,3}   B. {1,4}   C. {2}   D. {3}",
                 "2. 函数f(x)=x^2-1的零点是（ ）", "A. ±1   B. 1   C. -1   D. 0", "【答案】A"):
        d.line(line)
    r = client.post("/probe", files={"file": ("p.pdf", d.pdf(), "application/pdf")})
    assert r.status_code == 200, r.text
    res = ProbeResult.model_validate(r.json())
    assert res.pages == 1 and res.confidence is not None
    assert client.post("/probe", files={"file": ("p.pdf", sample_pdf(), "application/pdf")}).status_code == 413  # 2 pages
    assert [q.label for q in res.questions] == ["1", "2"]
    assert all(q.material_id and q.confidence > 0 for q in res.questions)
    after = {p.name for p in (data / "papers").iterdir()} if (data / "papers").is_dir() else set()
    assert after == before  # no paper directory is left, nothing of the page images or layout
    detail = MaterialDetail.model_validate(client.get(f"/materials/{res.questions[1].material_id}").json())
    assert detail.material.text == res.questions[1].text and "答案" not in detail.material.text
    assert client.post("/probe", files={"file": ("p.png", b"", "image/png")}).status_code == 400
    assert client.post("/probe", files={"file": ("p.png", b"not an image", "image/png")}).status_code in (400, 422)


def test_errors(client, data):
    r = client.post("/papers/pp00000000beef/files/0/pages", json={})
    assert r.status_code == 404 and r.json()["detail"]["reason"] == "file_not_found"
    assert client.post("/papers/../files/0/pages", json={}).status_code == 404
    put(data, "pp00000000bad1", "0", b"not a pdf and not an image")
    r = client.post("/papers/pp00000000bad1/files/0/pages", json={})
    assert r.status_code == 400 and r.json()["detail"]["reason"] == "unreadable"
    put(data, "pp00000000bad2", "0", sample_pdf())
    r = client.post("/papers/pp00000000bad2/files/0/pages", json={"max_pages": 1})
    assert r.status_code == 413 and r.json()["detail"]["reason"] == "too_many_pages"
    r = client.post("/papers/pp00000000bad2/pages/7/layout", json={})
    assert r.status_code == 404 and r.json()["detail"]["reason"] == "page_not_found"
    r = client.post("/papers/pp00000000bad2/split", json={"pages": [0]})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "layout_missing"
    assert client.post("/papers/pp00000000bad2/files/0/pages", json={"max_pages": 999}).status_code == 422


def test_photo_group_pages_continue_across_files(client, data):
    pid = "pp00000000a002"
    photos = _synth().scan(sample_pdf())
    for k, raw in enumerate(photos):
        put(data, pid, str(k), raw)
    got = []
    for k in range(len(photos)):
        res = RasterResult.model_validate(client.post(f"/papers/{pid}/files/{k}/pages",
                                                      json={"start": k}).json())
        got += [(p.n, p.file_page, p.text_layer) for p in res.pages]
    assert got == [(0, 0, False), (1, 0, False)]
    lay = PageLayout.model_validate(client.post(f"/papers/{pid}/pages/1/layout", json={}).json())
    assert lay.source == "ocr" and any("数列" in ln.text for ln in lay.lines)
    plan = SplitPlan.model_validate(client.post(f"/papers/{pid}/split", json={"pages": [1]}).json())
    assert [q.label for q in plan.questions] == ["3"]


def test_reraster_keeps_a_redacted_page(client, data):
    """Once a page is laid out (names painted out), rasterising its file again does not bring the header back."""
    pid = "pp00000000a003"
    d = _synth().Doc()
    d.line("姓名：张小明  班级：高一(3)班")
    for k in range(1, 4):
        d.line(f"{k}. 已知函数f(x)=x^2+{k}x，求f({k})的值。")
    put(data, pid, "0", d.pdf())
    client.post(f"/papers/{pid}/files/0/pages", json={})
    assert PageLayout.model_validate(client.post(f"/papers/{pid}/pages/0/layout", json={}).json()).redacted == 1
    before = (data / "papers" / pid / "pages" / "0.webp").read_bytes()
    client.post(f"/papers/{pid}/files/0/pages", json={})
    assert (data / "papers" / pid / "pages" / "0.webp").read_bytes() == before
    assert "张小明".encode() not in (data / "papers" / pid / "pages" / "0.json").read_bytes()


# ---------------------------------------------------------------- the OCR lock is per page (acceptance 7)


def _scan_pdf(pages: int) -> bytes:
    """A scanned paper of ``pages`` image-only pages."""
    d = _synth().Doc()
    for k in range(1, 26):
        d.line(f"{k}. 已知函数f(x)=x^2-{k}x+3，求f(x)在区间[0,{k}]上的最小值。")
    img = Image.open(BytesIO(_synth().scan(d.pdf())[0])).convert("RGB")
    buf = BytesIO()
    img.save(buf, format="PDF", save_all=True, append_images=[img] * (pages - 1), resolution=200)
    return buf.getvalue()


def test_a_chat_upload_waits_for_one_page_at_most(client, data):
    pid = "pp00000000a030"
    put(data, pid, "0", _scan_pdf(30))
    res = RasterResult.model_validate(client.post(f"/papers/{pid}/files/0/pages", json={}).json())
    assert len(res.pages) == 30 and not any(p.text_layer for p in res.pages)

    photo = (GOLDEN / "d2.png").read_bytes()

    def upload(mid: str) -> float:
        t = time.perf_counter()
        r = client.post("/materials", files={"file": ("p.png", photo, "image/png")}, data={"material_id": mid})
        assert r.status_code == 200, r.text
        return time.perf_counter() - t

    solo = min(upload("solo1"), upload("solo2"))  # the photo alone, OCR models warm

    page_times: list[float] = []
    stop = threading.Event()
    started = threading.Event()

    def import_pages():
        for n in range(30):
            if stop.is_set():
                break
            t = time.perf_counter()
            r = client.post(f"/papers/{pid}/pages/{n}/layout", json={})
            assert r.status_code == 200
            page_times.append(time.perf_counter() - t)
            started.set()

    th = threading.Thread(target=import_pages)
    th.start()
    try:
        assert started.wait(120)
        busy = upload("busy1")
    finally:
        stop.set()
        th.join()
    page = max(page_times)
    print(f"\nphoto alone {solo:.2f} s, during import {busy:.2f} s, "
          f"one scanned page {statistics.median(page_times):.2f} s "
          f"(max {page:.2f} s), pages done {len(page_times)}")
    assert busy - solo <= page + 0.5
    assert len(page_times) < 30  # it really ran alongside, not after the whole import
