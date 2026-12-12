"""v0.8 generated pictures (WP8-G, ``tutor/prep/pictures.py``; docs/V05-ARCH.md §9.4, OPS §13.3, TEACH §11).

Everything runs against a wire-format mock of the OpenAI-compatible ``POST /openai/v1/images/generations`` (in process,
through ``httpx.ASGITransport``: no socket, no network). When ``tutor.testing.provider_mock`` has the endpoint (WP8-A
adds it) one more test runs against it. No real key exists: the connection carries a test value."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from contracts import ConnectionIn, Lesson, ModelOverride, OpPic

from boardscript import compile as compile_bs
from tutor.prep import pictures as P
from tutor.providers import ProviderHub
from tutor.providers.base import ResolvedConnection

TEST_KEY = "sk-test-pictures-0000"  # a test value for the mock; no real credential exists
CAPTION = "一辆小车在光滑水平面上"
CAPTION2 = "一颗卫星绕地球运行"
SCRIPT = f"""lesson t 小车
stanza b1 小车
> 想象一下这个情境@1。
@1 pic gen := {CAPTION}
> 这张图示意了小车的运动。
> 再看另一个情境@1。
@1 pic gen := {CAPTION2}
qa _fallback
> 好。
"""


def png(w: int = 64, h: int = 48, rgb: tuple[int, int, int] = (90, 140, 200)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@dataclass
class MockImages:
    """Wire-format stand-in for the images endpoint. ``mode``: b64 (default), url, svg, html, size400, auth401,
    server500, refuse."""

    mode: str = "b64"
    delay_s: float = 0.0
    calls: list[dict] = field(default_factory=list)
    auth: list[str | None] = field(default_factory=list)
    active: int = 0
    max_active: int = 0

    def app(self):
        app = FastAPI()

        @app.post("/openai/v1/images/generations")
        async def gen(request: Request):
            body = await request.json()
            self.calls.append(body)
            self.auth.append(request.headers.get("authorization"))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                if self.delay_s:
                    await asyncio.sleep(self.delay_s)
                if self.mode == "auth401":
                    return JSONResponse({"error": {"message": "bad key", "type": "invalid_request_error"}}, 401)
                if self.mode == "server500":
                    return JSONResponse({"error": {"message": "boom"}}, 500)
                if self.mode == "refuse":
                    return JSONResponse({"error": {"message": "content_policy_violation", "code": "content_policy_violation"}}, 400)
                if self.mode == "size400" and body["size"] != "1024x1024":
                    return JSONResponse({"error": {"message": "Invalid value for 'size'"}}, 400)
                data = {"svg": SVG, "html": b"<html>hi</html>"}.get(self.mode, png())
                if self.mode == "url":
                    return {"created": 1, "data": [{"url": "http://mock.test/files/img.png"}]}
                return {"created": 1, "data": [{"b64_json": base64.b64encode(data).decode()}]}
            finally:
                self.active -= 1

        @app.get("/files/img.png")
        async def file(request: Request):
            self.auth.append(request.headers.get("authorization"))
            return Response(png(), media_type="image/png")

        return app

    def transport(self) -> httpx.AsyncBaseTransport:
        return httpx.ASGITransport(app=self.app())


CONN = ResolvedConnection(id="conn-img", name="生图", kind="openai", base_url="http://mock.test/openai/v1", api_key=TEST_KEY)


def port(mock: MockImages) -> P.OpenAIImageGen:
    return P.OpenAIImageGen(CONN, "mock-image-1", transport=mock.transport())


@pytest.fixture(scope="module")
def lesson() -> Lesson:
    from kernel.engine import Kernel

    return compile_bs(SCRIPT, Kernel(), problem_text="小车 卫星", pic_gen=True)


def run(coro):
    return asyncio.run(coro)


def frame(lesson: Lesson) -> list[tuple]:
    """Everything that decides where and when things are on the board."""
    return [(u.id, u.dur, [(o.id, o.at, o.t, o.dur, o.k) for o in u.ops]) for s in lesson.stanzas for u in s.utts]


# ------------------------------------------------------------------ the lesson


def test_compiled_lesson_has_pending_pictures(lesson):
    ops = list(P.gen_ops(lesson))
    assert [(o.gen.n, o.gen.state, o.gen.caption, o.src) for o in ops] == [
        (1, "pending", CAPTION, "gen.1"), (2, "pending", CAPTION2, "gen.2")]


def test_off_by_default_no_request(lesson, tmp_path):
    assert P.load_prefs(tmp_path / "missing.json").on is False
    assert P.PicPrefs().on is False
    mock = MockImages()
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=False))
    assert mock.calls == []
    assert [(r.state, r.reason) for r in rep.results] == [("failed", "off")] * 2
    assert all(o.gen.state == "failed" and o.gen.img is None for o in P.gen_ops(rep.lesson))
    assert not (tmp_path / "pics").exists()
    rep = run(P.make_pictures(lesson, tmp_path, None, on=True))
    assert [r.reason for r in rep.results] == ["no_model"] * 2


def test_ready_writes_png_and_never_moves_the_board(lesson, tmp_path):
    mock = MockImages()
    updates: list[tuple[str, str]] = []
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=True, on_update=lambda op, g: updates.append((op, g.state))))
    assert [(r.state, r.reason) for r in rep.results] == [("ready", None), ("ready", None)]
    gens = [o.gen for o in P.gen_ops(rep.lesson)]
    assert [g.img for g in gens] == ["pics/gen.1.png", "pics/gen.2.png"]
    for g in gens:
        data = (tmp_path / g.img).read_bytes()
        assert data.startswith(b"\x89PNG") and (g.w, g.h) == (1024, 768)
    assert frame(rep.lesson) == frame(lesson)  # placeholder → image: nothing reflows or retimes
    assert [s for _, s in updates] == ["ready", "ready"]
    # the request: OpenAI images wire format, prompt from the caption only, key in the header, one at a time
    assert [c["size"] for c in mock.calls] == ["1024x768", "1024x768"]
    assert mock.calls[0]["model"] == "mock-image-1" and mock.calls[0]["response_format"] == "b64_json"
    assert CAPTION in mock.calls[0]["prompt"] and "文字" in mock.calls[0]["prompt"]
    assert mock.auth == [f"Bearer {TEST_KEY}"] * 2
    assert mock.max_active == 1
    # the input lesson is untouched
    assert {o.gen.state for o in P.gen_ops(lesson)} == {"pending"}


def test_timeout_gives_failed_card(lesson, tmp_path):
    assert P.GEN_TIMEOUT_S == 15.0
    mock = MockImages(delay_s=2.0)
    t0 = time.monotonic()
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=True, timeout_s=0.2))
    took = time.monotonic() - t0
    assert [(r.state, r.reason) for r in rep.results] == [("failed", "timeout")] * 2
    assert all(150 <= r.ms < 1000 for r in rep.results)
    assert took < 1.5  # two pictures, each cut at its own budget
    assert frame(rep.lesson) == frame(lesson)
    assert not list((tmp_path / "pics").glob("*")) if (tmp_path / "pics").exists() else True


@pytest.mark.parametrize("mode, reason, code", [
    ("svg", "bad_image", "type"), ("html", "bad_image", "type"), ("auth401", "provider", "auth"),
    ("server500", "provider", "server"), ("refuse", "refused", "refused"),
])
def test_failures_are_failed_cards(lesson, tmp_path, mode, reason, code):
    rep = run(P.make_pictures(lesson, tmp_path, port(MockImages(mode=mode)), on=True))
    assert {(r.state, r.reason, r.code) for r in rep.results} == {("failed", reason, code)}
    assert all(o.gen.img is None for o in P.gen_ops(rep.lesson))


def test_url_answer_and_size_fallback(lesson, tmp_path):
    mock = MockImages(mode="url")
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=True))
    assert {r.state for r in rep.results} == {"ready"}
    assert mock.auth[1] == f"Bearer {TEST_KEY}"  # same host: the download may carry the key
    mock = MockImages(mode="size400")
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=True))
    assert {r.state for r in rep.results} == {"ready"}
    assert [c["size"] for c in mock.calls] == ["1024x768", "1024x1024"] * 2


def test_url_on_other_host_gets_no_key():
    seen: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/images/generations"):
            return httpx.Response(200, json={"data": [{"url": "http://cdn.other.test/x.png"}]})
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, content=png(), headers={"content-type": "text/plain"})

    got = run(P.OpenAIImageGen(CONN, "m", transport=httpx.MockTransport(handler)).generate("p", 1024, 768))
    assert got.mime == "image/png" and seen == [None]  # type decided by the bytes, not the header


def test_refused_captions_are_never_sent(lesson, tmp_path):
    for bad in ["一张明星的照片", "血腥的战场", "速度 v=3 的小车", "", "长" * 41]:
        assert P.refuse_reason(bad)
    assert P.refuse_reason(CAPTION) is None
    ops = list(P.gen_ops(lesson))
    bad = P.apply_states(lesson, {1: ops[0].gen.model_copy(update={"caption": "一张明星的照片"})})
    mock = MockImages()
    rep = run(P.make_pictures(bad, tmp_path, port(mock), on=True))
    assert [(r.n, r.state, r.reason) for r in rep.results] == [(1, "failed", "refused"), (2, "ready", None)]
    assert len(mock.calls) == 1 and "明星" not in mock.calls[0]["prompt"]


def test_at_most_four_per_lesson(lesson, tmp_path):
    base = lesson.model_copy(deep=True)
    utt = base.stanzas[0].utts[0]
    proto = utt.ops[0]
    extra = [proto.model_copy(update={"id": f"x{n}", "src": f"gen.{n}", "gen": proto.gen.model_copy(update={"n": n})})
             for n in range(3, 6)]
    utt.ops.extend(extra)
    mock = MockImages()
    rep = run(P.make_pictures(base, tmp_path, port(mock), on=True))
    assert [r.reason for r in rep.results].count("over_limit") == 1
    assert len(mock.calls) == 4


def test_settled_pictures_are_not_redone_and_fail_pending(lesson, tmp_path):
    mock = MockImages()
    rep = run(P.make_pictures(lesson, tmp_path, port(mock), on=True))
    again = run(P.make_pictures(rep.lesson, tmp_path, port(mock), on=True))
    assert again.results == [] and len(mock.calls) == 2
    assert {o.gen.state for o in P.gen_ops(P.fail_pending(lesson))} == {"failed"}
    assert P.fail_pending(rep.lesson) == rep.lesson


def test_detail_refs():
    from kernel.engine import Kernel

    ok = compile_bs(SCRIPT, Kernel(), problem_text="小车 卫星", pic_gen=True)
    assert P.detail_refs(ok) == []
    leaning = SCRIPT.replace("这张图示意了小车的运动。", "看图中左边的小车，数一数有几个轮子。")
    bad = compile_bs(leaning, Kernel(), problem_text="小车 卫星", pic_gen=True)
    refs = P.detail_refs(bad)
    assert refs == ["b1.u2：讲稿依赖了生成插图里的细节（插图只作示意，可能没有生成出来）"]
    assert "小车" not in refs[0]
    assert "pic gen" in P.WRITER_RULE and "4" in P.WRITER_RULE


def test_patch_package_updates_every_speed(lesson, tmp_path):
    (tmp_path / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    (tmp_path / "lesson@1.25.json").write_text(lesson.model_copy(update={"speed": 1.25}).model_dump_json(), encoding="utf-8")
    rep = run(P.make_pictures(lesson, tmp_path, port(MockImages()), on=True))
    changed = P.patch_package(tmp_path, rep.states)
    assert sorted(p.name for p in changed) == ["lesson.json", "lesson@1.25.json"]
    for name in ("lesson.json", "lesson@1.25.json"):
        got = Lesson.model_validate_json((tmp_path / name).read_text(encoding="utf-8"))
        assert [o.gen.state for o in P.gen_ops(got)] == ["ready", "ready"]
    assert P.patch_package(tmp_path, rep.states) == []


def test_sniff():
    assert P.sniff(png()).ext == "png"
    assert P.sniff(b"\xff\xd8\xff\xe0" + b"\0" * 100).ext == "jpg"
    assert P.sniff(b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 20).ext == "webp"
    for bad in [SVG, b"GIF89a" + b"\0" * 40, b"", png(5000, 1)[:40]]:
        with pytest.raises(P.BadImage):
            P.sniff(bad)


def test_logs_carry_no_caption(lesson, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    run(P.make_pictures(lesson, tmp_path, port(MockImages()), on=True))
    text = caplog.text
    assert "pic gen n=1 state=ready" in text
    assert CAPTION not in text and CAPTION2 not in text and TEST_KEY not in text


# ------------------------------------------------------------------ model choice and the router


def hub_with_image_model(tmp_path: Path, env: dict | None = None) -> ProviderHub:
    hub = ProviderHub(tmp_path / "settings" / "providers.json", env=env or {})
    hub.upsert(None, ConnectionIn(name="生图", kind="openai", base_url="http://mock.test/openai/v1", api_key=TEST_KEY,
                                  models=[ModelOverride(id="mock-image-1", caps=["image_gen"]),
                                          ModelOverride(id="mock-chat", caps=["chat"])]))
    return hub


def test_resolve_image_model(tmp_path):
    empty = ProviderHub(tmp_path / "e.json", env={})
    assert "没有能生成图片的模型" in P.resolve_image_model(empty, P.PicPrefs(on=True), {})
    hub = hub_with_image_model(tmp_path)
    got = P.resolve_image_model(hub, P.PicPrefs(on=True), {})
    assert isinstance(got, P.ImageModel) and got.model == "mock-image-1" and got.why.startswith("自动")
    cid = got.conn.id
    pinned = P.resolve_image_model(hub, P.PicPrefs(on=True, model=f"{cid}:other"), {})
    assert pinned.model == "other"
    env = P.resolve_image_model(hub, P.PicPrefs(on=True, model=f"{cid}:other"), {P.ENV_MODEL: f"{cid}:from-env"})
    assert env.model == "from-env"
    assert "不存在" in P.resolve_image_model(hub, P.PicPrefs(model="nope:x"), {})
    assert P.image_port(hub, P.PicPrefs(on=False), {}) is None
    assert isinstance(P.image_port(hub, P.PicPrefs(on=True), {}), P.OpenAIImageGen)


def test_end_to_end_with_hub(lesson, tmp_path):
    hub = hub_with_image_model(tmp_path)
    mock = MockImages()
    p = P.image_port(hub, P.PicPrefs(on=True), {}, transport=mock.transport())
    rep = run(P.make_pictures(lesson, tmp_path / "lesson", p, on=True))
    assert {r.state for r in rep.results} == {"ready"} and rep.model.endswith(":mock-image-1")


def test_router(lesson, tmp_path):
    from fastapi.testclient import TestClient

    hub = hub_with_image_model(tmp_path)
    prefs = P.prefs_path(hub.path)
    folder = tmp_path / "lessons" / "l1"
    run(P.make_pictures(lesson, folder, port(MockImages()), on=True))
    (folder / P.PIC_DIR / "gen.9.png").write_bytes(SVG)  # an SVG under a png name is never served
    app = FastAPI()
    app.include_router(P.build_pic_router(prefs, hub, lambda i: tmp_path / "lessons" / i if i == "l1" else None, env={}))
    c = TestClient(app)
    got = c.get("/api/settings/pictures").json()
    assert got["on"] is False and got["model"] is None and got["using"].endswith(":mock-image-1")
    assert got["timeout_s"] == 15.0 and got["max_per_lesson"] == 4 and len(got["candidates"]) == 1
    assert c.put("/api/settings/pictures", json={"on": True}).json()["on"] is True
    assert json.loads(prefs.read_text()) == {"on": True, "model": None}
    assert prefs.stat().st_mode & 0o777 == 0o600
    assert c.get("/api/settings/pictures").json()["on"] is True
    assert c.put("/api/settings/pictures", json={"on": True, "model": "bad"}).status_code == 400
    assert c.put("/api/settings/pictures", json={"on": True, "key": "x"}).status_code == 422
    r = c.get("/api/lessons/l1/pics/gen.1.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert r.headers["x-content-type-options"] == "nosniff"
    for bad in ["gen.9.png", "gen.1.svg", "..%2Flesson.json", "gen.3.png"]:
        assert c.get(f"/api/lessons/l1/pics/{bad}").status_code == 404
    assert c.get("/api/lessons/zz/pics/gen.1.png").status_code == 404


def test_against_provider_mock(lesson, tmp_path):
    """The shared mock endpoint of WP8-A (deterministic PNG, url answers, refusals, delays)."""
    from tutor.testing import provider_mock

    cfg = provider_mock.MockConfig()
    routes = {getattr(r, "path", "") for r in provider_mock.make_app(cfg).routes}
    assert "/openai/v1/images/generations" in routes  # WP8-A's mock endpoint (integration: no skip any more)
    conn = ResolvedConnection(id="m", name="mock", kind="openai", base_url="http://mock.test/openai/v1",
                              api_key=provider_mock.KEY)

    def port_for(cfg) -> P.OpenAIImageGen:
        return P.OpenAIImageGen(conn, "gpt-image-1", transport=httpx.ASGITransport(app=provider_mock.make_app(cfg)))

    rep = run(P.make_pictures(lesson, tmp_path / "a", port_for(cfg), on=True))
    assert {r.state for r in rep.results} == {"ready"}, rep.results
    first = (tmp_path / "a" / "pics" / "gen.1.png").read_bytes()
    assert P.sniff(first).mime == "image/png"
    run(P.make_pictures(lesson, tmp_path / "b", port_for(provider_mock.MockConfig()), on=True))
    assert (tmp_path / "b" / "pics" / "gen.1.png").read_bytes() == first  # deterministic
    sent = [e for e in cfg.log if e.get("path", "").endswith("/images/generations")]
    assert len(sent) == 2 and all(provider_mock.KEY not in json.dumps(e, ensure_ascii=False) for e in sent)

    rep = run(P.make_pictures(lesson, tmp_path / "c", port_for(provider_mock.MockConfig(image_refuse=True)), on=True))
    assert {(r.state, r.reason) for r in rep.results} == {("failed", "refused")}
    t0 = time.monotonic()
    rep = run(P.make_pictures(lesson, tmp_path / "d", port_for(provider_mock.MockConfig(image_delay_s=1.0)), on=True,
                              timeout_s=0.2))
    assert {(r.state, r.reason) for r in rep.results} == {("failed", "timeout")}
    assert time.monotonic() - t0 < 1.5
    rep = run(P.make_pictures(lesson, tmp_path / "e", port_for(provider_mock.MockConfig(fail={"/images/generations": [503, 503]})),
                              on=True))
    assert [(r.state, r.code) for r in rep.results] == [("failed", "server"), ("failed", "server")]
