# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/capabilities/test_loop_registry.py, DeepTutor 1.6.15. Entry-point plugin cases removed (no plugins);
# the built-in roster, activation and tool-owner cases kept against a demo spec.
"""Loop-capability registry: built-in specs only, created per call."""

from __future__ import annotations

import pytest

from tutor.agentic.capabilities import registry
from tutor.agentic.capabilities.registry import LoopCapabilitySpec
from tutor.agentic.core.context import UnifiedContext


@pytest.fixture()
def demo_specs(monkeypatch):
    specs = (LoopCapabilitySpec("demo_loop", "agentic_loop_fakes:DemoLoop"),)
    monkeypatch.setattr(registry, "BUILTIN_LOOP_CAPABILITY_SPECS", specs)
    return specs


def test_builtin_roster_names_the_mastery_loop() -> None:
    names = [spec.name for spec in registry.BUILTIN_LOOP_CAPABILITY_SPECS]
    assert names == ["mastery"]
    assert len(names) == len(set(names))


def test_missing_package_is_skipped(monkeypatch) -> None:
    specs = (LoopCapabilitySpec("absent", "tutor.agentic.capabilities.absent_pkg.loop:Absent"),)
    monkeypatch.setattr(registry, "BUILTIN_LOOP_CAPABILITY_SPECS", specs)
    assert registry.all_loop_capabilities() == ()


def test_each_call_creates_fresh_instances(demo_specs) -> None:
    first = registry.all_loop_capabilities()
    second = registry.all_loop_capabilities()
    assert [cap.name for cap in first] == ["demo_loop"]
    assert first[0] is not second[0]
    assert [cap.name for cap in registry.LOOP_CAPABILITIES] == ["demo_loop"]


def test_descriptor_drift_raises(monkeypatch) -> None:
    specs = (LoopCapabilitySpec("other_name", "agentic_loop_fakes:DemoLoop"),)
    monkeypatch.setattr(registry, "BUILTIN_LOOP_CAPABILITY_SPECS", specs)
    with pytest.raises(RuntimeError, match="drift"):
        registry.all_loop_capabilities()


def test_active_loop_capabilities_follow_is_active(demo_specs) -> None:
    assert registry.active_loop_capabilities(UnifiedContext()) == ()
    active = registry.active_loop_capabilities(UnifiedContext(active_capability="demo_loop"))
    assert [cap.name for cap in active] == ["demo_loop"]
    assert registry.any_exclusive_capability_active(UnifiedContext(active_capability="demo_loop")) is False


def test_capability_tool_owners(demo_specs) -> None:
    assert registry.capability_tool_owners() == {"demo_tool": "demo_loop"}
