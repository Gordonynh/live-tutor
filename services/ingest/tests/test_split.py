"""Deterministic split of a whole paper (V09-ARCH §3.4; acceptance items 2 and 3).

The unit tests build small papers with the text-layer PDF writer of ``test_textlayer.py`` (and scans of them).
``test_generated_papers_meet_the_acceptance_bar`` runs WP9-D's synthetic papers (``fixtures/tools/make_papers.py``,
local Chrome) through every ingest step and scores them with ``fixtures/tools/split_score.py``; it skips, saying
why, when that generator or Chrome is not available.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ingest.crop import crop_question

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "fixtures" / "tools"


def _synth():
    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def sample_doc():
    """Two columns, three sections, a figure, an inline answer, a question running over the column break, an
    answer zone, the header name line."""
    d = _synth().Doc(cols=2)
    d.full("2025年高三数学模拟考试试卷", size=18, center=True)
    d.full("姓名：张小明    班级：高三(2)班    考号：20250318")
    d.line("一、选择题：本题共4小题，每小题5分。")
    d.line("1. 已知集合A={x|x^2-3x+2<0}，")
    d.line("B={x|x>1}，则A∩B=（  ）")
    d.line("A. (1,2)    B. (0,2)")
    d.line("C. (1,+∞)   D. ∅")
    d.line("2. 复数z=(1+i)/(1-i)的虚部为（  ）")
    d.line("A. 1   B. -1   C. i   D. -i")
    d.line("3. 如图，在△ABC中，CD⊥AB于D，")
    d.line("AC=3，BC=4，则CD的长为（  ）")
    d.figure()
    d.line("A. 12/5   B. 5/2   C. 3   D. 4")
    d.line("4. 函数f(x)=x^3-3x的极大值为（  ）")
    d.line("A. 2   B. -2   C. 0   D. 1")
    d.line("【答案】A")
    d.line("【解析】f′(x)=3x^2-3，x=-1处取极大值2。")
    d.line("二、填空题：本题共2小题，每小题5分。")
    d.line("5. 已知a_1=2，a_{n+1}=2a_n，则a_5=＿＿＿＿．")
    d.next_col()
    d.line("6. (x-2/x)^6的展开式中常数项为＿＿＿＿．")
    d.line("三、解答题：解答应写出文字说明。")
    d.line("7.（12分）已知等差数列{a_n}中，a_1=2，")
    d.line("a_3=6。")
    d.line("(1) 求{a_n}的通项公式；")
    d.line("(2) 求前n项和S_n。")
    d.line("8.（13分）已知函数f(x)=x^3-3x+1。")
    d.line("(1) 求f(x)的单调区间；")
    d.line("(2) 求f(x)在[-2,2]上的最值。")
    d.line("参考答案")
    d.line("1. A  2. A  3. A  5. 32  6. -160")
    d.line("7. a_n=2n，S_n=n^2+n")
    d.line("8. 增区间(-∞,-1)，(1,+∞)")
    return d


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    d = sample_doc()
    return d, _synth().run_paper(tmp_path_factory.mktemp("data"), [d.pdf()])


def test_numbers_sections_types_and_scores(sample):
    _, run = sample
    plan = run.plan
    assert [q.label for q in plan.questions] == ["1", "2", "3", "4", "5", "6", "7", "8"]
    assert [s.label for s in plan.sections] == ["一、选择题", "二、填空题", "三、解答题"]
    assert [q.section for q in plan.questions] == [0, 0, 0, 0, 1, 1, 2, 2]
    assert [q.qtype for q in plan.questions] == ["choice"] * 4 + ["blank"] * 2 + ["answer"] * 2
    assert [q.score for q in plan.questions] == [5.0] * 6 + [12.0, 13.0]
    assert [q.key for q in plan.questions] == [f"q{k}" for k in range(1, 9)]
    assert all(p.confidence >= 0.8 for p in plan.pages), plan.pages


def test_options_and_parts(sample):
    _, run = sample
    q = {q.label: q for q in run.plan.questions}
    assert [(o.label, o.text) for o in q["1"].options] == [("A", "(1,2)"), ("B", "(0,2)"), ("C", "(1,+∞)"),
                                                           ("D", "∅")]
    assert [o.text for o in q["2"].options] == ["1", "-1", "i", "-i"]
    assert [o.text for o in q["3"].options] == ["12/5", "5/2", "3", "4"]
    assert q["5"].options == [] and q["5"].parts == []
    parts = q["7"].parts
    assert [p.label for p in parts] == ["1", "2"]
    assert [q["7"].text[p.c0:p.c1] for p in parts] == ["(1)求{a_n}的通项公式；", "(2)求前n项和S_n。"]
    assert q["7"].text.startswith("7.（12分）已知等差数列{a_n}中，a_1=2，\na_3=6。")


def test_figure_and_regions(sample):
    _, run = sample
    q = {q.label: q for q in run.plan.questions}
    assert q["3"].figures == ["p0.fig1"]
    assert all(not x.figures for k, x in q.items() if k != "3")
    fig = run.layouts[0].figures[0].rect
    r = q["3"].regions[0].rect
    assert r[0] <= fig[0] and r[1] <= fig[1] and r[2] >= fig[2] and r[3] >= fig[3]  # the region holds the figure
    assert "cross_page" in q["6"].flags or len(q["6"].regions) == 1


def test_answers_are_kept_apart(sample):
    _, run = sample
    q = {q.label: q for q in run.plan.questions}
    assert q["4"].answer.source == "inline" and q["4"].answer.text.startswith("【答案】A")
    assert len(q["4"].answer_lines) == 2 and "答案" not in q["4"].text and "解析" not in q["4"].text
    assert q["4"].text.endswith("A.2B.-2C.0D.1")
    keyed = {k: (v.answer.text if v.answer else None) for k, v in q.items() if k != "4"}
    assert keyed == {"1": "A", "2": "A", "3": "A", "5": "32", "6": "-160", "7": "a_n=2n，S_n=n^2+n",
                     "8": "增区间(-∞,-1)，(1,+∞)"}
    zone = {lid for r in run.plan.answer_zone for lid in r.lines}
    assert len(zone) == 4
    for x in run.plan.questions:
        own = {lid for r in x.regions for lid in r.lines}
        assert not own & zone


def test_the_header_name_is_nowhere(sample):
    _, run = sample
    assert run.layouts[0].redacted == 1
    blob = run.plan.model_dump_json() + "".join(lay.model_dump_json() for lay in run.layouts.values())
    assert "张小明" not in blob and "姓名" not in blob


def test_sequence_gap_restart_and_numbers_in_text(tmp_path):
    s = _synth()
    d = s.Doc()
    d.line("一、选择题：本题共3小题。")
    d.line("1. 已知集合A={1,2,3}，则集合A的子集个数为")
    d.line("2. 计算1+2+3+4+5的值，结果是")
    d.line("4. 已知x=1.5时，y的值为多少，请写出")
    d.line("3. 这一行看起来像题号，但号码倒退了，")
    d.line("二、解答题：本题共2小题。")
    d.line("1. 已知函数f(x)=x^2，求f(2)的值。")
    d.line("2. 已知数列a_n=2n+1，求a_{10}的值。")
    d.line("9. 跳得太远的号码当作正文处理吧。")
    run = s.run_paper(tmp_path, [d.pdf()])
    plan = run.plan
    assert [q.label for q in plan.questions] == ["1", "2", "4", "1", "2"]
    assert "gap" in plan.questions[2].flags and plan.questions[2].text.endswith("号码倒退了，")
    assert plan.questions[4].text.endswith("正文处理吧。")
    assert plan.pages[0].confidence < 0.8 and "gap" in plan.pages[0].flags


def test_instructions_before_the_first_section_are_not_questions(tmp_path):
    s = _synth()
    d = s.Doc()
    d.line("注意事项：")
    d.line("1. 答卷前，考生务必将自己的学校、班级填写在答题卡上。")
    d.line("2. 回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目涂黑。")
    d.line("3. 考试结束后，将本试卷和答题卡一并交回。")
    d.line("一、选择题：本题共2小题，每小题5分。")
    d.line("1. 已知集合A={1,2}，B={2,3}，则A∪B=（ ）")
    d.line("A. {1,2,3}   B. {2}   C. {1}   D. {3}")
    d.line("2. 已知i是虚数单位，则i^2=（ ）")
    d.line("A. 1   B. -1   C. i   D. -i")
    plan = s.run_paper(tmp_path, [d.pdf()]).plan
    assert [q.label for q in plan.questions] == ["1", "2"]
    assert plan.questions[0].text.startswith("1.已知集合")
    assert len(plan.ignored) == 4


def test_a_question_over_a_page_break_and_running_furniture(tmp_path):
    s = _synth()
    d = s.Doc()
    for page in range(2):
        if page:
            d.new_page()
        d.line("2025学年第一学期期中考试 高一数学", size=9)
        d.space(10)
        if page == 0:
            d.line("一、解答题：本题共2小题。")
            d.line("1.（10分）已知函数f(x)=x^2-2x+3，")
            for k in range(22):
                d.line(f"这是第一题的第{k + 1}行正文，内容较长以便占满整页的高度。")
        else:
            d.line("(2) 求f(x)在区间[0,3]上的最大值。")
            d.line("2.（12分）已知数列{a_n}满足a_1=1。")
            d.line("(1) 求a_2的值。")
        d._y[0] = 800
        d.line(f"第{page + 1}页 共2页", size=9)
    plan = s.run_paper(tmp_path, [d.pdf()]).plan
    assert [q.label for q in plan.questions] == ["1", "2"]
    q1 = plan.questions[0]
    assert [r.page for r in q1.regions] == [0, 1] and "cross_page" in q1.flags
    assert q1.text.endswith("(2)求f(x)在区间[0,3]上的最大值。")
    assert "期中考试" not in q1.text and "共2页" not in q1.text and "期中考试" not in plan.questions[1].text


# ---------------------------------------------------------------- answers never in a question (acceptance 3)


def answer_line_ids(plan, layouts) -> set[str]:
    """Every line the plan itself calls an answer: inline answer lines and the answer zone."""
    ids = {lid for r in plan.answer_zone for lid in r.lines}
    for q in plan.questions:
        ids |= set(q.answer_lines)
    return ids


def assert_no_leak(run, answer_texts: list[str] | None = None) -> int:
    """Questions' text and material anchors hold no answer line; in every crop the answer lines' pixels are white.
    Returns the number of answer lines checked."""
    plan, layouts = run.plan, run.layouts
    answers = answer_line_ids(plan, layouts)
    by_id = {ln.id: (n, ln) for n, lay in layouts.items() for ln in lay.lines}
    images = {}
    for n in layouts:
        with Image.open(run.papers.page_image(run.pid, n)) as im:
            images[n] = im.convert("RGB")
    for q in plan.questions:
        own = [lid for r in q.regions for lid in r.lines if lid not in set(q.answer_lines)]
        assert not set(own) & answers, q.label
        texts = [by_id[i][1].text for i in answers]
        for t in texts + list(answer_texts or []):
            if len(t) >= 8:  # shorter answer lines (「实验结果」) may well be words of the stem
                assert t not in q.text, (q.label, "answer text in the question")
        for marker in ("【答案】", "【解析】", "参考答案"):
            assert marker not in q.text
        if not q.regions:
            continue
        cropped = crop_question(q, layouts, images)
        anchor_texts = [ln.text for b in cropped.index.blocks for ln in b.lines]
        assert "\n".join(anchor_texts) == q.text
        assert not set(anchor_texts) & {by_id[i][1].text for i in answers if len(by_id[i][1].text) >= 8}
        canvas = np.asarray(Image.open(io.BytesIO(cropped.png)).convert("L"))
        for lid in answers:
            n, ln = by_id[lid]
            W, H = images[n].size
            quad = np.array(ln.quad, dtype=float).reshape(4, 2) * [W, H]
            c = quad.mean(axis=0)
            inner = quad - np.sign(quad - c) * 3  # names-ok: NumPy API member
            for p in cropped.pieces:
                if p.page != n:
                    continue
                pts = [((x - p.x0) * cropped.scale, (y - p.y0 + p.oy) * cropped.scale) for x, y in inner]
                mask = Image.new("1", (canvas.shape[1], canvas.shape[0]), 0)
                ImageDraw.Draw(mask).polygon(pts, fill=1)
                # only the part of the answer line inside this piece
                piece = Image.new("1", mask.size, 0)
                ImageDraw.Draw(piece).rectangle([0, p.oy * cropped.scale,
                                                 (p.x1 - p.x0) * cropped.scale - 1,
                                                 (p.oy + p.y1 - p.y0) * cropped.scale - 1], fill=1)
                m = np.asarray(mask, dtype=bool) & np.asarray(piece, dtype=bool)
                if m.any():
                    assert canvas[m].min() >= 250, (q.label, lid, "answer ink in the material")
    return len(answers)


def test_answers_never_in_question_synthetic(sample, tmp_path):
    d, run = sample
    assert assert_no_leak(run, ["a_n=2n，S_n=n^2+n", "增区间(-∞,-1)，(1,+∞)"]) == 6
    scan = _synth().scan(d.pdf(), angle=0.8)
    srun = _synth().run_paper(tmp_path, scan)
    assert assert_no_leak(srun) >= 4
    assert len(srun.plan.questions) == 8


# ---------------------------------------------------------------- WP9-D's generated papers (acceptance 2 and 3)


def _load_tool(name: str):
    path = TOOLS / f"{name}.py"
    if not path.is_file():
        return None
    mod_name = f"_wp9d_{name}"
    if mod_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(mod_name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[mod_name]


@pytest.fixture(scope="module")
def generated():
    make, score = _load_tool("make_papers"), _load_tool("split_score")
    if make is None or score is None:
        pytest.skip("WP9-D's fixtures/tools/make_papers.py or split_score.py is not in the tree yet")
    try:
        papers = make.generate(log=lambda *_: None)
    except make.Unavailable as e:  # no Chrome / node / playwright-core / font
        pytest.skip(f"synthetic papers cannot be generated here: {e}")
    if not papers:
        pytest.skip("no paper specs in fixtures/papers/specs")
    return papers, score


def _import(tmp: Path, files: list[Path], pid: str):
    return _synth().run_paper(tmp, [f.read_bytes() for f in files], pid=pid)


def _check(variant: str, generated, tmp_path_factory):
    papers, score = generated
    results, leaks, timings = [], 0, []
    for k, (name, p) in enumerate(papers.items()):
        if variant == "pdf":
            files, truth = [p.pdf], p.truth
        else:
            if not p.scan_pdf or not p.scan_pdf.is_file():
                continue
            files, truth = [p.scan_pdf], p.scan_truth
        t0 = time.perf_counter()
        run = _import(tmp_path_factory.mktemp(f"{variant}{k}"), files, f"pp{k:012x}")
        timings.append((time.perf_counter() - t0) / max(len(run.layouts), 1))
        r = score.score(run.plan.model_dump(), truth, {n: lay.model_dump() for n, lay in run.layouts.items()})
        leaks += r["answer_leaks"] + r["name_leaks"]
        assert_no_leak(run)
        if p.acceptance:
            results.append(r)
    assert leaks == 0
    if not results:
        pytest.skip(f"no acceptance papers with a {variant} variant")
    summary = score.aggregate(results)
    report = os.environ.get("LT_SPLIT_REPORT")
    if report:
        Path(report).write_text(json.dumps({"variant": variant, "summary": summary, "per_page_s": timings,
                                            "papers": [{k: v for k, v in r.items() if not k.startswith("_")}
                                                       for r in results]}, ensure_ascii=False, indent=1))
    assert score.check(summary, variant) == [], summary
    return summary


def test_generated_papers_meet_the_acceptance_bar(generated, tmp_path_factory):
    """§10.1 item 2 (text-layer PDFs): boundary F1 ≥ 0.98, numbers, sections, types, scores exact, parts and options
    ≥ 95%; item 3: no answer line in any question or material. The bar is the one in split_score.THRESHOLDS."""
    papers, _ = generated
    if len(papers) < 12:
        print(f"only {len(papers)} of the 12 planned papers exist")
    _check("pdf", generated, tmp_path_factory)


def test_generated_scans_meet_the_acceptance_bar(generated, tmp_path_factory):
    """§10.1 item 2, scanned variants: boundary F1 ≥ 0.92, figures ≥ 0.9; no answer and no name leaks."""
    _check("scan", generated, tmp_path_factory)
