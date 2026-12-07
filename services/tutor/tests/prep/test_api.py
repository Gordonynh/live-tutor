"""REST surface and the voice WebSocket, through the real FastAPI app (no network)."""

import json
import time

import httpx
import pytest
from contracts import LessonState, MaterialDetail
from fastapi.testclient import TestClient

from tutor.app import create_app


@pytest.fixture
def client(settings, deps):
    with TestClient(create_app(settings, lambda: deps)) as c:
        yield c


def wait_done(client, lesson_id) -> LessonState:
    for _ in range(200):
        state = LessonState.model_validate(client.get(f"/api/lessons/{lesson_id}").json())
        if state.status in ("ready", "failed"):
            return state
        time.sleep(0.01)
    raise AssertionError("prep did not finish")


def sse_states(client, lesson_id) -> list[LessonState]:
    r = client.get(f"/api/lessons/{lesson_id}/events")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    return [LessonState.model_validate_json(ln[5:].strip()) for ln in r.text.splitlines() if ln.startswith("data:")]


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_lesson_from_text_becomes_ready(client, p01_text, deps, voiced_tts):
    deps.tts = voiced_tts
    r = client.post("/api/lessons", json={"text": p01_text})
    assert r.status_code == 200
    lesson_id = r.json()["lesson_id"]
    state = wait_done(client, lesson_id)
    assert state.status == "ready" and state.lesson.id == lesson_id and len(state.lesson.qas) >= 5
    assert lesson_id in client.get("/api/lessons").json()

    events = sse_states(client, lesson_id)  # late subscriber: just the final state
    assert [e.status for e in events] == ["ready"] and events[0].lesson == state.lesson

    utt = state.lesson.beats[0].utts[0]
    audio = client.get(f"/api/lessons/{lesson_id}/{utt.audio}")
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert audio.content == b"ID3" + utt.say.encode()
    assert client.get(f"/api/lessons/{lesson_id}/audio/nope.mp3").status_code == 404
    assert client.get(f"/api/lessons/{lesson_id}/audio/..%2Flesson.json").status_code == 404


def test_unknown_problem_reports_model_not_configured(client):
    lesson_id = client.post("/api/lessons", json={"text": "已知数列 {an} 满足 a1=1，求它的通项公式。"}).json()["lesson_id"]
    state = wait_done(client, lesson_id)
    assert (state.status, state.reason, state.lesson) == ("failed", "model_not_configured", None)
    assert sse_states(client, lesson_id)[-1].reason == "model_not_configured"


def test_sse_streams_progress(client, p01_text, deps):
    import asyncio

    gate = asyncio.Event()
    inner = deps.tts

    class SlowTts:
        name = "slow"

        async def synthesize(self, say):
            await gate.wait()
            return await inner.synthesize(say)

    deps.tts = SlowTts()
    lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    for _ in range(200):
        if client.get(f"/api/lessons/{lesson_id}").json()["status"] == "tts":
            break
        time.sleep(0.01)
    client.portal.call(gate.set)  # release TTS once the subscriber below is likely attached
    statuses = [e.status for e in sse_states(client, lesson_id)]
    assert statuses[-1] == "ready" and set(statuses) <= {"tts", "ready"}


def test_lesson_requests_are_validated(client):
    assert client.post("/api/lessons", json={}).status_code == 422
    assert client.post("/api/lessons", json={"text": "  "}).status_code == 422
    assert client.post("/api/lessons", json={"text": "x", "bogus": 1}).status_code == 422
    assert client.get("/api/lessons/nope").status_code == 404
    assert client.get("/api/lessons/nope/events").status_code == 404
    assert client.get("/api/lessons/..%2F..%2Fetc").status_code == 404


def test_prepared_package_on_disk_is_served(client, settings, p01_lesson):
    folder = settings.lessons_dir / "p01"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
    assert client.get("/api/lessons/p01").json()["status"] == "ready"
    p01_lesson.title = "改过的标题"  # tutor-prep re-run while the server is up
    time.sleep(0.01)
    (folder / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
    assert client.get("/api/lessons/p01").json()["lesson"]["title"] == "改过的标题"


def test_materials_fall_back_to_golden_fixtures(client, root):
    detail = MaterialDetail.model_validate(client.get("/api/materials/d1").json())
    assert detail.material.id == "d1" and "PA⊥底面ABCD" in detail.material.text
    assert "[D1.q1.L2] PA⊥底面ABCD" in detail.summary
    png = client.get(f"/api/materials/d1/{detail.material.pages[0].img}")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.content == (root / "fixtures/golden/d1.png").read_bytes()
    assert client.get("/api/materials/d1/d1.index.json").status_code == 502  # not a page image; ingest is down
    assert client.get("/api/materials/zzz").status_code == 502
    r = client.post("/api/materials", files={"file": ("q.png", b"\x89PNG", "image/png")})
    assert r.status_code == 502 and r.json()["detail"]["reason"] == "ingest_unavailable"


def test_materials_are_proxied_to_ingest(client, deps, make_materials):
    fixture = make_materials().fixture("d1")
    seen = []

    def ingest(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.method == "POST" and request.url.path == "/materials":
            assert b'filename="q.png"' in request.content and b"\x89PNG" in request.content
            return httpx.Response(200, json={"material_id": "m-1"})
        if request.url.path == "/materials/m-1":
            return httpx.Response(200, content=fixture.model_dump_json(), headers={"content-type": "application/json"})
        if request.url.path == "/materials/m-1/pages/0.png":
            return httpx.Response(200, content=b"PNGDATA", headers={"content-type": "image/png"})
        return httpx.Response(404, json={"detail": "not found"})

    deps.materials = make_materials(ingest)
    r = client.post("/api/materials", files={"file": ("q.png", b"\x89PNG", "image/png")})
    assert r.status_code == 200 and r.json() == {"material_id": "m-1"}
    assert client.get("/api/materials/m-1").json()["index"]["blocks"][0]["id"] == "q1"
    assert client.get("/api/materials/m-1/pages/0.png").content == b"PNGDATA"
    assert client.get("/api/materials/m-2").status_code == 404
    assert seen == ["POST /materials", "GET /materials/m-1", "GET /materials/m-1/pages/0.png", "GET /materials/m-2"]


def test_voice_session_answers_from_qa_branches(client, p01_text):
    lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    lesson = wait_done(client, lesson_id).lesson
    caps = {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}
    with client.websocket_connect("/ws/session") as ws:
        ws.send_json({"t": "hello", "lesson_id": lesson_id, "caps": caps})
        ready = ws.receive_json()
        assert (ready["t"], ready["model"], ready["tts"]) == ("ready", "replay", "none")
        ws.send_json({"t": "pos", "beat": "b3", "utt": "b3.u2", "ms": 1200, "state": "playing"})

        def ask(text):
            ws.send_json({"t": "ask", "text": text, "via": "typed"})
            msgs = [ws.receive_json()]
            while msgs[-1]["t"] not in ("turn.end", "error") and msgs[0]["verdict"] == "commit":
                msgs.append(ws.receive_json())
            return msgs

        ruling, *utts, end = ask("为什么角 BED 是平面角？")
        assert (ruling["verdict"], ruling["qa"]) == ("commit", "q1")
        assert [m["t"] for m in utts] == ["live.utt"] and utts[0]["utt"] == json.loads(lesson.qas[0].utts[0].model_dump_json())
        assert end == {"t": "turn.end", "resume": {"beat": "b3", "utt": "b3.u2"}}

        ruling, *utts, end = ask("今天天气怎么样")
        assert ruling["qa"] == "_fallback" and [m["utt"]["id"] for m in utts] == ["qa._fallback.u1"]

    with client.websocket_connect("/ws/session") as ws:
        ws.send_json({"t": "hello", "lesson_id": "nope", "caps": caps})
        assert ws.receive_json()["code"] == "lesson_not_found"
