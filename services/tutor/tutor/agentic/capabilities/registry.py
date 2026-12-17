# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/capabilities/registry.py, DeepTutor 1.6.15. Built-in list cut to the mastery loop;
# no entry-point plugins and no capability catalog (extensions are created per call).
"""Factory registry for the built-in chat-loop extensions."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
import importlib
import importlib.util
import logging
from typing import cast

from tutor.agentic.capabilities.protocol import LoopExtension
from tutor.agentic.core.context import UnifiedContext

logger = logging.getLogger(__name__)

LoopFactory = Callable[[], LoopExtension]


@dataclass(frozen=True, slots=True)
class LoopCapabilitySpec:
    """Import-free descriptor for a built-in chat-loop extension."""

    name: str
    class_path: str

    def module_path(self) -> str:
        return self.class_path.rsplit(":", 1)[0]

    def create(self) -> LoopExtension:
        module_path, class_name = self.class_path.rsplit(":", 1)
        factory = getattr(importlib.import_module(module_path), class_name)
        extension = factory()
        if getattr(extension, "name", None) != self.name:
            raise RuntimeError(
                f"Loop capability descriptor drift for {self.class_path}: "
                f"expected {self.name!r}, got {getattr(extension, 'name', None)!r}"
            )
        return cast(LoopExtension, extension)

    def __call__(self) -> LoopExtension:
        return self.create()


#: The mastery loop (docs/V13-ARCH.md §3.2) is ported by a separate work package; until its
#: package exists the chat loop simply runs without it (see ``_available``).
BUILTIN_LOOP_CAPABILITY_SPECS: tuple[LoopCapabilitySpec, ...] = (
    LoopCapabilitySpec("mastery", "tutor.agentic.capabilities.mastery.loop:MasteryLoopCapability"),
)

LOOP_EXTENSION_FACTORIES: tuple[LoopFactory, ...] = cast(
    tuple[LoopFactory, ...], BUILTIN_LOOP_CAPABILITY_SPECS
)


def _available(spec: LoopCapabilitySpec) -> bool:
    return importlib.util.find_spec(spec.module_path().rsplit(".", 1)[0]) is not None


def _builtin_loop_extensions() -> tuple[LoopExtension, ...]:
    return tuple(spec.create() for spec in BUILTIN_LOOP_CAPABILITY_SPECS if _available(spec))


class _LoopCapabilitiesView(Sequence[LoopExtension]):
    """Sequence view that never retains extension instances."""

    def __len__(self) -> int:
        return len(_builtin_loop_extensions())

    def __iter__(self) -> Iterator[LoopExtension]:
        return iter(_builtin_loop_extensions())

    def __getitem__(self, index):  # noqa: ANN001, ANN204
        return _builtin_loop_extensions()[index]


LOOP_CAPABILITIES: Sequence[LoopExtension] = _LoopCapabilitiesView()


def all_loop_capabilities() -> tuple[LoopExtension, ...]:
    """Create an isolated extension set for the caller's turn."""
    return _builtin_loop_extensions()


def active_loop_capabilities(context: UnifiedContext) -> tuple[LoopExtension, ...]:
    return tuple(extension for extension in all_loop_capabilities() if extension.is_active(context))


def any_exclusive_capability_active(context: UnifiedContext) -> bool:
    return any(
        getattr(extension, "exclusive_tools", False)
        for extension in active_loop_capabilities(context)
    )


def capability_tool_owners() -> dict[str, str]:
    return {
        name: extension.name
        for extension in all_loop_capabilities()
        for name in extension.owned_tools
    }


__all__ = [
    "BUILTIN_LOOP_CAPABILITY_SPECS",
    "LOOP_CAPABILITIES",
    "LOOP_EXTENSION_FACTORIES",
    "LoopCapabilitySpec",
    "active_loop_capabilities",
    "all_loop_capabilities",
    "any_exclusive_capability_active",
    "capability_tool_owners",
]
