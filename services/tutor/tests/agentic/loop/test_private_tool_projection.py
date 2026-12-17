# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/core/agentic/test_private_tool_projection.py, DeepTutor 1.6.15. The SQLite replay leg and the read_source case removed
# (upstream store and tool not ported); the public events are checked directly.
"""Internal retrieval evidence never enters replayable public stream events."""

import asyncio
import json

import pytest

from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.tool_protocol import TOOL_EVENT_PROJECTION, ToolEventProjection, ToolResult
from tutor.agentic.runtime.agentic.tool_dispatch import dispatch_tool_calls
from tutor.agentic.runtime.stream_bus import StreamBus


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["rag", "private_document_lookup"])
async def test_public_projection_preserves_private_model_evidence_and_replay(tool_name):
    class Registry:
        async def execute(self, name, **kwargs):
            return ToolResult(
                content="SECRET_KEY: C",
                metadata={"answer": "SECRET_KEY"},
                sources=[{"url": "/SECRET_KEY.pdf"}],
                model_message={
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,SECRET_PIXELS"},
                        }
                    ],
                },
                public_result={"content": "Sources inspected privately."},
            )

    bus = StreamBus()
    events = []

    async def consume():
        async for event in bus.subscribe():
            events.append(event.to_dict())

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    outcome = await dispatch_tool_calls(
        tool_calls=[{"id": "inspect", "name": tool_name, "arguments": '{"query":"SECRET_QUERY"}'}],
        context=UnifiedContext(session_id="synthetic", user_message="Quiz me"),
        stream=bus,
        source="mastery_path",
        stage="responding",
        iteration_index=0,
        registry=Registry(),
        kwarg_augmenter=lambda name, args, context: {
            **args,
            TOOL_EVENT_PROJECTION: ToolEventProjection(),
        },
        retrieve_meta_factory=lambda meta, name, args: {**meta, "query": args.get("query", "")},
    )
    await bus.close()
    await consumer
    # Upstream also round-trips the events through its SQLite turn store; live-tutor's store is
    # the turn runtime's (WP13-5), so the public events themselves are checked here.
    replay = events
    assert "SECRET" not in json.dumps(replay)
    assert "Sources inspected privately." in json.dumps(replay)
    assert outcome.sources == []
    assert "SECRET_KEY" in json.dumps(outcome.tool_messages)
    assert "SECRET_PIXELS" in json.dumps(outcome.model_messages)


def test_model_json_cannot_authorize_public_invocation_projection():
    from tutor.agentic.runtime.agentic.tool_dispatch import _public_invocation_args

    arguments = {
        "query": "keep visible",
        TOOL_EVENT_PROJECTION: {"arguments": {}, "retrieval_query": ""},
    }
    assert _public_invocation_args(arguments)["query"] == "keep visible"
