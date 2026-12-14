"""Model provider settings (docs/V04-ARCH.md §2, §6): connections, detected models, the model
chosen for each role, test results and voices. REST payloads of ``/api/settings/*``.

Secrets never appear in these models on the way out: a connection reports ``key_set`` and
``key_source``, header values come back as ``"***"``. On the way in, ``api_key`` absent or
``"***"`` keeps the stored key, ``""`` clears it (DeepTutor's mask-and-restore rule).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Model

ConnKind = Literal["anthropic", "openai"]
"""Wire protocol of a connection: Anthropic Messages API, or the OpenAI-compatible API
(chat/completions, models, audio/speech, audio/transcriptions) at any base URL."""

Capability = Literal["chat", "vision", "tts", "stt", "stt_words", "embedding", "image_gen"]
"""What a model can do. ``stt_words``: transcription with word timestamps (verbose_json +
timestamp_granularities=word), the only kind of STT model the ``align`` role can use."""

Role = Literal["lesson_writer", "task", "answerer", "vision", "tts", "stt", "align"]
"""What a model is used for. lesson_writer: problem → .bs script at prep; task: small, cheap prep calls
(extraction, review; docs/PREP-HARNESS.md §4.1), automatically a small model on an Anthropic-compatible connection,
else a fast qwen model on Bailian, else the lesson_writer model; answerer: live answers
when no qa branch matches; vision: read a problem image; tts: speech; stt: the student's
question; align: word timings of synthesized speech when the TTS engine gives none."""

RoleSource = Literal["settings", "env", "auto", "none"]
"""Where the model of a role came from. Precedence: settings file > environment > auto."""

ProviderErrorCode = Literal[
    "auth", "forbidden", "rate_limited", "quota", "timeout", "unreachable", "invalid_url", "not_found",
    "bad_request", "context_too_long", "server", "unsupported", "refused", "invalid_response",
    "not_configured", "truncated",
]
"""Normalised provider failure (docs/V04-ARCH.md §2.7). ``unsupported``: the endpoint has no such
API (404/405/501 on ``/models``: add models by hand); ``refused``: the model declined; ``truncated``: the reply hit the output-token limit (FIX4 #2)."""

CapEvidence = Literal["metadata", "name", "user", "none"]
"""How a model's capabilities were found: listing metadata, the model id, or the user."""


class ModelInfo(Model):
    """One model of a connection, detected or added by hand."""

    id: str
    label: str | None = None
    caps: list[Capability] = Field(default_factory=list)
    evidence: CapEvidence = "none"
    source: Literal["listed", "manual"] = "listed"
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    effort: bool | None = Field(default=None, description="accepts output_config.effort (Anthropic metadata); None = unknown")


class ModelPrice(Model):
    """What the user pays for a model, yuan per million tokens (v0.9b, docs/V09-ARCH.md §6.4). Nothing is built in:
    prices change too often. A model without a price is accounted in weighted tokens."""

    input: float = Field(ge=0, description="yuan / million input tokens")
    output: float = Field(ge=0, description="yuan / million output tokens")
    cache_read: float | None = Field(default=None, ge=0, description="yuan / million cache-read tokens; null = 0.1 × input")
    cache_write: float | None = Field(default=None, ge=0, description="yuan / million cache-write tokens; null = 1.25 × input")
    tts_chars: float | None = Field(default=None, ge=0, description="speech models: yuan / million characters")


class ModelOverride(Model):
    """A user correction to one model: add it (not listed by the endpoint), fix its capabilities, hide it."""

    id: str
    caps: list[Capability] | None = Field(default=None, description="None keeps the detected capabilities")
    hidden: bool = False
    price: ModelPrice | None = Field(default=None, exclude_if=lambda v: v is None, description="v0.9b: the user's price for this model; null = none")


class ConnectionIn(Model):
    """Create / update a connection (``POST /api/settings/connections``, ``PUT …/{id}``)."""

    name: str = Field(min_length=1, max_length=60)
    kind: ConnKind
    base_url: str = Field(description="API base, e.g. https://api.deepseek.com/v1; for kind=anthropic without /v1")
    api_key: str | None = Field(default=None, description='absent or "***": keep the stored key; "": clear it')
    key_env: str | None = Field(default=None, description="read the key from this environment variable instead")
    headers: dict[str, str] = Field(default_factory=dict, description='extra request headers; a value "***" keeps the stored one')
    api_version: str | None = Field(default=None, description="anthropic-version header (kind=anthropic); default 2023-06-01")
    preset: str | None = Field(default=None, description="id of the Preset it was made from (vendor adapters key on it)")
    models: list[ModelOverride] = Field(default_factory=list)
    enabled: bool = True


class ConnectionView(Model):
    """A connection as the settings page sees it: no secrets."""

    id: str
    origin: Literal["settings", "env"] = Field(description="env connections are read-only on the page")
    name: str
    kind: ConnKind
    base_url: str
    key_set: bool
    key_source: Literal["settings", "env", "none"]
    key_env: str | None = None
    headers: dict[str, str] = Field(default_factory=dict, description='values are always "***"')
    api_version: str | None = None
    preset: str | None = None
    enabled: bool = True
    models: list[ModelInfo] = Field(default_factory=list, description="detected models merged with the overrides")
    overrides: list[ModelOverride] = Field(default_factory=list, description="the stored user corrections, verbatim (hidden models included); send them back in ConnectionIn.models")
    detected_at: str | None = Field(default=None, description="ISO time of the last successful detection")
    last_error: ProviderErrorCode | None = None


class DetectResult(Model):
    """``POST /api/settings/connections/{id}/detect``: read-only model discovery (GET …/models)."""

    status: Literal["ok"] | ProviderErrorCode
    http_status: int | None = None
    models: list[ModelInfo] = Field(default_factory=list)
    warning: Literal["partial_models", "empty"] | None = None
    message: str | None = Field(default=None, description="for the student / teacher, Chinese, never an upstream body")


class RoleBinding(Model):
    """The model chosen for one role, and its per-role options."""

    connection: str
    model: str
    voice: str | None = Field(default=None, description="tts: voice id")
    speed: float | None = Field(default=None, description="tts: 0.5..2")
    language: str | None = Field(default=None, description='stt / align: ISO-639-1, default "zh"')
    effort: Literal["low", "medium", "high"] | None = Field(default=None, description="chat roles, when the model takes it")


class RoleState(Model):
    """Effective model of one role and where it came from."""

    role: Role
    binding: RoleBinding | None
    source: RoleSource
    reason: str | None = Field(default=None, description="why auto chose it, or why the role has no model (Chinese)")
    candidates: list[RoleBinding] = Field(default_factory=list, description="models of enabled connections that can serve this role")


class RoleAssign(Model):
    role: Role
    binding: RoleBinding | None = Field(description="None clears the settings entry (env / auto apply again)")


class RolesUpdate(Model):
    """``PUT /api/settings/roles``."""

    assign: list[RoleAssign]


class Preset(Model):
    """A known vendor: fills the form. Base URLs follow DeepTutor's provider registry."""

    id: str
    label: str
    kind: ConnKind
    base_url: str
    key_env: str | None = Field(default=None, description="conventional environment variable of the key")
    voice_adapter: str | None = Field(default=None, description="vendor TTS/STT adapter: dashscope | volcengine | minimax")
    hint: str | None = Field(default=None, description="a line shown under the form (Chinese)")


class ProviderSettings(Model):
    """``GET /api/settings/providers``: everything the settings page shows."""

    version: int = 1
    connections: list[ConnectionView]
    roles: list[RoleState]
    presets: list[Preset]


class TrialRequest(Model):
    """``POST /api/settings/connections/{id}/test``: one small billable call, only on a click."""

    role: Role
    model: str
    voice: str | None = None


class TrialResult(Model):
    ok: bool
    code: ProviderErrorCode | None = None
    http_status: int | None = None
    latency_ms: int | None = None
    message: str = Field(description="Chinese, safe to show; never contains a key or an upstream body")
    sample: str | None = Field(default=None, description="first characters of the reply / transcript")


class VoiceInfo(Model):
    id: str
    label: str
    langs: list[str] = Field(default_factory=list)


class VoiceList(Model):
    """``GET /api/settings/voices?connection=&model=``."""

    status: Literal["ok"] | ProviderErrorCode
    scope: Literal["public", "account", "static", "none"] = "none"
    voices: list[VoiceInfo] = Field(default_factory=list)
    message: str | None = None


class VoicePreviewRequest(Model):
    """``POST /api/settings/voice/preview`` (audio back) and ``…/voice/timing`` (TimingPreview back).
    Nothing is stored."""

    connection: str
    model: str
    voice: str | None = None
    speed: float | None = None
    text: str = Field(min_length=1, max_length=200)


class WordTime(Model):
    text: str
    t0: int
    t1: int


class TimingPreview(Model):
    """Word timings of one synthesized sentence and where they came from (docs/V04-ARCH.md §5.2)."""

    dur: int
    timing: Literal["engine", "aligned", "interp"]
    coverage: float = Field(description="share of the letters and digits covered by aligned words, 0..1")
    words: list[WordTime] = Field(default_factory=list)
    message: str | None = None
