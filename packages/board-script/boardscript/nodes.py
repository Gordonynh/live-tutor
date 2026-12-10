"""AST of a ``.bs`` file. The model layer is stored as a ``contracts`` scene (the kernel's input:
``Scene`` for solid3d, ``PlotScene``, ``ChemScene``, ``PedScene``, ``MolScene``); the presentation
layer as the small dataclasses below."""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts import ChemScene, MolScene, PedScene, PlotScene, Scene

SceneT = Scene | PlotScene | ChemScene | PedScene | MolScene


@dataclass(frozen=True)
class Cue:
    """``@n`` inside a say line."""

    n: int


@dataclass(frozen=True)
class Slot:
    """``{=F.x}``, ``{=F.x:deg}`` (kind "=") or ``{?F.c}`` (kind "?")."""

    kind: str
    fig: str
    name: str
    fmt: str | None = None

    def __str__(self) -> str:
        return "{" + f"{self.kind}{self.fig}.{self.name}" + (f":{self.fmt}" if self.fmt else "") + "}"


Part = str | Cue | Slot


@dataclass(frozen=True)
class Ref:
    """``F.PC`` → head F, path [PC]; ``F.face(P,A,C)`` → path [face], args [P,A,C];
    ``G.arc(f,1)`` → path [arc], args [f, 1]; ``D1.q1.L2`` → head D1, path [q1, L2]."""

    head: str
    path: tuple[str, ...]
    args: tuple[str, ...] | None = None

    def __str__(self) -> str:
        tail = f"({','.join(self.args)})" if self.args is not None else ""
        return ".".join((self.head, *self.path)) + tail


@dataclass
class Action:
    """One ``@n <verb> …`` line."""

    line: int
    cue: int
    verb: str
    refs: list[Ref] = field(default_factory=list)
    role: str | None = None  # jot
    text: list[str | Slot] | None = None  # jot / eq payload, meas value
    quote: str | None = None  # material mark
    style: str | None = None  # material mark
    opts: dict[str, float | str] = field(default_factory=dict)  # view, grid


@dataclass
class Say:
    """One ``> …`` line and the action lines under it."""

    line: int
    parts: list[Part]
    actions: list[Action] = field(default_factory=list)


@dataclass
class Section:
    """A ``stanza`` (title) or a ``qa`` branch (triggers)."""

    kind: str  # "stanza" | "qa"
    id: str
    line: int
    title: str = ""
    triggers: list[str] = field(default_factory=list)
    says: list[Say] = field(default_factory=list)


@dataclass
class FigBlock:
    scene: SceneT
    line: int
    seg_lines: dict[str, int] = field(default_factory=dict)  # solid3d only


@dataclass
class Script:
    id: str | None = None
    title: str = ""
    line: int = 1  # line of the `lesson` header
    uses: list[tuple[str, int]] = field(default_factory=list)  # (alias, line)
    figs: list[FigBlock] = field(default_factory=list)
    unsupported: list[tuple[str, int]] = field(default_factory=list)  # (reason, line)
    stanzas: list[Section] = field(default_factory=list)
    qas: list[Section] = field(default_factory=list)

    @property
    def scenes(self) -> list[SceneT]:
        return [f.scene for f in self.figs]
