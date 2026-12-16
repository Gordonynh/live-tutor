"""Review edits of a split (V09-ARCH §3.7, §10.3 acceptance 1; ``ingest.edit``): merge, split, recrop, mark an
answer, redact and relabel, one case each, give exactly the hand-built expected ``SplitPlan``; bad edits are refused
with their index; untouched questions stay byte-identical; the route answers the plan or 422 ``bad_edit``.

The paper is synthetic (two single-column pages of hand-made ``PageLayout`` lines), so nothing here reads a PDF or
runs OCR. Every expected plan is the base plan with the change written out by hand.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from contracts import AnchorChar
from contracts.library import (LayoutFigure, LayoutLine, PageLayout, PageSplitInfo, SplitEdit, SplitEditApply,
                               SplitPlan)
from ingest import app as app_module
from ingest.edit import EditError, apply_edits

PID = "pp00000000e001"
EDITS = TypeAdapter(list[SplitEdit])

# (id, text, kind, y): one line every 0.06 of the page height, x from 0.1 to 0.1 + 0.02 per char
PAGE0 = [
    ("p0.L1", "1．求函数f(x)=x^2的最小值。", "qstart", 0.10),
    ("p0.L2", "【答案】0", "answer_inline", 0.16),
    ("p0.L3", "2．已知a=1，b=2，", "qstart", 0.22),
    ("p0.L4", "求a+b的值。", "text", 0.28),
    ("p0.L5", "3．解方程x+1=2。", "qstart", 0.34),
    ("p0.L6", "4．计算1+1。", "qstart", 0.40),
    ("p0.L7", "5．已知函数f(x)=2x，", "qstart", 0.46),
    ("p0.L8", "求f(3)。", "text", 0.52),
]
PAGE1 = [
    ("p1.L1", "6．以及f(4)的值。", "qstart", 0.10),
    ("p1.L2", "7．计算2+2。", "qstart", 0.16),
    ("p1.L3", "提示：先算括号。", "text", 0.22),
    ("p1.L4", "作答：x=4 某同学", "text", 0.28),
]
FIG0 = ("p0.fig1", (0.6, 0.21, 0.8, 0.29))  # beside question 2


def line(lid: str, text: str, kind: str, y: float) -> LayoutLine:
    w = 0.02
    chars = [AnchorChar(c=c, q=(0.1 + i * w, y, 0.1 + (i + 1) * w, y, 0.1 + (i + 1) * w, y + 0.03, 0.1 + i * w, y + 0.03),
                        conf=1.0) for i, c in enumerate(text)]
    x1 = round(0.1 + len(text) * w, 5)
    return LayoutLine(id=lid, text=text, quad=(0.1, y, x1, y, x1, y + 0.03, 0.1, y + 0.03), chars=chars, conf=1.0,
                      column=0, kind=kind)


def layouts() -> list[PageLayout]:
    out = []
    for n, rows in ((0, PAGE0), (1, PAGE1)):
        figs = [LayoutFigure(id=FIG0[0], rect=FIG0[1], column=0)] if n == 0 else []
        out.append(PageLayout(page=n, w=1000, h=1400, source="pdf_text", skew=0.0, columns=[(0.05, 0.05, 0.95, 0.95)],
                              lines=[line(*r) for r in rows], figures=figs, redacted=0, confidence=1.0))
    return out


def box(*ids: str) -> list[float]:
    """The union box of lines, as the splitter writes it (rounded to 5 places)."""
    rows = {r[0]: r for r in PAGE0 + PAGE1}
    x0, y0 = 0.1, min(rows[i][3] for i in ids)
    x1 = max(round(0.1 + len(rows[i][1]) * 0.02, 5) for i in ids)
    y1 = max(rows[i][3] + 0.03 for i in ids)
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def base() -> dict:
    """Revision 3 as the rule splitter would have written it (by hand): question 3 swallowed 「4．」, 「6．」 at the top
    of page 1 cut question 5 in two, 「提示」 and the student's working are question lines of question 7."""
    q = lambda key, label, regions, text, **kw: {  # noqa: E731
        "key": key, "label": label, "section": None, "qtype": kw.pop("qtype", "answer"), "score": None, "text": text,
        "regions": regions, "figures": kw.pop("figures", []), "parts": [], "options": [],
        "answer_lines": kw.pop("answer_lines", []), "masks": [], "answer": kw.pop("answer", None),
        "confidence": kw.pop("confidence", 0.62), "flags": kw.pop("flags", [])}
    r = lambda page, lines, rect=None: {"page": page, "rect": rect or box(*lines), "lines": lines}  # noqa: E731
    return {
        "paper_id": PID, "rev": 3, "author": "rule",
        "pages": [{"n": 0, "confidence": 0.62, "flags": ["gap"]}, {"n": 1, "confidence": 0.62, "flags": ["gap"]}],
        "sections": [{"ord": 0, "label": "一、解答题", "qtype": "answer", "score_each": None, "line": None}],
        "questions": [
            q("q1", "1", [r(0, ["p0.L1", "p0.L2"])], "1．求函数f(x)=x^2的最小值。", answer_lines=["p0.L2"],
              answer={"text": "【答案】0", "source": "inline", "lines": ["p0.L2"]}),
            q("q2", "2", [r(0, ["p0.L3", "p0.L4"], [0.1, 0.22, 0.8, 0.31])], "2．已知a=1，b=2，\n求a+b的值。",
              figures=["p0.fig1"]),
            q("q3", "3", [r(0, ["p0.L5", "p0.L6"])], "3．解方程x+1=2。\n4．计算1+1。"),
            q("q4", "5", [r(0, ["p0.L7", "p0.L8"])], "5．已知函数f(x)=2x，\n求f(3)。", flags=["gap"]),
            q("q5", "6", [r(1, ["p1.L1"])], "6．以及f(4)的值。"),
            q("q6", "7", [r(1, ["p1.L2", "p1.L3", "p1.L4"])], "7．计算2+2。\n提示：先算括号。\n作答：x=4 某同学", flags=["gap"]),
        ],
        "ignored": [], "answer_zone": [],
    }


def plan() -> SplitPlan:
    return SplitPlan.model_validate(base())


def expected(change) -> dict:
    """The base plan as revision 7 (user, from 3) with ``change(dict)`` applied by hand."""
    d = base()
    d.update(rev=7, author="user", base_rev=3)
    change(d)
    return SplitPlan.model_validate(d).model_dump(mode="json")


def run(*edits: dict) -> dict:
    return apply_edits(plan(), EDITS.validate_python(list(edits)), layouts(), 7).model_dump(mode="json")


def qd(d: dict, key: str) -> dict:
    return next(q for q in d["questions"] if q["key"] == key)


# ---------------------------------------------------------------- one case of each edit (acceptance 1)


def test_merge_joins_the_question_cut_over_the_page():
    def change(d):
        q4, q5 = qd(d, "q4"), qd(d, "q5")
        q4["regions"] += q5["regions"]
        q4["text"] = "5．已知函数f(x)=2x，\n求f(3)。\n6．以及f(4)的值。"
        q4["flags"] = ["cross_page", "gap"]
        d["questions"].remove(q5)

    assert run({"op": "merge", "question": "q4", "next": "q5"}) == expected(change)


def test_split_cuts_before_the_swallowed_number():
    def change(d):
        q3 = qd(d, "q3")
        q3["regions"] = [{"page": 0, "rect": box("p0.L5"), "lines": ["p0.L5"]}]
        q3["text"] = "3．解方程x+1=2。"
        new = dict(q3, key="q3s1", label="4", text="4．计算1+1。",
                   regions=[{"page": 0, "rect": box("p0.L6"), "lines": ["p0.L6"]}])
        d["questions"].insert(3, new)

    assert run({"op": "split", "question": "q3", "before": "p0.L6"}) == expected(change)


def test_recrop_moves_the_lines_inside_and_ignores_the_ones_left_out():
    # question 2's box dragged down over question 3's first line, its top edge below 「2．」
    rect = [0.1, 0.27, 0.8, 0.37]

    def change(d):
        q2, q3 = qd(d, "q2"), qd(d, "q3")
        q2["regions"] = [{"page": 0, "rect": rect, "lines": ["p0.L4", "p0.L5"]}]
        q2["text"] = "求a+b的值。\n3．解方程x+1=2。"
        q2["figures"] = []  # the figure's centre (y 0.25) is outside the new box
        q3["regions"] = [{"page": 0, "rect": box("p0.L5", "p0.L6"), "lines": ["p0.L6"]}]
        q3["text"] = "4．计算1+1。"
        d["ignored"] = ["p0.L3", "p0.fig1"]

    assert run({"op": "recrop", "question": "q2", "region": 0, "page": 0, "rect": rect}) == expected(change)


def test_mark_a_line_as_answer():
    def change(d):
        q6 = qd(d, "q6")
        q6["answer_lines"] = ["p1.L3"]
        q6["answer"] = {"text": "提示：先算括号。", "source": "inline", "lines": ["p1.L3"]}
        q6["text"] = "7．计算2+2。\n作答：x=4 某同学"

    assert run({"op": "mark", "lines": ["p1.L3"], "to": "answer", "question": "q6"}) == expected(change)


def test_redact_masks_and_drops_the_working_from_the_text():
    rect = [0.08, 0.27, 0.6, 0.32]

    def change(d):
        q6 = qd(d, "q6")
        q6["masks"] = [{"page": 1, "rect": rect}]
        q6["regions"][0]["lines"] = ["p1.L2", "p1.L3"]
        q6["text"] = "7．计算2+2。\n提示：先算括号。"
        d["ignored"] = ["p1.L4"]

    assert run({"op": "redact", "page": 1, "rect": rect}) == expected(change)


def test_relabel_changes_number_and_type_only():
    def change(d):
        q4 = qd(d, "q4")
        q4["label"], q4["qtype"], q4["section"] = "4", "blank", 0

    assert run({"op": "relabel", "question": "q4", "label": "4", "qtype": "blank", "section": 0}) == expected(change)


# ---------------------------------------------------------------- more behaviour


def test_untouched_questions_are_byte_identical_and_confirm_sets_confidence():
    before = plan()
    after = apply_edits(before, EDITS.validate_python([{"op": "mark", "lines": ["p1.L3"], "to": "answer",
                                                        "question": "q6"}]), layouts(), 7)
    for q in before.questions[:5]:
        assert next(x for x in after.questions if x.key == q.key).model_dump_json() == q.model_dump_json()
    out = apply_edits(before, EDITS.validate_python([{"op": "confirm", "pages": [1]}]), layouts())
    assert out.rev == 4 and out.base_rev == 3 and out.author == "user"
    assert [(p.n, p.confidence, p.flags) for p in out.pages] == [(0, 0.62, ["gap"]), (1, 1.0, [])]
    assert [q.confidence for q in out.questions] == [0.62, 0.62, 0.62, 0.62, 1.0, 1.0]
    assert out.questions[0] == before.questions[0]


def test_edits_apply_in_order_on_each_others_result():
    out = run({"op": "split", "question": "q3", "before": "p0.L6"},
              {"op": "relabel", "question": "q3s1", "qtype": "blank"},
              {"op": "merge", "question": "q4", "next": "q5"},
              {"op": "mark", "lines": ["p0.L3", "p0.L4"], "to": "ignore"},
              {"op": "confirm", "pages": [0, 1]})
    keys = [(q["key"], q["label"], q["qtype"]) for q in out["questions"]]
    assert keys == [("q1", "1", "answer"), ("q2", "2", "answer"), ("q3", "3", "answer"), ("q3s1", "4", "blank"),
                    ("q4", "5", "answer"), ("q6", "7", "answer")]
    q2 = qd(out, "q2")  # only its figure is left
    assert q2["text"] == "" and q2["figures"] == ["p0.fig1"] and q2["regions"][0]["lines"] == []
    assert out["ignored"] == ["p0.L3", "p0.L4"]


def test_marking_lines_of_another_question_moves_them_and_answers_stay_out_of_text():
    out = run({"op": "mark", "lines": ["p0.L2"], "to": "question", "question": "q1"})
    assert qd(out, "q1")["text"] == "1．求函数f(x)=x^2的最小值。\n【答案】0" and qd(out, "q1")["answer"] is None
    with pytest.raises(EditError, match="q5 would have no question lines"):  # q5's only line taken: merge instead
        run({"op": "recrop", "question": "q6", "region": 0, "page": 1, "rect": [0.05, 0.05, 0.9, 0.36]})
    # an answer line taken over by a recrop stays an answer line
    out = run({"op": "recrop", "question": "q2", "region": 0, "page": 0, "rect": [0.05, 0.155, 0.85, 0.31]})
    q2 = qd(out, "q2")
    assert q2["answer_lines"] == ["p0.L2"] and "【答案】" not in q2["text"]


def test_a_new_region_on_a_page_the_splitter_missed():
    rect = [0.05, 0.27, 0.9, 0.32]
    out = run({"op": "recrop", "question": "q4", "region": None, "page": 1, "rect": rect})
    q4 = qd(out, "q4")
    assert q4["regions"][1] == {"page": 1, "rect": rect, "lines": ["p1.L4"]}
    assert q4["text"].endswith("\n作答：x=4 某同学") and "cross_page" in q4["flags"]
    assert qd(out, "q6")["text"] == "7．计算2+2。\n提示：先算括号。"


@pytest.mark.parametrize("edit, index, needle", [
    ({"op": "merge", "question": "q3", "next": "q5"}, 0, "right after"),
    ({"op": "merge", "question": "q9", "next": "q1"}, 0, "no question q9"),
    ({"op": "split", "question": "q3", "before": "p0.L5"}, 0, "first line"),
    ({"op": "split", "question": "q3", "before": "p0.L7"}, 0, "not a question line"),
    ({"op": "split", "question": "q1", "before": "p0.L2"}, 0, "not a question line"),
    ({"op": "mark", "lines": ["p3.L1"], "to": "ignore"}, 0, "no line p3.L1"),
    ({"op": "mark", "lines": ["p1.L1"], "to": "ignore"}, 0, "q5 would have no question lines"),
    ({"op": "recrop", "question": "q1", "region": 4, "page": 0, "rect": [0.1, 0.1, 0.2, 0.2]}, 0, "no region 4"),
    ({"op": "recrop", "question": "q1", "region": 0, "page": 1, "rect": [0.1, 0.1, 0.2, 0.2]}, 0, "not on page 1"),
    ({"op": "redact", "page": 5, "rect": [0.1, 0.1, 0.2, 0.2]}, 0, "no page 5"),
    ({"op": "relabel", "question": "q1", "section": 3}, 0, "no section 3"),
    ({"op": "confirm", "pages": [0, 2]}, 0, "no page 2"),
])
def test_bad_edits_are_refused_with_their_index(edit, index, needle):
    with pytest.raises(EditError) as err:
        run(edit)
    assert err.value.index == index and needle in str(err.value)
    with pytest.raises(EditError) as err:
        run({"op": "confirm", "pages": [0]}, edit)
    assert err.value.index == 1


def test_a_split_figure_follows_its_half():
    # question 2 cut before its second line (top 0.28): the figure's centre (y 0.25) is above it, so it stays
    out = run({"op": "split", "question": "q2", "before": "p0.L4", "label": "2b"})
    assert qd(out, "q2")["figures"] == ["p0.fig1"] and qd(out, "q2s1")["figures"] == []
    assert qd(out, "q2s1")["label"] == "2b" and qd(out, "q2s1")["text"] == "求a+b的值。"


def test_new_keys_never_reuse_a_base_key():
    p = base()
    p["questions"][3]["key"] = "q3s1"  # a base key that the split would otherwise take
    out = apply_edits(SplitPlan.model_validate(p), EDITS.validate_python([{"op": "split", "question": "q3",
                                                                           "before": "p0.L6"}]), layouts(), 7)
    assert [q.key for q in out.questions][2:5] == ["q3", "q3s2", "q3s1"]


# ---------------------------------------------------------------- the route


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LT_DATA_DIR", str(tmp_path))
    d = tmp_path / "papers" / PID / "layout"
    d.mkdir(parents=True)
    for lay in layouts():
        (d / f"{lay.page}.json").write_text(lay.model_dump_json(), encoding="utf-8")
    return TestClient(app_module.app)  # no lifespan: the OCR models are not loaded


def test_route_answers_the_new_plan(client):
    body = SplitEditApply(plan=plan(), edits=EDITS.validate_python([{"op": "merge", "question": "q4", "next": "q5"}]),
                          rev=9)
    r = client.post(f"/papers/{PID}/edit", content=body.model_dump_json(), headers={"content-type": "application/json"})
    assert r.status_code == 200
    out = SplitPlan.model_validate_json(r.content)
    assert out.rev == 9 and out.base_rev == 3 and [q.key for q in out.questions] == ["q1", "q2", "q3", "q4", "q6"]


def test_route_refuses_a_bad_edit_with_its_index(client):
    body = {"plan": base(), "edits": [{"op": "confirm", "pages": [0]}, {"op": "merge", "question": "q1", "next": "q3"}]}
    r = client.post(f"/papers/{PID}/edit", content=json.dumps(body), headers={"content-type": "application/json"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["reason"] == "bad_edit" and detail["index"] == 1 and detail["message"].startswith("edit 1:")
    other = {"plan": {**base(), "paper_id": "pp00000000e002"}, "edits": [{"op": "mark", "lines": ["p0.L1"],
                                                                         "to": "ignore"}]}
    r = client.post(f"/papers/{PID}/edit", content=json.dumps(other), headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "paper_mismatch"
    r = client.post("/papers/pp00000000e002/edit", content=json.dumps(other), headers={"content-type": "application/json"})
    assert r.status_code == 422 and "no line p0.L1" in r.json()["detail"]["message"]  # no layouts: unknown lines
