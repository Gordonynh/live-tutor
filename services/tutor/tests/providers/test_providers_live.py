"""Live smoke tests against real services (docs/V04-ARCH.md §8.4). Real and billable: they run only
with ``LT_LIVE_SMOKE=1`` and ``LT_LIVE_ANTHROPIC_KEY`` and / or ``LT_LIVE_OPENAI_KEY`` (plus optional
``LT_LIVE_*_BASE_URL`` / ``LT_LIVE_*_MODEL``); otherwise the ``live_env`` fixture skips them.
Each does the smallest calls: detect, one 16-token chat, one short stream."""

from __future__ import annotations

import pytest

from contracts import ConnectionIn
from tutor.providers import ChatMsg, ChatRequest, ProviderHub

DEFAULTS = {
    "anthropic": ("https://api.anthropic.com", "claude-opus-5-5"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
}


@pytest.mark.parametrize("kind", ["anthropic", "openai"])
async def test_live_detect_chat_stream(live_env, kind, tmp_path):
    up = kind.upper()
    key = live_env.get(f"LT_LIVE_{up}_KEY")
    if not key:
        pytest.skip(f"LT_LIVE_{up}_KEY not set")
    base = live_env.get(f"LT_LIVE_{up}_BASE_URL") or DEFAULTS[kind][0]
    hub = ProviderHub(tmp_path / "p.json", env={})
    view = hub.upsert(None, ConnectionIn(name=f"live-{kind}", kind=kind, base_url=base, api_key=key))
    res = await hub.detect(view.id)
    assert res.status in ("ok", "unsupported"), res.message
    model = live_env.get(f"LT_LIVE_{up}_MODEL") or (hub.resolve("lesson_writer").binding.model
                                                       if res.status == "ok" and hub.resolve("lesson_writer")
                                                       else DEFAULTS[kind][1])
    client = hub.chat_client(hub.connection(view.id))
    req = ChatRequest(model=model, system="", messages=(ChatMsg(role="user", text="请只回答一个字：好"),),
                      max_tokens=16, timeout_s=60)
    out = await client.chat(req)
    assert out.finish in ("stop", "length")
    parts = [d async for d in client.stream(req)]
    assert isinstance("".join(parts), str)
    assert key not in hub.view().model_dump_json()
    await hub.aclose()
