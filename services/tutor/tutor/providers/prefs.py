"""Automatic model choice (docs/V04-ARCH.md §2.5). Used only when neither the settings file nor the
environment names a model for a role.

Chat roles: the first pattern of ``CHAT_PREFERENCE`` that some model matches wins; among models
matching the same pattern, enabled settings connections come before environment connections, then
connection order, then listing order. A model no pattern matches is never chosen automatically
(FIX4 #6): the user picks it on the settings page. The answerer prefers a model that does not reason
at length before its first word (FIX4 #7). ``tts`` is never chosen automatically (paid speech is the
user's call).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from contracts import ModelInfo

from .base import ResolvedConnection

CHAT_PREFERENCE: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p), why) for p, why in (
    (r"^claude-opus-5-5$", "Claude Opus 5.5"),
    (r"^claude-opus-", "Claude Opus 系列"),
    (r"^claude-sonnet-", "Claude Sonnet 系列"),
    (r"^claude-", "Claude 系列"),
    (r"^deepseek-(?:reasoner|v\d)", "DeepSeek 推理 / V 系列"),
    (r"^deepseek-", "DeepSeek"),
    (r"^qwen3?-max", "通义千问 Max"),
    (r"^qwen3?-(?:plus|turbo|flash)", "通义千问 Plus / Turbo / Flash"),
    (r"^kimi-k", "Kimi K 系列"),
    (r"^glm-[45]", "智谱 GLM-4/5"),
    (r"^gpt-6", "GPT-6 系列"),
    (r"^gpt-5", "GPT-5 系列"),
    (r"^gpt-4\.1", "GPT-4.1 系列"),
    (r"^gpt-4o", "GPT-4o 系列"),
    (r"^doubao-(?:seed-|1-5-|pro-|lite-)", "豆包"),
    (r"^minimax-m\d", "MiniMax M 系列"),
    (r"^moonshot-", "Moonshot"),
    (r"^gemini-", "Gemini 系列"),
))
# FIX4 #7: variants the preference rules never pick: Responses-only (-pro, -codex), search, speech and
# realtime models, whatever family they belong to. (``-pro`` only for OpenAI: ``gemini-2.5-pro`` chats.)
NOT_PREFERRED = re.compile(r"^(?:gpt-|o\d).*-(?:pro|codex)(?:$|[-_.])"
                           r"|-(?:search|realtime|audio|tts|transcribe|image|embedding)(?:$|[-_.])|search-api|deep-research")
# Models that write a long chain of thought before the first word: fine for prep, too slow for a live
# answer whose first line must arrive within ``FIRST_LINE_S`` (live/answerer.py).
REASONING_ONLY = re.compile(r"reasoner|^deepseek-r\d|(?:^|[-_])r1(?:$|[-_])|^o[134](?:$|-)|qwq|thinking")


@dataclass(frozen=True)
class Candidate:
    conn: ResolvedConnection
    model: ModelInfo
    conn_index: int  # settings connections first, then env ones
    model_index: int


def chat_rank(model_id: str) -> tuple[int, str | None]:
    """(position in the preference list, why); unmatched models (and the variants of
    ``NOT_PREFERRED``) rank last with no reason."""
    name = model_id.lower().rsplit("/", 1)[-1]
    if NOT_PREFERRED.search(name):
        return len(CHAT_PREFERENCE), None
    for i, (pat, why) in enumerate(CHAT_PREFERENCE):
        if pat.search(name):
            return i, why
    return len(CHAT_PREFERENCE), None


def reasoning_only(model_id: str) -> bool:
    return bool(REASONING_ONLY.search(model_id.lower().rsplit("/", 1)[-1]))


def best_chat(cands: list[Candidate], *, live: bool = False) -> tuple[Candidate, str] | None:
    """The preferred chat model and the reason shown on the page. Only a model the preference list
    knows is chosen (FIX4 #6: never one picked by listing order: on a vendor list that is as likely a
    video model as a chat one). ``live``: the answerer, which prefers a model that does not reason at
    length before answering (FIX4 #7) when the list has one."""
    chat = [c for c in cands if "chat" in c.model.caps and chat_rank(c.model.id)[1] is not None]
    if not chat:
        return None
    best = min(chat, key=lambda c: (live and reasoning_only(c.model.id), chat_rank(c.model.id)[0],
                                     c.conn.origin != "settings", c.conn_index, c.model_index))
    why = chat_rank(best.model.id)[1]
    where = f"{best.conn.name} 连接" if best.conn.origin == "settings" else f"环境变量连接 {best.conn.id}"
    return best, f"自动：{where}上按偏好表排第一的模型（{why}）"


# The ``task`` role (docs/PREP-HARNESS.md §4.1): small, fast models for extraction and review calls. First a small
# model on an Anthropic-compatible connection, then a fast qwen on Bailian (DashScope); none → the lesson_writer model.
TASK_ANTHROPIC = re.compile(r"haiku|(?:^|[-_])(?:flash|mini|lite|air|turbo)(?:$|[-_])")
TASK_QWEN = re.compile(r"^qwen(\d+(?:\.\d+)?)?-(?:flash|turbo)$")  # undated, no omni / audio / realtime variants


def _dashscope(c: Candidate) -> bool:
    return c.conn.preset == "dashscope" or "dashscope" in c.conn.base_url


def task_model(cands: list[Candidate]) -> tuple[Candidate, str] | None:
    """The automatic ``task`` model and the reason shown on the page, or None (the caller uses lesson_writer)."""
    def name(c: Candidate) -> str:
        return c.model.id.lower().rsplit("/", 1)[-1]

    chat = [c for c in cands if "chat" in c.model.caps and not NOT_PREFERRED.search(name(c)) and not reasoning_only(c.model.id)]
    small = [c for c in chat if c.conn.kind == "anthropic" and TASK_ANTHROPIC.search(name(c))]
    if small:
        best = min(small, key=lambda c: (c.conn.origin != "settings", c.conn_index, c.model_index))
        return best, f"自动：{best.conn.name} 连接（Anthropic 兼容）上的小模型，做抽取、自查这类小活"
    qwen = [(c, m) for c in chat if _dashscope(c) and (m := TASK_QWEN.match(name(c)))]
    if qwen:
        best = min(qwen, key=lambda cm: (-float(cm[1].group(1) or 0), cm[0].conn.origin != "settings", cm[0].conn_index,
                                         cm[0].model_index))[0]
        return best, f"自动：{best.conn.name} 连接（百炼）上的通义千问快档，做抽取、自查这类小活"
    return None


def first_with(cands: list[Candidate], cap: str) -> Candidate | None:
    found = [c for c in cands if cap in c.model.caps]
    if not found:
        return None
    return min(found, key=lambda c: (c.conn.origin != "settings", c.conn_index, c.model_index))


__all__ = ["CHAT_PREFERENCE", "NOT_PREFERRED", "REASONING_ONLY", "Candidate", "best_chat", "chat_rank", "first_with",
           "reasoning_only", "task_model"]
