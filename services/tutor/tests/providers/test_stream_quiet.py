"""Stream timeouts: a silent think before the first text may last up to the request's ``timeout_s``
and is never retried; once text flows the idle limit applies (fake SDK clients, no network)."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace as NS

import pytest

from tutor.providers import ChatMsg, ChatRequest, ProviderError, ResolvedConnection
from tutor.providers.anthropic import AnthropicChat
from tutor.providers.openai_compat import OpenAICompatChat

FAST = (0.0, 0.0, 0.0)
IDLE = 0.1


def ask(timeout_s: float) -> ChatRequest:
    return ChatRequest(model="m", system="", messages=(ChatMsg(role="user", text="问"),), max_tokens=100,
                       timeout_s=timeout_s)


# a script: ("wait", seconds) | ("text", str) | ("forever",)

def anthropic_events(script):
    async def gen():
        yield NS(type="message_start")
        started = False
        for step in script:
            if step[0] == "wait":
                await asyncio.sleep(step[1])
            elif step[0] == "forever":
                await asyncio.sleep(3600)
            else:
                if not started:
                    started = True
                    yield NS(type="content_block_start", content_block=NS(type="text"))
                yield NS(type="content_block_delta", delta=NS(type="text_delta", text=step[1]))
        yield NS(type="message_delta", delta=NS(stop_reason="end_turn"))
        yield NS(type="message_stop")
    return gen()


def openai_chunks(script):
    async def gen():
        for step in script:
            if step[0] == "wait":
                await asyncio.sleep(step[1])
            elif step[0] == "forever":
                await asyncio.sleep(3600)
            else:
                yield NS(choices=[NS(delta=NS(content=step[1]), finish_reason=None)])
        yield NS(choices=[NS(delta=NS(content=None), finish_reason="stop")])
    return gen()


class Calls:
    def __init__(self, make, script):
        self.n = 0
        self.make, self.script = make, script

    async def create(self, **_kw):
        self.n += 1
        return self.make(self.script)


def anthropic_client(script):
    c = AnthropicChat(ResolvedConnection(id="a", name="A", kind="anthropic", base_url="http://127.0.0.1:9"),
                      retry_delays=FAST, idle_timeout_s=IDLE)
    calls = Calls(anthropic_events, script)
    c._client = NS(messages=NS(create=calls.create), close=_noop)
    return c, calls


def openai_client(script):
    c = OpenAICompatChat(ResolvedConnection(id="o", name="O", kind="openai", base_url="http://127.0.0.1:9"),
                         retry_delays=FAST, idle_timeout_s=IDLE)
    calls = Calls(openai_chunks, script)
    c._client = NS(chat=NS(completions=NS(create=calls.create)), close=_noop)
    return c, calls


async def _noop():
    return None


CLIENTS = [anthropic_client, openai_client]


@pytest.mark.parametrize("make", CLIENTS)
async def test_a_silent_think_longer_than_idle_then_text_succeeds(make):
    client, calls = make([("wait", IDLE * 3), ("text", "好"), ("text", "的")])
    assert [d async for d in client.stream(ask(timeout_s=2.0))] == ["好", "的"]
    assert calls.n == 1


@pytest.mark.parametrize("make", CLIENTS)
async def test_silence_mid_text_still_times_out_on_idle(make):
    client, calls = make([("text", "好"), ("wait", IDLE * 3), ("text", "的")])
    got: list[str] = []
    t0 = time.monotonic()
    with pytest.raises(ProviderError) as e:
        async for d in client.stream(ask(timeout_s=5.0)):
            got.append(d)
    assert e.value.code == "timeout" and got == ["好"]
    assert time.monotonic() - t0 < 1.0  # the idle limit, not the request budget
    assert calls.n == 1


@pytest.mark.parametrize("make", CLIENTS)
async def test_a_stream_that_never_speaks_times_out_once_at_the_request_budget(make):
    client, calls = make([("forever",)])
    t0 = time.monotonic()
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask(timeout_s=0.4))]
    took = time.monotonic() - t0
    assert e.value.code == "timeout" and e.value.final and not e.value.transient
    assert calls.n == 1  # not retried: a retry would pay for the same think again
    assert 0.35 <= took < 1.5
