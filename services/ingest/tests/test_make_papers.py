"""WP9-D: the synthetic paper generator (fixtures/tools/make_papers.py) and its truth files."""

import ast
import json
import re
import unicodedata
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw

from contracts import SplitPlan

ROOT = Path(__file__).resolve().parents[3]
LABEL = re.compile(r"^\s*\d{1,3}\s*[.．、]\s*(?:[（(]\s*\d+\s*分\s*[)）])?")


# ---------------------------------------------------------------- without Chrome


def test_markup_gives_contract_notation(make_papers):
    at = make_papers.atoms("已知x^2-3x+2<0，a_{n+1}=2a_n，SO_4^{2-}")
    text = "".join(a.text for a in at)
    assert text == "已知x^2-3x+2<0，a_{n+1}=2a_n，SO_4^{2-}"
    assert "<sup>2</sup>" in at[2].html and "<sub>n+1</sub>" in "".join(a.html for a in at)
    with pytest.raises(ValueError):
        make_papers.parse_markup("2^{a_n}")


def test_line_breaking_pieces(make_papers):
    at = make_papers.atoms("如图，在四棱锥 P-ABCD 中，A=（　　）．")
    texts = [a.text for a in at]
    assert "图，" in texts  # closing punctuation sticks to what precedes it
    assert "P-ABCD" in texts  # a formula run never breaks
    assert any(t.startswith("（　　）") for t in texts)  # a blank is one piece
    assert " " in texts and all(a.space == (a.text == " ") for a in at)


def test_specs_cover_the_acceptance_list(make_papers):
    specs = [json.loads(p.read_text(encoding="utf-8")) for p in make_papers.spec_paths()]
    names = [s["name"] for s in specs]
    assert len(names) == len(set(names))
    acc = [s for s in specs if s.get("acceptance", True)]
    assert len(acc) >= 12
    cols = {s["page"].get("columns", 1) for s in acc}
    assert cols == {1, 2, 3}
    assert any(s["page"].get("landscape") and s["page"]["size"] == "A3" for s in acc)
    assert {s.get("answers", "key") for s in acc} >= {"key", "inline", "none"}
    assert sum(1 for s in acc if s.get("student")) >= 8
    assert any(s.get("numbering") == "restart" for s in acc)
    fixtures = set(re.findall(r'"fixture":\s*"(p\d\d)"', json.dumps(specs)))
    assert fixtures >= {"p01", "p02", "p03", "p04", "p05", "p06"}
    assert [s["name"] for s in specs if not s.get("acceptance", True)] == ["s13-messy"]
    for s in specs:  # every spec turns into paragraphs without Chrome
        blocks, qs, model = make_papers.build(s)
        assert qs and model["blocks"]


def test_rotation_map_follows_pil(make_papers):
    w, h = 400, 300
    img = Image.new("L", (w, h), 255)
    ImageDraw.Draw(img).rectangle([300, 60, 304, 64], fill=0)
    for ang in (1.5, -1.2):
        r = img.rotate(ang, resample=Image.NEAREST, fillcolor=255)
        px = [(x, y) for y in range(h) for x in range(w) if r.getpixel((x, y)) < 128]
        cx, cy = sum(p[0] for p in px) / len(px), sum(p[1] for p in px) / len(px)
        fx, fy = make_papers._rot(ang, w, h)(302.5 / w, 62.5 / h)
        assert abs(fx * w - cx) < 1.0 and abs(fy * h - cy) < 1.0


# ---------------------------------------------------------------- generated papers


def test_truth_plans_are_split_plans(papers):
    for name, p in papers.items():
        for t in (p.truth, p.scan_truth):
            plan = SplitPlan.model_validate(t["plan"])
            ids = {ln["id"] for pg in t["pages"] for ln in pg["lines"]}
            figs = {f["id"] for pg in t["pages"] for f in pg["figures"]}
            for q in plan.questions:
                assert q.text and q.regions, (name, q.key)
                assert all(lid in ids for r in q.regions for lid in r.lines)
                assert set(q.figures) <= figs
                for part in q.parts:
                    assert q.text[part.c0:part.c1].lstrip().startswith(("(", "（")), (name, q.key)
            assert [pg["n"] for pg in t["pages"]] == list(range(t["paper"]["pages"]))


def test_files_exist(papers):
    for p in papers.values():
        n = p.truth["paper"]["pages"]
        assert p.pdf.stat().st_size > 10_000 and p.scan_pdf.stat().st_size > 10_000
        assert len(p.photos) == n
        assert len(pdfium.PdfDocument(str(p.scan_pdf))) == n
        assert (p.dir.parent / ".gitignore").read_text().strip() == "*"


def _layer_text(pdf: Path, n: int) -> str:
    doc = pdfium.PdfDocument(str(pdf))
    # pdfium reports a line-final ASCII hyphen as U+FFFE (its hyphenation mark)
    return doc[n].get_textpage().get_text_range().replace("￾", "-")


def test_truth_text_is_the_text_layer(papers, split_score):
    for name, p in papers.items():
        t = p.truth
        for pg in t["pages"]:
            layer = split_score.norm(_layer_text(p.pdf, pg["n"]))
            for ln in pg["lines"] + pg["redact"]:
                assert split_score.norm(ln["text"]) in layer, (name, ln.get("id"), ln["text"])
        doc = pdfium.PdfDocument(str(p.scan_pdf))
        assert all(len(doc[k].get_textpage().get_text_range().strip()) == 0 for k in range(len(doc)))


def test_rects_hold_their_text(papers):
    """Line boxes are tight to the printed text: in reading order, inside the page, column lines in their column."""
    for name, p in papers.items():
        for pg in p.truth["pages"]:
            for ln in pg["lines"]:
                x0, y0, x1, y1 = ln["rect"]
                assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, (name, ln["id"])
                if ln["column"] is not None:
                    c = pg["columns"][ln["column"]]
                    assert c[0] - 0.002 <= x0 and x1 <= c[2] + 0.004, (name, ln["id"])
            col_lines = [ln for ln in pg["lines"] if ln["kind"] != "noise"]
            for a, b in zip(col_lines, col_lines[1:]):
                if a["band"] == b["band"] and a["column"] == b["column"]:
                    assert a["rect"][1] < b["rect"][1], (name, a["id"], b["id"])


def test_answers_and_names_stay_out_of_questions(papers, split_score):
    for name, p in papers.items():
        t = p.truth
        lines = {ln["id"]: ln for pg in t["pages"] for ln in pg["lines"]}
        for q in t["plan"]["questions"]:
            assert not any(m in q["text"] for m in split_score.MARKERS), (name, q["label"])
            body = [lid for r in q["regions"] for lid in r["lines"] if lid not in q["answer_lines"]]
            assert all(lines[lid]["role"] in ("stem", "part", "option") for lid in body)
            if q["answer"] and q["answer"]["source"] == "inline":
                assert q["answer_lines"] and all(lines[i]["role"] == "answer" for i in q["answer_lines"])
        blob = json.dumps({k: v for k, v in t.items() if k not in ("pages", "names")}, ensure_ascii=False)
        blob += json.dumps([pg["lines"] for pg in t["pages"]], ensure_ascii=False)
        assert "张小明" not in blob
        if t["names"]:
            assert any("张小明" in r["text"] for r in t["pages"][0]["redact"])


def _problem_key():
    """``modelport.replay.problem_key`` without importing the tutor package (it lives in the other env)."""
    src = (ROOT / "services/tutor/tutor/modelport/replay.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = {"_SUPER", "_DASHES", "_KEPT", "_BETWEEN_DIGITS", "_GAP", "_LABEL", "problem_key", "_latin", "problem_body"}
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in keep)
             or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) in keep for t in n.targets))]
    ns = {"unicodedata": unicodedata, "re": re}
    exec(compile(ast.Module(nodes, []), "replay", "exec"), ns)
    return ns["problem_key"], ns["problem_body"]


def test_replay_questions_are_the_fixture_problems(papers):
    """A question that quotes p01–p06 is the same problem as the fixture once its printed number and score are
    taken off (what the e2e needs for replay)."""
    key, body = _problem_key()
    seen = set()
    for name, p in papers.items():
        for r in p.truth["replay"]:
            md = next((ROOT / "fixtures/problems").glob(f"{r['fixture']}_*.md")).read_text(encoding="utf-8")
            stripped = LABEL.sub("", r["text"], count=1)
            assert key(stripped) == key(body(md)), (name, r["label"], r["fixture"])
            assert key(r["text"]) == key(body(md))  # problem_key itself drops the printed label (V09 integration)
            seen.add(r["fixture"])
    assert seen >= {"p01", "p02", "p03", "p04", "p05", "p06"}


def test_cached(make_papers, papers):
    again = make_papers.generate(log=lambda *_: pytest.fail("regenerated an unchanged paper"))
    assert again.keys() == papers.keys()
