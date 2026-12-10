"""Speech adapters against local mocks of each vendor's documented protocol (no keys, no network):
OpenAI-compatible /audio/speech and /audio/transcriptions (the shared provider mock), MiniMax t2a_v2,
Doubao Speech V3 SSE, and 百炼 CosyVoice / Paraformer over WebSocket. Wire shapes and the doc pages
they come from are in each adapter's docstring."""

from __future__ import annotations

import base64
import json
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse

from contracts import RoleBinding
from contracts.ports import TtsResult
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.provider_mock import mp3_silence, wav_silence
from tutor.tts import FallbackTts, TtsError, TtsUnavailable
from tutor.tts.factory import make_tts
from tutor.tts.openai_compat import OpenAICompatTts
from tutor.tts.speech_http import join_audio_path
from tutor.tts.vendor_dashscope import DashScopeStt, DashScopeTts, ws_url
from tutor.tts.vendor_minimax import MiniMaxTts
from tutor.tts.vendor_volcengine import VolcengineTts, speech_base
from tutor.voice.stt import OpenAICompatStt, make_stt

SAY = "二面角是一百二十度。"


# ---------------------------------------------------------------------------- vendor mock

def vendor_app(state: dict) -> FastAPI:
    app = FastAPI()

    @app.post("/minimax/v1/t2a_v2")
    async def minimax(request: Request):
        body = await request.json()
        state["minimax"] = body
        if request.headers.get("authorization") != f"Bearer {KEY}":
            return JSONResponse({"base_resp": {"status_code": 1004, "status_msg": "auth failed " + KEY}})
        return {"data": {"audio": mp3_silence(900).hex(), "status": 2}, "extra_info": {"audio_length": 900},
                "base_resp": {"status_code": 0, "status_msg": "success"}}

    @app.post("/minimax/v1/get_voice")
    async def minimax_voices(request: Request):
        return {"system_voice": [{"voice_id": "male-qn-qingse", "voice_name": "青涩青年"}], "voice_cloning": [],
                "base_resp": {"status_code": 0}}

    @app.post("/volc/api/v3/tts/unidirectional/sse")
    async def volc(request: Request):
        body = await request.json()
        state["volc"] = (dict(request.headers), body)
        if request.headers.get("x-api-key") != KEY:
            return JSONResponse({"code": 45000010, "message": "bad key"}, status_code=401)
        audio = mp3_silence(1000)
        half = len(audio) // 2

        def ev(d):
            return f"event: 352\ndata: {json.dumps(d)}\n\n".encode()

        async def events():
            yield ev({"code": 0, "data": base64.b64encode(audio[:half]).decode()})
            yield ev({"code": 0, "data": None, "sentence": {"text": SAY, "words": [
                {"word": "二面角", "startTime": 0.05, "endTime": 0.4, "confidence": 0.9},
                {"word": "是", "startTime": 0.4, "endTime": 0.5, "confidence": 0.9},
                {"word": "一百二十度", "startTime": 0.5, "endTime": 0.95, "confidence": 0.9}]}})
            yield ev({"code": 0, "data": base64.b64encode(audio[half:]).decode()})
            yield ev({"code": 20000000, "message": "ok", "data": None})

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.websocket("/api-ws/v1/inference")
    async def dashscope(ws: WebSocket):
        if ws.headers.get("authorization") != f"Bearer {KEY}":
            await ws.close(code=4401)
            return
        await ws.accept()
        run = json.loads(await ws.receive_text())
        task_id = run["header"]["task_id"]
        state.setdefault("dashscope", []).append(run)

        def event(name, output=None):
            return json.dumps({"header": {"task_id": task_id, "event": name},
                               "payload": {"output": output} if output is not None else {}})

        if run["payload"]["model"] == "cosyvoice-bad":
            await ws.send_text(json.dumps({"header": {"task_id": task_id, "event": "task-failed",
                                                      "error_code": "InvalidApiKey", "error_message": KEY}}))
            await ws.close()
            return
        await ws.send_text(event("task-started"))
        if run["payload"]["task"] == "tts":
            cont = json.loads(await ws.receive_text())
            state["dashscope_text"] = cont["payload"]["input"]["text"]
            assert json.loads(await ws.receive_text())["header"]["action"] == "finish-task"
            audio = mp3_silence(1000)
            await ws.send_bytes(audio[:400])
            words = [{"text": "二面角", "begin_time": 0, "end_time": 380, "begin_index": 0, "end_index": 3},
                     {"text": "是", "begin_time": 380, "end_time": 470, "begin_index": 3, "end_index": 4}]
            await ws.send_text(event("result-generated", {"sentence": {"index": 0, "words": words[:1]}}))
            await ws.send_text(event("result-generated", {"sentence": {"index": 0, "words": words}}))
            await ws.send_bytes(audio[400:])
            await ws.send_text(event("task-finished"))
        else:
            got = 0
            while True:
                msg = await ws.receive()
                if msg.get("bytes") is not None:
                    got += len(msg["bytes"])
                    continue
                if json.loads(msg["text"])["header"]["action"] == "finish-task":
                    break
            state["asr_bytes"] = got
            partial = {"sentence_id": 1, "begin_time": 0, "end_time": 500, "text": "为什么", "sentence_end": False}
            final = {"sentence_id": 1, "begin_time": 0, "end_time": 1000, "text": "为什么角BED是平面角",
                     "sentence_end": True, "words": [{"begin_time": 0, "end_time": 300, "text": "为什么", "punctuation": ""},
                                                     {"begin_time": 300, "end_time": 1000, "text": "角BED是平面角", "punctuation": "？"}]}
            await ws.send_text(event("result-generated", {"sentence": partial}))
            await ws.send_text(event("result-generated", {"sentence": final}))
            await ws.send_text(event("task-finished"))
        await ws.close()

    return app


class Vendor:
    def __init__(self) -> None:
        self.state: dict = {}
        self.server = uvicorn.Server(uvicorn.Config(vendor_app(self.state), host="127.0.0.1", port=0,
                                                    log_level="warning", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> "Vendor":
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline and self.thread.is_alive(), "vendor mock did not start"
            time.sleep(0.02)
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
        return self


@pytest.fixture(scope="module")
def vendor():
    v = Vendor().start()
    yield v
    v.server.should_exit = True
    v.thread.join(timeout=5)


def conn(base: str, preset: str | None = None, key: str = KEY, cid: str = "c") -> ResolvedConnection:
    return ResolvedConnection(id=cid, name=cid, kind="openai", base_url=base, api_key=key, preset=preset)


def fast(adapter):
    adapter.retry_delays = (0.0, 0.0, 0.0)
    return adapter


# ---------------------------------------------------------------------------- helpers

def test_join_audio_path_keeps_full_endpoints_and_queries():
    assert join_audio_path("https://x.test/v1/", "audio/speech") == "https://x.test/v1/audio/speech"
    assert join_audio_path("https://x.test/v1/audio/speech?api-version=1", "audio/speech").endswith("?api-version=1")
    assert join_audio_path("https://x.test/v1?k=1", "audio/speech") == "https://x.test/v1/audio/speech?k=1"


def test_endpoints_derived_from_presets():
    assert ws_url("https://dashscope.aliyuncs.com/compatible-mode/v1") == "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
    assert ws_url("http://127.0.0.1:9/x") == "ws://127.0.0.1:9/api-ws/v1/inference"
    ark = conn("https://ark.cn-beijing.volces.com/api/v3", "volcengine")
    assert speech_base(ark) == "https://openspeech.bytedance.com/api/v3"


def test_factory_dispatch_and_names():
    def pick(base, preset, model, voice="v"):
        return type(make_tts(conn(base, preset), RoleBinding(connection="c", model=model, voice=voice)))

    assert pick("https://api.openai.com/v1", "openai", "tts-1") is OpenAICompatTts
    assert pick("https://dashscope.aliyuncs.com/compatible-mode/v1", "dashscope", "cosyvoice-v3-flash") is DashScopeTts
    assert pick("https://ark.cn-beijing.volces.com/api/v3", "volcengine", "seed-tts-2.0") is VolcengineTts
    assert pick("https://openspeech.bytedance.com/api/v3", None, "seed-tts-1.0") is VolcengineTts
    assert pick("https://api.minimaxi.com/v1", "minimax", "speech-02-hd") is MiniMaxTts
    assert pick("https://api.siliconflow.cn/v1", "siliconflow", "FunAudioLLM/CosyVoice2-0.5B") is OpenAICompatTts
    tts = make_tts(conn("https://x.test/v1"), RoleBinding(connection="c", model="tts-1", voice="nova", speed=1.25))
    assert tts.name == "c:tts-1:nova@1.25x"
    assert make_tts(conn("https://x.test/v1"), RoleBinding(connection="c", model="tts-1", speed=1.0)).name == "c:tts-1:alloy"
    assert isinstance(make_stt(conn("https://dashscope.aliyuncs.com/compatible-mode/v1", "dashscope"),
                               RoleBinding(connection="c", model="paraformer-realtime-v2")), DashScopeStt)
    assert isinstance(make_stt(conn("https://x.test/v1"), RoleBinding(connection="c", model="whisper-1")), OpenAICompatStt)
    with pytest.raises(ProviderError):
        make_stt(ResolvedConnection(id="a", name="a", kind="anthropic", base_url="http://x.test"),
                 RoleBinding(connection="a", model="m"))


# ---------------------------------------------------------------------------- OpenAI-compatible

async def test_openai_speech_retries_transient_failures(provider_mock):
    provider_mock.cfg.fail = {"/audio/speech": [503, 429]}
    tts = fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1", "alloy", speed=1.1))
    res = await tts.synthesize(SAY)
    assert res.audio and res.dur > 0
    body = provider_mock.cfg.log[-1]["body"]
    assert body == {"model": "tts-1", "input": SAY, "voice": "alloy", "response_format": "mp3", "speed": 1.1}
    assert sum(1 for r in provider_mock.cfg.log if r["path"].endswith("/audio/speech")) == 3


async def test_openai_speech_errors_are_typed_for_tts_callers(provider_mock):
    bad = fast(OpenAICompatTts(conn(provider_mock.openai_base, key="sk-secret-123"), "tts-1"))
    with pytest.raises(TtsError) as e:
        await bad.synthesize(SAY)
    assert isinstance(e.value, ProviderError) and e.value.code == "auth"
    assert not isinstance(e.value, TtsUnavailable)  # retrying will not fix a bad key
    assert "sk-secret-123" not in str(e.value) and "sk-secret-123" not in e.value.detail
    provider_mock.cfg.fail = {"/audio/speech": [500, 500, 500, 500]}
    down = fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1"))
    with pytest.raises(TtsUnavailable):
        await down.synthesize(SAY)
    provider_mock.cfg.fail = {"/audio/speech": [500, 500, 500, 500]}
    silent = await FallbackTts(fast(OpenAICompatTts(conn(provider_mock.openai_base), "tts-1"))).synthesize(SAY)
    assert silent.audio == b"" and silent.dur > 0


async def test_openai_speech_pcm_is_wrapped_in_wav(provider_mock):
    tts = OpenAICompatTts(conn(provider_mock.openai_base), "tts-1", response_format="pcm")
    res = await tts.synthesize(SAY)
    assert res.mime == "audio/wav" and res.audio[:4] == b"RIFF" and res.dur > 0


async def test_whisper_words_are_ms_and_monotonic(provider_mock):
    provider_mock.cfg.transcript = "角BED是平面角"
    stt = OpenAICompatStt(conn(provider_mock.openai_base), "whisper-1")
    res = await stt.transcribe(wav_silence(2000), "audio/wav;codecs=pcm", words=True)
    assert res.text == "角BED是平面角" and res.dur == 2000
    assert [w.text for w in res.words] == ["角", "BED", "是", "平", "面", "角"]
    assert all(a.t1 <= b.t0 for a, b in zip(res.words, res.words[1:])) and res.words[-1].t1 <= 2000
    log = provider_mock.cfg.log[-1]
    assert log["body"]["timestamp_granularities[]"] == "word" and log["body"]["response_format"] == "verbose_json"


async def test_stt_unreachable_and_not_found(provider_mock):
    with pytest.raises(ProviderError) as e:
        await fast(OpenAICompatStt(conn("http://127.0.0.1:9/v1"), "whisper-1")).transcribe(wav_silence(300), "audio/wav")
    assert e.value.code == "unreachable"
    with pytest.raises(ProviderError) as e:
        await OpenAICompatStt(conn(provider_mock.openai_base), "nope-asr").transcribe(wav_silence(300), "audio/wav")
    assert e.value.code == "not_found"


# ---------------------------------------------------------------------------- vendors

async def test_minimax_synthesis(vendor):
    tts = make_tts(conn(f"{vendor.url}/minimax/v1", "minimax"),
                   RoleBinding(connection="c", model="speech-02-hd", voice="male-qn-qingse", speed=1.2))
    res = await tts.synthesize(SAY)
    assert isinstance(res, TtsResult) and res.mime == "audio/mpeg" and res.dur > 800 and res.words == []
    sent = vendor.state["minimax"]
    assert sent["voice_setting"] == {"voice_id": "male-qn-qingse", "speed": 1.2} and sent["output_format"] == "hex"
    bad = MiniMaxTts(conn(f"{vendor.url}/minimax/v1", "minimax", key="nope"), "speech-02-hd", "v")
    with pytest.raises(ProviderError) as e:
        await bad.synthesize(SAY)
    assert e.value.code == "auth" and KEY not in str(e.value) and KEY not in e.value.detail


async def test_volcengine_sse_with_word_timestamps(vendor):
    tts = make_tts(conn(f"{vendor.url}/volc/api/v3", "volcengine"),
                   RoleBinding(connection="c", model="seed-tts-2.0", voice="zh_female_vv"))
    res = await tts.synthesize(SAY)
    assert res.audio and res.timing == "engine"
    assert [(w.text, w.t0, w.t1) for w in res.words] == [("二面角", 50, 400), ("是", 400, 500), ("一百二十度", 500, 950)]
    headers, body = vendor.state["volc"]
    assert headers["x-api-resource-id"] == "seed-tts-2.0" and headers["x-api-key"] == KEY
    params = body["req_params"]["audio_params"]
    assert params["enable_timestamp"] is True and params["enable_subtitle"] is True
    with pytest.raises(ProviderError) as e:
        await VolcengineTts(conn(f"{vendor.url}/volc/api/v3", "volcengine", key="x"), "seed-tts-2.0", "v").synthesize(SAY)
    assert e.value.code == "auth"


async def test_dashscope_cosyvoice_websocket_with_words(vendor):
    tts = make_tts(conn(vendor.url, "dashscope"), RoleBinding(connection="c", model="cosyvoice-v3-flash", voice="longxiaochun"))
    res = await tts.synthesize(SAY)
    assert res.audio and res.dur > 900
    assert [(w.text, w.t0, w.t1) for w in res.words] == [("二面角", 0, 380), ("是", 380, 470)]
    run = vendor.state["dashscope"][-1]
    assert run["payload"]["parameters"]["word_timestamp_enabled"] is True
    assert run["payload"]["function"] == "SpeechSynthesizer" and vendor.state["dashscope_text"] == SAY
    with pytest.raises(ProviderError) as e:
        await DashScopeTts(conn(vendor.url, "dashscope"), "cosyvoice-bad", "v").synthesize(SAY)
    assert e.value.code == "auth" and KEY not in e.value.detail
    with pytest.raises(ProviderError) as e:
        await DashScopeTts(conn(vendor.url, "dashscope", key="x"), "cosyvoice-v3-flash", "v").synthesize(SAY)
    assert e.value.code in ("auth", "forbidden")  # handshake refused


async def test_dashscope_paraformer_keeps_the_final_sentence(vendor):
    stt = make_stt(conn(vendor.url, "dashscope"), RoleBinding(connection="c", model="paraformer-realtime-v2"))
    audio = wav_silence(1000)
    res = await stt.transcribe(audio, "audio/wav", words=True)
    assert res.text == "为什么角BED是平面角？" or res.text == "为什么角BED是平面角"
    assert [w.text for w in res.words] == ["为什么", "角BED是平面角？"]
    assert vendor.state["asr_bytes"] == len(audio)
    with pytest.raises(ProviderError):
        await stt.transcribe(wav_silence(300, rate=24000), "audio/wav")
