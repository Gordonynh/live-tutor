"""WP9-B: ``/api/library`` through the real app (docs/V09-ARCH.md §9.1, §9.2; acceptance 9 and 11 of §10.1).

Upload → start → papers and questions; ``/open`` makes the session once; ``/link``; deleting a paper keeps its
sessions without ``question_id``; the TTL prune keeps library lessons; chat problems land in 「零散题目」 (new ones
through the hook, earlier ones by the one-time import); the event stream; and no question text, answer or file name
in the logs."""

from __future__ import annotations

import json
import logging
import os
import time

import httpx
import pytest
from contracts.library import (ImportBatch, PaperDetail, PaperList, QuestionDetail, QuestionOpen, QuestionPage,
                               QuestionState)
from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.library.store import CHAT_PAPER_ID, CHAT_PAPER_TITLE
from tutor.modelport import ReplayModel
from tutor.prep.config import repo_root
from tutor.prep.materials import MaterialSource
from tutor.prep.pipeline import PrepDeps
from tutor.sessions.store import SessionStore
from tutor.tts import SilentTts

STEM = "已知正四棱锥P-ABCD的侧棱长为三，求侧面与底面所成二面角的余弦值"
ANSWER = "余弦值为三分之根号三"
FILE_NAME = "高三二班王同学的期中卷.pdf"


class NoToolchain:
    name = "none"

    def compile(self, *a, **kw):
        from tutor.prep.toolchain import ScriptError

        raise ScriptError(["no toolchain in these tests"])

    def bake(self, lesson, voiced):
        return lesson


@pytest.fixture
def deps(lib_settings):
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    root = repo_root()
    materials = MaterialSource("http://ingest.test", root / "fixtures" / "golden",
                               client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    return PrepDeps(model=ReplayModel(root / "fixtures" / "scripts", root / "fixtures" / "problems"),
                    toolchain=NoToolchain(), tts=SilentTts(), materials=materials,
                    lessons_dir=lib_settings.lessons_dir)


@pytest.fixture
def app_with(lib_settings, deps, fake_ingest_cls, data_dir):
    def make():
        fake = fake_ingest_cls(data_dir)
        app = create_app(lib_settings, lambda: deps, ingest=fake.client())
        app.state.fake_ingest = fake
        return app

    return make


@pytest.fixture
def client(app_with):
    with TestClient(app_with()) as c:
        yield c


def paper_pdf(make_pdf) -> bytes:
    return make_pdf(
        {"title": "2025 期中数学测试卷", "questions": [{"label": "1", "text": "1." + STEM, "answer": ANSWER},
                                                    {"label": "2", "text": "2.求函数f(x)=x^2-2x的最小值"}]},
        {"questions": [{"label": "3", "text": "3.解不等式x^2<4"}]})


def import_files(client, files: list[tuple[str, bytes]], text: str | None = None, options=None) -> ImportBatch:
    batch = client.post("/api/library/imports", json={"options": options or {}}).json()
    bid = batch["id"]
    for name, content in files:
        r = client.post(f"/api/library/imports/{bid}/files", files={"file": (name, content, "application/pdf")})
        assert r.status_code == 200, r.text
    if text is not None:
        assert client.post(f"/api/library/imports/{bid}/text", json={"text": text}).status_code == 200
    assert client.post(f"/api/library/imports/{bid}/start").json()["status"] in ("running", "done")
    for _ in range(500):
        b = ImportBatch.model_validate(client.get(f"/api/library/imports/{bid}").json())
        if b.status == "done":
            return b
        time.sleep(0.01)
    raise AssertionError("the import never finished")


def test_import_browse_open_link_delete(client, make_pdf, golden_lesson, lib_settings):
    b = import_files(client, [(FILE_NAME, paper_pdf(make_pdf))])
    pid = b.items[0].paper_id
    papers = PaperList.model_validate(client.get("/api/library/papers").json())
    assert [p.id for p in papers.items] == [pid] and papers.items[0].question_count == 3
    assert papers.items[0].counts.none == 3 and papers.items[0].pages_done == 2
    detail = PaperDetail.model_validate(client.get(f"/api/library/papers/{pid}").json())
    assert detail.paper.title == "2025 期中数学测试卷" and [q.label for q in detail.questions] == ["1", "2", "3"]
    qid = detail.questions[0].id

    # the printed answer only when asked for
    plain = client.get(f"/api/library/questions/{qid}").json()
    assert plain["answer"] is None and ANSWER not in json.dumps(plain, ensure_ascii=False)
    full = QuestionDetail.model_validate(client.get(f"/api/library/questions/{qid}", params={"answer": 1}).json())
    assert full.answer.text == ANSWER and full.text == "1." + STEM and full.session_id is None

    # page image through the tutor
    img = client.get(f"/api/library/papers/{pid}/pages/0")
    assert img.status_code == 200 and img.headers["content-type"] == "image/webp"
    assert client.get(f"/api/library/papers/{pid}/pages/9").status_code == 404

    # open: the first time makes the session, the second time returns it
    o1 = QuestionOpen.model_validate(client.post(f"/api/library/questions/{qid}/open").json())
    o2 = QuestionOpen.model_validate(client.post(f"/api/library/questions/{qid}/open").json())
    # v0.9b (WP9-G): opening a question without a lesson starts its prep first in line, so there is a lesson to follow
    assert o1.session_id == o2.session_id and o1.lesson_id is not None and o1.lesson_id == o2.lesson_id
    session = client.get(f"/api/sessions/{o1.session_id}").json()
    assert session["session"]["title"] == "2025 期中数学测试卷 · 第 1 题"
    problem = session["messages"][0]
    assert problem["kind"] == "problem" and problem["material_id"] == detail.questions[0].material_id
    assert client.get(f"/api/library/questions/{qid}").json()["session_id"] == o1.session_id

    # link a lesson (as the page does after POST /api/lessons); the session follows
    golden_lesson(lib_settings.lessons_dir, "l00000000aa")
    state = QuestionState.model_validate(client.post(f"/api/library/questions/{qid}/link",
                                                     json={"lesson_id": "l00000000aa"}).json())
    assert (state.prep, state.lesson_id) == ("ready", "l00000000aa")
    linked = client.get(f"/api/sessions/{o1.session_id}").json()["session"]
    assert linked["lesson_id"] == "l00000000aa"
    # the lesson is ready, yet the session keeps 「卷名 · 第 n 题」 (not the lesson's title): in the list too
    assert linked["title"] == "2025 期中数学测试卷 · 第 1 题"
    listed = {s["id"]: s["title"] for s in client.get("/api/sessions").json()["sessions"]}
    assert listed[o1.session_id] == "2025 期中数学测试卷 · 第 1 题"
    assert QuestionOpen.model_validate(client.post(f"/api/library/questions/{qid}/open").json()).lesson_id \
        == "l00000000aa"
    ready = QuestionPage.model_validate(client.get("/api/library/questions", params={"prep": "ready"}).json())
    assert [q.id for q in ready.items] == [qid] and ready.total == 1
    assert client.get("/api/library/papers").json()["items"][0]["counts"]["ready"] == 1
    assert client.post(f"/api/library/questions/{qid}/link", json={"lesson_id": "lnope000000"}).status_code == 404

    # rename
    r = client.patch(f"/api/library/papers/{pid}", json={"title": "期中卷", "year": 2025})
    assert r.status_code == 200 and (r.json()["title"], r.json()["title_set"], r.json()["meta"]["year"]) == \
        ("期中卷", True, 2025)
    assert client.patch(f"/api/library/papers/{pid}", json={"title": None}).status_code == 422

    # delete: the session stays, its question_id is cleared; the lesson stays for the TTL
    assert client.delete(f"/api/library/papers/{pid}").status_code == 204
    assert client.get(f"/api/library/papers/{pid}").status_code == 404
    assert client.get(f"/api/library/questions/{qid}").status_code == 404
    assert client.get(f"/api/sessions/{o1.session_id}").status_code == 200
    assert client.app.state.sessions.get(o1.session_id)["question_id"] is None
    assert (lib_settings.lessons_dir / "l00000000aa" / "lesson.json").is_file()
    assert not (lib_settings.data_dir / "papers" / pid).exists()

    # a new question never reuses a deleted id
    b2 = import_files(client, [("again.pdf", paper_pdf(make_pdf))])
    ids = [q["id"] for q in client.get(f"/api/library/papers/{b2.items[0].paper_id}").json()["questions"]]
    assert min(ids) > qid


def test_keep_includes_library_lessons(client, make_pdf, golden_lesson, lib_settings, monkeypatch):
    monkeypatch.setenv("LT_LESSON_TTL_DAYS", "7")
    b = import_files(client, [("a.pdf", paper_pdf(make_pdf))])
    qid = client.get(f"/api/library/papers/{b.items[0].paper_id}").json()["questions"][1]["id"]
    linked = golden_lesson(lib_settings.lessons_dir, "l0000000001")
    stale = golden_lesson(lib_settings.lessons_dir, "l0000000002")
    client.post(f"/api/library/questions/{qid}/link", json={"lesson_id": "l0000000001"})
    old = time.time() - 8 * 86400
    for folder in (linked, stale):
        for f in folder.iterdir():
            os.utime(f, (old, old))
        os.utime(folder, (old, old))
    assert "l0000000001" in client.app.state.library.lesson_ids()
    # any new prep job runs the TTL prune with keep = sessions ∪ library
    assert client.post("/api/lessons", json={"text": "一道新题：求1+1"}).status_code == 200
    assert linked.is_dir() and not stale.exists()


def test_chat_problems_land_in_the_chat_paper(client, golden_lesson, lib_settings):
    golden_lesson(lib_settings.lessons_dir, "l00000000c1")
    s = client.post("/api/sessions", json={"lesson_id": "l00000000c1", "text": STEM}).json()
    sample = client.post("/api/sessions", json={"lesson_id": "l00000000c1", "title": "样例"}).json()  # no problem
    papers = client.get("/api/library/papers", params={"source": "chat"}).json()["items"]
    assert [(p["id"], p["title"], p["question_count"]) for p in papers] == [(CHAT_PAPER_ID, CHAT_PAPER_TITLE, 1)]
    detail = client.get(f"/api/library/papers/{CHAT_PAPER_ID}").json()
    q = detail["questions"][0]
    assert (q["label"], q["lesson_id"], q["prep"]) == ("1", "l00000000c1", "ready")
    full = client.get(f"/api/library/questions/{q['id']}").json()
    assert full["text"] == STEM and full["session_id"] == s["id"]
    assert client.app.state.sessions.get(sample["id"])["question_id"] is None
    # opening it from the library returns the chat's own session
    assert client.post(f"/api/library/questions/{q['id']}/open").json()["session_id"] == s["id"]


def test_earlier_sessions_are_imported_once(app_with, lib_settings, golden_lesson):
    sessions = SessionStore(lib_settings.data_dir / "sessions.db", lib_settings.lessons_dir)
    sessions.open()  # before the lesson exists, so sessions.db's own import of old lessons finds none
    golden_lesson(lib_settings.lessons_dir, "l00000000d1")
    old_text = sessions.create("l00000000d1", text="旧会话里的题：求导数")
    old_photo = sessions.create("l00000000d1", material_id="mabcdef012345")
    for _ in range(2):  # a restart does not import them again
        with TestClient(app_with()) as c:
            detail = c.get(f"/api/library/papers/{CHAT_PAPER_ID}").json()
            assert [q["label"] for q in detail["questions"]] == ["1", "2"]
            assert detail["questions"][1]["material_id"] == "mabcdef012345"
            store = c.app.state.sessions
            assert store.get(old_text["id"])["question_id"] == detail["questions"][0]["id"]
            assert store.get(old_photo["id"])["question_id"] == detail["questions"][1]["id"]


def test_a_sample_photo_question_has_a_working_thumb_and_its_text(app_with, lib_settings, golden_lesson):
    """Integration fix: a chat session on a sample material (``d1``, a golden fixture ingest does not have) shows the
    fixture's page as its thumb (``d1.png``, not ``pages/0.png``) and its text as the excerpt."""
    import time

    sessions = SessionStore(lib_settings.data_dir / "sessions.db", lib_settings.lessons_dir)
    sessions.open()
    golden_lesson(lib_settings.lessons_dir, "l00000000d1")
    sessions.create("l00000000d1", material_id="d1")
    with TestClient(app_with()) as c:
        for _ in range(50):
            q = c.get(f"/api/library/papers/{CHAT_PAPER_ID}").json()["questions"][0]
            if q["excerpt"]:
                break
            time.sleep(0.05)
        assert q["material_id"] == "d1" and q["thumb"] == "/api/materials/d1/d1.png"
        assert q["excerpt"] and "四棱锥" in q["excerpt"]
        assert c.get(q["thumb"]).status_code == 200


def test_errors(client, make_pdf):
    assert client.get("/api/library/papers/ppnothere").status_code == 404
    assert client.get("/api/library/papers/pp0123456789ab").status_code == 404
    assert client.get("/api/library/questions/999").status_code == 404
    assert client.post("/api/library/questions/999/open").status_code == 404
    assert client.get("/api/library/imports/ibnope").status_code == 404
    assert client.get("/api/library/papers", params={"cursor": "!!"}).status_code == 422
    bid = client.post("/api/library/imports", json={}).json()["id"]
    word = client.post(f"/api/library/imports/{bid}/files", files={"file": ("卷.docx", b"PK\x03\x04xxxx", "x")})
    assert word.status_code == 422 and word.json()["detail"]["reason"] == "word_unsupported"
    junk = client.post(f"/api/library/imports/{bid}/files", files={"file": ("a.txt", b"just some words", "text/plain")})
    assert junk.status_code == 422
    assert client.post(f"/api/library/imports/{bid}/text", json={"text": "   "}).status_code == 422
    client.post(f"/api/library/imports/{bid}/start")
    late = client.post(f"/api/library/imports/{bid}/files", files={"file": ("a.pdf", make_pdf({}), "x")})
    assert late.status_code == 409
    cancelled = client.post(f"/api/library/imports/{bid}/cancel").json()
    assert cancelled["status"] in ("done", "cancelled")


def test_upload_cap(client, monkeypatch):
    from tutor.library import api as lib_api

    bid = client.post("/api/library/imports", json={}).json()["id"]
    real = lib_api.read_paper_upload

    async def small(request, cap=1024):
        return await real(request, cap)

    monkeypatch.setattr(lib_api, "read_paper_upload", small)
    r = client.post(f"/api/library/imports/{bid}/files", files={"file": ("a.pdf", b"%PDF" + b"x" * 5000, "x")})
    assert r.status_code == 413


def test_paper_list_pages_with_a_cursor(client, make_pdf):
    files = [(f"{i}.pdf", make_pdf({"questions": [{"label": "1", "text": f"1.第{i}份卷的题"}]})) for i in range(5)]
    import_files(client, files)
    seen, cursor = [], None
    while True:
        page = client.get("/api/library/papers", params={"limit": 2, **({"cursor": cursor} if cursor else {})}).json()
        seen += [p["id"] for p in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 5 == len(set(seen))
    qs = client.get("/api/library/questions", params={"limit": 3}).json()
    assert len(qs["items"]) == 3 and qs["total"] == 5 and qs["next_cursor"]


def test_event_stream(client, make_pdf):
    b = import_files(client, [("a.pdf", paper_pdf(make_pdf))])
    pid = b.items[0].paper_id
    with client.stream("GET", "/api/library/events") as stream:
        client.patch(f"/api/library/papers/{pid}", json={"subject": "math"})
        event = None
        for line in stream.iter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and event == "paper":
                data = json.loads(line.split(":", 1)[1])
                assert data["id"] == pid and data["status"] == "ready" and data["counts"]["none"] == 3
                break


def test_logs_carry_no_question_text_answers_or_file_names(app_with, make_pdf, golden_lesson, lib_settings, caplog):
    caplog.set_level(logging.DEBUG)
    text_paper = "一、解答题\n1. 甲乙两车相向而行求相遇时间\n参考答案\n1. 相遇用时两小时整"
    with TestClient(app_with()) as client:
        b = import_files(client, [(FILE_NAME, paper_pdf(make_pdf))], text=text_paper)
        for item in b.items:
            for q in client.get(f"/api/library/papers/{item.paper_id}").json()["questions"]:
                client.get(f"/api/library/questions/{q['id']}", params={"answer": 1})
                client.post(f"/api/library/questions/{q['id']}/open")
        golden_lesson(lib_settings.lessons_dir, "l00000000e1")
        client.post("/api/sessions", json={"lesson_id": "l00000000e1", "text": "聊天里发的题目文字绝不进日志"})
    logged = caplog.text
    assert "library" in logged  # the library did log (ids and counts)
    for secret in (STEM, ANSWER, FILE_NAME, "高三二班王同学", "2025 期中数学测试卷", "甲乙两车相向而行",
                   "相遇用时两小时整", "聊天里发的题目文字"):
        assert secret not in logged, secret
