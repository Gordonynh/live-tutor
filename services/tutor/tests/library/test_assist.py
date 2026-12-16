"""WP9-J: the model pass over low-confidence pages and model tagging (docs/V09-ARCH.md §3.6, §4.4, §6.4; acceptance 2
of §10.3).

The sample paper is ``s13-messy`` (missing, reversed and repeated numbers, 「2.5 m/s」 at a line start): its page is
built here from the spec (``fixtures/papers/specs/s13-messy.json``, so nothing needs Chrome), and from the generated
truth (``fixtures/papers/.gen/s13-messy/``) too when it is there. The deterministic split is the real one
(``services/ingest/ingest/split.py``, pure Python), the score is ``fixtures/tools/split_score.py``. The model is the
scripted ``paper_split`` / ``paper_split_bad`` / ``paper_tag`` (``tutor.testing.scenarios_v09``) behind ``FakeHub``.
"""

from __future__ import annotations

import importlib
import json
import logging
import shutil
import sys
from pathlib import Path

import pytest
from contracts.library import (ASSIST_CONFIDENCE, ImportOptions, PageLayout, PageSplitInfo, RasterPage, SplitPlan,
                               SplitQuestion, SplitRegion, SplitSection)

from tutor.library import assist
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore
from tutor.modelport import ModelRequest
from tutor.prep.config import repo_root
from tutor.providers import REQUEST_ROLE
from tutor.testing import scenarios_v09 as sc
from tutor.testing.fakes import FakeChat, FakeHub

ROOT = repo_root()
SPEC = ROOT / "fixtures" / "papers" / "specs" / "s13-messy.json"
GEN = ROOT / "fixtures" / "papers" / ".gen" / "s13-messy" / "s13-messy.truth.json"
PID = "pp0123456789ab"
VISION = {"vision": ("mock", "mock-vl")}


def _module(path: Path, name: str):
    sys.path.insert(0, str(path))
    try:
        return importlib.import_module(name)
    except ImportError as e:
        pytest.skip(f"{name} not importable here ({type(e).__name__})")
    finally:
        sys.path.remove(str(path))


@pytest.fixture(scope="module")
def rule_split():
    return _module(ROOT / "services" / "ingest", "ingest.split").split


@pytest.fixture(scope="module")
def split_score():
    return _module(ROOT / "fixtures" / "tools", "split_score")


# ---------------------------------------------------------------- synthetic pages


def spec_truth(spec: dict) -> dict:
    """A one-column A4 page of a spec in the truth format (``lt-paper-truth@1``: lines with id / text / rect / kind /
    role / owner, figures, and the plan), laid out top to bottom like the generator does."""
    lines: list[dict] = []
    figures: list[dict] = []
    plan_qs: list[dict] = []
    y = 0.05

    def add(text: str, kind: str, role: str, owner: str | None, x0: float = 0.07) -> str:
        nonlocal y
        lid = f"p0.L{len(lines) + 1}"
        lines.append({"id": lid, "text": text, "rect": [x0, round(y, 4), min(0.93, x0 + 0.014 * len(text)),
                                                         round(y + 0.018, 4)],
                      "column": None if role == "title" else 0, "kind": kind, "role": role, "owner": owner})
        y += 0.03
        return lid

    add(spec["title"], "title", "title", None, x0=0.4)
    qs = [q for s in spec["sections"] for q in s["questions"]]
    for i, q in enumerate(qs):
        key = f"q{i + 1}"
        ids, body = [], []
        for j, part in enumerate(f"{q['n']}．{q['stem']}".split("\n")):
            ids.append(add(part, "qstart" if j == 0 else "text", "stem", key))
            body.append(part)
        opts = q.get("options") or []
        for j in range(0, len(opts), 2):
            text = " ".join(f"{'ABCD'[j + t]}．{o}" for t, o in enumerate(opts[j:j + 2]))
            ids.append(add(text, "option", "option", key))
            body.append(text)
        for j, part in enumerate(q.get("parts") or []):
            text = f"({j + 1}){part}"
            ids.append(add(text, "part", "part", key))
            body.append(text)
        figs = []
        if q.get("figure"):
            fid = f"p0.fig{len(figures) + 1}"
            box = [0.39, round(y, 4), 0.61, round(y + 0.08, 4)]
            figures.append({"id": fid, "rect": box, "box": box, "column": 0, "owner": key})
            figs.append(fid)
            y += 0.1
        ans = add(f"【答案】{q['answer']}", "answer_inline", "answer", key)
        rect = [0.07, lines[int(ids[0].split("L")[1]) - 1]["rect"][1], 0.93, y]
        plan_qs.append({"key": key, "label": str(q["n"]), "section": None, "qtype": q.get("qtype", "choice"), "score": None,
                        "text": "\n".join(body), "regions": [{"page": 0, "rect": rect, "lines": ids + [ans]}],
                        "figures": figs, "answer_lines": [ans], "confidence": 1.0})
    page = {"n": 0, "w": 794, "h": 1123, "columns": [[0.07, 0.04, 0.93, 0.96]], "lines": lines, "figures": figures}
    return {"format": "lt-paper-truth@1", "name": spec["name"], "names": [], "pages": [page],
            "plan": {"paper_id": spec["name"], "rev": 1, "author": "user", "pages": [{"n": 0, "confidence": 1.0}],
                     "sections": [], "questions": plan_qs}}


def layouts_of(truth: dict) -> list[PageLayout]:
    out = []
    for p in truth["pages"]:
        lines = []
        for ln in p["lines"]:
            x0, y0, x1, y1 = ln["rect"]
            t = ln["text"]
            w = (x1 - x0) / max(len(t), 1)
            chars = [{"c": c, "q": [x0 + i * w, y0, x0 + (i + 1) * w, y0, x0 + (i + 1) * w, y1, x0 + i * w, y1],
                      "conf": 1.0} for i, c in enumerate(t)]
            lines.append({"id": ln["id"], "text": t, "quad": [x0, y0, x1, y0, x1, y1, x0, y1], "chars": chars,
                          "conf": 1.0, "column": ln["column"], "kind": ln["kind"]})
        figs = [{"id": f["id"], "rect": f["rect"], "column": f["column"]} for f in p["figures"]]
        out.append(PageLayout.model_validate({"page": p["n"], "w": int(p["w"]), "h": int(p["h"]), "source": "pdf_text",
                                              "skew": 0, "columns": p["columns"], "lines": lines, "figures": figs,
                                              "confidence": 1.0}))
    return out


def simple_layout(n: int, label: str, extra: int = 1) -> PageLayout:
    rows = [(f"{label}．求函数的值", "qstart")] + [(f"续写第{k}行", "text") for k in range(extra)] + \
        [("【答案】1", "answer_inline")]
    return rows_layout(n, rows)


def rows_layout(n: int, rows: list[tuple[str, str]]) -> PageLayout:
    lines = []
    for k, (t, kind) in enumerate(rows):
        y = 0.1 + 0.04 * k
        lines.append({"id": f"p{n}.L{k + 1}", "text": t, "quad": [0.1, y, 0.8, y, 0.8, y + 0.02, 0.1, y + 0.02],
                      "chars": [{"c": c, "q": [0.1, y, 0.1, y, 0.1, y + 0.02, 0.1, y + 0.02], "conf": 1.0} for c in t],
                      "conf": 1.0, "column": 0, "kind": kind})
    return PageLayout.model_validate({"page": n, "w": 800, "h": 1100, "source": "ocr", "skew": 0,
                                      "columns": [[0.05, 0.05, 0.95, 0.95]], "lines": lines, "figures": [],
                                      "confidence": 0.9})


def simple_plan(layouts: list[PageLayout], conf: float = 0.5) -> SplitPlan:
    qs = []
    for lay in layouts:
        ids = [ln.id for ln in lay.lines]
        qs.append(SplitQuestion(key=f"q{lay.page + 1}", label=str(lay.page + 1), qtype="answer",
                                text="\n".join(ln.text for ln in lay.lines[:-1]),
                                regions=[SplitRegion(page=lay.page, rect=(0.1, 0.1, 0.8, 0.3), lines=ids[:-1])],
                                confidence=conf))
    return SplitPlan(paper_id=PID, rev=1, author="rule", pages=[PageSplitInfo(n=lay.page, confidence=conf)
                                                                  for lay in layouts], sections=[], questions=qs)


# ---------------------------------------------------------------- a paper in a library


class Paper:
    def __init__(self, data_dir: Path, layouts: list[PageLayout], plan: SplitPlan) -> None:
        self.data_dir = data_dir
        self.store = LibraryStore(LibraryDB(data_dir / "library.db"))
        self.store.db.ensure()
        self.store.create_paper(PID, title="样卷", source="upload", sha="ab" * 32, files=[], items=[], bid="ib0")
        self.store.add_pages(PID, "ab" * 32, [RasterPage(n=lay.page, file_page=lay.page, w=lay.w, h=lay.h,
                                                         text_layer=True) for lay in layouts], "ib0", 0)
        folder = data_dir / "papers" / PID / "layout"
        folder.mkdir(parents=True)
        for lay in layouts:
            (folder / f"{lay.page}.json").write_text(lay.model_dump_json(), encoding="utf-8")
            self.store.set_page(PID, lay.page, status="done")
        self.store.save_split(plan)
        self.layouts = {lay.page: lay for lay in layouts}

    def revisions(self) -> list[tuple[int, str]]:
        with self.store.db.connect() as conn:
            return [(r["rev"], r["author"]) for r in conn.execute(
                "SELECT rev, author FROM split_revisions WHERE paper_id = ? ORDER BY rev", (PID,))]

    def edits(self) -> list[tuple[int, int, str]]:
        with self.store.db.connect() as conn:
            return [(r["rev"], r["base_rev"], r["edits_json"]) for r in conn.execute(
                "SELECT rev, base_rev, edits_json FROM split_edits WHERE paper_id = ?", (PID,))]

    def spend(self) -> list[tuple[str, str, float, str]]:
        with self.store.db.connect() as conn:
            return [(r["scope"], r["ref"], r["amount"], r["unit"]) for r in conn.execute("SELECT * FROM spend")]


def split_chat(bad: bool = False) -> FakeChat:
    return FakeChat(lambda req: sc.answer_split(req.system, req.messages[-1].text, bad=bad))


def s13_sources() -> list[str]:
    return ["spec", "gen"]


def truth_for(source: str) -> dict:
    if source == "gen":
        if not GEN.is_file():
            pytest.skip("fixtures/papers/.gen not generated (scripts/py-ingest python fixtures/tools/make_papers.py)")
        return json.loads(GEN.read_text(encoding="utf-8"))
    return spec_truth(json.loads(SPEC.read_text(encoding="utf-8")))


# ================================================================ roles, prompts, scenarios


def test_request_roles_and_prompts():
    assert REQUEST_ROLE["split"] == "vision" and REQUEST_ROLE["tag"] == "task"
    for role in ("split", "tag"):
        ModelRequest(role=role, system="", messages=[])  # the literal accepts both
    p, t = assist.prompt("split"), assist.prompt("tag")
    assert (p.id, p.role, t.id, t.role) == ("split@v1", "vision", "tag@v1", "task")
    assert assist.SPLIT_MARKER in p.render() and assist.TAG_MARKER in t.render()
    assert sc.SPLIT_MARKER == assist.SPLIT_MARKER and sc.TAG_MARKER == assist.TAG_MARKER
    assert (assist.PROMPTS_DIR / "split.v1.md").is_file() and "prep" not in assist.PROMPTS_DIR.parts


def test_scenarios_register_with_the_protocol_mock(monkeypatch):
    from tutor.testing import scenarios

    for name in ("paper_split", "paper_split_bad", "paper_tag"):
        monkeypatch.delitem(scenarios.SCENARIOS, name, raising=False)
    table: dict = {}
    sc.register(table)
    assert set(table) == {"paper_split", "paper_split_bad", "paper_tag"}
    for name, entry in table.items():
        monkeypatch.setitem(scenarios.SCENARIOS, name, entry)
    lay = simple_layout(0, "1")
    plan = simple_plan([lay])
    user = assist.page_message(lay, plan, image=False)
    body = {"messages": [{"role": "system", "content": assist.prompt("split").render()},
                         {"role": "user", "content": [{"type": "text", "text": user}]}]}
    reply = scenarios.combined(["cube", "paper_split"])
    got = json.loads(reply(body))
    assert got["questions"][0]["label"] == "1" and got["questions"][0]["answers"] == ["p0.L3"]
    anthropic = {"system": assist.prompt("split").render(), "messages": [{"role": "user", "content": user}]}
    assert json.loads(table["paper_split_bad"]["reply"](anthropic))["questions"][0]["lines"][-1] == "p0.L999"


# ================================================================ acceptance 2 of §10.3


@pytest.mark.parametrize("source", s13_sources())
async def test_low_confidence_page_goes_through_the_model_and_f1_reaches_098(tmp_path, source, rule_split,
                                                                            split_score, caplog):
    truth = truth_for(source)
    layouts = layouts_of(truth)
    rule = rule_split(layouts, PID, 1)
    lays = {lay.page: json.loads(lay.model_dump_json()) for lay in layouts}
    before = split_score.score(json.loads(rule.model_dump_json()), truth, lays)
    assert rule.pages[0].confidence < assist.REVIEW_BELOW  # the messy page is 「待校对」
    assert before["boundary_f1"] < 0.98
    paper = Paper(tmp_path, layouts, rule)
    chat = split_chat()
    hub = FakeHub(VISION, chat=chat)
    caplog.set_level(logging.DEBUG)
    plan = await assist.auto_assist(paper.store, hub, "ib1", PID)
    assert plan is not None and len(chat.calls) == 1
    after = split_score.score(json.loads(plan.model_dump_json()), truth, lays)
    print(f"{source}: boundary F1 {before['boundary_f1']:.3f} (rule) -> {after['boundary_f1']:.3f} (model pass)")
    assert after["boundary_f1"] >= 0.98 and after["answer_leaks"] == 0
    assert [q.label for q in plan.questions] == [q["label"] for q in truth["plan"]["questions"]]
    assert (plan.rev, plan.author, plan.base_rev) == (2, "model", 1)
    assert plan.pages[0].confidence == ASSIST_CONFIDENCE and plan.pages[0].flags == []
    # through the store: the revision is current, the page left 「待校对」, one split_edits row
    assert paper.store.split(PID) == plan and paper.store.paper_row(PID)["split_rev"] == 2
    assert paper.store.pages(PID)[0]["confidence"] == ASSIST_CONFIDENCE
    assert paper.revisions() == [(1, "rule"), (2, "model")] and paper.edits() == [(2, 1, "[]")]
    assert all("【答案】" not in q.text for q in plan.questions)
    figured = [q for q in plan.questions if q.figures]
    assert [q.label for q in figured] == [q["label"] for q in truth["plan"]["questions"] if q["figures"]]
    # the request: split@v1 to the vision model, the line table, no question text in any log line
    req = chat.calls[0]
    assert req.model == "mock-vl" and assist.SPLIT_MARKER in req.system and "<lines>" in req.messages[0].text
    assert paper.spend() and all(s[0] == "split" and s[1] == PID for s in paper.spend())
    texts = [ln["text"] for p in truth["pages"] for ln in p["lines"]]
    for rec in caplog.records:
        msg = rec.getMessage()
        assert not any(t[:8] in msg for t in texts if len(t) >= 8)
    # a second automatic run finds nothing below 0.8 (and the plan is no longer the rule's): no call
    assert await assist.auto_assist(paper.store, hub, "ib1", PID) is None and len(chat.calls) == 1


async def test_a_bad_answer_is_rejected_and_the_page_stays_for_review(tmp_path, rule_split):
    layouts = layouts_of(truth_for("spec"))
    rule = rule_split(layouts, PID, 1)
    paper = Paper(tmp_path, layouts, rule)
    chat = split_chat(bad=True)
    hub = FakeHub(VISION, chat=chat)
    plan = await assist.run_assist(paper.store, hub, PID, [0])
    assert len(chat.calls) == 1
    assert plan.rev == 1 and plan.author == "rule" and plan.questions == rule.questions
    assert plan.pages[0].confidence == rule.pages[0].confidence < assist.REVIEW_BELOW
    assert "assist_rejected" in plan.pages[0].flags
    assert paper.store.split(PID).pages[0].flags == plan.pages[0].flags  # recorded on the current revision
    assert paper.revisions() == [(1, "rule")] and paper.edits() == []
    assert paper.store.pages(PID)[0]["confidence"] == rule.pages[0].confidence
    # the automatic pass leaves a rejected page alone
    assert await assist.auto_assist(paper.store, hub, "ib2", PID) is None and len(chat.calls) == 1


def _answer(lay: PageLayout, **change) -> dict:
    out = sc.good_split(assist.page_message(lay, simple_plan([lay]), image=False))
    out.update(change)
    return out


@pytest.mark.parametrize("mutate,code", [
    (lambda a: a["questions"][0]["lines"].append("p0.L99"), "unknown_line"),
    (lambda a: a["questions"][0]["figures"].append("p0.fig9"), "unknown_figure"),
    (lambda a: a["questions"][0]["answers"].append(a["questions"][0]["lines"][0]), "line_twice"),
    (lambda a: a["ignored"].append(a["questions"][0]["lines"][0]), "line_twice"),
    (lambda a: a["questions"].append({"label": "2", "lines": []}), "empty_question"),
    (lambda a: a["questions"][0]["lines"].remove("p0.L3") or a["questions"].insert(0, {"label": "2", "lines": ["p0.L3"]}),
     "order"),
    (lambda a: a["questions"][0].update(label="一道很长的题目文字"), "bad_label"),
    (lambda a: a["questions"][0].update(continues=True), "bad_continues"),
    (lambda a: a["questions"][0].update(section=3), "bad_section"),
    (lambda a: a["questions"][0].update(lines="p0.L1"), "bad_shape"),
])
def test_validation_codes(mutate, code):
    lay = simple_layout(0, "1", extra=2)
    plan = simple_plan([lay])
    raw = _answer(lay)
    assert assist.validate(raw, lay, plan, first_page=True).questions[0].label == "1"
    mutate(raw)
    with pytest.raises(assist.Invalid) as e:
        assist.validate(raw, lay, plan, first_page=True)
    assert e.value.code == code


def test_section_headings_stay_out_and_less_coverage_is_refused():
    lay = simple_layout(0, "1", extra=2)
    plan = simple_plan([lay]).model_copy(update={"sections": [SplitSection(ord=0, label="一、解答题", line="p0.L2")]})
    raw = _answer(lay)
    with pytest.raises(assist.Invalid) as e:  # p0.L2 is the section heading of the plan
        assist.validate(raw, lay, plan, first_page=True)
    assert e.value.code == "fixed_line"
    thin = _answer(lay)
    thin["questions"][0]["lines"] = ["p0.L1"]
    ans = assist.validate(thin, lay, simple_plan([lay]), first_page=True)
    assert assist.coverage_model(lay, simple_plan([lay]), ans) < assist.coverage_rule(lay, simple_plan([lay]))
    with pytest.raises(assist.Invalid):
        assist._json_object("这一页我看不清")


async def test_thirty_pages_per_batch(tmp_path):
    layouts = [simple_layout(n, str(n + 1)) for n in range(35)]
    paper = Paper(tmp_path, layouts, simple_plan(layouts))
    chat = split_chat()
    hub = FakeHub(VISION, chat=chat)
    plan = await assist.auto_assist(paper.store, hub, "ib1", PID)
    assert len(chat.calls) == assist.MAX_PAGES == 30
    assert [p.confidence for p in plan.pages] == [ASSIST_CONFIDENCE] * 30 + [0.5] * 5
    assert assist.batch_used(paper.store, "ib1") == 30
    # the same batch has no pages left; another batch does
    assert await assist.auto_assist(paper.store, hub, "ib1", PID) is None
    assert len(chat.calls) == 30
    # a manual run of 35 pages sends 30 (answer cache cleared: the same page asks the same question)
    shutil.rmtree(tmp_path / "cache")
    chat2 = split_chat()
    await assist.run_assist(paper.store, FakeHub(VISION, chat=chat2), PID, list(range(35)))
    assert len(chat2.calls) == 30


async def test_no_vision_model_no_call(tmp_path):
    layouts = [simple_layout(0, "1")]
    paper = Paper(tmp_path, layouts, simple_plan(layouts))
    for roles in ({}, {"lesson_writer": ("m", "w")}, {"task": ("m", "t")}):
        chat = split_chat()
        hub = FakeHub(roles, chat=chat)
        assert not assist.model_available(hub)
        assert await assist.auto_assist(paper.store, hub, "ib1", PID) is None
        with pytest.raises(assist.AssistUnavailable) as e:
            await assist.run_assist(paper.store, hub, PID, [0])
        assert e.value.reason == "no_model" and chat.calls == []
    assert not assist.model_available(None)
    assert paper.revisions() == [(1, "rule")]


async def test_the_page_image_goes_with_the_line_table(tmp_path):
    layouts = [simple_layout(0, "1"), simple_layout(1, "2")]
    paper = Paper(tmp_path, layouts, simple_plan(layouts))
    pages = tmp_path / "papers" / PID / "pages"
    pages.mkdir()
    (pages / "0.webp").write_bytes(b"RIFF\x10\x00\x00\x00WEBPVP8 fake")
    (pages / "1.webp").write_bytes(b"\x00" * (assist.IMAGE_MAX_BYTES + 1))  # too big: the line table alone
    chat = split_chat()
    await assist.run_assist(paper.store, FakeHub(VISION, chat=chat), PID, [0, 1])
    first, second = chat.calls
    assert [i.mime for i in first.messages[0].images] == ["image/webp"] and 'image="yes"' in first.messages[0].text
    assert second.messages[0].images == () and 'image="no"' in second.messages[0].text


async def test_daily_cap_and_refusals(tmp_path):
    layouts = [simple_layout(0, "1")]
    paper = Paper(tmp_path, layouts, simple_plan(layouts))
    chat = split_chat()
    hub = FakeHub(VISION, chat=chat)
    paper.store.db.meta_set("daily_cap_amount", "10")
    paper.store.db.meta_set("daily_cap_unit", "wtok")
    with pytest.raises(assist.AssistRefused) as e:
        await assist.run_assist(paper.store, hub, PID, [0])
    assert e.value.reason == "budget" and chat.calls == []
    paper.store.db.meta_set("daily_cap_amount", "5000000")
    with pytest.raises(assist.AssistRefused) as e:
        await assist.run_assist(paper.store, hub, PID, [7])
    assert e.value.reason == "no_pages"
    with pytest.raises(assist.AssistRefused) as e:
        await assist.run_assist(paper.store, hub, "pp000000000000", [0])
    assert e.value.reason == "no_split"


async def test_a_review_edit_during_the_pass_wins(tmp_path):
    layouts = [simple_layout(0, "1")]
    paper = Paper(tmp_path, layouts, simple_plan(layouts))
    base = paper.store.split(PID)

    def answer(req):
        paper.store.save_split(base.model_copy(update={"rev": 2, "author": "user", "base_rev": 1}))
        return sc.answer_split(req.system, req.messages[-1].text)

    with pytest.raises(assist.AssistConflict) as e:
        await assist.run_assist(paper.store, FakeHub(VISION, chat=FakeChat(answer)), PID, [0])
    assert e.value.reason == "split_rev_changed"
    assert paper.revisions() == [(1, "rule"), (2, "user")] and paper.edits() == []


async def test_questions_across_pages_are_joined(tmp_path):
    # page 0: q1 and the start of q2; page 1 (assisted): the rest of q2 and q3, which goes on to page 2
    l0 = rows_layout(0, [("1．求函数的值", "qstart"), ("2．已知数列", "qstart")])
    l1 = rows_layout(1, [("续上页的条件", "text"), ("3．求函数的值", "qstart")])
    l2 = rows_layout(2, [("第三题的后半", "text"), ("4．求函数的值", "qstart")])
    r = (0.1, 0.1, 0.8, 0.3)
    # the rule split put the continuation on page 1 into question 3
    q4 = SplitQuestion(key="q4", label="4", qtype="answer", text="4．求函数的值", confidence=0.9,
                       regions=[SplitRegion(page=2, rect=r, lines=["p2.L2"])])
    base = SplitPlan(paper_id=PID, rev=1, author="rule", sections=[], pages=[
        PageSplitInfo(n=0, confidence=0.9), PageSplitInfo(n=1, confidence=0.4), PageSplitInfo(n=2, confidence=0.9)],
        questions=[
            SplitQuestion(key="q1", label="1", qtype="answer", text="1．求函数的值", confidence=0.9,
                          regions=[SplitRegion(page=0, rect=r, lines=["p0.L1"])]),
            SplitQuestion(key="q2", label="2", qtype="answer", text="2．已知数列", confidence=0.9,
                          regions=[SplitRegion(page=0, rect=r, lines=["p0.L2"])]),
            SplitQuestion(key="q3", label="3", qtype="answer", text="续上页的条件\n3．求函数的值\n第三题的后半",
                          confidence=0.4, regions=[SplitRegion(page=1, rect=r, lines=["p1.L1", "p1.L2"]),
                                                   SplitRegion(page=2, rect=r, lines=["p2.L1"])]),
            q4])
    paper = Paper(tmp_path, [l0, l1, l2], base)
    plan = await assist.run_assist(paper.store, FakeHub(VISION, chat=split_chat()), PID, [1])
    assert [q.label for q in plan.questions] == ["1", "2", "3", "4"]
    q2, q3 = plan.questions[1], plan.questions[2]
    assert q2.key == "q2" and [ln for g in q2.regions for ln in g.lines] == ["p0.L2", "p1.L1"]
    assert q2.text == "2．已知数列\n续上页的条件" and "cross_page" in q2.flags
    assert q3.key == "q3" and [ln for g in q3.regions for ln in g.lines] == ["p1.L2", "p2.L1"]
    assert q3.text == "3．求函数的值\n第三题的后半" and q3.confidence == ASSIST_CONFIDENCE
    assert plan.questions[0] == base.questions[0] and plan.questions[3] == q4  # untouched, byte for byte
    assert plan.pages[1].confidence == ASSIST_CONFIDENCE and plan.pages[0].confidence == 0.9


async def test_the_import_runner_calls_the_hook_before_cropping(parts, make_pdf):
    calls = []

    async def hook(bid, pid):
        calls.append((bid, pid, len(parts.store.question_ords(pid)), parts.store.split(pid).rev))

    parts.runner.assist = hook
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [{"label": "1", "text": "1.甲"}], "conf": 0.5}))
    parts.store.set_batch(batch.id, "running")
    await parts.runner.drain()
    pid = parts.store.batch(batch.id).items[0].paper_id
    assert calls == [(batch.id, pid, 0, 1)]
    assert parts.store.question_ords(pid) == {0}

    async def broken(bid, pid):
        raise RuntimeError("model down")

    parts.runner.assist = broken
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "b.pdf", make_pdf({"questions": [{"label": "1", "text": "1.乙"}], "conf": 0.5}))
    parts.store.set_batch(batch.id, "running")
    await parts.runner.drain()
    assert parts.store.question_ords(parts.store.batch(batch.id).items[0].paper_id) == {0}


def test_the_app_wires_the_hook():
    src = (ROOT / "services" / "tutor" / "tutor" / "app.py").read_text(encoding="utf-8")
    assert "library.runner.assist = assist_hook(library.store, hub, library.review)" in src  # V09-FIX2: + review


# ================================================================ tagging


def _tag_paper(tmp_path) -> tuple[LibraryStore, int, int]:
    store = LibraryStore(LibraryDB(tmp_path / "library.db"))
    store.db.ensure()
    store.create_paper(PID, title="数学卷", source="upload", sha="cd" * 32, files=[], items=[], bid="ib0")
    store.set_paper(PID, subject="math")
    tagged = store.add_question(PID, 0, SplitQuestion(key="q1", label="1", qtype="answer", confidence=1,
                                                      text="1．求二面角P-BC-A的大小", regions=[]), None, 1)
    bare = store.add_question(PID, 1, SplitQuestion(key="q2", label="2", qtype="answer", confidence=1,
                                                    text="2．小明有三个苹果，又买了两个", regions=[]), None, 1)
    with store.db.connect() as conn:
        conn.execute("DELETE FROM tags WHERE question_id = ?", (bare,))
        assert conn.execute("SELECT COUNT(*) FROM tags WHERE question_id = ?", (tagged,)).fetchone()[0] > 0
    return store, tagged, bare


def _tags(store, qid) -> list[tuple[str, str]]:
    with store.db.connect() as conn:
        return [(r["topic_id"], r["source"]) for r in conn.execute(
            "SELECT topic_id, source FROM tags WHERE question_id = ? ORDER BY topic_id", (qid,))]


async def test_model_tagging_only_for_questions_without_topics(tmp_path):
    from tutor.library import tags as tags_mod

    store, tagged, bare = _tag_paper(tmp_path)
    chat = FakeChat(lambda req: sc.answer_tag(req.system, req.messages[-1].text))
    res = await assist.run_tag(store, FakeHub({"task": ("mock", "mock-small")}, chat=chat), [tagged, bare])
    assert len(chat.calls) == 1 and res.tagged == [bare] and res.skipped == 1
    got = _tags(store, bare)
    assert len(got) == 1 and got[0][1] == "model" and got[0][0] in tags_mod.trees()["math"].leaves
    assert assist.TAG_MARKER in chat.calls[0].system and "<topics>" in chat.calls[0].messages[0].text
    # a second run: the question has a topic now
    res = await assist.run_tag(store, FakeHub({"task": ("mock", "mock-small")}, chat=chat), [bare])
    assert res.asked == 0 and len(chat.calls) == 1


async def test_model_tags_outside_the_list_are_dropped(tmp_path):
    store, _, bare = _tag_paper(tmp_path)
    leaf = next(iter(__import__("tutor.library.tags", fromlist=["trees"]).trees()["math"].leaves))
    for k, (answer, code) in enumerate(((json.dumps({"topics": ["math.not.a.leaf"]}), "unknown_topic"),
                                        (json.dumps({"topics": [leaf] * 4}), "too_many"), ("不知道", "not_json"))):
        # another model each time: the answer cache keys on the model
        res = await assist.run_tag(store, FakeHub({"lesson_writer": ("mock", f"w{k}")}, chat=FakeChat(answer)), [bare])
        assert res.rejected == {bare: code} and _tags(store, bare) == []
    with pytest.raises(assist.AssistUnavailable):
        await assist.run_tag(store, FakeHub({"vision": ("mock", "vl")}), [bare])
    assert assist.parse_topics(json.dumps({"topics": [leaf, leaf]}), {leaf}) == [leaf]
