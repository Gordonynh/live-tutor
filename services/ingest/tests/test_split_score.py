"""WP9-D: the split scorer (fixtures/tools/split_score.py) on the truths themselves and on spoiled copies."""

import copy

import pytest

PAPER = "s02-double-cross"  # double columns, a figure, a question over two columns and pages, an answer zone


def _quad(item):
    if item.get("quad"):
        return item["quad"]
    x0, y0, x1, y1 = item["rect"]
    return [x0, y0, x1, y0, x1, y1, x0, y1]


def _layouts(truth):
    """PageLayout-shaped dicts whose line ids are the truth's (all the scorer reads is id, quad, figure rects)."""
    return {pg["n"]: {"lines": [{"id": ln["id"], "quad": _quad(ln)} for ln in pg["lines"]],
                      "figures": [{"id": f["id"], "rect": f["rect"]} for f in pg["figures"]]}
            for pg in truth["pages"]}


@pytest.fixture(scope="module")
def truths(papers):
    return {"pdf": papers[PAPER].truth, "scan": papers[PAPER].scan_truth}


@pytest.mark.parametrize("variant", ["pdf", "scan"])
@pytest.mark.parametrize("mode", ["regions", "layout"])
def test_truth_scores_perfectly(split_score, truths, variant, mode):
    t = truths[variant]
    r = split_score.score(t["plan"], t, _layouts(t) if mode == "layout" else None)
    assert r["mode"] == mode
    assert r["boundary_f1"] == 1.0 and r["line_accuracy"] == 1.0 and r["sequence_exact"]
    assert r["section_accuracy"] == r["qtype_accuracy"] == r["score_accuracy"] == 1.0
    assert r["split_rate"] == 1.0 and r["figure_accuracy"] == 1.0 and r["answer_accuracy"] == 1.0
    assert r["answer_leaks"] == 0 and r["name_leaks"] == 0
    assert split_score.check(r, variant) == []


def test_every_truth_scores_perfectly(split_score, papers):
    results = [split_score.score(t["plan"], t) for p in papers.values() for t in (p.truth, p.scan_truth)]
    s = split_score.aggregate(results)
    assert s["papers"] == 2 * len(papers)
    assert split_score.check(s, "pdf") == [] and split_score.check(s, "scan") == []


def test_merged_questions_cost_boundary_f1(split_score, truths):
    t = truths["pdf"]
    plan = copy.deepcopy(t["plan"])
    a, b = plan["questions"][0], plan["questions"].pop(1)
    a["regions"] += b["regions"]
    a["text"] += "\n" + b["text"]
    a["options"] += b["options"]
    r = split_score.score(plan, t)
    n = len(t["plan"]["questions"])
    assert r["questions"]["matched"] == n - 2
    assert r["boundary_f1"] == pytest.approx(2 * (n - 2) / (2 * n - 1), abs=1e-3)
    assert not r["sequence_exact"]
    assert split_score.check(r, "pdf")


def test_answer_leaks_are_found(split_score, truths):
    t = truths["pdf"]
    zone_line = t["plan"]["answer_zone"][0]["lines"][1]  # 「1．A 2．A …」
    text = next(ln["text"] for pg in t["pages"] for ln in pg["lines"] if ln["id"] == zone_line)
    plan = copy.deepcopy(t["plan"])
    plan["questions"][0]["text"] += "\n" + text
    r = split_score.score(plan, t)
    assert r["answer_leaks"] == 1 and r["leaks"][0]["why"] == "text"
    plan = copy.deepcopy(t["plan"])
    plan["questions"][2]["regions"][0]["lines"].append(zone_line)  # the reader put a key line in a question
    r = split_score.score(plan, t, _layouts(t))
    assert r["answer_leaks"] == 1 and r["leaks"][0]["why"] == "line"
    plan = copy.deepcopy(t["plan"])
    plan["questions"][0]["text"] += "\n【解析】由题意"
    assert split_score.score(plan, t)["leaks"][0]["why"] == "marker"


def test_inline_answer_lines_count_only_when_not_marked(split_score, papers):
    t = papers["s04-inline-answers"].truth
    plan = copy.deepcopy(t["plan"])
    q = plan["questions"][0]
    assert q["answer_lines"]
    assert split_score.score(plan, t, _layouts(t))["answer_leaks"] == 0
    q["answer_lines"] = []  # same regions, but the 【答案】 lines are now read as question lines
    r = split_score.score(plan, t, _layouts(t))
    assert r["answer_leaks"] >= 1 and r["boundary_f1"] < 1


def test_name_leak(split_score, truths):
    t = truths["pdf"]
    plan = copy.deepcopy(t["plan"])
    plan["questions"][0]["text"] = "姓名：张小明\n" + plan["questions"][0]["text"]
    assert split_score.score(plan, t)["name_leaks"] == 1
    assert split_score.score(t["plan"], t, extra_texts=["… 张小明 …"])["name_leaks"] == 1


def test_labels_types_scores_parts_figures(split_score, truths):
    t = truths["pdf"]
    plan = copy.deepcopy(t["plan"])
    qs = plan["questions"]
    qs[0]["label"], qs[1]["label"] = qs[1]["label"], qs[0]["label"]
    qs[2]["qtype"] = "blank"
    qs[3]["score"] = 6
    qs[4]["options"] = []
    fig_q = next(q for q in qs if q["figures"])
    fig_q["figures"] = []
    r = split_score.score(plan, t)
    assert r["boundary_f1"] == 1.0 and not r["sequence_exact"]
    n = len(qs)
    assert r["qtype_accuracy"] == pytest.approx((n - 1) / n, abs=1e-3)
    assert r["score_accuracy"] == pytest.approx((n - 1) / n, abs=1e-3)
    assert r["split_rate"] < 1 and r["figure_accuracy"] < 1
    assert {m["label"] for m in r["mismatches"]} == {qs[2]["label"], qs[3]["label"]}
    fails = split_score.check(r, "pdf")
    assert any(f.startswith("qtype_accuracy") for f in fails) and any(f.startswith("sequence_exact") for f in fails)


def test_reading_order(split_score, truths):
    t = truths["pdf"]
    page = t["pages"][0]
    lay = _layouts(t)[0]
    assert split_score.score_layout(lay, page)["order_exact"]
    lines = lay["lines"]
    swapped = {"lines": lines[:5] + [lines[6], lines[5]] + lines[7:]}
    r = split_score.score_layout(swapped, page)
    assert not r["order_exact"] and r["inversions"] == 1
    r = split_score.score_layout({"lines": lines[:-6]}, page)
    assert r["missing"]


def test_cli(split_score, papers, tmp_path, capsys):
    p = papers[PAPER]
    assert split_score.main([str(p.truth_path), "--truth", str(p.truth_path), "--check", "pdf"]) == 0
    plan = copy.deepcopy(p.truth["plan"])
    plan["questions"].pop()
    (tmp_path / f"{PAPER}.split.json").write_text(__import__("json").dumps(plan, ensure_ascii=False))
    assert split_score.main([str(tmp_path), "--truth-dir", str(p.dir.parent), "--check", "pdf"]) == 1
    assert "FAIL boundary_f1" in capsys.readouterr().err
