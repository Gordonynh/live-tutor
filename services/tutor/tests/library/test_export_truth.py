"""WP9-K: ``python -m tutor.library export-truth`` writes a proofread split as ``lt-paper-truth@1`` that
``fixtures/tools/split_score.py`` reads (docs/V09-ARCH.md §4.7, §10.5): a plan scores perfectly against its own truth,
the roles of the lines are right, an unproofread split is refused, and nothing but the path and counts is printed."""

from __future__ import annotations

import importlib.util
import json

import pytest
from contracts import AnchorChar
from contracts.library import (ImportOptions, LayoutFigure, LayoutLine, PageLayout, PageSplitInfo, SplitAnswer,
                               SplitPlan, SplitQuestion, SplitRegion, SplitSection)

from tutor.library import cli
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore
from tutor.prep.config import repo_root

PID = "pp00000000e0e1"


def split_score():
    spec = importlib.util.spec_from_file_location("split_score", repo_root() / "fixtures" / "tools" / "split_score.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def line(n: int, k: int, text: str, y: float, kind: str, column: int | None = 0) -> LayoutLine:
    x0 = 0.08 if column in (0, None) else 0.54
    w = 0.38 / max(len(text), 1)
    chars = [AnchorChar(c=c, q=(x0 + i * w, y, x0 + (i + 1) * w, y, x0 + (i + 1) * w, y + 0.02, x0 + i * w, y + 0.02),
                        conf=1.0) for i, c in enumerate(text)]
    x1 = x0 + len(text) * w
    return LayoutLine(id=f"p{n}.L{k}", text=text, quad=(x0, y, x1, y, x1, y + 0.02, x0, y + 0.02), chars=chars,
                      conf=1.0, column=column, kind=kind)


def region(page: int, lines: list[LayoutLine]) -> SplitRegion:
    return SplitRegion(page=page, rect=(0.07, min(l.quad[1] for l in lines) - 0.005, 0.49,
                                        max(l.quad[5] for l in lines) + 0.005), lines=[l.id for l in lines])


@pytest.fixture
def paper(tmp_path):
    """A one-page paper: title, a section, two questions (one with an inline answer, one with a figure), the answer
    zone; its PageLayout on disk and a split revision by ``author``."""
    data = tmp_path / "data"
    db = LibraryDB(data / "library.db")
    store = LibraryStore(db)
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(PID, title="期中卷", source="upload", sha="ab" * 32, files=[], items=[], bid=bid)
    ls = [line(0, 1, "2025 期中考试 数学试卷", 0.03, "title", None),
          line(0, 2, "一、解答题", 0.08, "section"),
          line(0, 3, "1．已知x+1=3，求x。", 0.12, "qstart"),
          line(0, 4, "【答案】x=2", 0.15, "answer_inline"),
          line(0, 5, "2．如图，求AB的长。", 0.22, "qstart"),
          line(0, 6, "(1)求AB", 0.25, "part"),
          line(0, 7, "参考答案", 0.6, "answer_head"),
          line(0, 8, "2．AB=5", 0.63, "qstart"),
          line(0, 9, "第1页 共1页", 0.97, "noise", None)]
    fig = LayoutFigure(id="p0.fig1", rect=(0.1, 0.3, 0.3, 0.45), column=0)
    lay = PageLayout(page=0, w=1240, h=1754, source="pdf_text", skew=0.0, columns=[(0.05, 0.0, 0.5, 1.0)],
                     lines=ls, figures=[fig], confidence=1.0)
    (data / "papers" / PID / "layout").mkdir(parents=True)
    (data / "papers" / PID / "layout" / "0.json").write_text(lay.model_dump_json(), encoding="utf-8")
    q1 = SplitQuestion(key="q1", label="1", section=0, qtype="answer", text=ls[2].text, regions=[region(0, ls[2:4])],
                       answer_lines=["p0.L4"], answer=SplitAnswer(text="【答案】x=2", source="inline", lines=["p0.L4"]),
                       confidence=0.7)
    q2 = SplitQuestion(key="q2", label="2", section=0, qtype="answer", text=ls[4].text + "\n" + ls[5].text,
                       regions=[region(0, ls[4:6]).model_copy(update={"rect": (0.07, 0.215, 0.49, 0.46)})],
                       figures=["p0.fig1"],  # the region holds the figure, as a real split's does
                       answer=SplitAnswer(text="AB=5", source="key_section", lines=["p0.L8"]), confidence=0.7)

    def save(author: str, conf: float, rev: int) -> SplitPlan:
        plan = SplitPlan(paper_id=PID, rev=rev, author=author, pages=[PageSplitInfo(n=0, confidence=conf, flags=["gap"])],
                         sections=[SplitSection(ord=0, label="一、解答题", qtype="answer", line="p0.L2")],
                         questions=[q1, q2], answer_zone=[region(0, ls[6:8])])
        store.save_split(plan)
        return plan

    return {"data": data, "db": db, "save": save, "layout": lay}


def test_a_proofread_split_scores_perfectly_against_its_own_truth(paper, tmp_path):
    plan = paper["save"]("user", 0.7, 2)
    out = cli.export_truth(paper["db"], paper["data"], PID, tmp_path / "t.truth.json")
    truth = json.loads(out.read_text(encoding="utf-8"))
    assert truth["format"] == "lt-paper-truth@1" and truth["name"] == PID and truth["variant"] == "pdf"
    assert truth["plan"]["author"] == "user" and truth["plan"]["pages"][0] == {"n": 0, "confidence": 1.0, "flags": []}
    assert [q["key"] for q in truth["plan"]["questions"]] == ["q1", "q2"]
    role = {l["id"]: (l["role"], l["owner"]) for l in truth["pages"][0]["lines"]}
    assert role == {"p0.L1": ("title", None), "p0.L2": ("section", None), "p0.L3": ("stem", "q1"),
                    "p0.L4": ("answer", "q1"), "p0.L5": ("stem", "q2"), "p0.L6": ("part", "q2"),
                    "p0.L7": ("key_head", None), "p0.L8": ("key", "q2"), "p0.L9": ("footer", None)}
    assert truth["pages"][0]["figures"][0]["owner"] == "q2"
    ss = split_score()
    for layouts in (None, {0: json.loads(paper["layout"].model_dump_json())}):
        got = ss.score(plan.model_dump(), truth, layouts)
        assert got["boundary_f1"] == 1.0 and got["sequence_exact"] and got["answer_leaks"] == 0
        assert got["line_accuracy"] == 1.0 and got["figure_accuracy"] == 1.0 and got["name_leaks"] == 0


def test_an_unproofread_split_is_refused_unless_forced_or_every_page_confirmed(paper, tmp_path):
    paper["save"]("rule", 0.7, 1)
    with pytest.raises(cli.NotProofread) as e:
        cli.truth_of(paper["db"], paper["data"], PID)
    assert e.value.reason == "not_proofread"
    assert cli.truth_of(paper["db"], paper["data"], PID, force=True)["proofread"] is False
    paper["save"]("model", 1.0, 3)  # every page confirmed: proofread
    assert cli.truth_of(paper["db"], paper["data"], PID)["proofread"] is True
    with pytest.raises(cli.NotProofread) as e:
        cli.truth_of(paper["db"], paper["data"], "pp0000000000ff")
    assert e.value.reason == "no_paper"
    (paper["data"] / "papers" / PID / "layout" / "0.json").unlink()
    with pytest.raises(cli.NotProofread) as e:
        cli.truth_of(paper["db"], paper["data"], PID)
    assert e.value.reason == "no_layout"


def test_the_command_prints_the_path_and_counts_only_and_ignores_its_folder(paper, tmp_path, monkeypatch, capsys):
    paper["save"]("rule", 0.7, 1)
    assert cli.main(["--data-dir", str(paper["data"]), "export-truth", PID]) == 2
    assert "not_proofread" in capsys.readouterr().err
    paper["save"]("user", 0.7, 2)
    monkeypatch.setattr("tutor.prep.config.repo_root", lambda: tmp_path / "repo")
    assert cli.main(["--data-dir", str(paper["data"]), "export-truth", PID]) == 0
    printed = capsys.readouterr().out
    folder = tmp_path / "repo" / "fixtures" / "papers" / "real"
    assert (folder / f"{PID}.truth.json").is_file() and (folder / ".gitignore").read_text() == "*\n"
    assert "questions 2" in printed and "pages 1" in printed
    assert "期中" not in printed and "求" not in printed  # no title, no question text
