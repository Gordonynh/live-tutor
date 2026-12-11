"""diagram kernel: ``DiagramScene`` -> ``KernelResult`` with a ``DiagramFig`` (a schematic drawing,
docs/V05-ARCH.md §2.3.3). ``engine.Kernel`` routes every scene whose ``kind`` is ``diagram`` here.

The whole drawing shares one coordinate system and is normalised at once (unlike a per-shape
normalisation, this lets an arrow point at a box):

1. the bounding box of every finite point (declared points, item points, sampled arc points, label
   anchors); ``scale = min(496 / W, 240 / H)``, 1 when it is not finite or not positive; the scale is
   rounded down to 0.01 (to three significant digits below 1) so the result never exceeds the box;
2. y up (maths coordinates); every point is ``((x - minX) * scale, (y - minY) * scale)`` rounded to 0.1;
3. each label gets an anchor (``at``) and a side (``side``): centred when that touches nothing,
   otherwise the one of 8 compass directions whose label box overlaps the drawn lines and the other
   labels least; ties go to a fixed order (rotated to start at the bisector for an angle), so the
   result is deterministic.

A diagram has no facts and no proofs: it cannot carry a relation (``holds`` raises).
"""

from __future__ import annotations

import math
import re
import time

from contracts import Call, DiagramFig, DiagramScene, KernelResult

from .errors import KernelError

MAX_W, MAX_H = 496.0, 240.0
GAP = 4.0  # px between an anchor and its label box
FONT = 16.0  # px: a CJK character is this wide, a Latin one about 0.56 of it
LINE_H = 20.0
SIDES = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
_DIR = {"n": (0, 1), "ne": (1, 1), "e": (1, 0), "se": (1, -1), "s": (0, -1), "sw": (-1, -1), "w": (-1, 0), "nw": (-1, 1)}
_INK = 3.0  # px: a drawn line counts as this thick when it crosses a label box
ARC_STEP = 10.0  # degrees between two samples of an arc
_MATH = re.compile(r"\$([^$]*)\$")


def snap10(v: float) -> float:
    return round(v * 10) / 10 + 0.0


def quantise_scale(s: float) -> float:
    """Round down: to 0.01 from 1 up, to three significant digits below 1 (a small drawing would lose
    too much to 0.01 steps). Rounding down keeps the drawing inside 496 × 240."""
    if not math.isfinite(s) or s <= 0:
        return 1.0
    if s >= 1:
        return math.floor(s * 100 + 1e-9) / 100
    k = math.floor(math.log10(s)) - 2
    return round(math.floor(s / 10**k + 1e-9) * 10**k, 12)


def runs(text: str) -> list[dict]:
    """Label text -> runs: ``$…$`` pieces are math, the rest text."""
    out, pos = [], 0
    for m in _MATH.finditer(text):
        if m.start() > pos:
            out.append({"t": "text", "s": text[pos:m.start()]})
        if m.group(1).strip():
            out.append({"t": "math", "s": m.group(1).strip()})
        pos = m.end()
    if pos < len(text):
        out.append({"t": "text", "s": text[pos:]})
    return out


def label_size(text: str) -> tuple[float, float]:
    """A rough box of the label text (the client measures for real; this is only for choosing a side)."""
    w = 0.0
    for r in runs(text):
        s = re.sub(r"\\[A-Za-z]+", "x", r["s"]) if r["t"] == "math" else r["s"]
        s = s.replace("{", "").replace("}", "").replace("^", "").replace("_", "") if r["t"] == "math" else s
        w += sum(FONT if ord(c) > 0x2E7F else FONT * 0.56 for c in s)
    return max(w, FONT * 0.56), LINE_H


def _arc_points(c: tuple[float, float], r: float, d0: float, d1: float) -> list[tuple[float, float]]:
    sweep = d1 - d0
    while sweep <= 0:
        sweep += 360.0
    sweep = min(sweep, 360.0)
    n = max(2, math.ceil(sweep / ARC_STEP))
    return [(c[0] + r * math.cos(math.radians(d0 + sweep * i / n)), c[1] + r * math.sin(math.radians(d0 + sweep * i / n)))
            for i in range(n + 1)]


# ---------------------------------------------------------------- label placement


def _box(at: tuple[float, float], side: str, size: tuple[float, float]) -> tuple[float, float, float, float]:
    w, h = size
    if side == "c":
        return at[0] - w / 2, at[1] - h / 2, at[0] + w / 2, at[1] + h / 2
    dx, dy = _DIR[side]
    cx = at[0] + dx * (GAP + w / 2)
    cy = at[1] + dy * (GAP + h / 2)
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _clip_len(seg, box) -> float:
    """Length of the segment inside the box (Liang–Barsky)."""
    (x0, y0), (x1, y1) = seg
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0), (-dy, y0 - box[1]), (dy, box[3] - y0)):
        if p == 0:
            if q < 0:
                return 0.0
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return 0.0
    return (t1 - t0) * math.hypot(dx, dy)


def _cost(box, segs, placed) -> float:
    return sum(_clip_len(s, box) * _INK for s in segs) + sum(_overlap(box, b) for b in placed)


def place(at: tuple[float, float], size, segs, placed, centre: bool, first: str | None = None) -> str:
    """Choose a side: centred if allowed and free, else the cheapest of 8 directions (fixed order,
    starting at ``first`` when given)."""
    if centre and _cost(_box(at, "c", size), segs, placed) == 0:
        return "c"
    order = list(SIDES)
    if first in order:
        k = order.index(first)
        order = order[k:] + order[:k]
    best, best_cost = order[0], math.inf
    for side in order:
        c = _cost(_box(at, side, size), segs, placed)
        if c < best_cost - 1e-9:
            best, best_cost = side, c
    return best


def _bisector_side(p, v, q) -> str:
    def unit(a):
        n = math.hypot(a[0] - v[0], a[1] - v[1]) or 1.0
        return (a[0] - v[0]) / n, (a[1] - v[1]) / n

    u1, u2 = unit(p), unit(q)
    bx, by = u1[0] + u2[0], u1[1] + u2[1]
    if abs(bx) < 1e-9 and abs(by) < 1e-9:  # a straight angle: the normal of the first ray
        bx, by = -u1[1], u1[0]
    ang = math.degrees(math.atan2(by, bx)) % 360
    return ("e", "ne", "n", "nw", "w", "sw", "s", "se")[int(((ang + 22.5) % 360) // 45)]


# ---------------------------------------------------------------- the scene


def evaluate(scene: DiagramScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Normalise one ``fig <name> diagram`` block (pure arithmetic, no SymPy)."""
    scene = scene if isinstance(scene, DiagramScene) else DiagramScene.model_validate(scene)
    t0 = time.perf_counter()
    named: dict[str, tuple[float, float]] = {}
    for p in scene.pts:
        if p.name in named:
            raise KernelError(f"点 {p.name} 在这张图里写了两次", p.line)
        if not all(math.isfinite(c) for c in p.at):
            raise KernelError(f"点 {p.name} 的坐标不是有限数", p.line)
        named[p.name] = (float(p.at[0]), float(p.at[1]))

    raw: dict[str, dict] = {}
    for it in scene.items:
        if it.name in raw:
            raise KernelError(f"图形名「{it.name}」在这张图里用了两次", it.line)
        pts: list[tuple[float, float]] = []
        for q in it.pts:
            if isinstance(q, str):
                if q not in named:
                    raise KernelError(f"点 {q} 没有用 pt 声明", it.line)
                pts.append(named[q])
            else:
                pts.append((float(q[0]), float(q[1])))
        need = {"box": 2, "oval": 2, "line": 2, "arrow": 2, "arc": 1, "angle": 3, "label": 1}.get(it.kind)
        if (need is not None and len(pts) != need) or (it.kind == "poly" and len(pts) < 3):
            raise KernelError(f"{it.kind} {it.name} 的点数不对", it.line)
        if it.kind == "arc":
            if it.r is None or it.deg is None or not it.r > 0:
                raise KernelError(f"arc {it.name} 要写半径（> 0）和起止角", it.line)
            pts = _arc_points(pts[0], float(it.r), float(it.deg[0]), float(it.deg[1]))
        if it.kind == "angle":
            v = pts[1]
            if pts[0] == v or pts[2] == v:
                raise KernelError(f"angle {it.name}: 角的两边有一边退化成一个点", it.line)
        if it.kind == "label" and not (it.label or "").strip():
            raise KernelError(f"label {it.name} 没有文字", it.line)
        if not all(math.isfinite(c) for q in pts for c in q):
            raise KernelError(f"{it.kind} {it.name} 的坐标不是有限数", it.line)
        raw[it.name] = {"kind": it.kind, "pts": pts, "right": bool(it.right) and it.kind == "angle", "label": it.label}

    every = list(named.values()) + [q for r in raw.values() for q in r["pts"]]
    if every:
        min_x, max_x = min(q[0] for q in every), max(q[0] for q in every)
        min_y, max_y = min(q[1] for q in every), max(q[1] for q in every)
    else:
        min_x = max_x = min_y = max_y = 0.0
    width, height = max_x - min_x, max_y - min_y
    sx = MAX_W / width if width > 0 else math.inf
    sy = MAX_H / height if height > 0 else math.inf
    scale = quantise_scale(min(sx, sy))

    def norm(q: tuple[float, float]) -> tuple[float, float]:
        return snap10((q[0] - min_x) * scale), snap10((q[1] - min_y) * scale)

    w, h = min(MAX_W, snap10(width * scale)), min(MAX_H, snap10(height * scale))
    pts_out = {k: norm(v) for k, v in named.items()}
    items: dict[str, dict] = {}
    for name, r in raw.items():
        items[name] = {"kind": r["kind"], "pts": [norm(q) for q in r["pts"]], "right": r["right"],
                       "label": None, "at": None, "side": None}

    # segments that labels should keep off: every drawn outline (box / oval as their frame)
    segs: list = []
    for it in items.values():
        p = it["pts"]
        if it["kind"] in ("line", "arrow"):
            segs.append((p[0], p[1]))
        elif it["kind"] in ("box", "oval"):
            (x0, y0), (x1, y1) = p
            c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            segs += list(zip(c, c[1:] + c[:1]))
        elif it["kind"] == "poly":
            segs += list(zip(p, p[1:] + p[:1]))
        elif it["kind"] == "arc":
            segs += list(zip(p, p[1:]))

    placed: list = []
    for name, it in items.items():
        text = raw[name]["label"]
        if not text or not text.strip():
            continue
        size = label_size(text)
        p, kind = it["pts"], it["kind"]
        centre, first = False, None
        if kind in ("box", "oval"):
            at = ((p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2)
            inside = abs(p[1][0] - p[0][0]) >= size[0] + 2 * GAP and abs(p[1][1] - p[0][1]) >= size[1] + GAP
            centre = inside  # the label fits inside the shape, so it cannot cross the shape's own outline
        elif kind == "poly":
            at = (sum(q[0] for q in p) / len(p), sum(q[1] for q in p) / len(p))
            centre = True
        elif kind in ("line", "arrow"):
            at = ((p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2)
        elif kind == "arc":
            at = p[len(p) // 2]
        elif kind == "angle":
            at, first = p[1], _bisector_side(p[0], p[1], p[2])
        else:  # label: the declared anchor, centred when nothing is in the way
            at, centre = p[0], True
        at = (snap10(at[0]), snap10(at[1]))
        side = place(at, size, segs, placed, centre, first)
        placed.append(_box(at, side, size))
        it.update(label=runs(text), at=at, side=side)

    fig = DiagramFig(kind="diagram", w=w, h=h, scale=scale, pts=pts_out, items=items)
    return KernelResult(name=scene.name, fig=fig, pts_exact={}, params={}, facts={}, proofs={}, checks={},
                        warnings=[], elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))


def holds(scene: DiagramScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    raise KernelError("示意图不能承载关系结论（prove 不可用）；精确关系请用 calc 或模板图")
