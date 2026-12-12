"""Builds the 巧课利 / CHALKWISE lettering (apps/web/public/brand/wordmark.js) from hand-placed stroke skeletons.

No font is involved. Each stroke is a centre line drawn by hand (lines, quadratic / cubic curves, circular arcs) with
a few design rules applied when it is turned into an outline:

* contrast: the pen is thinner across horizontals than across verticals (width follows the stroke's direction);
* corners of a stroke (横折, 竖折 …) are filleted with a small radius, so turns are crisp but not sharp;
* tapers: 撇 / 提 / 钩 / 点 thin out (or swell) along their length;
* terminals: square to the stroke by default, or cut at a given angle (the C's top bar is cut at the slope of the
  mark's W legs, like the mark's own bar).

Output, per glyph, per stroke in writing order: the filled outline and the centre line (the animation reveals each
outline through its centre line drawn with a wide pen).  Run:  python3 scripts/brand/wordmark.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "apps/web/public/brand/wordmark.js"
STEP = 0.8  # sampling step, glyph units

# ---------------------------------------------------------------- geometry


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def mul(a, k):
    return (a[0] * k, a[1] * k)


def norm(a):
    d = math.hypot(*a) or 1.0
    return (a[0] / d, a[1] / d)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def quad(p0, c, p1, t):
    u = 1 - t
    return (u * u * p0[0] + 2 * u * t * c[0] + t * t * p1[0], u * u * p0[1] + 2 * u * t * c[1] + t * t * p1[1])


def cubic(p0, c1, c2, p1, t):
    u = 1 - t
    return tuple(u**3 * p0[i] + 3 * u * u * t * c1[i] + 3 * u * t * t * c2[i] + t**3 * p1[i] for i in range(2))


def sample(fn, est_len):
    n = max(2, int(est_len / STEP))
    return [fn(i / n) for i in range(n + 1)]


def skeleton_points(spec):
    """spec: list of ('M', p) ('L', p) ('Q', c, p) ('C', c1, c2, p) ('A', centre, r, deg0, deg1); polyline corners
    (L→L, L→Q …) are filleted with radius `r` given as ('R', r) anywhere in the list (default 2.4)."""
    radius = 2.4
    segs = []
    cur = None
    for item in spec:
        k = item[0]
        if k == "R":
            radius = item[1]
        elif k == "M":
            cur = item[1]
        elif k == "L":
            segs.append(("L", cur, item[1]))
            cur = item[1]
        elif k == "Q":
            segs.append(("Q", cur, item[1], item[2]))
            cur = item[2]
        elif k == "C":
            segs.append(("C", cur, item[1], item[2], item[3]))
            cur = item[3]
        elif k == "A":
            c, r, a0, a1 = item[1:]
            segs.append(("A", c, r, a0, a1))
            cur = (c[0] + r * math.cos(math.radians(a1)), c[1] + r * math.sin(math.radians(a1)))
    # fillet the joins between straight segments: shorten both and bridge with a quadratic at the corner
    pts = []
    for i, s in enumerate(segs):
        if s[0] == "L":
            a, b = s[1], s[2]
            d = norm(sub(b, a))
            seg_len = math.hypot(*sub(b, a))
            r_in = min(radius, seg_len / 2.2) if i > 0 and segs[i - 1][0] == "L" else 0
            r_out = min(radius, seg_len / 2.2) if i + 1 < len(segs) and segs[i + 1][0] == "L" else 0
            a2, b2 = add(a, mul(d, r_in)), sub(b, mul(d, r_out))
            line = sample(lambda t, a2=a2, b2=b2: (a2[0] + (b2[0] - a2[0]) * t, a2[1] + (b2[1] - a2[1]) * t), math.hypot(*sub(b2, a2)))
            pts += line if not pts else line[1:]
            if r_out:
                nxt = segs[i + 1]
                d2 = norm(sub(nxt[2], nxt[1]))
                r2 = min(radius, math.hypot(*sub(nxt[2], nxt[1])) / 2.2)
                q1 = add(b, mul(d2, r2))
                pts += sample(lambda t, b2=b2, b=b, q1=q1: quad(b2, b, q1, t), 2 * radius)[1:]
        elif s[0] == "Q":
            pts += sample(lambda t, s=s: quad(s[1], s[2], s[3], t), 1.2 * math.hypot(*sub(s[3], s[1])))[(1 if pts else 0):]
        elif s[0] == "C":
            pts += sample(lambda t, s=s: cubic(s[1], s[2], s[3], s[4], t), 1.3 * math.hypot(*sub(s[4], s[1])) + 20)[(1 if pts else 0):]
        elif s[0] == "A":
            c, r, a0, a1 = s[1:]
            arc = sample(lambda t: (c[0] + r * math.cos(math.radians(a0 + (a1 - a0) * t)), c[1] + r * math.sin(math.radians(a0 + (a1 - a0) * t))), abs(math.radians(a1 - a0)) * r)
            pts += arc[(1 if pts else 0):]
    # drop duplicates
    out = [pts[0]]
    for p in pts[1:]:
        if math.hypot(*sub(p, out[-1])) > 1e-6:
            out.append(p)
    return out


def tangent_in_out(seg):
    k = seg[0]
    if k == "L":
        d = norm(sub(seg[2], seg[1]))
        return d, d
    if k == "Q":
        return norm(sub(seg[2], seg[1])), norm(sub(seg[3], seg[2]))
    if k == "C":
        return norm(sub(seg[2], seg[1])), norm(sub(seg[4], seg[3]))
    c, r, a0, a1 = seg[1:]
    sgn = 1 if a1 > a0 else -1
    t0 = (-math.sin(math.radians(a0)) * sgn, math.cos(math.radians(a0)) * sgn)
    t1 = (-math.sin(math.radians(a1)) * sgn, math.cos(math.radians(a1)) * sgn)
    return t0, t1


def runs_of(spec):
    """Splits a stroke into runs at its corners (a turn of more than 25°): each run is drawn on its own and the
    runs overlap at the corner (square join, like a 黑体 横折). Returns [(points, ext_start, ext_end)]."""
    segs, cur = [], None
    for item in spec:
        k = item[0]
        if k == "M":
            cur = item[1]
        elif k == "L":
            segs.append(("L", cur, item[1])); cur = item[1]
        elif k == "Q":
            segs.append(("Q", cur, item[1], item[2])); cur = item[2]
        elif k == "C":
            segs.append(("C", cur, item[1], item[2], item[3])); cur = item[3]
    runs, run = [], []
    corner_before = False
    for i, sg in enumerate(segs):
        if sg[0] == "L":
            pts = sample(lambda t, a=sg[1], b=sg[2]: (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), math.hypot(*sub(sg[2], sg[1])))
        elif sg[0] == "Q":
            pts = sample(lambda t, sg=sg: quad(sg[1], sg[2], sg[3], t), 1.2 * math.hypot(*sub(sg[3], sg[1])) + 6)
        else:
            pts = sample(lambda t, sg=sg: cubic(sg[1], sg[2], sg[3], sg[4], t), 1.3 * math.hypot(*sub(sg[4], sg[1])) + 20)
        if i and math.degrees(math.acos(max(-1, min(1, sum(a * b for a, b in zip(tangent_in_out(segs[i - 1])[1], tangent_in_out(sg)[0])))))) > 25:
            runs.append([run, corner_before, True])
            run, corner_before = [], True
        run += pts if not run else pts[1:]
    runs.append([run, corner_before, False])
    return runs


def lengthen(pts, e0, e1):
    if e0:
        d = norm(sub(pts[1], pts[0])); pts = [sub(pts[0], mul(d, e0))] + pts
    if e1:
        d = norm(sub(pts[-1], pts[-2])); pts = pts + [add(pts[-1], mul(d, e1))]
    return pts


def simplify(pts, eps=0.04, closed=False):
    """Ramer–Douglas–Peucker: drop points that sit within eps of the line through their neighbours"""
    if len(pts) < 3:
        return pts
    def rdp(a, b):
        p0, p1 = pts[a], pts[b]
        d = sub(p1, p0); L = math.hypot(*d) or 1e-9
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            e = abs(cross(d, sub(pts[i], p0))) / L
            if e > best:
                best, bi = e, i
        if best > eps:
            return rdp(a, bi)[:-1] + rdp(bi, b)
        return [p0, p1]
    if closed:
        far = max(range(len(pts)), key=lambda i: math.hypot(*sub(pts[i], pts[0])))
        return rdp(0, far)[:-1] + (rdp(far, len(pts) - 1) if far < len(pts) - 1 else [pts[far]])
    return rdp(0, len(pts) - 1)


def oriented(d_ring):
    """same winding for every piece, so overlapping pieces add up (nonzero fill) instead of cancelling"""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(d_ring, d_ring[1:] + d_ring[:1]))
    return d_ring if area > 0 else d_ring[::-1]


def outline(pts, wh, wv, taper=None, cap0=None, cap1=None):
    """Offsets the centre line. Width = wh across a horizontal, wv across a vertical (in between by direction),
    times taper(s) for s in 0..1 along the length. cap0 / cap1: angle in degrees of the cut line at the start / end
    (None = square to the stroke)."""
    n = len(pts)
    lens = [0.0]
    for i in range(1, n):
        lens.append(lens[-1] + math.hypot(*sub(pts[i], pts[i - 1])))
    total = lens[-1] or 1.0
    left, right = [], []
    for i, p in enumerate(pts):
        a = pts[max(0, i - 1)]
        b = pts[min(n - 1, i + 1)]
        t = norm(sub(b, a))
        nrm = (-t[1], t[0])
        w = wv - (wv - wh) * abs(t[0])  # a horizontal stroke (t = (±1, 0)) is crossed by the thin side of the pen
        if taper:
            w *= taper(lens[i] / total)
        left.append(add(p, mul(nrm, w / 2)))
        right.append(sub(p, mul(nrm, w / 2)))

    def cut(side, k, ang):
        # move side[k] along the stroke direction onto the cut line through pts[k]
        if ang is None:
            return side[k]
        d = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
        j = 1 if k == 0 else n - 2
        t = norm(sub(pts[k], pts[j])) if k else norm(sub(pts[1], pts[0]))
        denom = cross(t, d)
        if abs(denom) < 1e-6:
            return side[k]
        s = cross(sub(pts[k], side[k]), d) / denom
        return add(side[k], mul(t, s))

    def trim(side, k, ang):
        # drop the samples next to an end that lie past its cut line, then move the end onto the line
        if ang is None:
            return side
        d = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
        t = norm(sub(pts[1], pts[0])) if k == 0 else norm(sub(pts[-1], pts[-2]))
        sgn = 1 if k else -1  # past the end = further along t (end) / further back (start)
        ref = cross(mul(t, sgn), d)
        beyond = lambda q: cross(sub(q, pts[k]), d) * ref > 1e-9
        side = list(side)
        if k:
            while len(side) > 3 and beyond(side[-2]):
                side.pop(-2)
        else:
            while len(side) > 3 and beyond(side[1]):
                side.pop(1)
        idx = -1 if k else 0
        side[idx] = cut(side, idx if k == 0 else len(side) - 1, ang) if False else side[idx]
        return side

    left[0], right[0] = cut(left, 0, cap0), cut(right, 0, cap0)
    left[-1], right[-1] = cut(left, n - 1, cap1), cut(right, n - 1, cap1)
    left, right = trim(trim(left, 0, cap0), n - 1, cap1), trim(trim(right, 0, cap0), n - 1, cap1)
    ring = oriented(simplify(left + right[::-1], closed=True))
    return "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in ring) + " Z"


def run_on(pts, e):
    """the pen's path runs on past both ends of the stroke, so a straight-cut (butt) reveal clears the whole end"""
    a = norm(sub(pts[1], pts[0])); b = norm(sub(pts[-1], pts[-2]))
    return [sub(pts[0], mul(a, e))] + list(pts) + [add(pts[-1], mul(b, e))]


def centre_d(pts, e=15.0):
    keep = run_on(simplify(pts, 0.15), e)
    return "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in keep)


# ---------------------------------------------------------------- tapers

def thin_end(k):  # 撇 / 提 / 钩: full → k at the end, mostly in the last half
    return lambda s: 1 - (1 - k) * max(0.0, (s - 0.35) / 0.65) ** 1.6


def swell():  # 点 / 捺: starts thinner, ends full
    return lambda s: 0.62 + 0.38 * min(1.0, s / 0.75)


def nah():  # 捺: grows, then the end is cut flat
    return lambda s: 0.7 + 0.45 * s


def hook(k=0.3, at=0.82):  # 竖钩 / 折钩: full until the turn, then a short tapering flick
    return lambda s: 1 if s < at else 1 - (1 - k) * ((s - at) / (1 - at)) ** 1.2


# ---------------------------------------------------------------- Chinese construction
# Chinese: 100 × 100 box, y down. Pen: vertical 10, horizontal 8 (黑体 contrast).
ZV, ZH = 10.0, 8.0


def zw(d):
    return ZV - (ZV - ZH) * abs(d[0])


def ring_d(ring):
    ring = oriented(simplify(ring, closed=True))
    return "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in ring) + " Z"


def miter(pts, e0=0.0, e1=0.0):
    """A straight stroke (横, 竖, 横折 …): every segment offset by its own half width, corners mitred, ends square.
    e0 / e1 lengthen the first / last segment (to sit flush with the outside of a stroke it meets)."""
    pts = list(pts)
    d0 = norm(sub(pts[1], pts[0])); pts[0] = sub(pts[0], mul(d0, e0))
    d1 = norm(sub(pts[-1], pts[-2])); pts[-1] = add(pts[-1], mul(d1, e1))
    ds = [norm(sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    hs = [zw(d) / 2 for d in ds]
    sides = []
    for sg in (1, -1):
        side = [add(pts[0], mul((-ds[0][1], ds[0][0]), sg * hs[0]))]
        for k in range(1, len(pts) - 1):
            na, nb = (-ds[k - 1][1], ds[k - 1][0]), (-ds[k][1], ds[k][0])
            a = add(pts[k], mul(na, sg * hs[k - 1]))
            b = add(pts[k], mul(nb, sg * hs[k]))
            den = cross(ds[k - 1], ds[k])
            if abs(den) < 1e-6:
                side.append(a)
            else:
                t = cross(sub(b, a), ds[k]) / den
                side.append(add(a, mul(ds[k - 1], t)))
        side.append(add(pts[-1], mul((-ds[-1][1], ds[-1][0]), sg * hs[-1])))
        sides.append(side)
    return ring_d(sides[0] + sides[1][::-1])


def shape(spec):
    """A hand-drawn closed outline: ('M', p) ('L', p) ('Q', c, p)."""
    pts, cur = [], None
    for it in spec:
        if it[0] == "M":
            cur = it[1]; pts.append(cur)
        elif it[0] == "L":
            cur = it[1]; pts.append(cur)
        elif it[0] == "Q":
            pts += sample(lambda t, a=cur, c=it[1], b=it[2]: quad(a, c, b, t), 12)[1:]
            cur = it[2]
    return ring_d(pts)


def taper(spec, tp=None, cap0=None, cap1=None):
    """A curved stroke (撇, 点, 捺, 提): variable width along the centre line."""
    pts = skeleton_points(spec)
    return outline(pts, ZH, ZV, tp, cap0, cap1)


def hook(x, y_end, tip, y_top):
    """the stem's last part and its hook (竖钩 / 折钩): the outer edge turns at the bottom and runs up to the tip"""
    xl, xr = x - ZV / 2, x + ZV / 2
    b = (xr - 2.5, y_end)                      # bottom of the turn
    tx, ty = tip
    slope = (ty - y_end) / (tx - b[0])          # bottom edge, rising to the left
    yl = y_end + slope * (xl - b[0]) - ZV * 1.05  # where the hook's top edge leaves the stem
    tip_top = (tx + 1.0, ty - 2.0)
    return shape([("M", (xl, y_top)), ("L", (xr, y_top)), ("L", (xr, y_end - 4)), ("Q", (xr, y_end), b),
                  ("L", (tx, ty)), ("L", tip_top), ("L", (xl, yl)), ("L", (xl, y_top))])


def S(parts, centre):
    """a stroke: outline pieces (drawn together) and the pen's centre line in writing direction"""
    return {"outline": " ".join(parts), "centre": "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in run_on(centre, ZV))}


def C(spec):  # centre points of a curve spec
    return simplify(skeleton_points(spec), 0.15)


_h, _v = ZH / 2, ZV / 2

QIAO = [  # 巧: 工 (横 竖 提) + 丂 (横 竖折折钩)
    S([miter([(8, 30), (33, 30)])], [(8, 30), (33, 30)]),
    S([miter([(20.5, 30), (20.5, 77)])], [(20.5, 30), (20.5, 77)]),
    S([taper([("M", (4.5, 84)), ("Q", (21, 79), (38.5, 71))], thin_end(0.42), cap0=90)], C([("M", (4.5, 84)), ("Q", (21, 79), (38.5, 71))])),
    S([miter([(43, 17.5), (96, 17.5)])], [(43, 17.5), (96, 17.5)]),
    S([miter([(57.5, 17.5), (56, 44), (85.5, 44), (85.5, 80)]), hook(85.5, 92, (73.5, 83), 70)],
      [(57.5, 17.5), (56, 44), (85.5, 44), (85.5, 89), (74, 83.5)]),
]

KE = [  # 课: 讠 (点 横折提) + 果 (竖 横折 横 横 横 竖 撇 点)
    S([taper([("M", (8.5, 10)), ("Q", (14, 15), (17.5, 23))], swell())], C([("M", (8.5, 10)), ("Q", (14, 15), (17.5, 23))])),
    S([miter([(4, 40), (18.5, 40), (18.5, 78)]),
       shape([("M", (13.5, 70)), ("L", (23.5, 70)), ("L", (23.5, 74.2)), ("L", (30.4, 68.6)), ("L", (32.2, 71)), ("L", (16.5, 85)), ("Q", (13.5, 87), (13.5, 83)), ("L", (13.5, 70))])],
      [(4, 40), (18.5, 40), (18.5, 81), (31, 70)]),
    S([miter([(40, 11), (40, 52)], e0=_h, e1=_h)], [(40, 7), (40, 56)]),
    S([miter([(40, 11), (90, 11), (90, 52)], e0=_v, e1=_h)], [(36, 11), (90, 11), (90, 56)]),
    S([miter([(40, 31.5), (90, 31.5)])], [(40, 31.5), (90, 31.5)]),
    S([miter([(40, 52), (90, 52)])], [(40, 52), (90, 52)]),
    S([miter([(35, 64), (96, 64)])], [(35, 64), (96, 64)]),
    S([miter([(65, 11), (65, 98)])], [(65, 11), (65, 98)]),
    S([taper([("M", (62, 67)), ("Q", (53, 82), (35, 92))], thin_end(0.3))], C([("M", (62, 67)), ("Q", (53, 82), (35, 92))])),
    S([taper([("M", (68.5, 68)), ("Q", (78, 81), (95, 89.5))], nah(), cap1=96)], C([("M", (68.5, 68)), ("Q", (78, 81), (95, 89.5))])),
]

LI = [  # 利: 禾 (撇 横 竖 撇 点) + 刂 (竖 竖钩)
    S([taper([("M", (53, 8)), ("Q", (38, 15.5), (16, 19.5))], thin_end(0.45))], C([("M", (53, 8)), ("Q", (38, 15.5), (16, 19.5))])),
    S([miter([(8.5, 37), (58.5, 37)])], [(8.5, 37), (58.5, 37)]),
    S([miter([(33.5, 18), (33.5, 98)])], [(33.5, 18), (33.5, 98)]),
    S([taper([("M", (31.5, 42)), ("Q", (24.5, 61), (7.5, 77))], thin_end(0.3))], C([("M", (31.5, 42)), ("Q", (24.5, 61), (7.5, 77))])),
    S([taper([("M", (38, 47.5)), ("Q", (47, 53), (54, 62))], swell())], C([("M", (38, 47.5)), ("Q", (47, 53), (54, 62))])),
    S([miter([(69.5, 22), (69.5, 73)])], [(69.5, 22), (69.5, 73)]),
    S([miter([(89.5, 5), (89.5, 80)]), hook(89.5, 94, (79, 86), 72)], [(89.5, 5), (89.5, 91), (79.5, 86.5)]),
]

ZH_BUILT = [{"ch": "巧", "strokes": QIAO}, {"ch": "课", "strokes": KE}, {"ch": "利", "strokes": LI}]

EV, EH = 15.0, 12.0
LEG = 58.9

# English (cap height 100, y down). Widths are advance boxes; spacing is added between them.
WLEG = 37.0  # the wordmark's W: horizontal run of a leg (steeper than the mark's, so the letter is not too wide)
EN_GLYPHS = [
    ("C", 90, [
        ([("M", (90, 6)), ("L", (51, 6)), ("A", (51, 50), 44, -90, -270), ("L", (82, 94))], {"cap0": 180 - LEG}),
    ]),
    ("H", 80, [
        ([("M", (7.5, 0)), ("L", (7.5, 100))], {}),
        ([("M", (72.5, 0)), ("L", (72.5, 100))], {}),
        ([("M", (7.5, 50)), ("L", (72.5, 50))], {}),
    ]),
    ("A", 86, [
        ([("R", 7), ("M", (5, 100)), ("L", (43, 4)), ("L", (81, 100))], {"cap0": 0, "cap1": 0}),
        ([("M", (20, 67)), ("L", (66, 67))], {}),
    ]),
    ("L", 66, [
        ([("R", 3), ("M", (7.5, 0)), ("L", (7.5, 94)), ("L", (64, 94))], {}),
    ]),
    ("K", 78, [
        ([("M", (7.5, 0)), ("L", (7.5, 100))], {}),
        ([("M", (74, 0)), ("L", (9, 60))], {"cap0": 0}),
        ([("M", (30, 41)), ("L", (78, 100))], {"cap1": 0}),
    ]),
    ("W", 4 * WLEG + 4, [
        ([("R", 8), ("M", (2, 0)), ("L", (2 + WLEG, 100)), ("L", (2 + 2 * WLEG, 22)), ("L", (2 + 3 * WLEG, 100)), ("L", (2 + 4 * WLEG, 0))], {"cap0": 0, "cap1": 0}),
    ]),
    ("I", 15, [
        ([("M", (7.5, 0)), ("L", (7.5, 100))], {}),
    ]),
    ("S", 74, [
        ([("M", (68, 17)), ("C", (58, 3), (12, 2), (11, 27)), ("C", (10, 49), (66, 46), (67, 72)), ("C", (68, 99), (20, 101), (6, 83))], {"cap0": 90 + 35, "cap1": 90 + 35}),
    ]),
    ("E", 68, [
        ([("R", 3), ("M", (66, 6)), ("L", (7.5, 6)), ("L", (7.5, 94)), ("L", (66, 94))], {}),
        ([("M", (7.5, 50)), ("L", (59, 50))], {}),
    ]),
]


def extend(spec, e0=0.0, e1=0.0):
    """Lengthens a stroke whose first / last piece is straight, so it reaches the far edge of the stroke it meets
    (no notch where two strokes join at a corner)."""
    spec = list(spec)
    pts = [(i, it) for i, it in enumerate(spec) if it[0] in ("M", "L")]
    if e0 and len(pts) > 1 and pts[1][1][0] == "L" and pts[1][0] == pts[0][0] + 1:
        (i, m), (_, l) = pts[0], pts[1]
        d = norm(sub(l[1], m[1]))
        spec[i] = ("M", sub(m[1], mul(d, e0)))
    if e1 and spec[-1][0] == "L":
        prev = next(it for it in reversed(spec[:-1]) if it[0] in ("M", "L", "Q", "C"))
        a = prev[-1]
        d = norm(sub(spec[-1][1], a))
        spec[-1] = ("L", add(spec[-1][1], mul(d, e1)))
    return spec


def build(glyphs, wv, wh, with_width=False):
    out = []
    for g in glyphs:
        ch, adv, strokes = (g[0], None, g[1]) if not with_width else g
        items = []
        for spec, opts in strokes:
            spec = extend(spec, opts.get("e0", 0), opts.get("e1", 0))
            if any(it[0] in ("R", "A") for it in spec) or with_width:
                pts = skeleton_points(spec)
                d = outline(pts, wh, wv, opts.get("taper"), opts.get("cap0"), opts.get("cap1"))
                allpts = pts
            else:
                runs = runs_of(spec)
                parts, allpts = [], []
                for j, (rp, c0, c1) in enumerate(runs):
                    last = j == len(runs) - 1
                    over = wv / 2
                    rp2 = lengthen(rp, over if c0 else 0, over if c1 else 0)
                    tp = opts.get("taper") if (last and (len(runs) == 1 or opts.get("taper_last", True))) else None
                    parts.append(outline(rp2, wh, wv, tp, opts.get("cap0") if j == 0 else None, opts.get("cap1") if last else None))
                    allpts += rp if not allpts else rp[1:]
                d = " ".join(parts)
                pts = allpts
            items.append({"outline": d, "centre": centre_d(allpts)})
        out.append({"ch": ch, **({"w": round(adv, 2)} if adv else {}), "strokes": items})
    return out


def main() -> None:
    data = {
        "zh": {"advance": 106, "pen": ZV, "glyphs": ZH_BUILT},
        "en": {"gap": 22, "pen": EV, "glyphs": build(EN_GLYPHS, EV, EH, with_width=True)},
    }
    js = (
        "// Generated by scripts/brand/wordmark.py — do not edit by hand. 巧课利 / CHALKWISE, drawn as outlines (no font).\n"
        "// Per glyph, per stroke in writing order: `outline` (filled) and `centre` (the pen's path, for the write-on).\n"
        f"window.WORDMARK = {json.dumps(data, ensure_ascii=False)};\n"
        + LAY
    )
    OUT.write_text(js, encoding="utf-8")
    print(f"wrote {OUT}")


LAY = r"""
/** Lays a set out in <g>: per stroke a filled outline (masked by its centre line when `write` is set).
 *  Returns the strokes ({ fill, pen, len }) in writing order and the width. */
window.layWord = function layWord(g, set, { x = 0, y = 0, scale = 1, write = false, uid = 'w' } = {}) {
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent.appendChild(e); return e; };
  const strokes = [];
  let cx = x, n = 0;
  const defs = write ? mk('defs', {}, g) : null;
  for (const glyph of set.glyphs) {
    const gg = mk('g', { transform: `translate(${cx} ${y}) scale(${scale})`, 'aria-hidden': 'true' }, g);
    for (const s of glyph.strokes) {
      const fill = mk('path', { d: s.outline, fill: 'currentColor' }, gg);
      let pen = null, len = 0;
      if (write) {
        const id = `${uid}-${n++}`;
        const m = mk('mask', { id, maskUnits: 'userSpaceOnUse', x: -40, y: -40, width: 400, height: 200 }, defs);
        pen = mk('path', { d: s.centre, fill: 'none', stroke: '#fff', 'stroke-width': set.pen * 2.6, 'stroke-linecap': 'butt', 'stroke-linejoin': 'round' }, m);
        fill.setAttribute('mask', `url(#${id})`);
        len = pen.getTotalLength();
        pen.style.strokeDasharray = `${len} ${len}`;
        pen.style.strokeDashoffset = String(len);
      }
      strokes.push({ fill, pen, len });
    }
    cx += ((glyph.w ?? set.advance) + (set.gap ?? 0)) * scale;
  }
  return { strokes, width: cx - x - (set.gap ?? 0) * scale };
};
"""

if __name__ == "__main__":
    main()
