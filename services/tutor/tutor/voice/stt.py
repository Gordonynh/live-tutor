# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/voice/adapters/openai_compat.py (OpenAICompatSTTAdapter: multipart
# upload, text / json / verbose_json parsing) and deeptutor/services/voice/base.py
# (normalize_stt_content_type), DeepTutor 1.6.15. Dropped OpenRouter base64 bodies and segment cues;
# added timestamp_granularities[]=word with word parsing, retries and ProviderError failures.
"""Server speech recognition (v0.4, docs/V04-ARCH.md §5.3).

    stt = make_stt(conn, RoleBinding(connection="c", model="whisper-1"))
    res = await stt.transcribe(wav, "audio/wav", words=True)   # SttResult{text, words[ms], dur}

OpenAI-compatible: ``POST {base}/audio/transcriptions`` multipart (``file``, ``model``,
``language``, ``response_format``). With ``words=True``: ``response_format=verbose_json`` and
``timestamp_granularities[]=word`` (reference, checked 2026-12-10:
https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create —
word timestamps need verbose_json, and ``gpt-4o-transcribe`` / ``gpt-4o-mini-transcribe`` only
answer ``json``/``text``, so they are refused before any request). DashScope Paraformer / Fun-ASR
models go to the native WebSocket recogniser (``tutor.tts.vendor_dashscope``).

Rules: the audio is never written to disk or logged; transcripts are not logged (length only);
failures raise ``tutor.providers.ProviderError``.

v0.6 hotwords (docs/V05-ARCH.md §9.2 WP6-D; TEACH §13.5): ``hotwords(lesson)`` lists the subject terms of a
lesson (a fixed vocabulary found in its text, plus its term cards); the OpenAI-compatible recogniser sends them
as the ``prompt`` form field, which steers the spelling of what it hears. ``term_fixes`` / ``fix_terms`` then
correct the few common mishearings (倒数 → 导数) of terms the lesson has, only where the misheard word is
not itself a word of the lesson. Built from the lesson only, never from what a student said; a poll's answer
(``Poll.key``, ``right`` / ``reveal``) is never read, so it cannot reach the recogniser.
"""

from __future__ import annotations

import inspect
import logging
import re
from collections.abc import Sequence
from typing import Any

import httpx

from contracts import Lesson, RoleBinding, SttPort
from contracts.ports import SttResult, TtsWord

from ..providers.base import ProviderError, ResolvedConnection
from ..tts.speech_http import (
    SPEECH_RETRY_DELAYS_S, auth_headers, content_type_only, join_audio_path, send_with_retry, speech_error,
)
from ..tts.wav import audio_ms

log = logging.getLogger("tutor.voice")

MAX_AUDIO_BYTES = 1_000_000  # an utter frame: 16 kHz mono PCM16 is 32 kB/s, so about 30 s
MAX_AUDIO_MS = 20_000

# Transcription models that answer only json / text (no verbose_json, so no word timestamps).
# whisper-1 and both of these shut down 2027-02-26 (https://developers.openai.com/api/docs/deprecations,
# read 2026-12-10); the replacement gpt-transcribe is not listed here, so a word request is tried and
# the settings page's timing preview shows whether it answers words (FIX4 #10).
JSON_ONLY = re.compile(r"gpt-4o(-mini)?-transcribe", re.I)
_EXT = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/webm": "webm", "audio/ogg": "ogg",
        "audio/mp4": "m4a", "audio/flac": "flac"}


def _words(rows: Any) -> list[TtsWord]:
    """``[{word, start, end}]`` in seconds → monotonic ``TtsWord`` in ms."""
    out: list[TtsWord] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("word") or row.get("text") or "").strip()
        try:
            t0 = round(float(row.get("start", 0.0)) * 1000)
            t1 = round(float(row.get("end", row.get("start", 0.0))) * 1000)
        except (TypeError, ValueError):
            continue
        if not text or t0 < 0:
            continue
        if out:  # keep the list monotonic whatever the service sends
            t0 = max(t0, out[-1].t0)
            out[-1].t1 = min(out[-1].t1, t0)
        out.append(TtsWord(text=text, t0=t0, t1=max(t1, t0)))
    return out


class OpenAICompatStt:
    def __init__(self, conn: ResolvedConnection, model: str, *, language: str | None = "zh",
                 timeout_s: float = 30.0) -> None:
        self.conn = conn
        self.model = model
        self.language = language
        self.timeout_s = timeout_s
        self.retry_delays = SPEECH_RETRY_DELAYS_S
        self.name = f"{conn.id}:{model}"

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False, hotwords: Sequence[str] = ()) -> SttResult:
        """``hotwords`` (v0.6): terms of the lesson, sent as ``prompt``."""
        if not audio:
            raise speech_error("bad_request", public="没有录到声音")
        if len(audio) > MAX_AUDIO_BYTES * 25:  # the API's own 25 MB ceiling; utter frames are far smaller
            raise speech_error("bad_request", public="录音太长")
        if words and JSON_ONLY.search(self.model):
            raise speech_error("unsupported", public="这个识别模型不给字级时间戳，请改用 whisper-1 这类模型")
        lang = language if language is not None else self.language
        media = content_type_only(mime)
        fmt = "verbose_json" if words else "json"
        data: dict[str, str] = {"model": self.model, "response_format": fmt}
        if lang:
            data["language"] = lang
        if words:
            data["timestamp_granularities[]"] = "word"
        prompt = hotword_prompt(hotwords)
        if prompt:
            data["prompt"] = prompt
        files = {"file": (f"utterance.{_EXT.get(media, 'wav')}", audio, media)}
        url = join_audio_path(self.conn.base_url, "audio/transcriptions")
        headers = auth_headers(self.conn)
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await send_with_retry(lambda: client.post(url, headers=headers, data=data, files=files),
                                         delays=self.retry_delays)
        res = self._parse(resp, words)
        if res.dur is None:
            res.dur = audio_ms(audio, media) or None
        log.debug("stt %s: %d bytes → %d chars, %d words", self.name, len(audio), len(res.text), len(res.words))
        return res

    @staticmethod
    def _parse(resp: httpx.Response, words: bool) -> SttResult:
        if "json" not in resp.headers.get("content-type", ""):
            return SttResult(text=(resp.text or "").strip())  # response_format=text
        try:
            body = resp.json()
        except ValueError:
            raise speech_error("invalid_response", detail="not json") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise speech_error("invalid_response", detail="no text field")
        dur = body.get("duration")
        res = SttResult(text=body["text"].strip(), language=body.get("language") if isinstance(body.get("language"), str) else None,
                        dur=round(float(dur) * 1000) if isinstance(dur, (int, float)) else None)
        if words:
            res.words = _words(body.get("words"))
            if not res.words and res.text:
                raise speech_error("unsupported", public="识别服务没有返回字级时间戳",
                                   detail="verbose_json without words")
        return res


def make_stt(conn: ResolvedConnection, binding: RoleBinding) -> SttPort:
    """``name`` is ``"<connection id>:<model>"`` (shown in ``ready.stt``)."""
    if conn.kind == "anthropic":
        raise speech_error("unsupported", public="Anthropic 接口没有语音识别")
    language = binding.language or "zh"
    from ..tts import vendor_dashscope

    if vendor_dashscope.is_dashscope_asr(conn, binding.model):
        return vendor_dashscope.DashScopeStt(conn, binding.model, language=language)
    if vendor_dashscope.is_dashscope_http_asr(conn, binding.model):
        return vendor_dashscope.DashScopeHttpStt(conn, binding.model, language=language)
    return OpenAICompatStt(conn, binding.model, language=language)


# ---------------------------------------------------------------- hotwords (v0.6)

HOTWORD_LIMIT = 40
PROMPT_CHARS = 180  # the prompt field is short (about 224 tokens); Chinese terms are 1–2 tokens a character
# Subject terms a recogniser tends to spell wrong. Only those that occur in the lesson's text become hotwords.
SUBJECT_TERMS: tuple[str, ...] = (
    # functions and sequences
    "导数", "导函数", "单调递增", "单调递减", "单调区间", "单调性", "极大值", "极小值", "极值点", "极值", "最大值",
    "最小值", "最值", "定义域", "值域", "零点", "切线", "斜率", "对称轴", "开口方向", "判别式", "不等式", "解集",
    "通项公式", "通项", "等差数列", "等比数列", "公差", "公比", "前n项和", "数列",
    # geometry
    "二面角", "线面角", "异面直线", "平面角", "法向量", "方向向量", "垂线", "垂足", "中点", "棱锥", "棱柱", "四棱锥",
    "三棱柱", "直三棱柱", "余弦值", "正弦值", "正切值", "勾股定理", "余弦定理", "正弦定理", "向量",
    # chemistry
    "化合价", "氧化剂", "还原剂", "氧化产物", "还原产物", "得失电子", "电子守恒", "配平", "双线桥", "单线桥",
    "孤电子对", "价层电子对", "成键电子对", "杂化", "键角", "空间结构", "三角锥形", "正四面体", "平面三角形", "V形",
    # biology
    "系谱图", "遗传病", "显性", "隐性", "常染色体", "伴X染色体", "杂合子", "纯合子", "基因型", "表现型", "携带者",
    "棋盘格", "患病概率",
)
# (misheard, meant): applied only when the lesson has ``meant`` and never says ``misheard`` itself
CONFUSIONS: tuple[tuple[str, str], ...] = (
    ("倒函数", "导函数"), ("倒数", "导数"), ("单掉", "单调"), ("极直", "极值"), ("定义于", "定义域"),
    ("二面脚", "二面角"), ("线面脚", "线面角"), ("法象量", "法向量"), ("等差数例", "等差数列"),
    ("等比数例", "等比数列"), ("化和价", "化合价"), ("配瓶", "配平"), ("杂和子", "杂合子"), ("纯和子", "纯合子"),
    ("健角", "键角"), ("孤点子对", "孤电子对"),
)
_CJK_TERM = re.compile(r"^[\u4e00-\u9fff]{2,8}$")


def lesson_text(lesson: Lesson) -> str:
    """What the lesson says and shows, for finding its terms: title, aim, stanza titles, briefs and sentences,
    qa answers, the materials, and the polls' questions and hints. Never ``Poll.right`` / ``reveal`` / ``key``
    (they contain the answer, which must not leave the server)."""
    parts: list[str] = [lesson.title, lesson.aim or ""]
    parts += [m.text for m in lesson.materials.values()]
    for st in lesson.stanzas:
        parts += [st.title, st.brief or ""]
        parts += [u.say for u in st.utts]
    for qa in lesson.qas:
        parts += [u.say for u in qa.utts]
    for poll in lesson.polls:
        parts += [u.say for u in poll.ask + poll.hint]
    return "\n".join(p for p in parts if p)


def _term_cards(lesson: Lesson) -> list[str]:
    out: list[str] = []
    for st in lesson.stanzas:
        for u in st.utts:
            for op in u.ops:
                if getattr(op, "k", None) == "text" and getattr(op, "role", None) == "term":
                    word = "".join(r.s for r in op.runs if r.t == "text").strip()
                    if _CJK_TERM.match(word):
                        out.append(word)
    return out


def _answers(lesson: Lesson) -> list[str]:
    """Every spelling of every poll answer: no hotword may contain one."""
    out: list[str] = []
    for poll in lesson.polls:
        if poll.key is None:
            continue
        values = [poll.key.expect, *poll.key.opts.values()]
        out += [s for v in values for s in (v.spoken, v.latex, v.exact) if s]
    return out


def hotwords(lesson: Lesson, limit: int = HOTWORD_LIMIT) -> list[str]:
    """The lesson's subject terms, in the order they first occur, then its term cards; at most ``limit``."""
    text = lesson_text(lesson)
    found = sorted((t for t in SUBJECT_TERMS if t in text), key=text.index)
    banned = _answers(lesson)
    out: list[str] = []
    for word in found + _term_cards(lesson):
        if word in out or any(a in word for a in banned):
            continue
        out.append(word)
        if len(out) >= limit:
            break
    return out


def hotword_prompt(words: Sequence[str], limit: int = PROMPT_CHARS) -> str:
    """``术语：导数、单调区间、…`` cut at a whole word so it stays under ``limit`` characters; "" for none."""
    out = "术语："
    taken = 0
    for word in words:
        piece = word if not taken else "、" + word
        if len(out) + len(piece) > limit:
            break
        out += piece
        taken += 1
    return out if taken else ""


def term_fixes(lesson: Lesson, words: Sequence[str] | None = None) -> list[tuple[str, str]]:
    """The ``(misheard, meant)`` pairs that apply to this lesson: ``meant`` is one of its terms (``words``,
    default ``hotwords(lesson)``) or part of one, and ``misheard`` occurs nowhere in the lesson."""
    words = hotwords(lesson) if words is None else words
    text = lesson_text(lesson)
    return [(bad, good) for bad, good in CONFUSIONS
            if any(good in w for w in words) and bad not in text]


def fix_terms(text: str, fixes: Sequence[tuple[str, str]]) -> str:
    """Correct the misheard terms of a transcript (pairs from ``term_fixes``; longer ones are listed first)."""
    for bad, good in fixes:
        if bad in text:
            text = text.replace(bad, good)
    return text


def takes_hotwords(engine: object) -> bool:
    """Does ``engine.transcribe`` accept ``hotwords=``? (``SttPort`` does not require it.)"""
    try:
        params = inspect.signature(engine.transcribe).parameters  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return False
    return "hotwords" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


__all__ = ["CONFUSIONS", "HOTWORD_LIMIT", "MAX_AUDIO_BYTES", "MAX_AUDIO_MS", "OpenAICompatStt", "ProviderError",
           "SUBJECT_TERMS", "fix_terms", "hotword_prompt", "hotwords", "lesson_text", "make_stt", "takes_hotwords",
           "term_fixes"]
