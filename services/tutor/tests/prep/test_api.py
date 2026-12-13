"""REST surface and the voice WebSocket, through the real FastAPI app (no network)."""

import json
import os
import time

import httpx
import pytest
from contracts import LessonState, MaterialDetail
from fastapi.testclient import TestClient

from tutor.api.routes import DRAIN_FACTOR, FORM_OVERHEAD_BYTES, MAX_JOB_RUNS, MAX_UPLOAD_BYTES, read_upload
from tutor.app import create_app
from tutor.prep.store import JOB_FILE, lesson_id_for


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

    utt = state.lesson.stanzas[0].utts[0]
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
        ws.send_json({"t": "greet", "lesson_id": lesson_id, "caps": caps})
        ready = ws.receive_json()
        assert (ready["t"], ready["model"], ready["tts"]) == ("ready", "replay", "none")
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 1200, "state": "playing"})

        def ask(text):
            ws.send_json({"t": "ask", "text": text, "via": "typed"})
            msgs = [ws.receive_json()]
            while msgs[-1]["t"] not in ("turn.end", "error") and msgs[0]["verdict"] == "commit":
                msgs.append(ws.receive_json())
            return msgs

        ruling, *utts, end = ask("为什么角 BED 是平面角？")
        assert (ruling["verdict"], ruling["qa"]) == ("commit", "q1")
        assert [m["t"] for m in utts] == ["live.utt"] and utts[0]["utt"] == json.loads(lesson.qas[0].utts[0].model_dump_json())
        assert end == {"t": "turn.end", "resume": {"stanza": "b3", "utt": "b3.u2"}, "turn": 1}  # v0.6: turns are numbered

        ruling, *utts, end = ask("今天天气怎么样")
        assert ruling["qa"] == "_fallback" and [m["utt"]["id"] for m in utts] == ["qa._fallback.u1"]

    with client.websocket_connect("/ws/session") as ws:
        ws.send_json({"t": "greet", "lesson_id": "nope", "caps": caps})
        assert ws.receive_json()["code"] == "lesson_not_found"


# ---------------------------------------------------------------- upload size cap (review defect #14)


def counting_ingest(seen):
    def ingest(request: httpx.Request) -> httpx.Response:
        seen.append(len(request.content))
        return httpx.Response(200, json={"material_id": "m-1"})

    return ingest


def test_upload_at_the_cap_passes_and_one_byte_more_is_413(client, deps, make_materials, monkeypatch):
    monkeypatch.setattr("tutor.api.routes.MAX_UPLOAD_BYTES", 4096)
    seen: list[int] = []
    deps.materials = make_materials(counting_ingest(seen))
    r = client.post("/api/materials", files={"file": ("q.png", b"x" * 4096, "image/png")})
    assert r.status_code == 200 and r.json() == {"material_id": "m-1"} and len(seen) == 1
    r = client.post("/api/materials", files={"file": ("q.png", b"x" * 4097, "image/png")})
    assert r.status_code == 413 and r.json()["detail"]["reason"] == "too_large"
    assert len(seen) == 1  # nothing was sent on to ingest


def test_the_real_cap_is_40_mb_and_an_oversized_body_is_refused_from_its_header(client, deps, make_materials):
    assert MAX_UPLOAD_BYTES == 40 * 1024 * 1024  # ingest.app.MAX_BYTES
    seen: list[int] = []
    deps.materials = make_materials(counting_ingest(seen))
    # 41 MB declared: refused on Content-Length alone, whatever has arrived of the body
    headers = {"content-type": "multipart/form-data; boundary=b", "content-length": str(41 * 1024 * 1024)}
    r = client.post("/api/materials", content=b"--b\r\n", headers=headers)
    assert r.status_code == 413 and "40 MB" in r.json()["detail"]["message"] and seen == []


async def test_a_chunked_upload_is_cut_off_while_it_streams():
    """No Content-Length: the body is counted as it arrives and refused once it is past the cap."""
    from fastapi import HTTPException
    from starlette.requests import Request

    cap, chunk = 1000, b"x" * 512
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="q.png"\r\nContent-Type: image/png\r\n\r\n'
    chunks = [head, *[chunk] * 400, b"\r\n--b--\r\n"]
    served = 0

    async def receive():
        nonlocal served
        served += 1
        return {"type": "http.request", "body": chunks[served - 1], "more_body": served < len(chunks)}

    scope = {"type": "http", "method": "POST", "path": "/api/materials", "query_string": b"", "app": object(),
             "headers": [(b"content-type", b"multipart/form-data; boundary=b")]}
    with pytest.raises(HTTPException) as e:
        await read_upload(Request(scope, receive), cap)
    assert e.value.status_code == 413
    assert served == len(chunks)  # the rest was read and dropped, so the client gets the answer

    served, chunks = 0, [head, *[chunk] * 4000, b"\r\n--b--\r\n"]  # far too much: not even drained
    with pytest.raises(HTTPException) as e:
        await read_upload(Request(scope, receive), cap)
    assert e.value.status_code == 413 and served * 512 <= DRAIN_FACTOR * (cap + FORM_OVERHEAD_BYTES) + 3 * 512

    served, chunks = 0, [head, b"y" * 700, b"\r\n--b--\r\n"]
    assert await read_upload(Request(scope, receive), cap) == ("q.png", b"y" * 700, "image/png")


def test_upload_without_a_file_part_is_422(client):
    assert client.post("/api/materials", data={"name": "x"}).status_code == 422
    assert client.post("/api/materials", json={"file": "x"}).status_code == 422


# ---------------------------------------------------------------- uploaded lessons: ids, resume, clean-up (WP7 leftovers)


def test_the_same_request_reuses_its_lesson_folder(client, settings, p01_text, deps, voiced_tts):
    deps.tts = voiced_tts
    first = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    assert first == lesson_id_for(None, p01_text) and wait_done(client, first).status == "ready"
    again = client.post("/api/lessons", json={"text": "  " + p01_text.replace("\n", " \n ")}).json()["lesson_id"]
    assert again == first and wait_done(client, again).status == "ready"
    other = client.post("/api/lessons", json={"material_id": "d2"}).json()["lesson_id"]
    assert other != first and wait_done(client, other).lesson.title == "直三棱柱线面角"
    assert sorted(p.name for p in settings.lessons_dir.iterdir()) == sorted([first, other])
    assert not list(settings.lessons_dir.glob(f"*/{JOB_FILE}"))  # finished jobs leave no request behind


def test_a_second_request_joins_the_running_job(client, p01_text, deps):
    import asyncio

    gate, calls, inner = asyncio.Event(), [], deps.model

    class SlowModel:
        name = "slow"

        async def complete(self, req):
            calls.append(req)
            await gate.wait()
            return await inner.complete(req)

    deps.model = SlowModel()
    a = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    b = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    assert a == b
    client.portal.call(gate.set)
    assert wait_done(client, a).status == "ready" and len(calls) == 1


def test_a_job_left_by_a_dead_process_is_resumed(settings, deps, p01_text):
    """What `pnpm dev --reload` does to a lesson that was being prepared: the next process finds the
    request in job.json and runs it again."""
    lesson_id = lesson_id_for(None, p01_text)
    folder = settings.lessons_dir / lesson_id
    folder.mkdir(parents=True)
    (folder / JOB_FILE).write_text(json.dumps({"material_id": None, "text": p01_text, "run": 1}), encoding="utf-8")
    with TestClient(create_app(settings, lambda: deps)) as client:
        assert client.get(f"/api/lessons/{lesson_id}").status_code == 200  # not 404: the job is back
        state = wait_done(client, lesson_id)
        assert state.status == "ready" and state.lesson.id == lesson_id
        assert sse_states(client, lesson_id)[-1].status == "ready"
    assert not (folder / JOB_FILE).exists() and (folder / "lesson.json").is_file()


def test_a_clean_shutdown_keeps_the_job_and_does_not_count_the_run(settings, deps, p01_text):
    import asyncio

    class StuckModel:
        name = "stuck"

        async def complete(self, req):
            await asyncio.Event().wait()

    model, deps.model = deps.model, StuckModel()
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
        marker = settings.lessons_dir / lesson_id / JOB_FILE
        request = json.loads(marker.read_text(encoding="utf-8"))
        assert {k: request[k] for k in ("material_id", "text", "run")} == {"material_id": None, "text": p01_text, "run": 1}
        assert len(request["key"]) == 64  # the lesson-cache key, recorded when the run ends well
        assert client.get(f"/api/lessons/{lesson_id}").json()["status"] == "model"
    # the app was shut down as by SIGTERM (reload, Ctrl-C): the job was cancelled, the request stays
    assert json.loads(marker.read_text(encoding="utf-8"))["run"] == 0
    deps.model = model
    for _ in range(MAX_JOB_RUNS + 2):  # reloading many times in a row never uses the job up
        with TestClient(create_app(settings, lambda: deps)) as client:
            state = client.get(f"/api/lessons/{lesson_id}").json()
            assert state["status"] != "failed"
    with TestClient(create_app(settings, lambda: deps)) as client:
        assert wait_done(client, lesson_id).status == "ready"
    assert not marker.exists()


def test_a_job_that_keeps_dying_is_given_up(settings, deps, p01_text):
    folder = settings.lessons_dir / "labcdef0123"
    folder.mkdir(parents=True)
    (folder / JOB_FILE).write_text(json.dumps({"material_id": None, "text": p01_text, "run": MAX_JOB_RUNS}), encoding="utf-8")
    broken = settings.lessons_dir / "l0000000000"
    broken.mkdir()
    (broken / JOB_FILE).write_text("{not json", encoding="utf-8")
    with TestClient(create_app(settings, lambda: deps)) as client:
        state = LessonState.model_validate(client.get("/api/lessons/labcdef0123").json())
        assert (state.status, state.reason) == ("failed", "internal_error") and "中断" in state.message
        assert client.get("/api/lessons/l0000000000").status_code == 404
    assert not (folder / JOB_FILE).exists() and not (broken / JOB_FILE).exists()


def test_old_uploaded_lessons_are_removed_when_a_new_one_is_made(client, settings, p01_text, p01_lesson):
    week = 7 * 86400

    def package(name, age_s, file="lesson.json"):
        folder = settings.lessons_dir / name
        folder.mkdir(parents=True)
        (folder / file).write_text(p01_lesson.model_dump_json() if file == "lesson.json" else "{}", encoding="utf-8")
        for path in (folder / file, folder):
            os.utime(path, (time.time() - age_s,) * 2)
        return folder

    old = package("l1111111111", week + 3600)
    old_failed = package("l2222222222", week + 3600, "state.json")
    old_tmp = package("l3333333333.tmp", week + 3600)
    recent = package("l4444444444", week - 3600)
    named = package("p01", 10 * week)  # tutor-prep packages are never touched
    custom = package("demo", 10 * week)
    unfinished = package("l5555555555", week + 3600, JOB_FILE)  # some process still owes this job: not pruned

    lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
    assert wait_done(client, lesson_id).status == "ready"
    assert not old.exists() and not old_failed.exists() and not old_tmp.exists()
    assert recent.is_dir() and named.is_dir() and custom.is_dir() and (settings.lessons_dir / lesson_id).is_dir()
    assert (unfinished / JOB_FILE).is_file()
    assert client.get("/api/lessons/l1111111111").status_code == 404


def test_ttl_zero_keeps_everything(client, settings, p01_text, p01_lesson, monkeypatch):
    monkeypatch.setenv("LT_LESSON_TTL_DAYS", "0")
    folder = settings.lessons_dir / "l1111111111"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
    for path in (folder / "lesson.json", folder):
        os.utime(path, (time.time() - 30 * 86400,) * 2)
    wait_done(client, client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"])
    assert folder.is_dir()
