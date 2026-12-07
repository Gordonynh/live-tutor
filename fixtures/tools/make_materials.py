"""Render the golden "photo of a printed exam question" images and their anchor indexes.

    scripts/py-ingest python fixtures/tools/make_materials.py

Writes fixtures/golden/d1.png, d2.png (deterministic) and d1.index.json, d2.index.json. The index
is built from a real RapidOCR run (single-character boxes); the figure region is known from the
drawing, so OCR hits inside it (vertex labels) are attributed to the figure and dropped.
This is fixture tooling only; the real ingest lives in services/ingest (WP4).
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from contracts import AnchorIndex

GOLDEN = Path(__file__).resolve().parents[1] / "golden"
SONGTI = "/System/Library/Fonts/Supplemental/Songti.ttc"  # index 6 = Songti SC Regular
TIMES_I = "/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf"
W, H = 1600, 900
PAPER = (246, 244, 238)
INK = (28, 28, 30)
ANGLE = 0.6  # degrees, counter-clockwise

MATERIALS = {
    "d1": {
        "lines": [
            "如图，在四棱锥P-ABCD中，底面ABCD是边长为2的正方形，",
            "PA⊥底面ABCD，PA=2。",
            "(1)求证：BD⊥平面PAC；",
            "(2)求二面角B-PC-D的大小。",
        ],
        "fig": "pyramid",
    },
    "d2": {
        "lines": [
            "在直三棱柱ABC-A1B1C1中，AB⊥AC，AB=AC=AA1=2，",
            "M为BC的中点。",
            "(1)求证：AM⊥平面BCC1B1；",
            "(2)求直线A1M与平面ABC所成角的正弦值。",
        ],
        "fig": "prism",
    },
}


def project(p, yaw, pitch):
    """contracts.lesson camera convention -> (screen_x, screen_y_up)."""
    psi, th = math.radians(yaw), math.radians(pitch)
    x, y, z = p
    xr = x * math.cos(psi) - y * math.sin(psi)
    yr = x * math.sin(psi) + y * math.cos(psi)
    return xr, yr * math.sin(th) + z * math.cos(th)


# Same points, faces and cameras as fixtures/golden/p0x.kernel.json (see build_golden.py).
FIGS = {
    "pyramid": dict(
        pts={"A": (0, 0, 0), "B": (2, 0, 0), "C": (2, 2, 0), "D": (0, 2, 0), "P": (0, 0, 2)},
        faces=["ADCB", "PAB", "PBC", "PCD", "PDA"],
        aux=[],
        cam=(-12, 18),
        label={"A": (-36, -6), "B": (6, 2), "C": (12, -22), "D": (-6, -50), "P": (-12, -52)},
    ),
    "prism": dict(
        pts={
            "A": (0, 0, 0), "B": (2, 0, 0), "C": (0, 2, 0),
            "A1": (0, 0, 2), "B1": (2, 0, 2), "C1": (0, 2, 2), "M": (1, 1, 0),
        },
        faces=["ACB", "A1B1C1", "ABB1A1", "BCC1B1", "CAA1C1"],
        aux=["AM", "A1M"],
        cam=(-62, 20),
        label={"A": (-38, -22), "B": (-10, 8), "C": (12, -22), "A1": (-50, -40), "B1": (-14, 6),
               "C1": (12, -34), "M": (12, 2)},
    ),
}


def edges_by_visibility(spec) -> tuple[list[str], list[str]]:
    """Convex solid: an edge is solid when at least one of its faces looks at the viewer."""
    pts, (yaw, pitch) = spec["pts"], spec["cam"]
    psi, th = math.radians(yaw), math.radians(pitch)
    front: dict[frozenset, bool] = {}
    for face in spec["faces"]:
        f = split_pts(face)
        a, b, c = (np.array(pts[n], float) for n in f[:3])
        n = np.cross(b - a, c - b)
        yr = n[0] * math.sin(psi) + n[1] * math.cos(psi)
        facing = -yr * math.cos(th) + n[2] * math.sin(th) > 0
        for u, v in zip(f, f[1:] + f[:1]):
            key = frozenset((u, v))
            front[key] = front.get(key, False) or facing
    solid = ["".join(sorted(k)) for k, v in front.items() if v]
    dashed = ["".join(sorted(k)) for k, v in front.items() if not v] + spec["aux"]
    return solid, dashed


def split_pts(name: str) -> list[str]:
    out, i = [], 0
    while i < len(name):
        j = i + 1
        while j < len(name) and name[j].isdigit():
            j += 1
        out.append(name[i:j])
        i = j
    return out


def draw_figure(d: ImageDraw.ImageDraw, kind: str, box: tuple[int, int, int, int]) -> None:
    spec = FIGS[kind]
    scr = {k: project(v, *spec["cam"]) for k, v in spec["pts"].items()}
    xs, ys = [p[0] for p in scr.values()], [p[1] for p in scr.values()]
    pad = 62
    s = min((box[2] - box[0] - 2 * pad) / (max(xs) - min(xs)), (box[3] - box[1] - 2 * pad) / (max(ys) - min(ys)))
    ox = (box[0] + box[2]) / 2 - s * (max(xs) + min(xs)) / 2
    oy = (box[1] + box[3]) / 2 + s * (max(ys) + min(ys)) / 2
    px = {k: (ox + s * x, oy - s * y) for k, (x, y) in scr.items()}

    def dash(a, b, on=14, off=10):
        n = math.dist(a, b)
        t = 0.0
        while t < n:
            u, v = t / n, min(t + on, n) / n
            d.line([(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u),
                    (a[0] + (b[0] - a[0]) * v, a[1] + (b[1] - a[1]) * v)], fill=INK, width=3)
            t += on + off

    solid, dashed = edges_by_visibility(spec)
    for seg in solid:
        a, b = split_pts(seg)
        d.line([px[a], px[b]], fill=INK, width=3)
    for seg in dashed:
        a, b = split_pts(seg)
        dash(px[a], px[b])
    big = ImageFont.truetype(TIMES_I, 40)
    small = ImageFont.truetype(TIMES_I, 26)
    for name, (dx, dy) in spec["label"].items():
        x, y = px[name][0] + dx, px[name][1] + dy
        d.text((x, y), name[0], font=big, fill=INK)
        if len(name) > 1:
            d.text((x + big.getlength(name[0]) + 1, y + 20), name[1:], font=small, fill=INK)


def rot(pt, angle=ANGLE):
    """Where PIL's rotate(angle) about the image centre moves a pixel."""
    a = math.radians(angle)
    x, y = pt[0] - W / 2, pt[1] - H / 2
    return W / 2 + x * math.cos(a) + y * math.sin(a), H / 2 - x * math.sin(a) + y * math.cos(a)


def render(mid: str) -> tuple[Image.Image, list[float]]:
    spec = MATERIALS[mid]
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(SONGTI, 46, index=6)
    x0, y0, lead = 96, 120, 84
    for i, line in enumerate(spec["lines"]):
        d.text((x0, y0 + i * lead), line, font=font, fill=INK)
    fig_box = (980, 400, 1480, 840)
    draw_figure(d, spec["fig"], fig_box)
    img = img.rotate(ANGLE, resample=Image.Resampling.BICUBIC, fillcolor=PAPER)
    img = img.filter(ImageFilter.GaussianBlur(0.6))

    # uneven lighting + sensor noise, seeded so the PNG is reproducible
    rng = np.random.default_rng(20261207 + int(mid[1:]))
    arr = np.asarray(img).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    light = 1.0 - 0.10 * ((xx / W - 0.35) ** 2 + (yy / H - 0.3) ** 2)
    arr = arr * light[..., None] + rng.normal(0, 2.5, (H, W, 1))  # luminance noise
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    corners = [(fig_box[0], fig_box[1]), (fig_box[2], fig_box[1]), (fig_box[2], fig_box[3]), (fig_box[0], fig_box[3])]
    quad = [v for c in corners for v in rot(c)]
    return img, quad


def norm_quad(box) -> list[float]:
    out = []
    for x, y in box:
        out += [round(min(max(float(x) / W, 0.0), 1.0), 5), round(min(max(float(y) / H, 0.0), 1.0), 5)]
    return out


def union_quad(quads: list[list[float]]) -> list[float]:
    xs = [v for q in quads for v in q[0::2]]
    ys = [v for q in quads for v in q[1::2]]
    return [min(xs), min(ys), max(xs), min(ys), max(xs), max(ys), min(xs), max(ys)]


def inside(q: list[float], region: list[float]) -> bool:
    cx, cy = sum(q[0::2]) / 4, sum(q[1::2]) / 4
    return min(region[0::2]) <= cx <= max(region[0::2]) and min(region[1::2]) <= cy <= max(region[1::2])


def build_index(mid: str, png: Path, fig_quad_px: list[float], engine) -> dict:
    res = engine(str(png), return_word_box=True, return_single_char_box=True)
    fig_quad = norm_quad(list(zip(fig_quad_px[0::2], fig_quad_px[1::2])))
    rows = []
    for box, txt, score, words in zip(res.boxes, res.txts, res.scores, res.word_results):
        quad = norm_quad(box)
        if inside(quad, fig_quad):
            continue
        chars = [{"c": c, "q": norm_quad(b), "conf": round(float(s), 4)} for c, s, b in words if c.strip()]
        rows.append({"text": "".join(ch["c"] for ch in chars), "conf": round(float(score), 4), "quad": quad,
                     "chars": chars, "raw": txt})
    rows.sort(key=lambda r: r["quad"][1])
    lines = []
    for i, r in enumerate(rows, 1):
        lines.append({"id": f"q1.L{i}", "text": r["text"], "conf": r["conf"], "quad": r["quad"], "chars": r["chars"]})
    index = {
        "material": mid,
        "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
        "pages": [{"n": 0, "w": W, "h": H, "img": png.name}],
        "blocks": [
            {"id": "q1", "page": 0, "kind": "question", "quad": union_quad([ln["quad"] for ln in lines] + [fig_quad]),
             "lines": lines},
            {"id": "q1.fig1", "page": 0, "kind": "figure", "quad": fig_quad, "lines": []},
        ],
    }
    AnchorIndex.model_validate(index)
    return index


def dump_index(index: dict) -> str:
    """Readable JSON: one character per line of the file."""
    def j(o):
        return json.dumps(o, ensure_ascii=False, separators=(", ", ": "))
    out = ["{", f'  "material": {j(index["material"])},', f'  "sha256": {j(index["sha256"])},',
           f'  "pages": {j(index["pages"])},', '  "blocks": [']
    for bi, b in enumerate(index["blocks"]):
        out.append(f'    {{"id": {j(b["id"])}, "page": {b["page"]}, "kind": {j(b["kind"])}, "quad": {j(b["quad"])},')
        out.append('     "lines": [' + ("" if b["lines"] else "]}" + ("," if bi < len(index["blocks"]) - 1 else "")))
        for li, ln in enumerate(b["lines"]):
            out.append(f'      {{"id": {j(ln["id"])}, "text": {j(ln["text"])}, "conf": {ln["conf"]}, "quad": {j(ln["quad"])},')
            out.append('       "chars": [')
            out += [f"        {j(ch)}{',' if ci < len(ln['chars']) - 1 else ''}" for ci, ch in enumerate(ln["chars"])]
            out.append("       ]}" + ("," if li < len(b["lines"]) - 1 else ""))
        if b["lines"]:
            out.append("     ]}" + ("," if bi < len(index["blocks"]) - 1 else ""))
    out += ["  ]", "}"]
    return "\n".join(out) + "\n"


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def main() -> int:
    from rapidocr import RapidOCR

    engine = RapidOCR()
    ok = True
    for mid, spec in MATERIALS.items():
        png = GOLDEN / f"{mid}.png"
        img, fig_quad = render(mid)
        img.save(png, optimize=True)
        index = build_index(mid, png, fig_quad, engine)
        got = [ln["text"] for ln in index["blocks"][0]["lines"]]
        for want, have in zip(spec["lines"], got):
            # OCR may return half-width punctuation; quote matching normalises width (§4.1 rule 4)
            same = nfkc(want) == nfkc(have)
            ok &= same
            print(f"{mid} {'ok  ' if same else 'DIFF'} {have!r}" + ("" if same else f"   expected {want!r}"))
        ok &= len(got) == len(spec["lines"])
        (GOLDEN / f"{mid}.index.json").write_text(dump_index(index), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
