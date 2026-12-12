"""/api/sessions through the real app (docs/handoff/CHAT.md): create after POST /api/lessons, the status follows the
prep job (which runs with no page watching), the ready lesson names the session, rename / pin / delete, messages,
search, and the lessons of sessions are kept by the uploaded-lesson TTL."""

import time

import pytest
from contracts import ChatSession, ChatSessionDetail
from fastapi.testclient import TestClient

from tutor.app import create_app


@pytest.fixture
def client(settings, deps):
    with TestClient(create_app(settings, lambda: deps)) as c:
        yield c


def wait_status(client, sid, want, tries=300) -> ChatSession:
    for _ in range(tries):
        s = ChatSession.model_validate(client.get(f"/api/sessions/{sid}").json()["session"])
        if s.status == want:
            return s
        time.sleep(0.01)
    raise AssertionError(f"session never became {want}")


def test_session_lifecycle(client, p01_text, settings):
    assert client.get("/api/sessions").json() == {"sessions": []}
    lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    r = client.post("/api/sessions", json={"lesson_id": lesson_id, "text": p01_text})
    assert r.status_code == 200
    s = ChatSession.model_validate(r.json())
    # before the lesson is ready the title is the start of the problem text (the silent replay may be done already)
    assert (s.status, s.title) in (("preparing", title_of(p01_text)), ("ready", "四棱锥二面角"))
    # nothing subscribes to the lesson's events: the prep job still finishes, and the lesson names the session
    ready = wait_status(client, s.id, "ready")
    assert ready.title == "四棱锥二面角"

    detail = ChatSessionDetail.model_validate(client.get(f"/api/sessions/{s.id}").json())
    assert [(m.role, m.kind) for m in detail.messages] == [("user", "problem"), ("tutor", "lesson")]
    assert detail.messages[0].text == p01_text and detail.messages[1].lesson_id == lesson_id

    q = client.post(f"/api/sessions/{s.id}/messages", json={"role": "user", "kind": "ask", "text": "为什么 BD⊥AC？"})
    assert q.status_code == 200 and q.json()["kind"] == "ask"
    client.post(f"/api/sessions/{s.id}/messages", json={"role": "tutor", "kind": "answer", "text": "因为底面是正方形。"})
    assert client.post(f"/api/sessions/{s.id}/messages", json={"role": "user", "kind": "lesson", "text": "x"}).status_code == 422
    assert client.post(f"/api/sessions/{s.id}/messages", json={"role": "user", "kind": "ask", "text": ""}).status_code == 422
    assert [m["kind"] for m in client.get(f"/api/sessions/{s.id}").json()["messages"]][-2:] == ["ask", "answer"]

    hits = client.get("/api/sessions", params={"q": "正方形"}).json()["sessions"]
    assert [h["id"] for h in hits] == [s.id] and "正方形" in hits[0]["match"]
    assert client.get("/api/sessions", params={"q": "没有这个词"}).json()["sessions"] == []

    p = client.patch(f"/api/sessions/{s.id}", json={"title": "我的二面角", "pinned": True}).json()
    assert (p["title"], p["pinned"]) == ("我的二面角", True)
    assert client.get(f"/api/sessions/{s.id}").json()["session"]["title"] == "我的二面角"  # not renamed back

    assert client.delete(f"/api/sessions/{s.id}").status_code == 204
    assert client.get(f"/api/sessions/{s.id}").status_code == 404
    assert client.delete(f"/api/sessions/{s.id}").status_code == 404
    assert (settings.data_dir / "sessions.db").is_file()


def test_unknown_ids_and_samples(client, settings):
    assert client.post("/api/sessions", json={"lesson_id": "lnope000000"}).status_code == 404
    assert client.post("/api/sessions", json={"lesson_id": "../x"}).status_code == 404
    assert client.get("/api/sessions/snotasession").status_code == 404
    assert client.patch("/api/sessions/../../x", json={"pinned": True}).status_code == 404
    # a session on an existing lesson (a sample, say) needs no prep; a lesson that disappears reads as missing
    folder = settings.lessons_dir / "p01"
    folder.mkdir(parents=True)
    from pathlib import Path

    golden = Path(__file__).resolve().parents[4] / "fixtures" / "golden" / "p01.lesson.json"
    (folder / "lesson.json").write_text(golden.read_text(encoding="utf-8"), encoding="utf-8")
    s = client.post("/api/sessions", json={"lesson_id": "p01", "title": "四棱锥二面角"}).json()
    assert s["status"] == "ready" and s["title"] == "四棱锥二面角"
    import shutil

    shutil.rmtree(folder)
    client.app.state.store._states.pop("p01", None)
    assert client.get(f"/api/sessions/{s['id']}").json()["session"]["status"] == "missing"


def test_failed_prep_marks_the_session(client):
    text = "已知数列 {an} 满足 a1=1，求它的通项公式。"
    lesson_id = client.post("/api/lessons", json={"text": text}).json()["lesson_id"]
    s = client.post("/api/sessions", json={"lesson_id": lesson_id, "text": text}).json()
    failed = wait_status(client, s["id"], "failed")
    assert failed.reason == "model_not_configured" and failed.title == title_of(text)


def title_of(text):
    from tutor.sessions import title_from_text

    return title_from_text(text)


def test_ttl_keeps_the_lessons_of_sessions(client, settings, p01_text):
    import os

    from tutor.prep.store import lesson_id_for

    assert client.get("/api/sessions").json() == {"sessions": []}  # the database exists (its one-time import is done)
    old = settings.lessons_dir / "l0000000001"
    kept = settings.lessons_dir / "l0000000002"
    for d in (old, kept):
        d.mkdir(parents=True)
        (d / "lesson.json").write_text("{}", encoding="utf-8")
        past = time.time() - 30 * 86400
        for f in (d, d / "lesson.json"):
            os.utime(f, (past, past))
    client.app.state.sessions.create("l0000000002", text="题")
    lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]  # a new job prunes
    assert lesson_id == lesson_id_for(None, p01_text)
    for _ in range(100):
        if not old.exists():
            break
        time.sleep(0.01)
    assert not old.exists() and kept.exists()
