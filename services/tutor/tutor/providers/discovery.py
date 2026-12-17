# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/settings/provider_probe.py (probe_provider, discovery_request,
# model_services, endpoint-suffix table, status classes), services/llm/utils.py (build_auth_headers,
# collect_model_names), services/llm/capabilities.py (MODEL_OVERRIDES vision prefixes; v1.3 WP13-1:
# PROVIDER_CAPABILITIES "supports_tools" per vendor), DeepTutor 1.6.15. httpx instead of aiohttp, Anthropic
# cursor pages, our error codes, per-model capabilities; tool support keyed by our presets, not a binding table.
"""Model discovery and capability classification (docs/V04-ARCH.md §2.4). Read-only: one ``GET``
of the models listing (plus its pages), no billable call, no settings written here.

Classification of each model, first that applies:
1. listing metadata (``evidence="metadata"``): Anthropic ``capabilities``; OpenRouter
   ``architecture``; DashScope native ``capabilities`` (DeepTutor ``model_services``);
2. the model id (``evidence="name"``), the table in ``_NAME_RULES``;
3. the user's override (``evidence="user"``), applied by ``merge_models``.

Upstream bodies are never echoed: a status becomes a code and a Chinese message.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Sequence
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from contracts import Capability, ConnKind, DetectResult, ModelInfo, ModelOverride

from .base import DEFAULT_ANTHROPIC_VERSION, ResolvedConnection

MAX_PAGES = 30
PAGE_TIMEOUT_S = 20.0
TOTAL_TIMEOUT_S = 30.0

# A full endpoint pasted into the base URL field: cut it back to the base (DeepTutor probe_provider).
_ENDPOINT_SUFFIXES = (
    "/chat/completions", "/completions", "/responses", "/messages", "/embeddings", "/audio/speech",
    "/audio/transcriptions", "/images/generations", "/videos/generations", "/models", "/api/embed",
    "/api/embeddings",
)

DETECT_MESSAGES: dict[str, str] = {
    "ok": "找到 {n} 个模型",
    "auth": "密钥无效或已过期{status}",
    "forbidden": "这个密钥没有列出模型的权限{status}",
    "unsupported": "这个地址不提供模型列表，请手动添加模型",
    "rate_limited": "请求太多，请稍后再试",
    "server": "服务返回了错误{status}，请稍后再试",
    "timeout": "探测超时",
    "unreachable": "连不上这个地址",
    "invalid_url": "地址格式不对（要以 http:// 或 https:// 开头，不能带用户名密码）",
}


# ------------------------------------------------------------------ URLs and headers


def valid_url(url: str) -> bool:
    """http(s), a host, no credentials in the URL, a numeric port if any (DeepTutor's checks)."""
    try:
        parts = urlsplit((url or "").strip())
        _ = parts.port  # raises ValueError on a malformed port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username and not parts.password


def normalize_base_url(kind: ConnKind, url: str) -> str:
    """Trim spaces and trailing slashes; cut a pasted endpoint suffix; for ``anthropic`` also cut a
    trailing ``/v1`` (the SDK appends ``/v1/messages`` itself; DeepTutor AnthropicProvider)."""
    base = (url or "").strip().rstrip("/")
    for suffix in _ENDPOINT_SUFFIXES:
        if base.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            break
    if kind == "anthropic" and base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base


def auth_headers(conn: ResolvedConnection) -> dict[str, str]:
    """DeepTutor ``build_auth_headers`` without Azure: ``x-api-key`` + ``anthropic-version`` for
    Anthropic, ``Authorization: Bearer`` otherwise. Extra headers of the connection go on top."""
    headers: dict[str, str] = {}
    if conn.kind == "anthropic":
        headers["anthropic-version"] = conn.api_version or DEFAULT_ANTHROPIC_VERSION
        if conn.api_key:
            headers["x-api-key"] = conn.api_key
    elif conn.api_key:
        headers["Authorization"] = f"Bearer {conn.api_key}"
    headers.update(conn.headers)
    return headers


def discovery_request(conn: ResolvedConnection) -> tuple[str, dict[str, Any]]:
    """URL and first-page query of the models listing. Vendor metadata only on the configured host,
    never another region (DeepTutor ``discovery_request``)."""
    base = normalize_base_url(conn.kind, conn.base_url)
    parsed = urlsplit(base)
    path = parsed.path.rstrip("/")
    params: dict[str, Any] = {}
    if conn.kind == "anthropic":
        path += "/v1/models"
        params = {"limit": 1000}
    elif conn.preset == "ollama":
        path = path.removesuffix("/v1") + "/api/tags"
    elif conn.preset == "dashscope" and (parsed.hostname or "").endswith(".aliyuncs.com"):
        # The official native catalog carries capability metadata and pagination.
        path = path.replace("/compatible-mode/v1", "/api/v1")
        if "/services/" in path:
            path = path.split("/services/", 1)[0]
        path += "/models"
        params = {"page_no": 1, "page_size": 100}
    else:
        path += "/models"
        if "openrouter.ai" in (parsed.hostname or ""):
            params["output_modalities"] = "all"
    return urlunsplit(parsed._replace(path=path, query="", fragment="")), params


def _model_name(entry: object) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        # ``model`` before ``name``: DashScope's native catalog puts the callable code in ``model``
        # ("qwen4-max") and a display name in ``name`` ("Qwen4-Max", "决策模型"); Ollama has both equal.
        for key in ("id", "model", "name"):
            value = entry.get(key)
            if isinstance(value, str) and value:
                return value
    return None


# ------------------------------------------------------------------ capabilities


def model_services(item: dict[str, Any]) -> list[str]:
    """Explicit listing metadata only (DeepTutor ``model_services``, verbatim rules): OpenRouter
    ``architecture``, Gemini ``supportedGenerationMethods``, DashScope native ``capabilities``."""
    detected: set[str] = set()

    def values(value: Any) -> list[Any]:
        return value if isinstance(value, list) else []

    architecture = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    metadata = item.get("inference_metadata") if isinstance(item.get("inference_metadata"), dict) else {}
    outputs = {str(v).lower() for v in [*values(architecture.get("output_modalities")),
                                        *values(item.get("output_modalities")),
                                        *values(metadata.get("response_modality"))]}
    methods = values(item.get("supportedGenerationMethods", item.get("supported_generation_methods")))
    kinds = {str(v) for v in values(item.get("capabilities"))}
    if any(isinstance(m, str) and m in {"generateContent", "generateMessage", "chat", "completion"} for m in methods) \
            or kinds & {"TG", "Reasoning"}:
        detected.add("llm")
    if (any(isinstance(m, str) and m in {"embedContent", "batchEmbedContents", "embedText", "embedding"} for m in methods)
            or item.get("type") == "embedding" or "embeddings" in outputs or kinds & {"ME", "TR"}):
        detected.add("embedding")
    if "text" in outputs and "embedding" not in detected and not kinds & {"ASR", "Realtime-ASR"}:
        detected.add("llm")
    if "audio" in outputs or kinds & {"TTS", "Realtime-Text-to-Speech"}:
        detected.add("tts")
    if kinds & {"ASR", "Realtime-ASR"} or item.get("type") in ("transcription", "speech-to-text"):
        detected.add("stt")
    if "image" in outputs or "IG" in kinds:
        detected.add("imagegen")
    return sorted(detected)


def _image_input(item: dict[str, Any]) -> bool:
    architecture = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    inputs = [*(architecture.get("input_modalities") or []), *(item.get("input_modalities") or [])]
    return "image" in {str(v).lower() for v in inputs if isinstance(v, str)} or "VU" in {
        str(v) for v in (item.get("capabilities") or []) if isinstance(v, str)}


_SERVICE_CAPS: dict[str, Capability] = {"llm": "chat", "embedding": "embedding", "tts": "tts", "stt": "stt",
                                        "imagegen": "image_gen"}

# Name rules (docs/V04-ARCH.md §2.4), matched case-insensitively on the id without a vendor prefix.
# FIX4 #6: realtime (WebSocket-only) models, audio-in/audio-out chat models and video generators
# serve none of our roles; they are checked first so "speech", "image" or "vl" in them cannot win.
_NO_ROLE = re.compile(r"realtime|livetranslate|i2v|t2v|(?:^|[-_.])video|cogvideo|seedance|hailuo|(?:^|[-_.])sora"
                      r"|(?:^|[-_.])audio(?:$|[-_.])|^gpt-audio")
_TTS = re.compile(r"tts|cosyvoice|sambert|t2a|fish-?speech|speech-0|speech-02|(?<!-to-)speech(?!-to-text)")
_STT = re.compile(r"whisper|transcribe|asr|paraformer|sensevoice|funasr|speech-to-text")
_STT_WORDS = re.compile(r"whisper")
_EMBED = re.compile(r"embed|(?:^|[/_.\-])(?:bge|e5|gte)-|m3e|^tao-\d+k")
_IMAGE_GEN = re.compile(r"dall-e|gpt-image|flux|stable-diffusion|sdxl|wanx|cogview|seedream|kolors|t2i"
                        r"|(?:^|[-_.])image(?:$|[-_.])")
_NOT_CHAT = re.compile(r"rerank|moderation")
# DeepTutor capabilities.MODEL_OVERRIDES vision families, plus Chinese vendors' vision suffixes.
_VISION = re.compile(r"-vl|vl-|vision|qvq|gpt-4o|gpt-4\.1|gpt-5|^claude-|gemini|glm-4v|glm-4\.\dv|internvl"
                     r"|minicpm-v|llava|bakllava|moondream|kimi-k2\.[56]|kimi-k3|qwen3\.8-max")


def caps_from_name(model_id: str) -> list[Capability]:
    name = model_id.lower().rsplit("/", 1)[-1]
    if _NO_ROLE.search(name):
        return []
    if _NOT_CHAT.search(name):
        return []
    if _STT.search(name):
        return ["stt", "stt_words"] if _STT_WORDS.search(name) else ["stt"]
    if _TTS.search(name):
        return ["tts"]
    if _EMBED.search(name):
        return ["embedding"]
    if _IMAGE_GEN.search(name):
        return ["image_gen"]
    if _VISION.search(name):
        return ["chat", "vision"]
    return ["chat"]


# v1.3 (docs/V13-ARCH.md §4.1): which connections get ``tools``. DeepTutor ``PROVIDER_CAPABILITIES["supports_tools"]``
# by preset: the hosted vendors call functions, the local servers (Ollama, vLLM) are off by default there because
# tool calling depends on how the model was served. An unknown OpenAI-compatible address counts as hosted
# (DeepTutor's ``custom``). Zhipu and Qianfan are not in DeepTutor's table; both document function calling.
_TOOLS_BY_PRESET: dict[str, bool] = {
    "anthropic": True, "custom_anthropic": True, "openai": True, "deepseek": True, "dashscope": True,
    "siliconflow": True, "moonshot": True, "zhipu": True, "volcengine": True, "minimax": True, "qianfan": True,
    "custom": True, "ollama": False, "vllm": False,
}
# Chat models that cannot call functions whatever the endpoint: the first reasoning previews.
_NO_TOOLS = re.compile(r"^o1-(?:mini|preview)")


def takes_tools(kind: ConnKind, preset: str | None, model: str, info: ModelInfo | None = None) -> bool:
    """Whether a request to ``model`` on this connection may carry ``tools``. Computed from the connection's preset
    and the model (its listed capabilities when known), so the answer is the same at discovery and at call time.
    A model known not to chat never takes tools."""
    if info is not None and info.caps and "chat" not in info.caps:
        return False
    name = model.lower().rsplit("/", 1)[-1]
    if _NO_TOOLS.search(name) or (info is None and "chat" not in (caps_from_name(model) or ["chat"])):
        return False
    if kind == "anthropic":
        return True
    return _TOOLS_BY_PRESET.get(preset or "custom", True)


def _anthropic_caps(caps: Any) -> bool:
    """The Anthropic Models API ``capabilities`` tree: a dict whose leaves are ``{"supported": bool}``.
    Another gateway's own ``capabilities`` dict (``{"vision": true}``) is not read with that schema
    (FIX4 #11)."""
    return isinstance(caps, dict) and any(
        isinstance(v, dict) and isinstance(v.get("supported"), bool) for v in caps.values())


def classify(item: object, kind: ConnKind) -> ModelInfo | None:
    """One listing entry → ModelInfo (metadata first, then the name)."""
    mid = _model_name(item)
    if not mid:
        return None
    entry = item if isinstance(item, dict) else {}
    label = entry.get("display_name") if isinstance(entry.get("display_name"), str) else None
    if label is None and isinstance(entry.get("name"), str) and entry["name"] not in ("", mid):
        label = entry["name"]  # DashScope native catalog: display name beside the ``model`` code
    caps_meta = entry.get("capabilities")
    if kind == "anthropic" or _anthropic_caps(caps_meta):
        if _anthropic_caps(caps_meta):  # Anthropic Models API (platform.claude.com/docs/en/api/models-list)
            def supported(key: str) -> bool | None:
                value = caps_meta.get(key)
                if isinstance(value, dict) and isinstance(value.get("supported"), bool):
                    return value["supported"]
                return None

            caps: list[Capability] = ["chat"]
            if supported("image_input"):
                caps.append("vision")
            return ModelInfo(id=mid, label=label, caps=caps, evidence="metadata",
                             max_input_tokens=_int(entry.get("max_input_tokens")),
                             max_output_tokens=_int(entry.get("max_tokens")), effort=supported("effort"))
        # an Anthropic-compatible gateway without metadata: every Messages model chats
        caps = caps_from_name(mid)
        return ModelInfo(id=mid, label=label, caps=caps or ["chat"], evidence="name")
    services = model_services(entry) if entry else []
    if services:
        caps = []
        for s in services:
            cap = _SERVICE_CAPS.get(s)
            if cap and cap not in caps:
                caps.append(cap)
        if "chat" in caps and (_image_input(entry) or "vision" in caps_from_name(mid)):
            caps.insert(caps.index("chat") + 1, "vision")
        if "stt" in caps and _STT_WORDS.search(mid.lower()):
            caps.insert(caps.index("stt") + 1, "stt_words")
        if caps:
            return ModelInfo(id=mid, label=label, caps=caps, evidence="metadata",
                             max_input_tokens=_int(entry.get("context_length")))
    return ModelInfo(id=mid, label=label, caps=caps_from_name(mid), evidence="name")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def merge_models(detected: Sequence[ModelInfo], overrides: Iterable[ModelOverride]) -> list[ModelInfo]:
    """Detected models with the user's corrections: ``caps`` replace the detected ones
    (``evidence="user"``); an id the listing lacks is added (``source="manual"``); hidden ones go."""
    out: dict[str, ModelInfo] = {m.id: m for m in detected}
    hidden: set[str] = set()
    for o in overrides:
        if o.hidden:
            hidden.add(o.id)
        current = out.get(o.id)
        if current is None:
            caps = list(o.caps) if o.caps is not None else caps_from_name(o.id)
            out[o.id] = ModelInfo(id=o.id, caps=caps, evidence="user" if o.caps is not None else "name",
                                  source="manual")
        elif o.caps is not None:
            out[o.id] = current.model_copy(update={"caps": list(o.caps), "evidence": "user"})
    return [m for m in out.values() if m.id not in hidden]


# ------------------------------------------------------------------ probe


def _result(status: str, *, http_status: int | None = None, models: list[ModelInfo] | None = None,
            warning: str | None = None) -> DetectResult:
    models = models or []
    msg = DETECT_MESSAGES.get(status, DETECT_MESSAGES["server"]).format(
        n=len(models), status=f"（HTTP {http_status}）" if http_status else "")
    if status == "ok" and not models:
        msg, warning = "连接正常，但列表里没有模型；请手动添加", warning or "empty"
    elif status == "ok" and warning == "partial_models":
        msg += "（列表可能不完整）"
    return DetectResult(status=status, http_status=http_status, models=models, warning=warning, message=msg)


def _items(payload: Any) -> tuple[list[Any] | None, dict[str, Any] | None]:
    """Model entries of one page and, for DashScope's native catalog, its ``output`` block."""
    output = payload.get("output") if isinstance(payload, dict) else None
    if isinstance(output, dict) and isinstance(output.get("models"), list):
        return output["models"], output
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict):
        items = payload.get("data", payload.get("models"))
        if isinstance(items, list) and payload.get("success") is not False:
            return items, None
    return None, None


async def probe(conn: ResolvedConnection, *, timeout_s: float = PAGE_TIMEOUT_S,
                total_timeout_s: float = TOTAL_TIMEOUT_S) -> DetectResult:
    """``GET …/models`` with its pages (DeepTutor ``probe_provider``). A recognised listing verifies
    access to that endpoint only; anything else is a status code, never an upstream body."""
    if not valid_url(conn.base_url):
        return _result("invalid_url")
    url, params = discovery_request(conn)
    headers = auth_headers(conn)
    entries: list[Any] = []
    seen: set[str] = set()
    warning: str | None = None
    try:
        async with asyncio.timeout(total_timeout_s), httpx.AsyncClient(
                timeout=timeout_s, follow_redirects=False) as client:
            for _page in range(MAX_PAGES):
                response = await client.get(url, headers=headers, params=dict(params) or None)
                status = response.status_code
                if status == 401:
                    return _result("auth", http_status=status)
                if status == 403:
                    return _result("forbidden", http_status=status)
                if status in (404, 405, 501):
                    return _result("unsupported", http_status=status)
                if status == 429:
                    return _result("rate_limited", http_status=status)
                if status != 200:
                    return _result("server", http_status=status)
                try:
                    payload = response.json()
                except ValueError:
                    return _result("unsupported", http_status=status)
                items, native = _items(payload)
                if items is None:
                    return _result("unsupported", http_status=status)
                names = list(dict.fromkeys(n for n in map(_model_name, items) if n))
                if items and not names:
                    return _result("unsupported", http_status=status)
                if items and all(n in seen for n in names):
                    warning = "partial_models"
                    break
                entries.extend(items)
                seen.update(names)
                if native is not None:
                    total = native.get("total")
                    if not isinstance(total, (int, float)) or len(seen) >= total or not items:
                        break
                    params["page_no"] = int(native.get("page_no") or params.get("page_no", 1)) + 1
                elif isinstance(payload, dict) and payload.get("has_more"):
                    cursor = payload.get("last_id")
                    if not isinstance(cursor, str) or not cursor or params.get("after_id") == cursor:
                        warning = "partial_models"
                        break
                    params["after_id"] = cursor
                else:
                    break
            else:
                warning = "partial_models"
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException):
        return _result("timeout")
    except (httpx.InvalidURL, httpx.UnsupportedProtocol):
        return _result("invalid_url")
    except (httpx.HTTPError, OSError, ValueError):
        return _result("unreachable")
    models: dict[str, ModelInfo] = {}
    for item in entries:
        info = classify(item, conn.kind)
        if info is not None and info.id not in models:
            models[info.id] = info
    return _result("ok", http_status=200, models=list(models.values()), warning=warning)


__all__ = ["auth_headers", "caps_from_name", "classify", "discovery_request", "merge_models", "model_services",
           "normalize_base_url", "probe", "takes_tools", "valid_url"]
