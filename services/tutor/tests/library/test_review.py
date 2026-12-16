"""WP9-I: review of a paper's split through the real app (docs/V09-ARCH.md §3.7, §9.1; §10.3 acceptance 1, tutor
side). ``PUT …/split`` makes a revision (optimistic concurrency, 409 on a stale ``base_rev``), recrops only the questions
whose picture changed, unlinks the lesson of a question whose text changed and keeps the others; ``…/split/undo`` goes
back to ``base_rev`` and the questions get their old material ids back; revisions are pruned to ``SPLIT_KEEP``; a
pasted paper takes merge / relabel / confirm; the assist route answers 501 / 409 / the plan.

Ingest is the conftest fake plus an ``/edit`` route (a small applier of merge, relabel, redact, mark and confirm over
the fake's one-line questions: the real one is ``ingest.edit``, tested in services/ingest/tests/test_edit.py) and a
crop whose material id follows the question's text and masks, like a picture would."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import types

import httpx
import pytest
from contracts.library import (ImportBatch, PaperDetail, PageRect, SplitAnswer, SplitEditApply, SplitPlan,
                               SplitQuestion)
from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.library import review as review_mod
from tutor.modelport import ReplayModel
from tutor.prep.config import repo_root
from tutor.prep.materials import MaterialSource
from tutor.prep.pipeline import PrepDeps
from tutor.tts import SilentTts

STEM1 = "1.已知函数f(x)=x^2-2x，求它的最小值"
STEM2 = "2.且求出取得最小值时x的值"
STEM3 = "3.解不等式x^2<4"


class NoToolchain:
    name = "none"

    def compile(self, *a, **kw):
        from tutor.prep.toolchain import ScriptError

        raise ScriptError(["no toolchain in these tests"])

    def bake(self, lesson, voiced):
        return lesson


def editing_fake(base_cls):
    class EditingIngest(base_cls):
        """The fake ingest with ``POST /papers/{pid}/edit`` and picture-like material ids."""

        def __call__(self, request: httpx.Request) -> httpx.Response:
            if m := re.fullmatch(r"/papers/(pp[0-9a-f]{12})/edit", request.url.path):
                self.calls[("edit", m.group(1))] += 1
                return self.edit(SplitEditApply.model_validate_json(request.content))
            return super().__call__(request)

        def crop(self, pid: str, q: SplitQuestion) -> httpx.Response:
            self.calls[("crop", pid, q.key)] += 1
            from contracts.library import CropResult

            seed = q.text + json.dumps([m.model_dump(mode="json") for m in q.masks]) + json.dumps(q.answer_lines)
            mid = "m" + hashlib.sha256(seed.encode()).hexdigest()[:12]
            return httpx.Response(200, content=CropResult(material_id=mid, text=q.text).model_dump_json())

        def edit(self, body: SplitEditApply) -> httpx.Response:
            qs = [q.model_copy(deep=True) for q in body.plan.questions]
            pages = {p.n: p.model_copy(deep=True) for p in body.plan.pages}
            for i, e in enumerate(body.edits):
                keys = [q.key for q in qs]

                def bad(why: str) -> httpx.Response:
                    return httpx.Response(422, json={"detail": {"reason": "bad_edit", "message": f"edit {i}: {why}",
                                                                "index": i}})

                if e.op == "merge":
                    if e.question not in keys or e.next not in keys or keys.index(e.next) != keys.index(e.question) + 1:
                        return bad(f"{e.next} is not the question right after {e.question}")
                    a, b = qs[keys.index(e.question)], qs[keys.index(e.next)]
                    a.text, a.regions = a.text + "\n" + b.text, a.regions + b.regions
                    qs.remove(b)
                elif e.op == "relabel":
                    if e.question not in keys:
                        return bad(f"no question {e.question}")
                    q = qs[keys.index(e.question)]
                    for f in e.model_fields_set - {"op", "question"}:
                        setattr(q, f, getattr(e, f))
                elif e.op == "redact":
                    for q in qs:
                        if any(r.page == e.page for r in q.regions):
                            q.masks.append(PageRect(page=e.page, rect=e.rect))
                elif e.op == "mark" and e.to == "answer":
                    q = qs[keys.index(e.question)]
                    q.answer_lines += e.lines
                    q.answer = SplitAnswer(text="答", source="inline", lines=list(q.answer_lines))
                elif e.op == "confirm":
                    for n in e.pages:
                        pages[n].confidence, pages[n].flags = 1.0, []
                else:
                    return bad("not in the fake")
            plan = body.plan.model_copy(update={
                "rev": body.rev or body.plan.rev + 1, "author": "user", "base_rev": body.plan.rev, "questions": qs,
                "pages": [pages[p.n] for p in body.plan.pages]})
            return httpx.Response(200, content=plan.model_dump_json())

    return EditingIngest


@pytest.fixture
def client(lib_settings, fake_ingest_cls, data_dir):
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    root = repo_root()
    materials = MaterialSource("http://ingest.test", root / "fixtures" / "golden",
                               client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    deps = PrepDeps(model=ReplayModel(root / "fixtures" / "scripts", root / "fixtures" / "problems"),
                    toolchain=NoToolchain(), tts=SilentTts(), materials=materials, lessons_dir=lib_settings.lessons_dir)
    fake = editing_fake(fake_ingest_cls)(data_dir)
    app = create_app(lib_settings, lambda: deps, ingest=fake.client())
    app.state.fake_ingest = fake
    with TestClient(app) as c:
        yield c


def import_files(client, files=(), text: str | None = None) -> str:
    bid = client.post("/api/library/imports", json={"options": {}}).json()["id"]
    for name, content in files:
        assert client.post(f"/api/library/imports/{bid}/files", files={"file": (name, content, "application/pdf")}
                           ).status_code == 200
    if text is not None:
        assert client.post(f"/api/library/imports/{bid}/text", json={"text": text}).status_code == 200
    client.post(f"/api/library/imports/{bid}/start")
    for _ in range(500):
        b = ImportBatch.model_validate(client.get(f"/api/library/imports/{bid}").json())
        if b.status == "done":
            return b.items[0].paper_id
        time.sleep(0.01)
    raise AssertionError("the import never finished")


def detail(client, pid: str) -> PaperDetail:
    return PaperDetail.model_validate(client.get(f"/api/library/papers/{pid}").json())


def put(client, pid: str, base_rev: int, *edits: dict) -> httpx.Response:
    return client.put(f"/api/library/papers/{pid}/split", json={"base_rev": base_rev, "edits": list(edits)})


@pytest.fixture
def paper(client, make_pdf, golden_lesson, lib_settings):
    """Three questions over two pages, page 0 待校对 (0.5); questions 1 and 2 linked to ready lessons."""
    pid = import_files(client, [("p.pdf", make_pdf(
        {"conf": 0.5, "questions": [{"label": "1", "text": STEM1, "answer": "x=1 时最小值 -1"},
                                    {"label": "2", "text": STEM2}]},
        {"questions": [{"label": "3", "text": STEM3}]}))])
    d = detail(client, pid)
    for q, lid in zip(d.questions[:2], ("l00000000a1", "l00000000a2")):
        golden_lesson(lib_settings.lessons_dir, lid)
        assert client.post(f"/api/library/questions/{q.id}/link", json={"lesson_id": lid}).status_code == 200
    return pid


def test_edit_undo_and_lesson_links(client, paper, caplog):
    caplog.set_level(logging.DEBUG)
    pid, fake = paper, client.app.state.fake_ingest
    d0 = detail(client, pid)
    assert d0.paper.status == "review" and d0.paper.split_rev == 1 and d0.paper.review_pages == 1
    q1, q2, q3 = d0.questions
    mats0 = [q.material_id for q in d0.questions]
    o2 = client.post(f"/api/library/questions/{q2.id}/open").json()  # question 2 has a session
    assert client.get(f"/api/library/papers/{pid}/split").json()["rev"] == 1

    # revision 2: a redaction over page 0 (pictures of 1 and 2 change, texts do not) and question 3 relabelled
    crops = fake.count("crop", pid)
    r = put(client, pid, 1, {"op": "redact", "page": 0, "rect": [0.6, 0.1, 0.9, 0.2]},
            {"op": "relabel", "question": "q3", "label": "三", "qtype": "blank"})
    assert r.status_code == 200, r.text
    p2 = SplitPlan.model_validate(r.json())
    assert (p2.rev, p2.author, p2.base_rev) == (2, "user", 1)
    assert fake.count("crop", pid) - crops == 2  # only questions 1 and 2 were cropped again
    d2 = detail(client, pid)
    assert [q.id for q in d2.questions] == [q1.id, q2.id, q3.id]
    assert d2.questions[0].material_id != mats0[0] and d2.questions[2].material_id == mats0[2]
    assert [q.lesson_id for q in d2.questions] == ["l00000000a1", "l00000000a2", None]  # same texts: lessons kept
    assert (d2.questions[2].label, d2.questions[2].qtype) == ("三", "blank")
    assert d2.paper.split_rev == 2 and d2.paper.status == "review"

    # stale base_rev: 409, nothing written
    r = put(client, pid, 1, {"op": "confirm", "pages": [0]})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "split_rev_changed"
    assert detail(client, pid).paper.split_rev == 2
    # an edit that does not apply: 422 with its number, nothing written
    r = put(client, pid, 2, {"op": "confirm", "pages": [0]}, {"op": "merge", "question": "q1", "next": "q3"})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "bad_edit"
    assert "第 2 条" in r.json()["detail"]["message"] and detail(client, pid).paper.split_rev == 2

    # revision 3: merge 1 + 2 (question 1's text changes: unlinked; question 2's row goes, its session loses it) and
    # confirm page 0 (the paper leaves 待校对)
    r = put(client, pid, 2, {"op": "merge", "question": "q1", "next": "q2"}, {"op": "confirm", "pages": [0]})
    assert r.status_code == 200, r.text
    d3 = detail(client, pid)
    assert [q.id for q in d3.questions] == [q1.id, q3.id] and [q.ord for q in d3.questions] == [0, 1]
    m = d3.questions[0]
    assert (m.lesson_id, m.prep) == (None, "none") and m.material_id not in mats0
    assert d3.paper.status == "ready" and d3.paper.review_pages == 0 and d3.paper.question_count == 2
    assert client.app.state.sessions.get(o2["session_id"])["question_id"] is None
    assert client.get(f"/api/library/questions/{q2.id}").status_code == 404
    full = client.get(f"/api/library/questions/{q1.id}").json()
    assert full["text"] == STEM1 + "\n" + STEM2

    # undo → revision 2: the merged question is split again; materials are the revision-2 ones
    r = client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 3})
    assert r.status_code == 200 and r.json()["rev"] == 2
    du = detail(client, pid)
    assert [q.material_id for q in du.questions] == [q.material_id for q in d2.questions]
    assert du.questions[0].id == q1.id and du.questions[1].id not in (q1.id, q2.id, q3.id)  # a new row for q2
    assert du.paper.split_rev == 2 and du.paper.status == "review"  # page 0 is 0.5 again
    # undo again → revision 1: the import's material ids
    assert client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 3}).status_code == 409
    r = client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 2})
    assert r.status_code == 200 and r.json()["rev"] == 1
    assert [q.material_id for q in detail(client, pid).questions] == mats0
    assert detail(client, pid).questions[2].label == "3"
    r = client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 1})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "nothing_to_undo"

    # the next revision after an undo takes MAX(rev) + 1 and records where it came from
    r = put(client, pid, 1, {"op": "confirm", "pages": [1]})
    assert (r.json()["rev"], r.json()["base_rev"]) == (4, 1)
    with client.app.state.library.db.connect() as conn:
        edits = {row[0]: (row[1], json.loads(row[2])) for row in
                 conn.execute("SELECT rev, base_rev, edits_json FROM split_edits WHERE paper_id = ?", (pid,))}
        revs = [row[0] for row in conn.execute("SELECT rev FROM split_revisions WHERE paper_id = ? ORDER BY rev",
                                               (pid,))]
    assert revs == [1, 2, 3, 4] and sorted(edits) == [2, 3, 4]
    assert edits[3] == (2, [{"op": "merge", "question": "q1", "next": "q2"}, {"op": "confirm", "pages": [0]}])
    assert edits[2][1][1] == {"op": "relabel", "question": "q3", "label": "三", "qtype": "blank"}

    # no question text in the logs
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert STEM1 not in logged and STEM2 not in logged and "最小值" not in logged


def test_answer_mark_keeps_the_lesson_when_the_text_stays(client, paper):
    pid = paper
    q1 = detail(client, pid).questions[0]
    r = put(client, pid, 1, {"op": "mark", "lines": ["p0.L1"], "to": "answer", "question": "q1"})
    assert r.status_code == 200
    after = detail(client, pid).questions[0]
    assert after.id == q1.id and after.material_id != q1.material_id and after.lesson_id == "l00000000a1"


def test_revisions_are_pruned_but_never_the_current_one(client, paper, monkeypatch):
    pid = paper
    monkeypatch.setattr(review_mod, "SPLIT_KEEP", 3)
    rev = 1
    for _ in range(5):
        rev = put(client, pid, rev, {"op": "confirm", "pages": [1]}).json()["rev"]
    lib = client.app.state.library
    with lib.db.connect() as conn:
        revs = [r[0] for r in conn.execute("SELECT rev FROM split_revisions WHERE paper_id = ? ORDER BY rev", (pid,))]
        kept = [r[0] for r in conn.execute("SELECT rev FROM split_edits WHERE paper_id = ? ORDER BY rev", (pid,))]
    assert revs == [4, 5, 6] and kept == [4, 5, 6]
    # undo to 5, 4; then 3 was pruned: nothing to undo; the current one (4) is kept by the next prunes
    assert client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 6}).json()["rev"] == 5
    assert client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 5}).json()["rev"] == 4
    r = client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 4})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "nothing_to_undo"
    for _ in range(3):
        put(client, pid, 4, {"op": "confirm", "pages": [1]})
        client.post(f"/api/library/papers/{pid}/split/undo",
                    json={"base_rev": detail(client, pid).paper.split_rev})
    with lib.db.connect() as conn:
        revs = [r[0] for r in conn.execute("SELECT rev FROM split_revisions WHERE paper_id = ? ORDER BY rev", (pid,))]
    assert 4 in revs and len(revs) == 4 and detail(client, pid).paper.split_rev == 4


def test_pasted_paper_takes_merge_relabel_confirm(client):
    pid = import_files(client, text="1. 求函数f(x)=x^2的最小值\n2. 并求此时x的值\n3. 解方程x+1=2")
    d = detail(client, pid)
    assert len(d.questions) == 3
    r = put(client, pid, 1, {"op": "redact", "page": 0, "rect": [0.1, 0.1, 0.2, 0.2]})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "bad_edit"
    r = put(client, pid, 1, {"op": "merge", "question": "q1", "next": "q2"}, {"op": "relabel", "question": "q3",
                                                                             "label": "2"})
    assert r.status_code == 200, r.text
    d2 = detail(client, pid)
    assert [q.label for q in d2.questions] == ["1", "2"] and d2.questions[0].id == d.questions[0].id
    full = client.get(f"/api/library/questions/{d2.questions[0].id}").json()["text"]
    assert "最小值" in full and "此时" in full
    r = client.post(f"/api/library/papers/{pid}/split/undo", json={"base_rev": 2})
    assert r.status_code == 200 and len(detail(client, pid).questions) == 3


def test_unknown_paper_and_importing(client):
    assert client.get("/api/library/papers/pp0000000000ff/split").status_code == 404
    assert put(client, "pp0000000000ff", 1, {"op": "confirm", "pages": [0]}).status_code == 404
    r = client.put("/api/library/papers/pp0000000000ff/split", json={"base_rev": 1, "edits": []})
    assert r.status_code == 422  # contract: 1..200 edits


def test_page_lines(client, paper, data_dir):
    from contracts import AnchorChar
    from contracts.library import LayoutFigure, LayoutLine, PageLayout

    def line(k: int, text: str, y: float) -> LayoutLine:
        q = (0.1, y, 0.5, y, 0.5, y + 0.02, 0.1, y + 0.02)
        return LayoutLine(id=f"p0.L{k}", text=text, quad=q, chars=[AnchorChar(c=text, q=q, conf=1.0)], conf=1.0,
                          column=0, kind="qstart")

    lay = PageLayout(page=0, w=1000, h=1400, source="pdf_text", skew=0.0, columns=[(0.05, 0.05, 0.95, 0.95)],
                     lines=[line(1, "甲", 0.1), line(2, "乙", 0.2)],
                     figures=[LayoutFigure(id="p0.fig1", rect=(0.6, 0.1, 0.9, 0.3), column=0)], confidence=1.0)
    folder = data_dir / "papers" / paper / "layout"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "0.json").write_text(lay.model_dump_json(), encoding="utf-8")
    r = client.get(f"/api/library/papers/{paper}/pages/0/lines")
    assert r.status_code == 200
    assert r.json() == {"page": 0, "w": 1000, "h": 1400, "figures": [{"id": "p0.fig1", "rect": [0.6, 0.1, 0.9, 0.3]}],
                        "lines": [{"id": "p0.L1", "rect": [0.1, 0.1, 0.5, 0.12], "kind": "qstart", "text": "甲"},
                                  {"id": "p0.L2", "rect": [0.1, 0.2, 0.5, 0.22], "kind": "qstart", "text": "乙"}]}
    assert client.get(f"/api/library/papers/{paper}/pages/7/lines").status_code == 404


def test_assist_route(client, paper, monkeypatch):
    from tutor.library import api as api_mod  # noqa: F401 - the route imports .assist lazily

    import sys

    pid = paper
    fake = types.ModuleType("tutor.library.assist")

    class AssistRefused(Exception):
        def __init__(self, reason="x"):
            super().__init__(reason)
            self.reason = reason

    class AssistUnavailable(AssistRefused):
        pass

    calls = []

    async def run_assist(store, hub, paper_id, pages):
        calls.append((paper_id, pages))
        if pages == [9]:
            raise AssistUnavailable("no_model")
        plan = store.split(paper_id)
        new = plan.model_copy(update={"rev": 2, "author": "model", "base_rev": 1,
                                      "questions": plan.questions[:2]})
        store.save_split(new)
        return new

    fake.run_assist, fake.AssistRefused, fake.AssistUnavailable = run_assist, AssistRefused, AssistUnavailable
    fake.model_available = lambda hub, role="split": False
    monkeypatch.setitem(sys.modules, "tutor.library.assist", fake)
    import tutor.library as pkg

    monkeypatch.setattr(pkg, "assist", fake, raising=False)
    assert client.get(f"/api/library/papers/{pid}/split/assist").json()["available"] is False
    r = client.post(f"/api/library/papers/{pid}/split/assist", json={"pages": [9]})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "assist_unavailable"
    r = client.post(f"/api/library/papers/{pid}/split/assist", json={"pages": [0]})
    assert r.status_code == 200 and r.json()["author"] == "model"
    d = detail(client, pid)
    assert d.paper.split_rev == 2 and len(d.questions) == 2  # the questions follow the adopted revision
    monkeypatch.setitem(sys.modules, "tutor.library.assist", None)  # the module missing: 501
    monkeypatch.delattr(pkg, "assist", raising=False)
    r = client.post(f"/api/library/papers/{pid}/split/assist", json={"pages": [0]})
    assert r.status_code == 501 and r.json()["detail"]["reason"] == "assist_missing"
