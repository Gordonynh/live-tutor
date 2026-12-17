"""Static boundary check for the ported loop (docs/V13-ARCH.md §9.2 WP13-2).

Walks every ``.py`` under ``tutor/agentic`` without importing it and collects each module it can
reach: ``import`` / ``from … import`` statements at any depth (lazy imports inside functions
included), ``importlib.import_module("…")`` / ``find_spec("…")`` literals, and ``"pkg.mod:Class"``
class paths (lazy tool and capability specs). Every ``tutor.agentic.*`` target must exist on disk or
belong to a package a later work package adds; none may name a module that was cut from the port.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re

import tutor

AGENTIC = Path(tutor.__file__).resolve().parent / "agentic"
PREFIX = "tutor.agentic"

# Added by later packages (WP13-3 mastery and learning, WP13-6 tools).
PENDING = (
    "tutor.agentic.capabilities.mastery",
    "tutor.agentic.learning",
    "tutor.agentic.tools.mastery_nav",
    "tutor.agentic.tools.mastery_tool",
    "tutor.agentic.tools.library_questions",
    "tutor.agentic.tools.start_lesson",
    "tutor.agentic.tools.check_question",
)

# Upstream modules deliberately not ported. A reference to any of them is a port bug.
CUT = (
    "tutor.agentic.knowledge",
    "tutor.agentic.multi_user",
    "tutor.agentic.plugins",
    "tutor.agentic.api",
    "tutor.agentic.book",
    "tutor.agentic.co_writer",
    "tutor.agentic.agents.base_agent",
    "tutor.agentic.agents.solve",
    "tutor.agentic.agents.research",
    "tutor.agentic.agents.question",
    "tutor.agentic.agents.loop.native_engine",
    "tutor.agentic.agents.loop.native_history",
    "tutor.agentic.agents.loop.ts_engine",
    "tutor.agentic.agents._shared.tool_runtime",
    "tutor.agentic.capabilities.explore_context",
    "tutor.agentic.capabilities.partner_group",
    "tutor.agentic.capabilities.setup",
    "tutor.agentic.capabilities.solve",
    "tutor.agentic.capabilities.catalog",
    "tutor.agentic.runtime.ts_engine",
    "tutor.agentic.runtime.providers.mcp",
    "tutor.agentic.runtime.providers.cli",
    "tutor.agentic.runtime.registry.capability_registry",
    "tutor.agentic.services.rag",
    "tutor.agentic.services.workspace",
    "tutor.agentic.services.sandbox",
    "tutor.agentic.services.memory",
    "tutor.agentic.services.notebook",
    "tutor.agentic.services.partners",
    "tutor.agentic.services.path_service",
    "tutor.agentic.services.mcp",
    "tutor.agentic.services.storage",
    "tutor.agentic.services.search",
    "tutor.agentic.services.session.sqlite_store",
    "tutor.agentic.services.session.turns",
    "tutor.agentic.services.llm.provider_core",
    "tutor.agentic.services.llm.factory",
    "tutor.agentic.services.llm.request_cache",
    "tutor.agentic.tools.rag_tool",
    "tutor.agentic.tools.web_search",
    "tutor.agentic.tools.exec",
)

_CLASS_PATH = re.compile(r"^(tutor\.agentic(?:\.[A-Za-z_]\w*)+):[A-Za-z_]\w*$")
_DOTTED = re.compile(r"^tutor\.agentic(?:\.[A-Za-z_]\w*)*$")


def _module_name(path: Path) -> str:
    rel = path.relative_to(AGENTIC.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return "tutor." + ".".join(parts)


def _resolve_relative(module: str, is_package: bool, level: int, target: str | None) -> str:
    base = module.split(".") if is_package else module.split(".")[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join(base + ([target] if target else []))


def _targets(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    module = _module_name(path)
    is_package = path.name == "__init__.py"
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = (
                _resolve_relative(module, is_package, node.level, node.module)
                if node.level
                else (node.module or "")
            )
            found.add(base)
            # ``from pkg import sub`` may name a submodule; checked leniently below.
            found.update(f"{base}.{alias.name}?" for alias in node.names if alias.name != "*")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            match = _CLASS_PATH.match(text)
            if match:
                found.add(match.group(1))
            elif _DOTTED.match(text) and text.count(".") >= 2:
                found.add(text)
    return {name for name in found if name.startswith(PREFIX)}


def _exists(name: str) -> bool:
    rel = Path(*name.split(".")[1:])
    base = AGENTIC.parent / rel
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _under(name: str, roots: tuple[str, ...]) -> bool:
    return any(name == root or name.startswith(root + ".") for root in roots)


def _all_targets() -> dict[str, set[str]]:
    return {
        str(path.relative_to(AGENTIC)): _targets(path)
        for path in sorted(AGENTIC.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


def test_the_walk_sees_lazy_and_string_imports() -> None:
    targets = _all_targets()
    assert len(targets) > 60
    specs = targets["tools/builtin_specs.py"]
    assert "tutor.agentic.tools.builtin" in specs
    assert "tutor.agentic.tools.start_lesson" in specs
    registry = targets["capabilities/registry.py"]
    assert "tutor.agentic.capabilities.mastery.loop" in registry


def test_no_import_points_at_a_cut_module() -> None:
    offenders = {
        f"{source}: {name.rstrip('?')}"
        for source, names in _all_targets().items()
        for name in names
        if _under(name.rstrip("?"), CUT)
    }
    assert not offenders, sorted(offenders)


def test_every_agentic_import_resolves_or_is_pending() -> None:
    missing = set()
    for source, names in _all_targets().items():
        for name in names:
            lenient = name.endswith("?")
            name = name.rstrip("?")
            if _exists(name) or _under(name, PENDING):
                continue
            if lenient:
                # ``from pkg import attr``: fine when ``pkg`` itself exists (``attr`` is a name).
                parent = name.rsplit(".", 1)[0]
                if _exists(parent) or _under(parent, PENDING):
                    continue
            missing.add(f"{source}: {name}")
    assert not missing, sorted(missing)


def test_no_upstream_package_prefix_remains() -> None:
    hits = [
        str(path.relative_to(AGENTIC))
        for path in AGENTIC.rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".yaml", ".yml"}
        and "deeptutor." in path.read_text(encoding="utf-8")
    ]
    assert hits == []
