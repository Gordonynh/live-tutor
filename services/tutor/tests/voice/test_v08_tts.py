"""v0.8 streamed synthesis, adapter side (docs/V05-ARCH.md §6.7, §9.4 WP8-A; docs/handoff/V08-0.md §8).

Every streaming ``TtsPort.stream`` against its wire-format mock, no key, no network:

* ``OpenAICompatTts.stream`` ↔ ``provider_mock`` ``POST /openai/v1/audio/speech`` (``response_format: "pcm"``,
  chunked);
* ``DashScopeTts.stream`` ↔ ``testing/mock_dashscope.py`` (CosyVoice over the inference WebSocket);
* ``VolcengineTts.stream`` ↔ ``testing/mock_volcengine.py`` (V3 SSE);

plus the shared plumbing (``PcmTo24k``, ``typed_stream``) and the mock image endpoint for WP8-G
(``POST /openai/v1/images/generations``, deterministic PNG).
"""

from __future__ import annotations

import array
import asyncio
import base64
import math
import struct
import time
import zlib

import httpx
import pytest

from contracts.ports import StreamTtsPort, TtsChunk, TtsPort
from contracts.session import STREAM_RATE
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.mock_dashscope import DashScopeMock, DashScopeMockConfig
from tutor.testing.mock_volcengine import VolcengineMock, VolcengineMockConfig
from tutor.testing.provider_mock import mock_png, pcm_audio
from tutor.tts import EdgeTts, FallbackTts, SilentTts, TtsError, TtsUnavailable
from tutor.tts.base import PcmTo24k, typed_stream
from tutor.tts.openai_compat import OpenAICompatTts, PcmBody
from tutor.tts.vendor_dashscope import DashScopeTts
from tutor.tts.vendor_volcengine import VolcengineTts

SAY = "垂足落在边上，所以高在三角形内部。"  # 16 letters → 16 × 180 ms on the mocks
LETTERS = sum(ch.isalnum() for ch in SAY)
O_HEADERS = {"Authorization": f"Bearer {KEY}"}


def conn(base: str, preset: str | None = None, key: str = KEY) -> ResolvedConnection:
    return ResolvedConnection(id="mock", name="mock", kind="openai", base_url=base, api_key=key, preset=preset)


def fast(tts):
    tts.retry_delays = (0, 0, 0)
    return tts


async def collect(chunks) -> tuple[list[TtsChunk], list[float]]:
    out, at = [], []
    async for c in chunks:
        out.append(c)
        at.append(time.monotonic())
    return out, at


def tone(n: int, rate: int, hz: float = 440.0) -> bytes:
    return array.array("h", (round(8000 * math.sin(2 * math.pi * hz * i / rate)) for i in range(n))).tobytes()


# ------------------------------------------------------------------ plumbing


def test_pcm_to_24k_carries_the_odd_byte_and_passes_24k_through():
    pcm = tone(480, 24000)
    r = PcmTo24k()
    parts = [r.push(pcm[i:i + 7]) for i in range(0, len(pcm), 7)]
    assert all(len(p) % 2 == 0 for p in parts) and b"".join(parts) == pcm


def test_pcm_to_24k_resamples_continuously_across_chunks():
    pcm = tone(16000, 16000)  # one second at 16 kHz
    whole = PcmTo24k(16000).push(pcm)
    r = PcmTo24k(16000)
    pieces = b"".join(r.push(pcm[i:i + 1001]) for i in range(0, len(pcm), 1001))
    assert pieces == whole
    assert abs(len(whole) // 2 - 24000) <= 2  # 1 s stays 1 s


async def test_typed_stream_puts_a_deadline_on_the_first_audio_and_closes_the_source():
    closed = []

    async def slow():
        try:
            yield TtsChunk(words=[])  # empty: skipped, does not count as audio
            await asyncio.sleep(5)
            yield TtsChunk(pcm=b"\x00\x00")
        finally:
            closed.append(True)

    t0 = time.monotonic()
    with pytest.raises(TtsUnavailable) as e:
        await collect(typed_stream(slow(), first_s=0.1, total_s=10))
    assert time.monotonic() - t0 < 1 and isinstance(e.value, ProviderError) and e.value.code == "timeout"
    assert closed == [True]


async def test_typed_stream_types_provider_failures():
    async def broken():
        yield TtsChunk(pcm=b"\x01\x00")
        raise ProviderError("auth", "密钥无效或已过期")

    with pytest.raises(TtsError) as e:
        await collect(typed_stream(broken()))
    assert not isinstance(e.value, TtsUnavailable) and e.value.code == "auth"  # fatal: not retried


def test_pcm_body_reads_the_label_or_the_first_bytes():
    pcm = tone(240, 24000)
    assert PcmBody("audio/pcm").push(pcm) == pcm
    unlabelled = PcmBody("application/octet-stream")
    assert unlabelled.push(pcm[:3]) == b"" and unlabelled.push(pcm[3:]) == pcm  # raw 24 kHz, as promised
    r = PcmBody("audio/pcm;rate=16000")
    assert abs(len(r.push(tone(1600, 16000))) // 2 - 2400) <= 2
    wav = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16) + b"data\xff\xff\xff\xff"
    w = PcmBody("audio/wav")
    assert w.push(wav[:20]) == b"" and w.push(wav[20:] + pcm) == pcm
    for label, head in (("audio/mpeg", b"\xff\xfb\x90\x00"), ("", b"ID3\x04"), ("application/json", b'{"er')):
        with pytest.raises(ProviderError) as e:
            PcmBody(label).push(head)
        assert e.value.code == "unsupported"


def test_which_engines_stream():
    o = OpenAICompatTts(conn("http://127.0.0.1:1/v1"), "tts-1")
    d = DashScopeTts(conn("http://127.0.0.1:1/v1", "dashscope"), "cosyvoice-v2", "longxiaochun")
    v = VolcengineTts(conn("http://127.0.0.1:1/api/v3", "volcengine"), "seed-tts-2.0", "zh_female")
    assert all(isinstance(t, StreamTtsPort) and isinstance(t, TtsPort) for t in (o, d, v))
    for whole in (SilentTts(), FallbackTts(o), EdgeTts()):
        assert isinstance(whole, TtsPort) and not isinstance(whole, StreamTtsPort)


# ------------------------------------------------------------------ OpenAI-compatible /audio/speech, pcm


async def test_openai_pcm_streams_chunk_by_chunk(provider_mock):
    provider_mock.cfg.speech_tone = True
    provider_mock.cfg.speech_chunk_delay_s = 0.03
    tts = OpenAICompatTts(conn(provider_mock.openai_base), "gpt-4o-mini-tts", "alloy")
    t0 = time.monotonic()
    chunks, at = await collect(tts.stream(SAY))
    audio = b"".join(c.pcm for c in chunks)
    assert audio == pcm_audio(LETTERS * 180, 24000, tone=True)  # in order, nothing lost or doubled
    assert all(len(c.pcm) % 2 == 0 and not c.words for c in chunks) and len(chunks) >= 20
    assert at[0] - t0 < (at[-1] - t0) / 3  # the first audio came long before the last
    body = next(e for e in provider_mock.cfg.log if e["path"].endswith("/audio/speech"))["body"]
    assert body == {"model": "gpt-4o-mini-tts", "input": SAY, "voice": "alloy", "response_format": "pcm"}


async def test_openai_pcm_at_another_rate_is_resampled(provider_mock):
    provider_mock.cfg.speech_pcm_rate = 16000
    chunks, _ = await collect(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1").stream(SAY))
    n = sum(len(c.pcm) for c in chunks) // 2
    assert abs(n - LETTERS * 180 * STREAM_RATE // 1000) <= 2


async def test_openai_compressed_answer_is_refused_before_any_chunk(provider_mock):
    provider_mock.cfg.speech_pcm_type = "audio/mpeg"
    with pytest.raises(TtsError) as e:
        await collect(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1").stream(SAY))
    assert e.value.code == "unsupported"


async def test_openai_status_failures_before_the_first_byte_are_retried(provider_mock):
    provider_mock.cfg.fail = {"/audio/speech": [503, 429]}
    chunks, _ = await collect(fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1")).stream(SAY))
    assert sum(len(c.pcm) for c in chunks) == LETTERS * 180 * 48
    provider_mock.cfg.fail = {"/audio/speech": [401]}
    with pytest.raises(TtsError) as e:
        await collect(fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1")).stream(SAY))
    assert e.value.code in ("auth", "bad_request", "server") and not isinstance(e.value, TtsUnavailable)


async def test_openai_bad_key_and_nothing_to_speak(provider_mock):
    with pytest.raises(TtsError) as e:
        await collect(OpenAICompatTts(conn(provider_mock.openai_base, key="wrong"), "tts-1").stream(SAY))
    assert e.value.code == "auth"
    with pytest.raises(TtsError):
        OpenAICompatTts(conn(provider_mock.openai_base), "tts-1").stream("……")


async def test_openai_drop_mid_stream_fails_after_some_audio(provider_mock):
    provider_mock.cfg.speech_drop_after = 4800 * 3
    got = []
    with pytest.raises(TtsUnavailable):
        async for c in fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1")).stream(SAY):
            got.append(c)
    assert sum(len(c.pcm) for c in got) == 4800 * 3


async def test_openai_first_chunk_deadline(provider_mock):
    provider_mock.cfg.speech_first_delay_s = 1.0
    tts = OpenAICompatTts(conn(provider_mock.openai_base), "tts-1")
    agen = typed_stream(tts._stream(SAY), first_s=0.2, total_s=5)
    with pytest.raises(TtsUnavailable) as e:
        await collect(agen)
    assert e.value.code == "timeout"


async def test_closing_the_stream_early_stops_reading(provider_mock):
    provider_mock.cfg.speech_chunk_delay_s = 0.2
    agen = OpenAICompatTts(conn(provider_mock.openai_base), "tts-1").stream(SAY)
    first = await anext(agen)
    t0 = time.monotonic()
    await agen.aclose()
    assert first.pcm and time.monotonic() - t0 < 0.5


# ------------------------------------------------------------------ DashScope CosyVoice (optional adapter)


@pytest.fixture(scope="module")
def ds_server():
    srv = DashScopeMock().start()
    yield srv
    srv.stop()


@pytest.fixture
def ds(ds_server):
    ds_server.reset()
    return ds_server


def ds_tts(srv, model: str = "cosyvoice-v2") -> DashScopeTts:
    return DashScopeTts(conn(srv.base_url, "dashscope"), model, "longxiaochun")


async def test_dashscope_streams_pcm_and_each_word_once(ds):
    ds.cfg.tts_tone = True
    ds.cfg.tts_chunk_bytes = 4800
    chunks, _ = await collect(ds_tts(ds).stream(SAY))
    audio = b"".join(c.pcm for c in chunks)
    assert len(audio) == LETTERS * 180 * 48 and any(audio)
    words = [w for c in chunks for w in c.words]
    assert [w.text for w in words] == [ch for ch in SAY if ch.isalnum()]  # half-way result + full result, no repeats
    assert [w.t0 for w in words] == [i * 180 for i in range(LETTERS)] and words[-1].t1 == LETTERS * 180
    assert chunks[0].pcm  # audio before any word
    run = next(e for e in ds.cfg.log if e.get("action") == "run-task")
    assert run["task"] == "tts" and run["parameters"]["format"] == "pcm" and run["parameters"]["sample_rate"] == 24000
    assert run["parameters"]["word_timestamp_enabled"] is True and run["streaming"] == "duplex"
    assert all("text" not in e for e in ds.cfg.log)  # the mock keeps lengths, never the sentence


async def test_dashscope_failures(ds):
    ds.cfg.fail_run = "Throttling"
    with pytest.raises(TtsUnavailable) as e:
        await collect(ds_tts(ds).stream(SAY))
    assert e.value.code == "rate_limited"
    ds.reset()
    ds.cfg.tts_fail_after = 9600 * 2
    got = []
    with pytest.raises(TtsError):
        async for c in ds_tts(ds).stream(SAY):
            got.append(c)
    assert sum(len(c.pcm) for c in got) == 9600 * 2
    ds.reset()
    with pytest.raises(TtsError) as e:
        await collect(ds_tts(ds, "cosyvoice-x").stream(SAY))
    assert e.value.code == "not_found"


async def test_dashscope_whole_synthesis_still_works_on_the_mock(ds):
    res = await ds_tts(ds).synthesize(SAY)
    assert res.mime == "audio/mpeg" and res.dur > 0 and len(res.words) == LETTERS


# ------------------------------------------------------------------ Volcengine V3 SSE (optional adapter)


@pytest.fixture(scope="module")
def ve_server():
    srv = VolcengineMock().start()
    yield srv
    srv.stop()


@pytest.fixture
def ve(ve_server):
    ve_server.reset()
    return ve_server


def ve_tts(srv, key: str = KEY) -> VolcengineTts:
    return VolcengineTts(conn(srv.base_url, "volcengine", key), "seed-tts-2.0", "zh_female_vv")


async def test_volcengine_streams_pcm_and_words(ve):
    ve.cfg.tone = True
    chunks, _ = await collect(ve_tts(ve).stream(SAY))
    assert sum(len(c.pcm) for c in chunks) == LETTERS * 180 * 48 and len([c for c in chunks if c.pcm]) >= 5
    words = [w for c in chunks for w in c.words]
    assert len(words) == LETTERS and words[1].t0 == 180 and words[-1].t1 == LETTERS * 180  # seconds → ms
    req = next(e for e in ve.cfg.log if e.get("action") == "request")
    assert req["auth_ok"] and req["resource"] == "seed-tts-2.0" and req["request_id"] and req["speaker"]
    assert req["audio_params"]["format"] == "pcm" and req["audio_params"]["sample_rate"] == 24000


async def test_volcengine_failures(ve):
    with pytest.raises(TtsError) as e:
        await collect(ve_tts(ve, "wrong").stream(SAY))
    assert e.value.code == "auth"
    ve.cfg.fail_after = 9600
    got = []
    with pytest.raises(TtsError):
        async for c in ve_tts(ve).stream(SAY):
            got.append(c)
    assert sum(len(c.pcm) for c in got) == 9600
    ve.reset()
    ve.cfg.drop_after = 9600 * 2
    got = []
    with pytest.raises(TtsError) as e:
        async for c in ve_tts(ve).stream(SAY):
            got.append(c)
    assert e.value.code == "invalid_response" and sum(len(c.pcm) for c in got) == 9600 * 2


async def test_volcengine_whole_synthesis_still_works_on_the_mock(ve):
    res = await ve_tts(ve).synthesize(SAY)
    assert res.mime == "audio/mpeg" and res.dur > 0 and len(res.words) == LETTERS


# ------------------------------------------------------------------ mock image endpoint (for WP8-G)


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


def test_mock_png_is_deterministic_and_valid():
    a, b, c = mock_png("x", 64, 48), mock_png("x", 64, 48), mock_png("y", 64, 48)
    assert a == b and a != c and png_size(a) == (64, 48)
    n = struct.unpack(">I", a[33:37])[0]  # the IDAT chunk follows the 8-byte signature and the 25-byte IHDR
    assert a[37:41] == b"IDAT"
    rows = zlib.decompress(a[41:41 + n])
    assert len(rows) == 48 * (1 + 64 * 3) and len(set(rows[1:1 + 192])) <= 3  # flat rows, a filter byte each


def test_images_generations_returns_a_deterministic_png(provider_mock):
    url = f"{provider_mock.openai_base}/images/generations"
    body = {"model": "gpt-image-1", "prompt": "一辆小车在光滑水平面上，简笔插画", "size": "1024x768", "n": 1}
    r1 = httpx.post(url, headers=O_HEADERS, json=body).json()
    r2 = httpx.post(url, headers=O_HEADERS, json=body).json()
    png = base64.b64decode(r1["data"][0]["b64_json"])
    assert png == base64.b64decode(r2["data"][0]["b64_json"]) and png_size(png) == (1024, 768)
    other = httpx.post(url, headers=O_HEADERS, json={**body, "prompt": "一个弹簧振子"}).json()
    assert other["data"][0]["b64_json"] != r1["data"][0]["b64_json"]
    two = httpx.post(url, headers=O_HEADERS, json={**body, "n": 2, "size": "auto"}).json()["data"]
    assert len(two) == 2 and two[0]["b64_json"] != two[1]["b64_json"]
    assert png_size(base64.b64decode(two[0]["b64_json"])) == (1024, 1024)


def test_images_generations_url_answers_are_served_by_the_mock(provider_mock):
    r = httpx.post(f"{provider_mock.openai_base}/images/generations", headers=O_HEADERS,
                   json={"model": "dall-e-3", "prompt": "斜面上的木块", "size": "256x256", "response_format": "url"})
    link = r.json()["data"][0]["url"]
    assert link.startswith(provider_mock.url) and "/_mock/images/" in link
    got = httpx.get(link)
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and png_size(got.content) == (256, 256)


def test_images_generations_failures(provider_mock):
    url = f"{provider_mock.openai_base}/images/generations"
    ok = {"model": "gpt-image-1", "prompt": "插画"}
    assert httpx.post(url, json=ok).status_code == 401
    assert httpx.post(url, headers=O_HEADERS, json={**ok, "model": "nope"}).status_code == 404
    assert httpx.post(url, headers=O_HEADERS, json={**ok, "size": "big"}).status_code == 400
    assert httpx.post(url, headers=O_HEADERS, json={**ok, "n": 9}).status_code == 400
    assert httpx.post(url, headers=O_HEADERS, json={**ok, "prompt": ""}).status_code == 400
    provider_mock.cfg.image_refuse = True
    r = httpx.post(url, headers=O_HEADERS, json=ok)
    assert r.status_code == 400 and r.json()["error"]["code"] == "content_policy_violation"
    provider_mock.cfg.image_refuse = False
    provider_mock.cfg.fail = {"/images/generations": [500]}
    assert httpx.post(url, headers=O_HEADERS, json=ok).status_code == 500
    assert httpx.post(url, headers=O_HEADERS, json=ok).status_code == 200
    provider_mock.cfg.image_delay_s = 0.5
    with pytest.raises(httpx.ReadTimeout):
        httpx.post(url, headers=O_HEADERS, json=ok, timeout=0.1)
    models = [m["id"] for m in httpx.get(f"{provider_mock.openai_base}/models", headers=O_HEADERS).json()["data"]]
    assert "gpt-image-1" not in models  # nothing picks an image model on its own
