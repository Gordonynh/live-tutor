"""v0.9a question library contracts (WP9-0; docs/V09-ARCH.md §9.3; handoff docs/handoff/V09-0.md): page layouts and
split plans (ingest → tutor), import batches, papers, questions, the library's SSE events."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
HANDOFF = ROOT / "docs" / "handoff" / "V09-0.md"


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def ts_text() -> str:
    return TS.read_text(encoding="utf-8")


def ts_interface(name: str) -> str:
    return ts_text().split(f"export interface {name} {{", 1)[1].split("\n}", 1)[0]


def ts_type(name: str) -> str:
    return ts_text().split(f"export type {name} = ", 1)[1].split(";", 1)[0]


def chars(text: str, x0: float = 0.1, y0: float = 0.1, w: float = 0.01, h: float = 0.02) -> list[dict]:
    out = []
    for i, ch in enumerate(text):
        x = x0 + i * w
        out.append({"c": ch, "q": [x, y0, x + w, y0, x + w, y0 + h, x, y0 + h], "conf": 1.0})
    return out


def line(lid: str, text: str, kind: str = "text", column: int | None = 0) -> dict:
    ch = chars(text)
    quad = [ch[0]["q"][0], ch[0]["q"][1], ch[-1]["q"][2], ch[-1]["q"][3], ch[-1]["q"][4], ch[-1]["q"][5],
            ch[0]["q"][6], ch[0]["q"][7]]
    return {"id": lid, "text": text, "quad": quad, "chars": ch, "conf": 1.0, "column": column, "kind": kind}


LAYOUT = {
    "page": 0, "w": 1240, "h": 1754, "source": "pdf_text", "skew": 0.0,
    "columns": [[0.05, 0.12, 0.49, 0.95], [0.51, 0.12, 0.95, 0.95]],
    "lines": [
        line("p0.L1", "2025年高考数学试卷", "title", None),
        line("p0.L2", "一、选择题：本题共3小题，每小题5分", "section"),
        line("p0.L3", "1.已知集合A={x|x^2-3x+2<0}，则A=", "qstart"),
        line("p0.L4", "A.(1,2)B.(0,2)", "option"),
        line("p0.L5", "【答案】A", "answer_inline"),
        line("p0.L6", "第1页共2页", "noise", None),
    ],
    "figures": [{"id": "p0.fig1", "rect": [0.6, 0.3, 0.8, 0.45], "column": 1}],
    "redacted": 2, "confidence": 1.0,
}

QUESTION = {
    "key": "q1", "label": "1", "section": 0, "qtype": "choice", "score": 5,
    "text": "1.已知集合A={x|x^2-3x+2<0}，则A=\nA.(1,2)B.(0,2)",
    "regions": [{"page": 0, "rect": [0.05, 0.2, 0.49, 0.3], "lines": ["p0.L3", "p0.L4", "p0.L5"]}],
    "figures": [], "parts": [], "options": [{"label": "A", "text": "(1,2)"}, {"label": "B", "text": "(0,2)"}],
    "answer_lines": ["p0.L5"], "masks": [],
    "answer": {"text": "A", "source": "inline", "lines": ["p0.L5"]},
    "confidence": 0.95, "flags": [],
}

PLAN = {
    "paper_id": "pp0123456789ab", "rev": 1, "author": "rule",
    "pages": [{"n": 0, "confidence": 0.95, "flags": []}],
    "sections": [{"ord": 0, "label": "一、选择题", "qtype": "choice", "score_each": 5, "line": "p0.L2"}],
    "questions": [QUESTION], "ignored": [], "answer_zone": [],
}

SUMMARY = {
    "id": 7, "paper_id": "pp0123456789ab", "ord": 0, "label": "1", "section_ord": 0, "qtype": "choice", "score": 5,
    "excerpt": "1.已知集合A={x|x^2-3x+2<0}，则A=", "options": [{"label": "A", "text": "(1,2)"}],
    "has_figure": False, "answer_known": True, "material_id": "m0123456789ab",
    "thumb": "/api/materials/m0123456789ab/pages/0.png", "lesson_id": None, "prep": "none", "prep_reason": None,
}

PAPER = {
    "id": "pp0123456789ab", "title": "2025年高考数学试卷", "title_set": False, "source": "upload",
    "meta": {"subject": "math", "year": 2025, "region": None, "exam": None, "grade": None},
    "status": "ready", "page_count": 2, "pages_done": 2, "review_pages": 0, "question_count": 19,
    "counts": {"none": 19, "queued": 0, "running": 0, "ready": 0, "failed": 0}, "split_rev": 1,
    "created_at": 1765700000.0, "updated_at": 1765700100.0,
}


def roundtrip(tp, raw: dict) -> dict:
    ad = TypeAdapter(tp)
    return json.loads(ad.dump_json(ad.validate_python(raw)))


# ------------------------------------------------------------------ models


def test_page_layout_roundtrip_and_schema():
    assert roundtrip(c.PageLayout, LAYOUT) == LAYOUT
    jsonschema.validate(LAYOUT, schema("page-layout"))


def test_layout_line_text_must_equal_chars():
    bad = line("p0.L1", "x^2")
    bad["text"] = "x2"
    with pytest.raises(ValidationError, match="concatenation"):
        c.LayoutLine.model_validate(bad)


def test_script_markers_are_zero_width_chars():
    ln = line("p0.L1", "x^2")
    ln["chars"][1]["q"] = [0.11, 0.1, 0.11, 0.1, 0.11, 0.12, 0.11, 0.12]  # "^": zero width
    assert c.LayoutLine.model_validate(ln).text == "x^2"


def test_split_plan_roundtrip_and_schema():
    assert roundtrip(c.SplitPlan, PLAN) == PLAN
    jsonschema.validate(PLAN, schema("split-plan"))


def test_split_question_defaults_for_pasted_text():
    q = c.SplitQuestion.model_validate({"key": "q1", "label": "17", "qtype": "answer", "text": "已知数列{a_n}…",
                                        "regions": [], "confidence": 1.0})
    assert q.figures == [] and q.answer_lines == [] and q.masks == [] and q.answer is None and q.section is None


@pytest.mark.parametrize("field, value", [("qtype", "essay"), ("flags", ["odd"]), ("confidence", "high")])
def test_split_question_is_strict(field, value):
    with pytest.raises(ValidationError):
        c.SplitQuestion.model_validate({**QUESTION, field: value})


def test_unknown_keys_are_errors():
    with pytest.raises(ValidationError):
        c.PageLayout.model_validate({**LAYOUT, "extra": 1})


def test_ingest_requests():
    assert c.RasterRequest().model_dump() == {"start": 0, "max_pages": c.PAPER_MAX_PAGES, "redact": True}
    with pytest.raises(ValidationError):
        c.RasterRequest(max_pages=c.PAPER_MAX_PAGES + 1)
    assert c.LayoutRequest().redact is True
    assert c.SplitRequest(pages=[0, 1]).rev == 1
    res = c.RasterResult.model_validate({"pages": [{"n": 3, "file_page": 0, "w": 1240, "h": 1754, "text_layer": False}]})
    assert res.pages[0].reason is None
    assert c.CropResult(material_id="m0123456789ab", text="题").text == "题"


def test_import_models():
    batch = c.ImportBatch.model_validate({
        "id": "ib0123456789ab", "status": "open", "options": {}, "created_at": 1.0, "updated_at": 1.0,
        "items": [{"batch_id": "ib0123456789ab", "ord": 0, "kind": "pdf", "name": "卷.pdf", "bytes": 1024,
                   "file_sha": "ab" * 32, "state": "duplicate", "duplicate_of": "pp0123456789ab"}],
    })
    assert batch.options == c.ImportOptions(redact_names=True, photos="one", auto_prep=False)
    assert batch.items[0].pages_done == 0 and batch.items[0].group is None
    jsonschema.validate(json.loads(batch.model_dump_json()), schema("import-batch"))
    assert c.ImportCreate().options.redact_names is True
    with pytest.raises(ValidationError):
        c.ImportText(text="")
    prog = {"batch_id": "ib0123456789ab", "ord": 0, "paper_id": "pp0123456789ab", "state": "running",
            "step": "layout", "pages_done": 3, "pages_total": 12, "questions": 0, "reason": None}
    assert roundtrip(c.ImportProgress, prog) == prog
    jsonschema.validate(prog, schema("import-progress"))


def test_paper_models():
    assert roundtrip(c.PaperSummary, PAPER) == PAPER
    detail = {"paper": PAPER, "sections": [{"ord": 0, "label": "一、选择题", "qtype": "choice", "score_each": 5}],
              "pages": [{"n": 0, "w": 1240, "h": 1754, "status": "done", "reason": None, "text_source": "pdf_text",
                         "confidence": 0.95}],
              "questions": [SUMMARY]}
    assert roundtrip(c.PaperDetail, detail) == detail
    jsonschema.validate(detail, schema("paper-detail"))
    jsonschema.validate({"items": [PAPER], "next_cursor": None}, schema("paper-list"))
    changed = {"id": PAPER["id"], "rev": 1, "status": "review", "counts": PAPER["counts"]}
    assert roundtrip(c.PaperChanged, changed) == changed


def test_paper_patch_tells_absent_from_null():
    patch = c.PaperPatch.model_validate({"year": None, "exam": "新课标Ⅰ卷"})
    assert patch.model_fields_set == {"year", "exam"}
    with pytest.raises(ValidationError):
        c.PaperPatch(title="")
    with pytest.raises(ValidationError):
        c.PaperPatch.model_validate({"subject": "数学"})


def test_question_models():
    assert roundtrip(c.QuestionSummary, SUMMARY) == SUMMARY
    detail = {**SUMMARY, "paper_title": "2025年高考数学试卷", "text": QUESTION["text"],
              "parts": [{"label": "1", "c0": 0, "c1": 5}], "session_id": None, "answer": None}
    assert roundtrip(c.QuestionDetail, detail) == detail
    jsonschema.validate(detail, schema("question-detail"))
    assert issubclass(c.QuestionDetail, c.QuestionSummary)
    jsonschema.validate({"items": [SUMMARY], "next_cursor": "abc", "total": 1}, schema("question-page"))
    assert c.QuestionOpen(session_id="s1").lesson_id is None
    jsonschema.validate({"session_id": "s1", "lesson_id": None}, schema("question-open"))
    state = {"id": 7, "prep": "running", "lesson_id": "l0123456789", "reason": None}
    assert roundtrip(c.QuestionState, state) == state
    jsonschema.validate(state, schema("question-state"))
    assert c.QuestionLink(lesson_id="p01").lesson_id == "p01"


def test_question_prep_is_not_lesson_status():
    prep = set(TypeAdapter(c.QuestionPrep).json_schema()["enum"])
    assert prep == {"none", "queued", "paused", "running", "ready", "failed"}
    with pytest.raises(ValidationError):
        c.QuestionState(id=1, prep="tts")


def test_answers_only_where_meant():
    """Printed answers live in SplitQuestion.answer and QuestionDetail.answer only (§0 decision 5)."""
    holders = {name for name in c.__all__ if isinstance(getattr(c, name), type)
               and hasattr(getattr(c, name), "model_fields") and "answer" in getattr(c, name).model_fields}
    assert {"SplitQuestion", "QuestionDetail"} <= holders
    lib = {"QuestionSummary", "PaperSummary", "PaperDetail", "ImportItem", "ImportProgress", "QuestionState",
           "PageLayout", "CropResult"}
    assert not (holders & lib)


# ------------------------------------------------------------------ generated files


def test_v09a_roots_are_registered():
    for stem in ("page-layout", "split-plan", "import-batch", "import-progress", "paper-list", "paper-detail",
                 "question-page", "question-detail", "question-open", "question-state"):
        assert stem in gen.ROOTS
        assert (SCHEMA / f"{stem}.schema.json").exists(), stem


def test_ts_has_the_v09a_names():
    text = ts_text()
    for name in ("PageLayout", "LayoutLine", "LayoutFigure", "SplitPlan", "SplitQuestion", "SplitRegion", "ImportBatch",
                 "ImportItem", "ImportProgress", "ImportOptions", "ImportText", "PaperSummary", "PaperDetail",
                 "PaperList", "PaperPatch", "PaperChanged", "PaperMeta", "PrepCounts", "SectionInfo", "PageInfo",
                 "QuestionSummary", "QuestionDetail", "QuestionPage", "QuestionOpen", "QuestionLink", "QuestionState",
                 "RasterRequest", "RasterResult", "LayoutRequest", "SplitRequest", "CropResult"):
        assert f"export interface {name} {{" in text, name
    assert ts_type("QuestionPrep") == '"none" | "queued" | "paused" | "running" | "ready" | "failed"'
    assert ts_type("Rect") == "[number, number, number, number]"  # its own alias, not TimeSpan
    assert "rect: Rect;" in ts_interface("SplitRegion")
    assert "times: TimeSpan[];" in ts_interface("Utt")
    assert "columns: Rect[];" in ts_interface("PageLayout")
    assert "prep: QuestionPrep;" in ts_interface("QuestionSummary")
    for const in ("PAPER_MAX_BYTES = 104857600", "PAPER_MAX_PAGES = 200", "REVIEW_BELOW = 0.8",
                  "ASSIST_CONFIDENCE = 0.85"):
        assert f"export const {const};" in text


def test_generated_files_are_fresh():
    stale = [p for p, t in gen.build().items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    assert not stale


# ------------------------------------------------------------------ the handoff's examples


def _examples() -> list[tuple[str, dict]]:
    text = HANDOFF.read_text(encoding="utf-8")
    return [(name, json.loads(body))
            for name, body in re.findall(r"<!-- example: (\w+) -->\s*```json\n(.*?)```", text, re.S)]


def test_handoff_examples_are_valid():
    examples = _examples()
    assert len(examples) >= 4
    for name, raw in examples:
        getattr(c, name).model_validate(raw)
