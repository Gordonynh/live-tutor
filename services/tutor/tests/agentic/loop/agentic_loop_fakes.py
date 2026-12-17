# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/agents/chat/test_agent_loop.py (_llm_chunk, _usage_only_chunk, _ScriptedChatClient),
# tests/capabilities/test_loop_registry.py (_DemoLoop), DeepTutor 1.6.15. Turn/Call round builder added.
"""Scripted OpenAI-shaped client for the agent loop, in the shape the loop consumes.

The loop calls ``client.chat.completions.create(**kwargs)`` and reads stream chunks
(``choices[0].delta.content`` / ``.tool_calls`` / ``.reasoning_content``, ``finish_reason``, ``usage``).
``ScriptedChatClient`` serves one scripted round per call and records every request. A round is either a
list of raw chunks (built with :func:`chunk`) or a :class:`Turn` / any object with the fields of
``tutor.testing.agent_script.Round`` (``text``, ``calls`` with ``name`` / ``arguments`` / ``id``, ``reason``,
``reasoning``, ``pieces``, ``usage``), converted by :func:`round_chunks`. The real adapter over
``ChatClient.stream_events`` is the turn runtime's (WP13-5); this fake stands in for it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any


def chunk(
    *,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    usage: Any = None,
    finish_reason: str | None = None,
    reasoning_content: str | None = None,
    provider_specific_fields: dict[str, Any] | None = None,
) -> SimpleNamespace:
    delta_fields: dict[str, Any] = {"content": content}
    if reasoning_content is not None:
        delta_fields["reasoning_content"] = reasoning_content
    if tool_calls is not None:
        delta_fields["tool_calls"] = [
            SimpleNamespace(
                index=tc.get("index", i),
                id=tc.get("id"),
                extra_content=tc.get("extra_content"),
                function=SimpleNamespace(name=tc.get("name"), arguments=tc.get("arguments")),
            )
            for i, tc in enumerate(tool_calls)
        ]
    else:
        delta_fields["tool_calls"] = None
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(**delta_fields),
                finish_reason=finish_reason,
                provider_specific_fields=provider_specific_fields,
            )
        ],
        usage=usage,
    )


def usage_chunk(*, prompt: int, completion: int, total: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[],
        usage=SimpleNamespace(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion if total is None else total,
        ),
    )


@dataclass(frozen=True)
class Call:
    name: str
    args: dict[str, Any] | str = field(default_factory=dict)
    id: str | None = None

    @property
    def arguments(self) -> str:
        return self.args if isinstance(self.args, str) else json.dumps(self.args, ensure_ascii=False)


@dataclass(frozen=True)
class Turn:
    """One model round: optional reasoning, text, tool calls, finish reason, token counts."""

    text: str = ""
    calls: tuple[Call, ...] = ()
    finish: str | None = None
    reasoning: str = ""
    pieces: int = 1
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def reason(self) -> str:
        return self.finish or ("tool_calls" if self.calls else "stop")


def _split(text: str, pieces: int) -> list[str]:
    pieces = max(1, min(pieces, len(text) or 1))
    size = -(-len(text) // pieces) if text else 0
    return [text[i : i + size] for i in range(0, len(text), size)] if text else [""]


def round_chunks(round_: Any, *, call_ids: list[int]) -> list[SimpleNamespace]:
    """OpenAI stream chunks for one round (``Turn`` or a ``Round``-like object)."""
    out: list[SimpleNamespace] = []
    reasoning = getattr(round_, "reasoning", "") or ""
    if reasoning:
        out.append(chunk(reasoning_content=reasoning))
    text = getattr(round_, "text", "") or ""
    if text:
        out.extend(chunk(content=part) for part in _split(text, 2))
    for index, call in enumerate(getattr(round_, "calls", ()) or ()):
        call_ids[0] += 1
        cid = getattr(call, "id", None) or f"call_{call_ids[0]}"
        parts = _split(call.arguments, int(getattr(round_, "pieces", 1) or 1))
        for n, part in enumerate(parts):
            out.append(
                chunk(
                    tool_calls=[
                        {
                            "index": index,
                            "id": cid if n == 0 else None,
                            "name": call.name if n == 0 else None,
                            "arguments": part,
                        }
                    ]
                )
            )
    out.append(chunk(finish_reason=str(getattr(round_, "reason", "stop"))))
    usage = dict(getattr(round_, "usage", {}) or {})
    prompt = int(usage.get("input_tokens", usage.get("prompt_tokens", 25)))
    completion = int(usage.get("output_tokens", usage.get("completion_tokens", max(1, len(text)))))
    out.append(usage_chunk(prompt=prompt, completion=completion))
    return out


async def _stream(chunks: list[SimpleNamespace]):
    for item in chunks:
        yield item


class ScriptedChatClient:
    """``client.chat.completions.create`` serving one scripted round per call."""

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []
        self._ids = [0]
        parent = self

        class _Completions:
            async def create(self, **kwargs: Any):
                parent.calls.append({**kwargs, "messages": list(kwargs.get("messages") or [])})
                if not parent._script:
                    raise RuntimeError("Scripted client exhausted")
                item = parent._script.pop(0)
                if isinstance(item, BaseException):
                    raise item
                chunks = item if isinstance(item, list) else round_chunks(item, call_ids=parent._ids)
                return _stream(chunks)

        self.chat = SimpleNamespace(completions=_Completions())

    @property
    def call_count(self) -> int:
        return len(self.calls)


async def collect_events(bus: Any):
    """Subscribe to a StreamBus before the turn runs; returns (events, consumer task)."""
    import asyncio

    events: list[Any] = []

    async def _consume() -> None:
        async for event in bus.subscribe():
            events.append(event)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)
    return events, consumer


class DemoLoop:
    """A loop extension for registry tests (structurally a ``LoopExtension``)."""

    name = "demo_loop"
    owned_tools = ("demo_tool",)

    def is_active(self, context: Any) -> bool:
        return context.active_capability == "demo_loop"

    def system_block(self, context: Any, *, language: str, prompts: dict[str, Any]):
        return None

    def augment_kwargs(self, tool_name: str, kwargs: dict[str, Any], context: Any) -> dict[str, Any]:
        return kwargs

    def pre_loop_seed(self, context: Any) -> str:
        return ""
