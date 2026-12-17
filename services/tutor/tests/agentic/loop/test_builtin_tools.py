# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/core/test_builtin_tools.py, DeepTutor 1.6.15. Only the registry-alias case is kept (rewritten for an
# empty alias table); every other case tests a cut tool. ReadMemoryTool and the §3.3 catalog cases are new.
"""Built-in tools and the tool registry of the agent loop (docs/V13-ARCH.md §3.3)."""

from __future__ import annotations

from typing import Any

import pytest

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from tutor.agentic.runtime.registry.tool_registry import ToolRegistry, get_tool_registry
from tutor.agentic.tools.builtin import MEMORY_READER_KWARG, NO_MEMORY_TEXT, ReadMemoryTool
from tutor.agentic.tools.builtin_specs import BUILTIN_TOOL_NAMES, TOOL_ALIASES


@pytest.mark.asyncio
async def test_tool_registry_has_no_aliases_and_rejects_unknown_tools() -> None:
    class DummyTool(BaseTool):
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name="dummy",
                description="dummy",
                parameters=[ToolParameter(name="query", type="string")],
            )

        async def execute(self, **kwargs: Any) -> ToolResult:
            self.calls.append(kwargs)
            return ToolResult(content="dummy")

    tool = DummyTool()
    registry = ToolRegistry()
    registry.register(tool)
    assert TOOL_ALIASES == {}
    result = await registry.execute("dummy", query="find this")
    assert result.content == "dummy"
    assert tool.calls == [{"query": "find this"}]
    for removed_name in ("rag_hybrid", "code_execution", "run_code"):
        assert registry.get(removed_name) is None
        with pytest.raises(KeyError, match="Unknown tool"):
            await registry.execute(removed_name, query="x")


def test_catalog_is_the_v13_surface() -> None:
    assert BUILTIN_TOOL_NAMES[:5] == (
        "ask_user",
        "read_memory",
        "library_questions",
        "start_lesson",
        "check_question",
    )
    assert "mastery_mark_explained" in BUILTIN_TOOL_NAMES
    assert "mastery_prepare_lesson" not in BUILTIN_TOOL_NAMES
    assert "write_memory" not in BUILTIN_TOOL_NAMES


def test_registry_loads_ported_tools_and_skips_absent_modules() -> None:
    registry = get_tool_registry()
    assert registry.get("ask_user") is not None
    assert registry.get("read_memory") is not None
    names = [tool.name for tool in registry.get_enabled(["ask_user", "no_such_tool", "read_memory"])]
    assert names == ["ask_user", "read_memory"]


@pytest.mark.asyncio
async def test_read_memory_reads_through_the_injected_reader() -> None:
    result = await ReadMemoryTool().execute(**{MEMORY_READER_KWARG: lambda: "偏好：先讲思路\n"})
    assert result.content == "偏好：先讲思路"
    assert result.metadata["char_count"] == len("偏好：先讲思路")


@pytest.mark.asyncio
async def test_read_memory_without_reader_or_entries_says_so() -> None:
    assert (await ReadMemoryTool().execute()).content == NO_MEMORY_TEXT
    assert (await ReadMemoryTool().execute(**{MEMORY_READER_KWARG: lambda: "  "})).content == NO_MEMORY_TEXT


def test_read_memory_takes_no_model_arguments() -> None:
    definition = ReadMemoryTool().get_definition()
    assert definition.name == "read_memory"
    assert definition.parameters == []
