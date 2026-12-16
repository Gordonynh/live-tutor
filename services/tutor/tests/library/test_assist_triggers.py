"""V09-FIX2: the triggers around ``library.assist`` (docs/V09-ARCH.md §3.6, §4.4, §6.4, §17.4).

1. The automatic model split pass is resumed after a crash: a process dying inside the pass (or between the rule split
   and the pass) leaves the marker ``started`` (or none) and no stored question; the restarted batch runs the pass
   before cropping, once. A paper already out of ``importing`` with a cut-short pass is run once when the runner idles
   and its new revision is adopted (changed questions re-cropped). Finished passes, papers imported without a model and
   a spent batch / daily cap send nothing.
2. Model tagging: off by default; with the switch on, an import's questions without topics are tagged after they are
   stored (``paper_tag``), at most ``MAX_TAG`` per batch; ``GET`` / ``PATCH`` / ``POST /api/library/tag``.

The ingest is the conftest fake, plus the ``layout/<n>.json`` files the real one writes (the pass reads them). The model
is the scripted ``paper_split`` / ``paper_tag`` behind ``FakeHub``; a "crash" is ``Killed`` raised inside a request.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from contracts.library import ImportOptions, PageLayout

from tutor.library import assist
from tutor.library.api import LibraryService
from tutor.prep.config import load_settings
from tutor.prep.store import LessonStore
from tutor.sessions.store import SessionStore
from tutor.testing import scenarios_v09 as sc
from tutor.testing.fakes import FakeChat, FakeHub

VISION = {"vision": ("mock", "mock-vl")}
TASK = {"task": ("mock", "mock-small")}


def answer(req) -> str:
    """``paper_split`` or ``paper_tag``, by the prompt (like ``scenarios.combined``)."""
    if assist.SPLIT_MARKER in req.system:
        return sc.answer_split(req.system, req.messages[-1].text)
    return sc.answer_tag(req.system, req.messages[-1].text)


def chat(kill_at: int | None = None, killed=None) -> FakeChat:
    """The scripted model; ``kill_at``: the n-th request (1-based) kills the process instead."""
    box: list[int] = [0]

    def reply(req):
        box[0] += 1
        if kill_at is not None and box[0] == kill_at:
            raise killed
        return answer(req)

    return FakeChat(reply)


def layout_fake(base_cls):
    class LayoutIngest(base_cls):
        """The conftest fake ingest, also writing ``layout/<n>.json`` like the real one."""

        def layout(self, pid: str, n: int) -> httpx.Response:
            r = super().layout(pid, n)
            if r.status_code == 200:
                folder = self.papers / pid / "layout"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"{n}.json").write_text(PageLayout.model_validate_json(r.content).model_dump_json(),
                                                  encoding="utf-8")
            return r

    return LayoutIngest


class Lib:
    """A ``LibraryService`` over one data directory; ``restart(hub)`` is the next process (new objects, same files)."""

    def __init__(self, data: Path, ingest_cls) -> None:
        self.data, self.ingest_cls = data, ingest_cls
        settings = load_settings(data_dir=data, tts="silent")
        self.lessons_dir = settings.lessons_dir
        self.lessons_dir.mkdir(parents=True, exist_ok=True)

    def restart(self, hub) -> "Lib":
        self.fake = self.ingest_cls(self.data)
        sessions = SessionStore(self.data / "sessions.db", self.lessons_dir)
        sessions.open()
        self.lib = LibraryService(self.data, LessonStore(self.lessons_dir), sessions, self.fake.client())
        self.lib.db.ensure()
        self.store, self.runner = self.lib.store, self.lib.runner
        self.runner.assist = assist.assist_hook(self.store, hub, self.lib.review)  # as tutor.app wires it
        return self

    def batch(self, content: bytes) -> str:
        batch = self.store.new_batch(ImportOptions())
        sha = hashlib.sha256(content).hexdigest()
        item = self.store.add_item(batch.id, "pdf", "a.pdf", len(content), None, sha)
        self.runner.stage(batch.id, item.ord, content)
        self.store.set_batch(batch.id, "running")
        return batch.id

    def paper_of(self, bid: str) -> str:
        return self.store.batch(bid).items[0].paper_id

    def revs(self, pid: str) -> list[tuple[int, str]]:
        with self.store.db.connect() as conn:
            return [(r["rev"], r["author"]) for r in conn.execute(
                "SELECT rev, author FROM split_revisions WHERE paper_id = ? ORDER BY rev", (pid,))]

    def question_revs(self, pid: str) -> list[int]:
        with self.store.db.connect() as conn:
            return [r[0] for r in conn.execute("SELECT split_rev FROM questions WHERE paper_id = ? ORDER BY ord",
                                               (pid,))]


@pytest.fixture
def lib(data_dir, fake_ingest_cls) -> Lib:
    return Lib(data_dir, layout_fake(fake_ingest_cls))


def two_pages(make_pdf, title: str | None = None) -> bytes:
    p0 = {"conf": 0.5, "questions": [{"label": "1", "text": "1.已知函数f(x)=x^2-2x，求它的最小值"},
                                     {"label": "2", "text": "2.求二面角P-BC-A的大小"}]}
    if title:
        p0["title"] = title
    return make_pdf(p0, {"conf": 0.5, "questions": [{"label": "3", "text": "3.小明有三个苹果，又买了两个"}]})


# ================================================================ 1. resuming the automatic split pass


async def test_a_crash_inside_the_pass_is_resumed_before_cropping(lib, make_pdf, killed):
    hub_chat = chat(kill_at=2, killed=killed)  # page 0 answered, the process dies on page 1
    lib.restart(FakeHub(VISION, chat=hub_chat))
    bid = lib.batch(two_pages(make_pdf))
    with pytest.raises(killed):
        await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert assist.auto_state(lib.store, pid) == assist.STARTED
    assert lib.revs(pid) == [(1, "rule")] and lib.store.question_ords(pid) == set()
    assert lib.fake.count("crop", pid) == 0

    # the next process: the batch resumes, the pass runs again (page 0 from the answer cache), then cropping
    again = chat()
    lib.restart(FakeHub(VISION, chat=again))
    await lib.runner.drain()
    assert len(again.calls) == 1  # page 1 only: page 0's answer is cached (and booked at 0)
    assert lib.revs(pid) == [(1, "rule"), (2, "model")] and assist.auto_state(lib.store, pid) == "adopted"
    assert lib.question_revs(pid) == [2, 2, 2]  # cropped from the model's revision, once each
    assert lib.fake.count("crop", pid) == 3
    assert lib.store.paper_row(pid)["status"] == "ready"
    assert assist.batch_used(lib.store, bid) == 2

    # idempotent: another process, an idle runner, nothing is asked again
    third = chat()
    lib.restart(FakeHub(VISION, chat=third))
    lib.store.set_batch(bid, "running")
    await lib.runner.drain()
    await lib.runner.idle()
    assert third.calls == [] and lib.revs(pid) == [(1, "rule"), (2, "model")]


async def test_a_crash_between_the_rule_split_and_the_pass(lib, make_pdf, killed, monkeypatch):
    lib.restart(FakeHub(VISION, chat=chat()))
    real = assist.AutoHooks.__call__

    async def die(self, bid, pid):
        raise killed

    monkeypatch.setattr(assist.AutoHooks, "__call__", die)
    bid = lib.batch(two_pages(make_pdf))
    with pytest.raises(killed):
        await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert assist.auto_state(lib.store, pid) is None and lib.revs(pid) == [(1, "rule")]
    monkeypatch.setattr(assist.AutoHooks, "__call__", real)
    again = chat()
    lib.restart(FakeHub(VISION, chat=again))
    await lib.runner.drain()
    assert len(again.calls) == 2 and lib.question_revs(pid) == [2, 2, 2]


async def test_a_finished_pass_is_not_run_again(lib, make_pdf, killed):
    # the pass was refused by the daily cap (a finished outcome); the process then died while cropping
    lib.restart(FakeHub(VISION, chat=chat()))
    lib.store.db.meta_set("daily_cap_amount", "10")
    lib.store.db.meta_set("daily_cap_unit", "wtok")
    lib.fake.kill.add(("crop", "1"))
    bid = lib.batch(two_pages(make_pdf))
    with pytest.raises(killed):
        await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert assist.auto_state(lib.store, pid) == "budget"
    lib.store.db.meta_set("daily_cap_amount", "5000000")
    again = chat()
    lib.restart(FakeHub(VISION, chat=again))
    await lib.runner.drain()
    await lib.runner.idle()
    assert again.calls == [] and lib.revs(pid) == [(1, "rule")] and lib.question_revs(pid) == [1, 1, 1]


async def test_an_imported_paper_with_a_cut_short_pass_is_run_once_when_idle(lib, make_pdf, killed):
    # imported without a vision model: rule split, questions stored, no marker; a vision model now is no backfill
    lib.restart(FakeHub({}, chat=chat()))
    bid = lib.batch(two_pages(make_pdf))
    await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert lib.store.paper_row(pid)["status"] == "review" and assist.auto_state(lib.store, pid) is None
    idle = chat()
    lib.restart(FakeHub(VISION, chat=idle))
    await lib.runner.idle()
    assert idle.calls == []

    # a pass on the imported paper was cut short (the process died in it): without a vision model it waits
    lib.store.db.meta_set(assist.AUTO_KEY + pid, assist.STARTED)
    lib.restart(FakeHub({}, chat=idle))
    await lib.runner.idle()
    assert idle.calls == [] and assist.auto_state(lib.store, pid) == assist.STARTED
    # dying again inside it keeps the marker
    lib.restart(FakeHub(VISION, chat=chat(kill_at=1, killed=killed)))
    with pytest.raises(killed):
        await lib.runner.idle()
    assert assist.auto_state(lib.store, pid) == assist.STARTED
    # then it runs once, and the new revision is adopted (Review.adopted: rows on it, changed pictures re-cropped)
    done = chat()
    lib.restart(FakeHub(VISION, chat=done))
    events = lib.lib.events.subscribe()
    await lib.runner.idle()
    assert len(done.calls) == 2 and assist.auto_state(lib.store, pid) == "adopted"
    assert lib.revs(pid)[-1] == (2, "model") and lib.store.paper_row(pid)["split_rev"] == 2
    assert lib.question_revs(pid) == [2, 2, 2] and lib.store.paper_row(pid)["status"] == "ready"
    assert not events.empty()  # the paper's page is told
    await lib.runner.idle()
    assert len(done.calls) == 2  # once


async def test_the_resumed_pass_keeps_the_batch_and_daily_caps(lib, make_pdf):
    lib.restart(FakeHub({}, chat=chat()))
    bid = lib.batch(two_pages(make_pdf))
    await lib.runner.drain()
    pid = lib.paper_of(bid)
    # the batch's 30 pages are spent by other papers: nothing is sent, the marker says why
    lib.store.db.meta_set(assist.BATCH_KEY + bid, str(assist.MAX_PAGES))
    lib.store.db.meta_set(assist.AUTO_KEY + pid, assist.STARTED)
    c = chat()
    lib.restart(FakeHub(VISION, chat=c))
    await lib.runner.idle()
    assert c.calls == [] and assist.auto_state(lib.store, pid) == "cap"
    # 29 spent: one page goes
    lib.store.db.meta_set(assist.BATCH_KEY + bid, str(assist.MAX_PAGES - 1))
    lib.store.db.meta_set(assist.AUTO_KEY + pid, assist.STARTED)
    await lib.runner.idle()
    assert len(c.calls) == 1 and assist.batch_used(lib.store, bid) == assist.MAX_PAGES
    # the daily cap: refused before any request, booked nothing
    lib.store.db.meta_set(assist.AUTO_KEY + pid, assist.STARTED)
    with lib.store.db.connect() as conn:
        conn.execute("UPDATE split_revisions SET author = 'rule'")  # a rule revision again, for the test
        conn.execute("DELETE FROM split_revisions WHERE rev > 1")
        conn.execute("UPDATE papers SET split_rev = 1")
        conn.execute("UPDATE pages SET confidence = 0.5")
    lib.store.db.meta_set(assist.BATCH_KEY + bid, "0")
    lib.store.db.meta_set("daily_cap_amount", "10")
    lib.store.db.meta_set("daily_cap_unit", "wtok")
    d = chat()
    lib.restart(FakeHub(VISION, chat=d))
    await lib.runner.idle()
    assert d.calls == [] and assist.auto_state(lib.store, pid) == "budget"


async def test_a_paper_edited_or_deleted_meanwhile_is_left_alone(lib, make_pdf):
    lib.restart(FakeHub({}, chat=chat()))
    bid = lib.batch(two_pages(make_pdf))
    await lib.runner.drain()
    pid = lib.paper_of(bid)
    plan = lib.store.split(pid)
    lib.store.save_split(plan.model_copy(update={"rev": 2, "author": "user", "base_rev": 1}))
    lib.store.db.meta_set(assist.AUTO_KEY + pid, assist.STARTED)
    lib.store.db.meta_set(assist.AUTO_KEY + "pp00000000dead", assist.STARTED)
    c = chat()
    lib.restart(FakeHub(VISION, chat=c))
    await lib.runner.idle()
    assert c.calls == [] and assist.auto_state(lib.store, pid) == "not_rule"
    assert assist.auto_state(lib.store, "pp00000000dead") == "gone" and assist.pending(lib.store) == []


# ================================================================ 2. model tagging


def topics_of(store, pid: str) -> dict[str, list[str]]:
    with store.db.connect() as conn:
        out: dict[str, list[str]] = {}
        for r in conn.execute("SELECT q.label, t.source FROM questions q JOIN tags t ON t.question_id = q.id "
                              "WHERE q.paper_id = ? AND t.weight > 0 ORDER BY q.ord, t.topic_id", (pid,)):
            out.setdefault(r[0], []).append(r[1])
    return out


async def test_tagging_after_an_import_is_off_by_default(lib, make_pdf):
    c = chat()
    lib.restart(FakeHub(TASK, chat=c))
    pid = lib.paper_of(lib.batch(two_pages(make_pdf, "2025 数学试卷")))
    await lib.runner.drain()
    assert not assist.tag_auto(lib.store) and c.calls == []
    assert "3" not in topics_of(lib.store, pid)


async def test_tagging_after_an_import_with_the_switch_on(lib, make_pdf):
    c = chat()
    lib.restart(FakeHub(TASK, chat=c))
    assist.set_tag_auto(lib.store, True)
    bid = lib.batch(two_pages(make_pdf, "2025 数学试卷"))
    await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert lib.store.paper_row(pid)["subject"] == "math"
    asked = [r for r in c.calls if assist.TAG_MARKER in r.system]
    # only the questions the rules left without a topic (question 2's 二面角 has a rule topic)
    assert topics_of(lib.store, pid) == {"1": ["model"], "2": ["rule"], "3": ["model"]} and len(asked) == 2
    assert assist.untagged(lib.store, pid) == []
    assert int(lib.store.db.meta_get(assist.TAG_BATCH_KEY + bid)) == len(asked)
    with lib.store.db.connect() as conn:
        assert conn.execute("SELECT SUM(amount) FROM spend WHERE scope = 'tag' AND ref = ?", (pid,)).fetchone()[0] > 0


async def test_tagging_keeps_the_batch_cap_and_needs_a_model(lib, make_pdf):
    c = chat()
    lib.restart(FakeHub(VISION, chat=c))  # no task / writer model: nothing
    assist.set_tag_auto(lib.store, True)
    bid = lib.batch(two_pages(make_pdf, "2025 数学试卷"))
    await lib.runner.drain()
    pid = lib.paper_of(bid)
    assert not [r for r in c.calls if assist.TAG_MARKER in r.system]
    # the batch has one question of its 200 left
    lib.store.db.meta_set(assist.TAG_BATCH_KEY + bid, str(assist.MAX_TAG - 1))
    t = chat()
    res = await assist.auto_tag(lib.store, FakeHub(TASK, chat=t), bid, pid)
    assert res is not None and res.asked == len(t.calls) <= 1
    assert int(lib.store.db.meta_get(assist.TAG_BATCH_KEY + bid)) == assist.MAX_TAG - 1 + res.asked
    assert await assist.auto_tag(lib.store, FakeHub(TASK, chat=t), bid, pid) is None


# ---------------------------------------------------------------- the routes, through the real app


@pytest.fixture
def client(lib_settings, fake_ingest_cls, data_dir):
    from fastapi.testclient import TestClient

    from tutor.app import create_app

    app = create_app(lib_settings, ingest=layout_fake(fake_ingest_cls)(data_dir).client())
    with TestClient(app) as c:
        yield c


def test_tag_routes(client, make_pdf):
    import time

    from contracts.library import ImportBatch

    bid = client.post("/api/library/imports", json={"options": {}}).json()["id"]
    client.post(f"/api/library/imports/{bid}/files", files={"file": ("a.pdf", two_pages(make_pdf, "2025 数学试卷"),
                                                                     "application/pdf")})
    client.post(f"/api/library/imports/{bid}/start")
    for _ in range(500):
        b = ImportBatch.model_validate(client.get(f"/api/library/imports/{bid}").json())
        if b.status == "done":
            break
        time.sleep(0.01)
    pid = b.items[0].paper_id
    app = client.app
    app.state.providers = FakeHub({})
    assert client.get("/api/library/tag").json() == {"available": False, "auto": False}
    r = client.post("/api/library/tag", json={"paper_id": pid})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "tag_unavailable"
    assert client.post("/api/library/tag", json={}).json()["detail"]["reason"] == "nothing_to_tag"
    assert client.post("/api/library/tag", json={"paper_id": "pp0000000000ff"}).status_code == 404
    assert client.patch("/api/library/tag", json={"auto": True}).json() == {"available": False, "auto": True}
    assert client.patch("/api/library/tag", json={"auto": False}).json()["auto"] is False

    c = chat()
    app.state.providers = FakeHub(TASK, chat=c)
    assert client.get("/api/library/tag").json() == {"available": True, "auto": False}
    store = app.state.library.store
    bare = assist.untagged(store, pid)
    assert bare  # question 3 has no rule topic
    r = client.post("/api/library/tag", json={"paper_id": pid})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["asked"] == len(bare) and body["tagged"] == bare and body["stopped"] is None
    assert assist.untagged(store, pid) == []
    # by question ids: they all have topics now, nothing is asked
    qids = [q["id"] for q in client.get(f"/api/library/papers/{pid}").json()["questions"]]
    body = client.post("/api/library/tag", json={"question_ids": qids}).json()
    assert body["asked"] == 0 and body["skipped"] == len(qids)
    assert len([r for r in c.calls if assist.TAG_MARKER in r.system]) == len(bare)
    assert json.dumps(body)  # plain JSON
