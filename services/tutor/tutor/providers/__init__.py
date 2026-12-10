"""Provider layer (v0.4, docs/V04-ARCH.md §2): connections of two kinds (Anthropic Messages API,
OpenAI-compatible API at any base URL), model discovery and capability classification, the model
of each role, the settings file and its REST API.

Files (docs/handoff/V04-providers.md):
  base.py           shared types: ResolvedConnection, ChatRequest/Result, ChatClient, ProviderError
  presets.py        known vendors for the form
  hub.py            ProviderHub: resolve(role), chat_client(), tts(), stt(), settings operations, trial
  api.py            REST /api/settings/*
  anthropic.py      Anthropic Messages API client          openai_compat.py  OpenAI-compatible client
  discovery.py      GET models, capability classification  store.py          settings file, env connections
  errors.py         ProviderError mapping, retry loop       prefs.py          automatic model choice
  redact.py         log redaction
"""

from .base import (
    REQUEST_ROLE, ROLE_CAPS, ChatClient, ChatMsg, ChatRequest, ChatResult, ImagePart, ProviderError,
    ResolvedConnection, ResolvedRole,
)
from .hub import ProviderHub
from .presets import PRESETS, preset

__all__ = [
    "PRESETS", "REQUEST_ROLE", "ROLE_CAPS", "ChatClient", "ChatMsg", "ChatRequest", "ChatResult",
    "ImagePart", "ProviderError", "ProviderHub", "ResolvedConnection", "ResolvedRole", "preset",
]
