# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/discovery.py (discover_voices: the MiniMax get_voice request and its
# system_voice / voice_cloning / voice_generation groups, the "never guess voices" rule), DeepTutor
# 1.6.15. Rewritten around VoiceList; preview, timing and transcribe routes are our own.
"""Voice REST routes for the settings page (v0.4, docs/V04-ARCH.md §6).

| method | path                              | body → reply                                         |
|--------|-----------------------------------|------------------------------------------------------|
| GET    | /api/settings/voices              | ?connection=&model= → VoiceList                      |
| POST   | /api/settings/voice/preview       | VoicePreviewRequest → audio bytes (Cache-Control: no-store) |
| POST   | /api/settings/voice/timing        | VoicePreviewRequest → TimingPreview                  |
| POST   | /api/settings/voice/transcribe    | multipart ``file`` (≤ 1 MB) + ``connection`` + ``model`` [+ ``words``] → SttResult JSON; audio discarded |

Live session audio of model answers: ``GET /api/sessions/{sid}/audio/{name}`` (in-memory, per session).

Errors: unknown connection → 404; bad input → 400/413/422; an upstream failure → 400
``{"detail": "<中文>", "code": "<ProviderErrorCode>"}`` (``GET /voices`` instead answers 200 with
``VoiceList.status``). Nothing is stored: not the preview text, not the audio, not the transcript.
Voice discovery follows DeepTutor's "never guess voices" rule (services/voice/discovery.py): a list
only where the provider documents one (OpenAI's fixed voices on api.openai.com, a MiniMax account's
voices); everywhere else the page asks for a voice id.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse

from contracts import RoleBinding, TimingPreview, VoiceInfo, VoiceList, VoicePreviewRequest, WordTime

from ..providers.base import ProviderError, ResolvedConnection
from ..providers.hub import ProviderHub
from ..tts.align import coverage
from ..tts.base import TtsError
from ..tts.factory import make_tts
from ..tts.openai_compat import OPENAI_VOICES
from ..tts.speech_http import auth_headers, join_audio_path, speech_error
from ..tts.timing import MIN_COVERAGE, judge_alignment
from ..tts.vendor_minimax import is_minimax_tts
from .clips import SessionClips
from .stt import MAX_AUDIO_BYTES, make_stt

log = logging.getLogger("tutor.voice")


def _fail(err: Exception) -> JSONResponse:
    if isinstance(err, ProviderError):
        return JSONResponse({"detail": err.public, "code": err.code}, status_code=400)
    return JSONResponse({"detail": "语音合成失败", "code": "invalid_response"}, status_code=400)


async def _minimax_voices(conn: ResolvedConnection) -> VoiceList:
    """``POST {base}/get_voice {"voice_type": "all"}`` (DeepTutor ``discover_voices``; reference
    https://platform.minimax.io/docs/api-reference/voice-management-get as cited there)."""
    p = urlsplit(conn.base_url)
    base = conn.base_url[: -len("/t2a_v2")] if p.path.rstrip("/").endswith("/t2a_v2") else conn.base_url
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            resp = await client.post(join_audio_path(base, "get_voice"), headers=auth_headers(conn),
                                     json={"voice_type": "all"})
    except httpx.HTTPError:
        return VoiceList(status="unreachable", message="连不上这个地址，请手动填写音色 id")
    if resp.status_code in (401, 403):
        return VoiceList(status="auth", message="密钥没有查询音色的权限，请手动填写音色 id")
    try:
        data = resp.json() if resp.status_code < 400 else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or (data.get("base_resp") or {}).get("status_code") != 0:
        return VoiceList(status="invalid_response", message="音色列表取不到，请手动填写音色 id")
    voices: dict[str, VoiceInfo] = {}
    for group in ("system_voice", "voice_cloning", "voice_generation"):
        for row in data.get(group) or []:
            if isinstance(row, dict) and isinstance(row.get("voice_id"), str) and row["voice_id"].strip():
                vid = row["voice_id"]
                voices[vid] = VoiceInfo(id=vid, label=str(row.get("voice_name") or vid))
    return VoiceList(status="ok", scope="account", voices=list(voices.values()))


def build_voice_router(hub: ProviderHub, clips: SessionClips) -> APIRouter:
    router = APIRouter()

    def conn_of(conn_id: str) -> ResolvedConnection:
        conn = hub.connection(conn_id)
        if conn is None:
            raise HTTPException(status_code=404, detail="没有这个连接")
        return conn

    @router.get("/api/settings/voices", response_model=VoiceList, response_model_exclude_none=True)
    async def voices(connection: str, model: str) -> VoiceList:
        conn = conn_of(connection)
        if conn.kind == "anthropic":
            return VoiceList(status="unsupported", message="Anthropic 接口没有语音合成")
        host = (urlsplit(conn.base_url).hostname or "").lower()
        if host == "api.openai.com":
            return VoiceList(status="ok", scope="static",
                             voices=[VoiceInfo(id=v, label=v, langs=["multi"]) for v in OPENAI_VOICES])
        if is_minimax_tts(conn, model):
            return await _minimax_voices(conn)
        return VoiceList(status="unsupported", message="这个连接不提供音色列表，请手动填写音色 id")

    async def synth(body: VoicePreviewRequest):
        conn = conn_of(body.connection)
        tts = make_tts(conn, RoleBinding(connection=body.connection, model=body.model, voice=body.voice,
                                         speed=body.speed))
        return await tts.synthesize(body.text)

    @router.post("/api/settings/voice/preview")
    async def preview(body: VoicePreviewRequest) -> Response:
        try:
            res = await synth(body)
        except (ProviderError, TtsError) as e:
            return _fail(e)
        return Response(res.audio, media_type=res.mime, headers={"Cache-Control": "no-store"})

    @router.post("/api/settings/voice/timing", response_model=TimingPreview, response_model_exclude_none=True)
    async def timing(body: VoicePreviewRequest):
        try:
            res = await synth(body)
        except (ProviderError, TtsError) as e:
            return _fail(e)
        if res.words:
            words, how, msg = res.words, "engine", None
        else:
            aligner = hub.aligner()
            words, how, msg = [], "interp", "这个语音引擎不给字级时间，也没有设对齐模型：按字数插值"
            if aligner is not None and res.audio:
                try:
                    heard = await aligner.transcribe(res.audio, res.mime, words=True)
                    words, cov, why = judge_alignment(body.text, heard.words, res.dur, MIN_COVERAGE)
                    how, msg = "aligned", None
                    if why is not None:  # FIX4 #5: the same judgement the lesson uses
                        msg = f"对齐结果不可用（{why}），课里不会用它，按字数插值"
                except ProviderError as e:
                    msg = f"对齐失败（{e.public}）：按字数插值"
        if how != "aligned":
            cov = coverage(body.text, words) if words else 0.0
        return TimingPreview(dur=res.dur, timing=how, coverage=round(cov, 3),
                             words=[WordTime(text=w.text, t0=w.t0, t1=w.t1) for w in words], message=msg)

    @router.post("/api/settings/voice/transcribe")
    async def transcribe(file: UploadFile = File(...), connection: str = Form(...), model: str = Form(...),
                         words: bool = Form(False), language: str = Form("zh")):
        conn = conn_of(connection)
        audio = await file.read(MAX_AUDIO_BYTES + 1)
        await file.close()
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="录音太长（最多 1 MB）")
        try:
            stt = make_stt(conn, RoleBinding(connection=connection, model=model, language=language))
            res = await stt.transcribe(audio, file.content_type or "audio/wav", language=language, words=words)
        except ProviderError as e:
            return _fail(e)
        finally:
            del audio
        return res.model_dump()

    @router.get("/api/sessions/{sid}/audio/{name}")
    async def session_audio(sid: str, name: str) -> Response:
        clip = clips.get(sid, name)
        if clip is None:
            raise HTTPException(status_code=404, detail="not_found")
        return Response(clip[0], media_type=clip[1], headers={"Cache-Control": "no-store"})

    return router


__all__ = ["build_voice_router", "speech_error"]
