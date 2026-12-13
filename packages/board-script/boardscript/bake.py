"""``bake``: put an unbaked ``Lesson`` on a timeline (MVP-ARCH §4.3, WP0 handoff §7; v0.6: docs/V05-ARCH.md §5.2).

With TTS word boundaries, every word is located in ``Utt.say`` and an op starts at the ``t0`` of
the first word that reaches past its cue offset (so a cue at offset 0 fires with the first word,
not at the start of the audio). Without them (or when too little of the sentence can be aligned)
the timeline is interpolated per character with punctuation weights and ``timing`` is
``"interp"``; that is also the silent, offline path.

How long an op lasts (v0.6):

* Ops that write on the board need the pen (``PEN_KINDS``: text, math, tab, poll card, fig.show, fig.mark,
  fig.grid, line.mark, swap). Their cost comes from ``REVEAL_COST``: an ideal and a floor per reveal unit
  (text 120 / 60 ms per unit, a formula 90 ms per glyph, a shape by its stroke length with labels taking 30 %,
  a table or a choice card by the share of text in it, a highlight 240 ms), the ideal capped at 8000 ms,
  the floor always winning. The op runs until the next later cue of its sentence, but never shorter than
  its floor nor longer than its ideal. At a playback speed above 1 the ideal is divided by the speed; the
  floor stays.
* Then ``pen_queue`` makes it one pen: pen ops are taken in time order and each starts no earlier than
  ``PEN_FLY_MS`` after the previous one ends; an op pushed back more than 1500 ms (4000 ms) is written in a
  third (a sixth) of its time, never under its floor. A board line (``text``, ``math``, ``swap``) still
  ends at most ``TAIL_MS`` after its sentence, and no op starts after its sentence's end; when those
  limits leave no room the line is cut short, and the pacing check (``boardscript.lint``) reports the
  sentence. Within a stanza, a qa branch or a poll group the pen carries over from one sentence to the
  next (the player leaves ``UTT_GAP`` between them, ``board-runtime/src/timeline.ts``).
* Other ops (``fig.pulse``, ``fig.view``, ``fig.meas``, ``mat.*``, ``pic``, ``wipe``, ``page``) do not need
  the pen; they keep the v0.4 rule: until the next later cue, clamped per kind (``BOUNDS``).

Everything here is offline, deterministic and the same for every run.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Mapping, Sequence

from contracts import Lesson, Run, TtsResult, TtsWord, Utt

# reveal duration bounds in ms per op kind (v0.4 rule: the gap to the next cue, clamped). From v0.6 only the ops
# that do not need the pen are timed with them; the rows of the pen kinds are the v0.4 values, kept for reference
# (the pen ops get their time from REVEAL_COST).
BOUNDS = {
    "fig.show": (400, 900), "fig.pulse": (500, 1000), "fig.mark": (300, 800), "mat.mark": (300, 800),
    "fig.meas": (400, 900), "fig.view": (800, 2000), "mat.view": (400, 900), "math": (600, 2400),
    "fig.grid": (400, 1200),
    # v0.5 general vocabulary (docs/V05-ARCH.md §2.3): a script table, a line mark, a picture card
    "tab": (600, 2400), "line.mark": (300, 800), "pic": (400, 900),
    # v0.6 (docs/V05-ARCH.md §4.4): a wiped block fades out in a fixed time, a new page slides in
    "wipe": (120, 120), "page": (400, 400),
}
# entities that are drawn stroke by stroke and take longer than a point or a label: a whole curve
# (`f`, `g1`), a piece of one, an equation skeleton, an electron bridge (docs/V02-ARCH.md §2.5), a
# pedigree chart or one generation of it, a molecule, the cage of its electron pairs
# (docs/V03-ARCH.md §2.5). Told from the entity string alone, whatever the figure kind. v0.6: used for the
# figure kinds whose geometry the stroke estimate does not read (chem, pedigree, mol3d, diagram).
SLOW_ENT = re.compile(r"(?:[a-z]\d*|arc\(.*\)|eqn|bridge\(.*\)|wire|chart|gen\(.*\)|mol\(.*\)|cage\(.*\))")
SLOW_SHOW = (700, 1600)  # v0.4 bounds of a fig.show of a SLOW_ENT entity, kept for reference
TAIL_MS = 350  # how far a board line may run past the end of its sentence: the runtime's gap between sentences
# TeX commands that draw nothing themselves; every other command (\perp, \angle, \sqrt …) is one glyph.
# \ce (mhchem) only switches notation: \ce{KMnO4} is 5 glyphs.
TEX_LAYOUT = frozenset({"text", "dfrac", "frac", "tfrac", "mathrm", "mathbf", "mathit", "left", "right", "quad",
                        "qquad", "displaystyle", "limits", "ce"})
_TEX_TOKEN = re.compile(r"\\([A-Za-z]+)|\\.|\S")
MIN_COVERAGE = 0.5  # share of spoken characters the word list must account for

# ---------------------------------------------------------------- v0.6 reveal cost (§5.2; TEACH §7.2, OPS §17)

UNIT_MS = (120, 60)  # ideal / floor of one reveal unit of text (a Latin word, a number, one CJK character)
GLYPH_MS = 90  # one glyph of a formula; ideal = floor, not capped
SHAPE_MS = 400  # floor of a shape, a table, a card
LABEL_SHARE = 0.3  # labels take 30 % of a shape's time
MARK_MS = 240  # a highlight on a written line
ITEM_CAP_MS = 8000  # cap of the ideal of one block; the floor wins over it
STROKE_PX_MS = 0.75  # pen speed along a stroke, board px per ms
FIG_PX = 360  # nominal size of a figure block, for the stroke estimate
# share of text in a panel: the rest of its time draws frames, axes and curves
PANEL_SHARE = {"tab": 0.7, "fig.grid": 0.7, "poll": 0.5, "line1d": 0.4, "plot2d": 0.35}


@dataclass(frozen=True)
class Cost:
    """How one kind of pen op is costed: ``by`` names the measure (``units``: reveal units of its text and
    glyphs of its formulas; ``content``: like ``text`` or ``math``, whichever the op carries; ``shape``: stroke
    length and labels; ``fixed``: ``ms``); ``share`` is the share of text in a panel."""

    by: str
    share: float = 1.0
    ms: int = 0


REVEAL_COST: dict[str, Cost] = {
    "text": Cost("units"),
    "math": Cost("units"),
    "swap": Cost("content"),
    "tab": Cost("units", PANEL_SHARE["tab"]),
    "fig.grid": Cost("units", PANEL_SHARE["fig.grid"]),
    "poll": Cost("units", PANEL_SHARE["poll"]),
    "fig.show": Cost("shape"),
    "fig.mark": Cost("shape"),
    "line.mark": Cost("fixed", ms=MARK_MS),
}
PEN_KINDS = frozenset(REVEAL_COST)
LINE_KINDS = frozenset({"text", "math", "swap"})  # board lines: never more than TAIL_MS past their sentence

# ---------------------------------------------------------------- v0.6 one pen (§5.2 step 2; RENDER §14.5 offline)

PEN_FLY_MS = 80  # the pen flies from the end of one block to the start of the next
PUSH_SLOW = ((4000, 6), (1500, 3))  # pushed back more than this many ms → written this many times faster
UTT_GAP = 350  # the player's pause between two sentences (board-runtime timeline.ts)
SPEEDS = (1.0, 1.25, 1.5)  # playback speeds a lesson package is baked for (§5.5)

Core = tuple[int, int, int, int]  # characters [k0, k1) of say are spoken during [t0, t1) ms


def char_ms(ch: str) -> int:
    """Silent-timeline model: how long one character of ``say`` takes."""
    if ch.isspace():
        return 0
    if ch in "，、,":
        return 260
    if ch in "。！？；：.!?;:":
        return 420
    if ch == "-":
        return 60
    if ch.isascii() and ch.isalnum():
        return 240
    if "一" <= ch <= "鿿":
        return 210
    return 120


def glyphs(runs: Sequence[Run]) -> int:
    """Written glyphs of a jotted line. A text run counts its non-space characters; a math run
    counts what gets drawn: ``\\text{-}`` is 1, ``\\dfrac{2 \\sqrt{6}}{3}`` is 4, ``A_1`` is 2."""
    n = 0
    for run in runs:
        if run.t != "math":
            n += sum(not ch.isspace() for ch in run.s)
            continue
        n += _tex_glyphs(run.s)
    return max(n, 1)


def _tex_glyphs(tex: str) -> int:
    n = 0
    for m in _TEX_TOKEN.finditer(tex):
        if m.group(1):
            n += m.group(1) not in TEX_LAYOUT
        elif not m.group().startswith("\\"):
            n += m.group() not in "{}_^&~$"
    return n


_LATIN_UNIT = re.compile(r"[A-Za-z0-9]+(?:[.'’][A-Za-z0-9]+)*")


def ink_units(runs: Sequence[Run]) -> tuple[int, int]:
    """Reveal units of a line: ``(units of its text runs, glyphs of its math runs)``. A Latin word, a number
    such as ``3.14`` or a word such as ``don't`` is one unit; every other written character (CJK, punctuation)
    is one unit; spaces and combining marks are none (§4.2 ``inkUnits``)."""
    units = glyph_n = 0
    for run in runs:
        if run.t == "math":
            glyph_n += _tex_glyphs(run.s)
            continue
        rest = _LATIN_UNIT.sub(" ", run.s)
        units += len(_LATIN_UNIT.findall(run.s))
        units += sum(not ch.isspace() and not unicodedata.combining(ch) for ch in rest)
    return units, glyph_n


def _clamp_cost(ideal: float, floor: float, speed: float) -> tuple[int, int]:
    """``(ideal, floor)`` in whole ms: the ideal capped at ITEM_CAP_MS, divided by the speed, never under the
    floor (TIMELINE §5: the floor wins, a speed cannot break it)."""
    floor = math.ceil(floor)
    ideal = min(ITEM_CAP_MS, ideal)
    if speed and speed != 1:
        ideal = ideal / speed
    return max(floor, round(ideal)), floor


def _units_cost(units: int, glyph_n: int, share: float = 1.0, least: int = 0) -> tuple[float, float]:
    ideal = units * UNIT_MS[0] + glyph_n * GLYPH_MS
    floor = units * UNIT_MS[1] + glyph_n * GLYPH_MS
    if share != 1.0:
        return ideal / share, max(least, floor / share)
    return ideal, max(least, floor)


def reveal_cost(op, figs: Mapping[str, object] | None = None, speed: float = 1.0) -> tuple[int, int]:
    """``(ideal, floor)`` ms of a pen op (``op.k`` in ``PEN_KINDS``). ``figs`` (the lesson's figures) lets a
    ``fig.show`` measure its strokes and a ``fig.grid`` count its cells; without them both use estimates."""
    cost = REVEAL_COST[op.k]
    if cost.by == "fixed":
        return _clamp_cost(cost.ms, cost.ms, speed)
    fig = (figs or {}).get(getattr(op, "fig", None) or "")
    if cost.by == "shape":
        return _clamp_cost(*_shape_cost(op, fig), speed)
    if op.k in ("text", "swap") and getattr(op, "runs", None) is not None:
        units, glyph_n = ink_units(op.runs)
    elif op.k in ("math", "swap"):
        units, glyph_n = 0, _tex_glyphs(op.tex or "")
    elif op.k == "tab":
        units, glyph_n = _cells_units(cell for row in op.rows for cell in row)
    elif op.k == "fig.grid":
        units, glyph_n = _grid_units(op, fig)
    elif op.k == "poll":
        units, glyph_n = ink_units(op.stem)
        for opt in op.opts:
            units += 1  # the letter
            glyph_n += _tex_glyphs(opt.tex)
    else:  # pragma: no cover - REVEAL_COST and the branches above list the same kinds
        raise KeyError(op.k)
    if units + glyph_n == 0:
        units = 1
    least = SHAPE_MS if cost.share != 1.0 else 0
    return _clamp_cost(*_units_cost(units, glyph_n, cost.share, least), speed)


def _cells_units(cells: Iterable[Sequence[Run]]) -> tuple[int, int]:
    units = glyph_n = 0
    for cell in cells:
        u, s = ink_units(cell)
        units, glyph_n = units + u, glyph_n + s
    return units, glyph_n


def _grid_units(op, fig) -> tuple[int, int]:
    table = getattr(fig, "tables", {}).get(op.table) if fig is not None else None
    if table is None:
        return len(op.cells), 0
    cells = []
    for r, c in op.cells:
        try:
            cells.append(table.rows[r].cells[c])
        except IndexError:
            cells.append([])
    units, glyph_n = _cells_units(cells)
    return units or len(op.cells), glyph_n


# ---------------------------------------------------------------- stroke estimate of a shape


def _shape_cost(op, fig) -> tuple[float, float]:
    """Ideal and floor of a ``fig.show`` / ``fig.mark``: ``max(stroke / pen speed, label ideal / share)`` and
    ``max(400, label floor / share)`` (OPS §17). Strokes are measured on the figure's own geometry for solid3d,
    plot2d and line1d (laid out at ``FIG_PX``); every label (a point's name, a tick's number) is one reveal unit.
    Other kinds use one label per entity, and a long stroke for the entities ``SLOW_ENT`` names."""
    if op.k == "fig.mark":  # a right-angle square, an arc, two tick marks: short strokes, no label
        return SHAPE_MS, SHAPE_MS
    px = labels = 0.0
    kind = getattr(fig, "kind", "")
    share = PANEL_SHARE.get(kind, LABEL_SHARE)
    measure = _MEASURE.get(kind)
    for ent in op.ents:
        got = None
        if measure is not None:
            try:
                got = measure(fig, ent)
            except (KeyError, ValueError, IndexError, TypeError, ZeroDivisionError):
                got = None
        if got is None:  # not measured: the v0.4 class of the entity
            got = (FIG_PX * 1.2, 0) if SLOW_ENT.fullmatch(ent) or ent == "all" else (0, 1)
        px, labels = px + got[0], labels + got[1]
    ideal = max(px / STROKE_PX_MS, labels * UNIT_MS[0] / share)
    floor = max(SHAPE_MS, labels * UNIT_MS[1] / share)
    return ideal, floor


_POINT = re.compile(r"[A-Z]\d*'?")
NET_TURN_PX = FIG_PX * 3  # an unfolding takes at least this much pen time (about 1.4 s at STROKE_PX_MS)


def _solid_xy(fig) -> dict[str, tuple[float, float]]:
    """The solid's points on screen (camera convention of ``contracts.lesson``), scaled to ``FIG_PX``."""
    yaw, pitch = math.radians(fig.camera.yaw), math.radians(fig.camera.pitch)
    flat = {}
    for name, (x, y, z) in fig.pts.items():
        x1 = x * math.cos(yaw) - y * math.sin(yaw)
        y1 = x * math.sin(yaw) + y * math.cos(yaw)
        flat[name] = (x1, y1 * math.sin(pitch) + z * math.cos(pitch))
    xs, ys = [p[0] for p in flat.values()], [p[1] for p in flat.values()]
    size = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    k = FIG_PX / size
    return {name: (x * k, y * k) for name, (x, y) in flat.items()}


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _measure_solid(fig, ent: str):
    """``(stroke px, labels)`` of one solid3d entity; None when the string is not understood."""
    xy = _solid_xy(fig)
    if ent in xy:
        return 0, 1  # a dot and its name
    if ent == "body" and getattr(fig, "round", None) is not None:  # 2026-12: two rims (one for a cone) and two silhouettes
        b = fig.round
        k = FIG_PX / max(2 * max(b.r, b.r2), abs(fig.pts[b.top][2] - fig.pts[b.bottom][2]), 1e-9)
        h = abs(fig.pts[b.top][2] - fig.pts[b.bottom][2]) * k
        return (2 * math.pi * (b.r + b.r2) * k * 0.6 + 2 * h), len(b.pts)
    if ent == "body":
        edges = {frozenset(pair) for face in fig.faces for pair in zip(face, face[1:] + face[:1])}
        verts = {p for face in fig.faces for p in face}
        return sum(_dist(xy[a], xy[b]) for a, b in map(tuple, edges)), len(verts)
    m = re.fullmatch(r"net\((.*)\)", ent)
    if m:  # 2026-12: faces turning about their shared edges into one plane; the turn is the stroke, moved names labels
        faces = [_POINT.findall(run) for run in m.group(1).split(",")]
        rim = sum(_dist(xy[a], xy[b]) for f in faces for a, b in zip(f, f[1:] + f[:1]))
        moved = {p for f in faces[1:] for p in f} - set(faces[0])
        return max(NET_TURN_PX, 1.5 * rim), len(moved)
    m = re.fullmatch(r"(face|ang)\((.*)\)", ent)
    if m:
        pts = [p.strip() for p in m.group(2).split(",")]
        if m.group(1) == "ang":
            return 10, 0  # a small arc at the vertex
        return sum(_dist(xy[a], xy[b]) for a, b in zip(pts, pts[1:] + pts[:1])), 0
    if ent in fig.segs:
        a, b = fig.segs[ent]
        return _dist(xy[a], xy[b]), 0
    parts = _POINT.findall(ent)
    if len(parts) == 2 and "".join(parts) == ent:
        return _dist(xy[parts[0]], xy[parts[1]]), 0
    return None


def _measure_plot(fig, ent: str):
    """``(stroke px, labels)`` of one plot2d entity; the window is laid out ``FIG_PX`` × 0.75 ``FIG_PX``."""
    w = fig.window
    sx, sy = FIG_PX / (w.x1 - w.x0), FIG_PX * 0.75 / (w.y1 - w.y0)
    if ent == "axes":
        return FIG_PX * 1.75, 1 + len(fig.xticks) + len(fig.yticks)  # two arrows, the origin, the ticks
    if ent in fig.curves:
        return _curve_px(fig.curves[ent].paths, sx, sy), 1
    if ent in fig.pts:
        return 0, 1
    if ent == "span" and fig.span is not None:
        return abs(fig.span.x1 - fig.span.x0) * sx + 2 * FIG_PX * 0.2, 0
    m = re.fullmatch(r"(arc|zone)\((\w+),(\d+)\)", ent)
    if m:
        name, k = m.group(2), int(m.group(3))
        if m.group(1) == "zone":
            return 0, 1  # a tinted band and a ↗ / ↘ glyph
        piece = fig.pieces[name][k - 1]
        lo = w.x0 if piece.x0 is None else max(w.x0, piece.x0)
        hi = w.x1 if piece.x1 is None else min(w.x1, piece.x1)
        return _curve_px(fig.curves[name].paths, sx, sy) * max(0.0, hi - lo) / (w.x1 - w.x0), 0
    m = re.fullmatch(r"(drop|tan|level)\((\w+)\)", ent)
    if m:
        pt = fig.pts[m.group(2)]
        if m.group(1) == "drop":
            return abs(pt.x) * sx + abs(pt.y) * sy, 2  # two dashed guides, two coordinates
        return (60, 0) if m.group(1) == "tan" else (FIG_PX, 0)
    return None


def _curve_px(paths, sx: float, sy: float) -> float:
    return sum(math.hypot((b[0] - a[0]) * sx, (b[1] - a[1]) * sy) for path in paths for a, b in zip(path, path[1:]))


def _measure_line(fig, ent: str):
    """``(stroke px, labels)`` of one line1d entity; the window is laid out ``FIG_PX`` wide."""
    x0, x1 = fig.window
    k = FIG_PX / (x1 - x0)
    if ent == "axis":
        return FIG_PX, len(fig.ticks)
    if ent in fig.pts:
        return 0, 1
    m = re.fullmatch(r"set\((\w+)\)", ent)
    if m:
        px = 0.0
        for seg in fig.sets[m.group(1)]:
            lo = x0 if seg.lo is None else max(x0, seg.lo)
            hi = x1 if seg.hi is None else min(x1, seg.hi)
            px += max(0.0, hi - lo) * k + 12  # the stroke and its end marks
        return px, 0
    return None


_MEASURE = {"solid3d": _measure_solid, "plot2d": _measure_plot, "line1d": _measure_line}

# ---------------------------------------------------------------- word timing


def interp(say: str, total: int | None = None) -> tuple[list[Core], int]:
    """One span per timed character; stretched to ``total`` ms when the audio length is known."""
    cores: list[Core] = []
    t = 0
    for i, ch in enumerate(say):
        if ms := char_ms(ch):
            cores.append((i, i + 1, t, t + ms))
            t += ms
    if total and t and total != t:
        cores = [(k0, k1, round(t0 * total / t), round(t1 * total / t)) for k0, k1, t0, t1 in cores]
    return cores, total or t


def align(say: str, words: Sequence[TtsWord]) -> list[Core] | None:
    """Locate each TTS word in ``say``, in order. Punctuation, spacing, case and full/half width
    are ignored; words that cannot be found are skipped. None when the match is too poor."""
    def key(ch: str) -> str:
        return unicodedata.normalize("NFKC", ch).casefold()[:1]

    at = [i for i, ch in enumerate(say) if ch.isalnum()]
    owner = [n for n, w in enumerate(words) for ch in w.text if ch.isalnum()]
    spoken = [key(ch) for w in words for ch in w.text if ch.isalnum()]
    if not at or not spoken:
        return None
    found: dict[int, list[int]] = {}
    hits = 0
    matcher = SequenceMatcher(None, [key(say[i]) for i in at], spoken, autojunk=False)
    for a, b, n in matcher.get_matching_blocks():
        hits += n
        for k in range(n):
            found.setdefault(owner[b + k], []).append(at[a + k])
    if hits < MIN_COVERAGE * len(at):
        return None
    cores: list[Core] = []
    t0 = t1 = 0
    for n in sorted(found):  # matching blocks are monotonic, so the spans are too
        t0 = max(words[n].t0, t0)
        t1 = max(words[n].t1, t0, t1)
        cores.append((min(found[n]), max(found[n]) + 1, t0, t1))
    return cores


# ---------------------------------------------------------------- planning one sentence


@dataclass(frozen=True)
class OpPlan:
    """One op of a sentence before the pen is shared: ``t`` its cue's word, ``dur`` its own time (the gap to
    the next cue, kept between ``floor`` and ``ideal``), ``pen`` whether it writes on the board."""

    t: int
    dur: int
    floor: int
    ideal: int
    pen: bool


@dataclass(frozen=True)
class UttPlan:
    timing: str
    total: int
    times: list[Core]
    ops: list[OpPlan]


def plan_utt(utt: Utt, words: Sequence[TtsWord] | None = None, *, dur: int | None = None,
             figs: Mapping[str, object] | None = None, speed: float = 1.0) -> UttPlan:
    """Word timing of a sentence and every op's cue time and own duration, before ``TAIL_MS`` and the pen
    queue. Shared by ``bake_utt`` and the pacing check (``boardscript.lint``)."""
    cores = align(utt.say, words) if words else None
    if cores:
        timing, total = "tts", max(dur or 0, cores[-1][3])
    else:
        timing = "interp"
        if dur is None and speed and speed != 1:
            dur = round(interp(utt.say)[1] / speed) or None
        cores, total = interp(utt.say, dur)
    n = len(cores)
    times = [(cores[i][0] if i else 0, cores[i + 1][0] if i + 1 < n else len(utt.say), cores[i][2], cores[i][3])
             for i in range(n)]
    # an op starts with the first word (character) that reaches past its cue: with the first word
    # for a cue at offset 0, at the end when nothing is spoken after the cue
    starts = [next((t0 for _, k1, t0, _ in cores if k1 > op.at), total) for op in utt.ops]
    marks = sorted({*starts, total})
    costs = [reveal_cost(op, figs, speed) if op.k in PEN_KINDS else None for op in utt.ops]
    # the pen ops of one cue are written one after the other, so they share the time until the next cue
    ideals: dict[int, int] = {}
    for t, cost in zip(starts, costs):
        if cost is not None:
            ideals[t] = ideals.get(t, 0) + cost[0]
    count = {t: sum(1 for s, c in zip(starts, costs) if s == t and c is not None) for t in ideals}
    plans = []
    for op, t, cost in zip(utt.ops, starts, costs):
        gap = next((m for m in marks if m > t), total) - t  # until the next later cue of this utt
        if cost is not None:
            ideal, floor = cost
            if count[t] > 1:
                gap = (gap - PEN_FLY_MS * (count[t] - 1)) * ideal // ideals[t]
            plans.append(OpPlan(t, min(max(gap, floor), ideal), floor, ideal, True))
        else:
            lo, hi = BOUNDS[op.k]
            plans.append(OpPlan(t, min(max(gap, lo), hi), lo, hi, False))
    return UttPlan(timing, total, times, plans)


# ---------------------------------------------------------------- one pen


def _slowed(dur: int, floor: int, delay: int) -> int:
    for over, times in PUSH_SLOW:
        if delay > over:
            return min(dur, max(floor, dur // times))
    return dur


def pen_queue(ops: Sequence, *, floors: Mapping[str, int] | None = None, busy_until: int | None = None,
              latest_end: Mapping[str, int] | None = None, latest_start: int | None = None) -> list:
    """One pen (§5.2 step 2): the ops that write (``op.k`` in ``PEN_KINDS``) are taken by ``t`` (ties in list
    order); each starts at ``max(t, end of the previous one + PEN_FLY_MS)``; pushed back more than 1500 ms its
    ``dur`` becomes ``max(floor, dur / 3)``, more than 4000 ms ``max(floor, dur / 6)``. Other ops are returned
    unchanged. Returns new ops in the input order; deterministic.

    ``floors``: op id → floor ms (default: the op's own ``dur``, i.e. never shortened by the push rule).
    ``busy_until``: the pen is busy until then (the previous sentence's last block, on this sentence's clock).
    ``latest_end``: op id → the latest end allowed (a board line: its sentence's end + ``TAIL_MS``); the op is
    cut short to meet it, starting earlier (back to its own ``t``) when it would have no time left.
    ``latest_start``: no op starts later (its sentence's end). The last two may leave two blocks overlapping:
    that sentence has more board than speech, which the pacing check reports."""
    floors, latest_end = floors or {}, latest_end or {}
    out = list(ops)
    free = busy_until
    for i in sorted(range(len(ops)), key=lambda i: (ops[i].t, i)):
        op = ops[i]
        if op.k not in PEN_KINDS:
            continue
        start = op.t if free is None else max(op.t, free + PEN_FLY_MS)
        if latest_start is not None:
            start = max(op.t, min(start, latest_start))
        dur = _slowed(op.dur, floors.get(op.id, op.dur), start - op.t)
        if op.id in latest_end:
            end_by = latest_end[op.id]
            if end_by - start < 1:
                start = max(op.t, min(start, end_by - 1))
            dur = min(dur, end_by - start)
        dur = max(dur, 1)
        out[i] = op.model_copy(update={"t": start, "dur": dur})
        free = start + dur if free is None else max(free, start + dur)
    return out


def pen_end(utt: Utt) -> int | None:
    """When the last block a sentence writes is done, on the sentence's clock; None when it writes nothing."""
    ends = [op.t + op.dur for op in utt.ops if op.k in PEN_KINDS]
    return max(ends) if ends else None


# ---------------------------------------------------------------- baking


def bake_utt(utt: Utt, words: Sequence[TtsWord] | None = None, *, dur: int | None = None,
             audio: str | None = None, figs: Mapping[str, object] | None = None, speed: float = 1.0,
             busy_until: int | None = None) -> Utt:
    """Fill ``times``, ``dur``, ``timing`` and every op's ``t`` / ``dur``.

    ``words``: TTS word boundaries (ms from the start of the audio); ``dur``: audio length in ms;
    ``audio``: URL to store in ``Utt.audio`` (left unchanged when None). v0.6: ``figs`` (the lesson's figures)
    for the stroke estimate of ``fig.show`` and the cells of ``fig.grid``; ``speed`` (the playback speed the
    audio was voiced at: reveal ideals are divided by it, and a silent sentence is that much shorter);
    ``busy_until``: the pen is still busy with the previous sentence until then (ms on this sentence's clock).
    """
    plan = plan_utt(utt, words, dur=dur, figs=figs, speed=speed)
    total = plan.total
    ops = []
    for op, p in zip(utt.ops, plan.ops):
        d = p.dur
        if op.k in LINE_KINDS:
            d = max(1, min(d, total + TAIL_MS - p.t))
        ops.append(op.model_copy(update={"t": p.t, "dur": d}))
    floors = {op.id: p.floor for op, p in zip(utt.ops, plan.ops)}
    ends = {op.id: total + TAIL_MS for op in utt.ops if op.k in LINE_KINDS}
    ops = pen_queue(ops, floors=floors, busy_until=busy_until, latest_end=ends, latest_start=total)
    return utt.model_copy(update={"audio": audio if audio is not None else utt.audio, "dur": total,
                                  "timing": plan.timing, "times": plan.times, "ops": ops})


def _audio_url(utt_id: str, speed: float) -> str:
    return f"audio/{utt_id}.mp3" if speed == 1 else f"audio/{utt_id}@{speed:g}x.mp3"


def tracks(lesson: Lesson) -> list[tuple[str, int, str | None, list[Utt]]]:
    """The groups of sentences the player plays back to back: every stanza, every qa branch, every group of
    every poll. ``(section key, index, poll group or None, utts)``; the pen carries over within a group."""
    out: list[tuple[str, int, str | None, list[Utt]]] = []
    for key in ("stanzas", "qas"):
        out += [(key, i, None, list(sec.utts)) for i, sec in enumerate(getattr(lesson, key))]
    for i, poll in enumerate(lesson.polls):
        out += [("polls", i, group, list(getattr(poll, group))) for group in ("ask", "hint", "right", "reveal")]
    return out


def bake(lesson: Lesson, tts: Mapping[str, TtsResult | Sequence[TtsWord]] | None = None, *,
         audio: Mapping[str, str] | None = None, speed: float = 1.0) -> Lesson:
    """Bake every utterance of the lesson (stanzas, qa branches, and v0.6 every poll's sentences).

    ``tts``: utt id -> ``TtsResult`` (or just its word list). Utterances without an entry, or
    whose words cannot be aligned, get the interpolated timeline. ``audio``: utt id -> audio URL;
    by default an utterance with a ``TtsResult`` that carries audio gets ``audio/<utt id>.mp3``
    (``audio/<utt id>@1.25x.mp3`` at another speed). v0.6 ``speed``: the playback speed the ``tts`` results
    were voiced at; the baked lesson says so in ``Lesson.speed`` (absent at 1). Ids do not change.
    """
    tts, audio = tts or {}, audio or {}

    def one(utt: Utt, busy: int | None) -> Utt:
        entry, url = tts.get(utt.id), audio.get(utt.id)
        if isinstance(entry, TtsResult):
            if url is None and entry.audio:
                url = _audio_url(utt.id, speed)
            return bake_utt(utt, entry.words, dur=entry.dur or None, audio=url, figs=lesson.figs, speed=speed,
                            busy_until=busy)
        return bake_utt(utt, entry, audio=url, figs=lesson.figs, speed=speed, busy_until=busy)

    def run(utts: Sequence[Utt]) -> list[Utt]:
        out, busy = [], None
        for utt in utts:
            baked = one(utt, busy)
            out.append(baked)
            end = pen_end(baked)
            if end is not None:
                busy = end - (baked.dur + UTT_GAP)
            elif busy is not None:
                busy -= baked.dur + UTT_GAP
        return out

    update: dict = {key: [sec.model_copy(update={"utts": run(sec.utts)}) for sec in getattr(lesson, key)]
                    for key in ("stanzas", "qas")}
    if lesson.polls:
        update["polls"] = [poll.model_copy(update={g: run(getattr(poll, g)) for g in ("ask", "hint", "right", "reveal")})
                           for poll in lesson.polls]
    update["speed"] = None if speed == 1 else speed
    return Lesson.model_validate(lesson.model_copy(update=update).model_dump())


def bake_speeds(lesson: Lesson, tts: Mapping[float, Mapping[str, TtsResult | Sequence[TtsWord]]] | None = None, *,
                audio: Mapping[float, Mapping[str, str]] | None = None,
                speeds: Sequence[float] = SPEEDS) -> dict[float, Lesson]:
    """One baked lesson per playback speed (§5.5): ``tts[speed]`` are the results voiced at that speed (the TTS
    speed parameter, not a client-side stretch); a speed without results is baked silent at that speed.
    Every package has the same utterance and op ids, so the player can map a position between them."""
    tts, audio = tts or {}, audio or {}
    return {s: bake(lesson, tts.get(s), audio=audio.get(s), speed=s) for s in speeds}


# Load the pacing check now, while the package is being imported: ``boardscript/__init__`` binds the name
# ``lint`` to the compiler's ``lint`` function after this module, and a submodule imported later would put
# itself in that attribute's place (``from boardscript import lint`` would then get the module).
from . import lint as _pacing  # noqa: E402,F401  pylint: disable=wrong-import-position
