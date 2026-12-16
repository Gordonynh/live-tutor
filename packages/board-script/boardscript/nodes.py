"""AST of a ``.bs`` file. The model layer is stored as a ``contracts`` scene (the kernel's input:
``Scene`` for solid3d, ``PlotScene``, ``ChemScene``, ``PedScene``, ``MolScene``, and from v0.5
``CalcScene``, ``LineScene``, ``DiagramScene``, v0.8 ``PlaneScene``); the presentation layer as the small dataclasses
below.
v0.6 (docs/handoff/V06-A.md): ``PollBlock`` / ``Opt`` (``poll`` blocks), the verbs ``swap`` / ``wipe`` / ``page``
(``Action``), and the calc block of a live answer's ``% `` lines (``FigBlock.live`` / ``FigBlock.imports``).
v1.1 (docs/V11-ARCH.md §3, §4.2): a live answer's drawing lines (``% on F``, ``% fig Y …``) and the lines they wrote
into a figure (``FigBlock.live_lines``)."""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts import CalcScene, ChemScene, DiagramScene, LineScene, MolScene, PedScene, PlaneScene, PlotScene, Scene

SceneT = Scene | PlotScene | ChemScene | PedScene | MolScene | CalcScene | LineScene | DiagramScene | PlaneScene


@dataclass(frozen=True)
class Cue:
    """``@n`` inside a say line."""

    n: int


@dataclass(frozen=True)
class Slot:
    """``{=F.x}``, ``{=F.x:deg}`` / ``{=F.x:rad}`` (kind "=") or ``{?F.c}`` (kind "?"). An angle is in degrees
    unless ``:rad`` says otherwise (``slot_form``)."""

    kind: str
    fig: str
    name: str
    fmt: str | None = None

    def __str__(self) -> str:
        return "{" + f"{self.kind}{self.fig}.{self.name}" + (f":{self.fmt}" if self.fmt else "") + "}"


SLOT_FORMATS = ("deg", "rad")


def slot_form(fact, fmt: str | None):
    """The form a value slot reads and writes: ``(form, in_degrees)``, or ``(None, False)`` when ``:deg`` is asked
    of a fact that is not an angle. An angle the kernel knows (a fact with a degree form) is in degrees by default,
    since a secondary-school lesson says 「一百二十度」, not 「三分之二派」; ``:rad`` keeps the radian form and
    ``:deg`` states the default. Everything else, a ``bondangle`` included (already in degrees), is the fact itself."""
    deg = getattr(fact, "deg", None)
    if fmt == "rad":
        return fact, False
    if fmt == "deg":
        return (deg, True) if deg is not None else (None, False)
    return (deg, True) if deg is not None else (fact, False)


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


@dataclass(frozen=True)
class Marked:
    """A stretch of a ``jot`` payload with one inline emphasis (v0.5): ``mark`` is ``stress`` (``**…**``),
    ``shade`` (``==…==``), ``rule`` (``__…__``), ``ring`` (``[[…]]``) or None (no emphasis). ``parts`` are as
    in ``Action.text``, markers removed; a ``$…$`` math segment never spans two stretches."""

    mark: str | None
    parts: tuple[str | Slot, ...]


@dataclass
class Action:
    """One ``@n <verb> …`` line."""

    line: int
    cue: int
    verb: str
    refs: list[Ref] = field(default_factory=list)  # show / pulse / meas / grid / view / material mark; pic (v0.5)
    role: str | None = None  # jot
    text: list[str | Slot] | None = None  # jot / eq payload, meas value; jot term: the term (emphasis markers removed)
    quote: str | None = None  # material mark; mark #tag (v0.5): the quoted part of the block, None = whole block
    style: str | None = None  # material mark; mark #tag: stress / shade / rule / ring; tab: table / pair
    opts: dict[str, float | str] = field(default_factory=dict)  # view, grid
    # ---- v0.5 (docs/V05-ARCH.md §2.3)
    tag: str | None = None  # jot / eq / tab: the `#tag` this line defines; mark: the `#tag` it points at (no #)
    chain: str | None = None  # eq: `chain=<name>`, an explicit derivation chain
    gloss: list[str | Slot] | None = None  # jot term: the explanation after `|`; mark #tag: the comment after `:=`
    pieces: list[Marked] | None = None  # jot: the payload cut at inline emphasis (always set for jot)
    rows: list[list[list[str | Slot]]] | None = None  # tab: rows[r][c] = payload of one cell
    # ---- v0.6 (docs/handoff/V06-A.md): swap #tag := … → tag + text (raw payload; the compiler reads it as runs or
    # LaTeX by the kind of the tagged block, see parser.emphasis); wipe #tag → tag; page → nothing
    # ---- v0.8 (docs/handoff/V08-0.md)
    caption: str | None = None  # pic gen := 图注 → the caption (refs empty); None for a crop `pic D1.q1.fig1`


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
    brief: str | None = None  # v0.5 stanza: the `brief` line (scheme rail summary)
    brief_line: int | None = None
    triggers: list[str] = field(default_factory=list)
    says: list[Say] = field(default_factory=list)


@dataclass(frozen=True)
class CalcImport:
    """``% let h = F.be`` in a live answer (v0.6): the calc name ``h`` stands for the exact value of fact ``F.be``
    of an earlier figure. ``parser.fold_imports`` turns it into a ``let`` before the kernel sees the scene."""

    name: str
    src: str  # "F.be"
    line: int


@dataclass
class FigBlock:
    scene: SceneT
    line: int
    seg_lines: dict[str, int] = field(default_factory=dict)  # solid3d only
    # v0.6: id of the qa branch whose `% ` lines made this calc block (named LIVE_FIG); v1.1: also of the new figure Y
    live: str | None = None
    imports: list[CalcImport] = field(default_factory=list)  # v0.6, live calc block only
    # v1.1: line numbers of the statements a live answer drew into this figure (`% on F` under a lesson figure, every
    # statement of the new figure `Y`); their asks are free of rule 6 and their lines are the answer's own
    live_lines: list[int] = field(default_factory=list)


@dataclass
class Opt:
    """``opt B {=W.s2} why=把不等号方向弄反了`` in a choice poll (v0.6)."""

    line: int
    letter: str  # "A" … "D", in order
    value: Slot | str  # a value slot {=W.x} / {=W.x:deg}, or LaTeX (the script's $…$ without the dollars)
    why: str | None = None  # the mistake this option stands for; None for the right option


@dataclass
class PollBlock:
    """``poll k1 after=b4 open expect={=W.a10} wait=30`` and the lines under it (v0.6, docs/V05-ARCH.md §3.4).
    ``>`` lines are the question, ``+`` the words for a right answer, ``-`` the hint, ``=`` the reveal; action
    lines ``@n …`` belong to the sentence above them, whatever its group."""

    id: str
    line: int
    after: str  # stanza id
    kind: str  # "open" | "choice"
    expect: Slot | str | None = None  # slot or LaTeX; required for open, optional for choice
    wait: int | None = None  # seconds as written (5–120); None = not written (the compiler uses 30)
    ask: list[Say] = field(default_factory=list)
    right: list[Say] = field(default_factory=list)
    hint: list[Say] = field(default_factory=list)
    reveal: list[Say] = field(default_factory=list)
    opts: list[Opt] = field(default_factory=list)  # choice only, 2–4


@dataclass
class Script:
    id: str | None = None
    title: str = ""
    line: int = 1  # line of the `lesson` header
    tier: str = "exact"  # v0.5 header `tier exact|general`; "exact" when absent
    tier_line: int | None = None
    aim: str | None = None  # v0.5 header `aim <core question>`
    aim_line: int | None = None
    uses: list[tuple[str, int]] = field(default_factory=list)  # (alias, line)
    figs: list[FigBlock] = field(default_factory=list)
    unsupported: list[tuple[str, int]] = field(default_factory=list)  # (reason, line)
    stanzas: list[Section] = field(default_factory=list)
    qas: list[Section] = field(default_factory=list)
    polls: list[PollBlock] = field(default_factory=list)  # v0.6, in file order

    @property
    def scenes(self) -> list[SceneT]:
        return [f.scene for f in self.figs]
