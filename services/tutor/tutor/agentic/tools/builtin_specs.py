# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/tools/builtin_specs.py, DeepTutor 1.6.15. Catalog cut to the tool surface of docs/V13-ARCH.md §3.3
# (ask_user, read_memory, live-tutor's own tools, mastery tools); upstream's tool named for marking an
# explanation done is renamed mastery_mark_explained; no aliases. V14 (WP14-3b): practice_questions added.
"""Import-cheap catalog of the agent loop's built-in tools.

The runtime registry needs to know which names exist at process boot, but it
does not need the implementation classes until a turn actually mounts one.
Keeping the class paths here prevents registry construction from importing the
entire capability graph (and, historically, depending on a lucky import order
to avoid a cycle).
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
from typing import Iterator, Sequence

from tutor.agentic.core.tool_protocol import BaseTool


@dataclass(frozen=True, slots=True)
class BuiltinToolSpec:
    name: str
    class_path: str

    def load_class(self) -> type[BaseTool]:
        module_path, class_name = self.class_path.rsplit(":", 1)
        module = importlib.import_module(module_path)
        tool_type = getattr(module, class_name)
        if not isinstance(tool_type, type) or not issubclass(tool_type, BaseTool):
            raise TypeError(f"Built-in tool {self.name!r} did not resolve to a BaseTool class")
        return tool_type

    def create(self) -> BaseTool:
        tool = self.load_class()()
        if tool.name != self.name:
            raise RuntimeError(
                f"Built-in tool catalog drift: {self.class_path} declares {tool.name!r}, "
                f"expected {self.name!r}"
            )
        return tool


def _specs(module: str, members: tuple[tuple[str, str], ...]) -> tuple[BuiltinToolSpec, ...]:
    return tuple(BuiltinToolSpec(name, f"{module}:{class_name}") for name, class_name in members)


#: The tool surface of docs/V13-ARCH.md §3.3. Classes are imported only when a turn mounts the tool;
#: a spec whose module is not installed yet is skipped by the registry with a warning.
BUILTIN_TOOL_SPECS: tuple[BuiltinToolSpec, ...] = (
    *_specs(
        "tutor.agentic.tools.builtin",
        (
            ("ask_user", "AskUserTool"),
            ("read_memory", "ReadMemoryTool"),
        ),
    ),
    # live-tutor's own tools (§3.3, §5).
    BuiltinToolSpec("library_questions", "tutor.agentic.tools.library_questions:LibraryQuestionsTool"),
    BuiltinToolSpec("start_lesson", "tutor.agentic.tools.start_lesson:StartLessonTool"),
    BuiltinToolSpec("check_question", "tutor.agentic.tools.check_question:CheckQuestionTool"),
    # v1.4 (docs/V14-ARCH.md §3.3, §5.2): a practice set in the chat (terminal).
    BuiltinToolSpec("practice_questions", "tutor.agentic.tools.practice_questions:PracticeQuestionsTool"),
    *_specs(
        "tutor.agentic.tools.mastery_nav",
        (
            ("mastery_open_session", "MasteryOpenSessionTool"),
            ("mastery_new_session", "MasteryNewSessionTool"),
        ),
    ),
    *_specs(
        "tutor.agentic.capabilities.mastery.tools",
        (
            ("mastery_status", "MasteryStatusTool"),
            ("mastery_quiz", "MasteryQuizTool"),
            ("mastery_mark_explained", "MasteryMarkExplainedTool"),
            ("mastery_grade", "MasteryGradeTool"),
            ("mastery_skip_question", "MasterySkipQuestionTool"),
            ("mastery_repair_question", "MasteryRepairQuestionTool"),
            ("mastery_defer_objective", "MasteryDeferObjectiveTool"),
            ("mastery_assess", "MasteryAssessTool"),
            ("mastery_build", "MasteryBuildTool"),
            ("mastery_mode", "MasteryModeTool"),
            ("mastery_profile", "MasteryProfileTool"),
            ("mastery_revise", "MasteryReviseTool"),
            ("mastery_paths", "MasteryPathsTool"),
            ("mastery_switch", "MasterySwitchTool"),
            ("mastery_leave", "MasteryLeaveTool"),
        ),
    ),
)

BUILTIN_TOOL_NAMES: tuple[str, ...] = tuple(spec.name for spec in BUILTIN_TOOL_SPECS)
BUILTIN_TOOL_SPEC_BY_NAME: dict[str, BuiltinToolSpec] = {
    spec.name: spec for spec in BUILTIN_TOOL_SPECS
}

TOOL_ALIASES: dict[str, tuple[str, dict[str, object]]] = {}

if len(BUILTIN_TOOL_SPEC_BY_NAME) != len(BUILTIN_TOOL_SPECS):
    raise RuntimeError("Duplicate name in the built-in tool catalog")


class LazyBuiltinToolTypes(Sequence[type[BaseTool]]):
    """Compatibility sequence that imports a class only when it is iterated."""

    def __init__(self, specs: tuple[BuiltinToolSpec, ...]) -> None:
        self._specs = specs

    def __len__(self) -> int:
        return len(self._specs)

    def __getitem__(self, index):  # noqa: ANN001, ANN204
        if isinstance(index, slice):
            return tuple(spec.load_class() for spec in self._specs[index])
        return self._specs[index].load_class()

    def __iter__(self) -> Iterator[type[BaseTool]]:
        return (spec.load_class() for spec in self._specs)


__all__ = [
    "BUILTIN_TOOL_NAMES",
    "BUILTIN_TOOL_SPEC_BY_NAME",
    "BUILTIN_TOOL_SPECS",
    "BuiltinToolSpec",
    "LazyBuiltinToolTypes",
    "TOOL_ALIASES",
]
