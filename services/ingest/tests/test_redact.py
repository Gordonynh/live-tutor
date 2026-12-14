"""The header name field never survives an import (V09-ARCH §3.3 step 4, §8; acceptance item 4): not in any
``PageLayout`` or plan, not in any file under data/papers/ or data/materials/, and OCR run again on the stored page
image cannot read it. (The library database is WP9-B's; ``in/`` holds the tutor's upload until it deletes it.)"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

from ingest import paper
from ingest.ocr import ocr_page

NAME = "张小明"
OTHER = ("高三(2)班", "20250318")


def _synth():
    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def header_doc(cols: int = 2):
    d = _synth().Doc(cols=cols)
    d.full("2025年高三数学模拟考试试卷", size=18, center=True)
    d.full(f"姓名：{NAME}    班级：高三(2)班    考号：20250318", size=12)
    d.line("一、选择题：本题共2小题，每小题5分。")
    d.line("1. 已知集合A={x|x^2-3x+2<0}，B={x|x>1}，")
    d.line("则A∩B=（  ）")
    d.line("A. (1,2)   B. (0,2)   C. (1,+∞)   D. ∅")
    d.line("2. 复数z=(1+i)/(1-i)的虚部为（  ）")
    d.line("A. 1   B. -1   C. i   D. -i")
    if cols > 1:
        d.next_col()
    d.line("二、解答题：解答应写出文字说明。")
    d.line("3.（12分）已知等差数列{a_n}中，a_1=2，a_3=6。")
    d.line("(1) 求{a_n}的通项公式；")
    d.line("(2) 求前n项和S_n。")
    return d


def _variants():
    d = header_doc()
    return {"pdf": [d.pdf()], "scan": _synth().scan(d.pdf(), angle=0.6)}


@pytest.fixture(scope="module", params=["pdf", "scan"])
def imported(request, tmp_path_factory):
    files = _variants()[request.param]
    data = tmp_path_factory.mktemp(request.param)
    run = _synth().run_paper(data, files)
    for q in run.plan.questions:
        paper.crop(run.papers, run.materials, run.pid, q)
    return request.param, data, run


def _needles(s: str) -> list[bytes]:
    return [s.encode("utf-8"), json.dumps(s).strip('"').encode("ascii"), s.encode("utf-16-be")]


def test_name_is_dropped_from_layouts_and_plan(imported):
    variant, _, run = imported
    assert run.layouts[0].redacted >= 1
    blob = run.plan.model_dump_json() + "".join(lay.model_dump_json() for lay in run.layouts.values())
    assert NAME not in blob and "姓名" not in blob
    for other in OTHER:
        assert other not in blob
    assert len(run.plan.questions) == 3  # the rest of the page is still read


def test_name_is_in_no_stored_file(imported):
    variant, data, run = imported
    checked = 0
    for root in (data / "papers", data / "materials"):
        for f in root.rglob("*"):
            if not f.is_file() or f.parent.name == "in":
                continue
            raw = f.read_bytes()
            for needle in _needles(NAME):
                assert needle not in raw, f"name in {f.relative_to(data)}"
            checked += 1
    assert checked >= 8


def test_ocr_of_the_stored_page_cannot_read_the_name(imported):
    variant, _, run = imported
    with Image.open(run.papers.page_image(run.pid, 0)) as im:
        img = im.convert("RGB")
    text = "".join(ln.text for ln in ocr_page(img))
    assert "张小" not in text and "小明" not in text and "姓名" not in text
    assert "20250318" not in text
    assert "选择题" in text  # the page itself is still readable


@pytest.mark.parametrize("variant", ["pdf", "scan"])
def test_the_name_never_reaches_the_disk_even_before_layout(variant, tmp_path):
    """Integration fix: the first page is redacted before its image is first written, so an import cancelled or
    killed between the raster and layout steps leaves no unredacted page (image or sidecar) behind."""
    from ingest.store import PaperStore

    ps, pid = PaperStore(tmp_path / "papers"), "pp0123456789ab"
    src = ps.dir(pid, create=True) / "in"
    src.mkdir(exist_ok=True)
    start = 0
    for k, data in enumerate(_variants()[variant]):
        (src / str(k)).write_bytes(data)
        res = paper.raster(ps, pid, str(k), start, 200)  # no layout step at all
        assert all(p.reason is None for p in res.pages)
        start += len(res.pages)
    stored = [f for f in (tmp_path / "papers").rglob("*") if f.is_file() and f.parent.name != "in"]
    assert stored and not any(f.parent.name == "layout" for f in stored)
    for f in stored:
        raw = f.read_bytes()
        for needle in _needles(NAME):
            assert needle not in raw, f"name in {f.relative_to(tmp_path)}"
    meta = json.loads(ps.page_meta(pid, 0).read_text(encoding="utf-8"))
    assert meta["redacted"] >= 1
    with Image.open(ps.page_image(pid, 0)) as im:
        text = "".join(ln.text for ln in ocr_page(im.convert("RGB")))
    assert "张小" not in text and "小明" not in text and "姓名" not in text and "20250318" not in text
    assert "选择题" in text
    lay = paper.layout(ps, pid, 0)  # the layout step still reports what was painted out
    assert lay.redacted >= 1 and NAME not in lay.model_dump_json()


def test_without_redaction_the_name_stays(tmp_path):
    run = _synth().run_paper(tmp_path, [header_doc().pdf()], redact=False)
    assert run.layouts[0].redacted == 0
    assert any(NAME in ln.text for ln in run.layouts[0].lines)


def test_only_the_header_before_the_first_question_is_touched(tmp_path):
    d = _synth().Doc()
    d.line("一、解答题：本题共1小题。")
    d.line("1. 小明的班级共有学生45人，其中姓名为两个字的有12人，")
    d.line("求姓名为两个字的学生所占的比例。")
    run = _synth().run_paper(tmp_path, [d.pdf()])
    assert run.layouts[0].redacted == 0
    assert run.plan.questions[0].text.startswith("1.小明的班级")


def test_papers_directories_are_private(imported):
    _, data, run = imported
    for d in (data / "papers", data / "papers" / run.pid, data / "papers" / run.pid / "pages",
              data / "papers" / run.pid / "layout"):
        assert d.stat().st_mode & 0o777 == 0o700, d
