// Hand-drawn strokes (v0.6, docs/V05-ARCH.md §4.2 "rough 手绘、双遍、线宽抖动", "箭头一笔画完"; OPS §4.4–4.5,
// RENDER §10): every drawn line, frame, axis, arrow and annotation of the board is a list of `Stroke`s
// that can be revealed by arc length, so the pen tip can ride on its front.
//
//   strokes(seed, compose, pen)   rough.js generator only (never its renderers or hachure fills); a fresh
//                                 option object per pass (the library keeps its random state on it):
//                                 seed = nonZero(seed + pass), disableMultiStroke, preserveVertices
//   flattening                    move / lineTo / bcurveTo → polylines; a cubic is cut into
//                                 n = clamp(ceil(sqrt(0.75 M / ε)), 1, 64) even steps (Wang's formula,
//                                 ε = 1/12 px), coordinates on a 0.1 px grid
//   one stroke                    a polyline that starts < 0.05 px from where the previous one ended is
//                                 joined to it (the four sides of a rectangle are one stroke)
//   width band                    every ~80 px of arc one width step, ±8 % (LCG 1664525 / 1013904223,
//                                 seed nonZero(nonZero(seed) + pass × 7919)), at most 6 steps
//   second pass                   width × 0.85, opacity × 0.65, drawn after the whole first pass
//   arrow                         shaft → wing 1 → back to the tip → wing 2, one stroke; wing length
//                                 clamp(shaft × 0.25, 8, 16), 30°
//   data curves                   `exactStroke`: the points as they are, one pass, one width (function
//                                 graphs, molecules: kernel data never wobbles)
//
// Pure and deterministic: same arguments → same strokes, on every frame and every machine (the rough.js
// version is pinned in package.json). Results are memoised.
import rough from 'roughjs';
import type { Drawable, OpSet, Options } from 'roughjs/bin/core';
import { clamp, f2, hashSeed } from '../util';

export type Pt = readonly [number, number];

/** One stroke of the pen, revealed from its first point to its last. */
export interface Stroke {
  /** flat [x0, y0, x1, y1, …], 0.1 px grid, no point equal to the one before it */
  xy: number[];
  /** arc length at every point; arc[0] = 0 */
  arc: number[];
  total: number;
  /** stroke widths along the arc, 1–6 bands of equal point count */
  widths: number[];
  /** base width of this pass */
  width: number;
  opacity: number;
  /** 0 = first pass, 1 = the lighter second pass */
  pass: 0 | 1;
}

export interface SketchPen {
  /** base width, default 2 */
  width?: number;
  /** default 1 */
  opacity?: number;
  /** only one pass */
  single?: boolean;
  /** default 1 */
  roughness?: number;
  /** default 1 */
  bowing?: number;
}

/** Roughness by what is drawn (OPS §4.4): structure steady, annotation loose. */
export const ROUGH = { curve: 0.4, axis: 0.6, grid: 0.6, arc: 0.8, plain: 1, ring: 1.3, rule: 1.6 } as const;
export const BOWING = { ring: 1.5, rule: 2 } as const;

export const SKETCH = {
  /** Bézier flattening tolerance, px */
  tol: 1 / 12,
  maxSteps: 64,
  /** two polylines closer than this at the joint are one stroke */
  join: 0.05,
  /** arc length per width band, px */
  band: 80,
  maxBands: 6,
  /** ±8 % */
  jitter: 0.16,
  pass2Width: 0.85,
  pass2Opacity: 0.65,
  /** rectangles / ellipses with min(w, h) ≤ this are drawn at most `smallRough` rough */
  small: 40,
  smallRough: 0.6,
  passPrime: 7919,
  wingMin: 8,
  wingMax: 16,
  wingShare: 0.25,
  wingAngle: Math.PI / 6,
} as const;

/** Unsigned 32-bit, never 0 (rough.js falls back to Math.random on seed 0). */
export const nonZero = (v: number): number => v >>> 0 || 1;
const q10 = (v: number): number => Math.round(v * 10) / 10;
const q4 = (v: number): number => Math.round(v * 4) / 4;

/** The width jitter generator (Numerical Recipes LCG, `imul` so every engine agrees). */
export function lcg(seed: number): () => number {
  let s = nonZero(seed);
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

/** Number of even steps a cubic needs so no step strays more than `SKETCH.tol` from the curve (Wang). */
export function wangSteps(x0: number, y0: number, x1: number, y1: number, x2: number, y2: number, x3: number, y3: number): number {
  const m = Math.max(Math.hypot(x0 - 2 * x1 + x2, y0 - 2 * y1 + y2), Math.hypot(x1 - 2 * x2 + x3, y1 - 2 * y2 + y3));
  return clamp(Math.ceil(Math.sqrt((0.75 * m) / SKETCH.tol)), 1, SKETCH.maxSteps);
}

/** Polylines of the stroke sets of a drawable (and the first fill polygon), flattened. */
export function flatten(sets: readonly OpSet[]): { lines: number[][]; fill: number[] | null } {
  const lines: number[][] = [];
  let fill: number[] | null = null;
  for (const set of sets) {
    if (set.type === 'fillSketch') continue;
    const out: number[][] = [];
    let cur: number[] = [];
    let [px, py] = [0, 0];
    const end = (): void => {
      if (cur.length >= 4) out.push(cur);
      cur = [];
    };
    for (const op of set.ops) {
      const d = op.data;
      if (op.op === 'move') {
        end();
        [px, py] = [d[0]!, d[1]!];
        cur = [q10(px), q10(py)];
        continue;
      }
      if (!cur.length) cur = [q10(px), q10(py)];
      if (op.op === 'lineTo') {
        [px, py] = [d[0]!, d[1]!];
        cur.push(q10(px), q10(py));
      } else {
        const [x1, y1, x2, y2, x3, y3] = d as [number, number, number, number, number, number];
        const n = wangSteps(px, py, x1, y1, x2, y2, x3, y3);
        for (let k = 1; k <= n; k++) {
          const t = k / n;
          const u = 1 - t;
          const [a, b, c, e] = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t];
          cur.push(q10(a * px + b * x1 + c * x2 + e * x3), q10(a * py + b * y1 + c * y2 + e * y3));
        }
        [px, py] = [x3, y3];
      }
    }
    end();
    if (set.type === 'path') lines.push(...out);
    else if (!fill && out[0]) fill = out[0];
  }
  return { lines, fill };
}

/** Joins every polyline that starts where the previous one ended (|dx|, |dy| < 0.05) onto it. */
export function joinLines(lines: readonly number[][]): number[][] {
  const out: number[][] = [];
  for (const ln of lines) {
    const prev = out[out.length - 1];
    if (prev && Math.abs(prev[prev.length - 2]! - ln[0]!) < SKETCH.join && Math.abs(prev[prev.length - 1]! - ln[1]!) < SKETCH.join) prev.push(...ln.slice(2));
    else out.push([...ln]);
  }
  return out;
}

/** A polyline without repeated points, its arc lengths and its width bands. */
export function makeStroke(line: readonly number[], width: number, opacity: number, pass: 0 | 1, rand: (() => number) | null): Stroke | null {
  const xy: number[] = [];
  for (let i = 0; i + 1 < line.length; i += 2) {
    const [x, y] = [line[i]!, line[i + 1]!];
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    if (xy.length && xy[xy.length - 2] === x && xy[xy.length - 1] === y) continue;
    xy.push(x, y);
  }
  if (xy.length < 4) return null;
  const arc = [0];
  for (let i = 2; i < xy.length; i += 2) arc.push(arc[arc.length - 1]! + Math.hypot(xy[i]! - xy[i - 2]!, xy[i + 1]! - xy[i - 1]!));
  const total = arc[arc.length - 1]!;
  const n = rand ? clamp(Math.round(total / SKETCH.band), 1, SKETCH.maxBands) : 1;
  const widths = Array.from({ length: n }, () => (rand ? q4(width * (1 + (rand() - 0.5) * SKETCH.jitter)) : width));
  return { xy, arc, total, widths, width, opacity, pass };
}

type Compose = (g: ReturnType<typeof rough.generator>, o: Options) => Drawable | Drawable[];

const gen = rough.generator();
const memo = new Map<string, Stroke[]>();
const MEMO_MAX = 6000;

function remember(key: string, make: () => Stroke[]): Stroke[] {
  let hit = memo.get(key);
  if (!hit) {
    if (memo.size >= MEMO_MAX) memo.clear();
    memo.set(key, (hit = make()));
  }
  return hit;
}

/**
 * The strokes `compose` draws, in one or two passes (OPS §4.4 `makeTrails`): first pass in full, then
 * the second (thinner, lighter, another seed). `post` reworks each pass's joined polylines (the arrow).
 */
export function strokes(seed: number, compose: Compose, pen: SketchPen = {}, post?: (lines: number[][]) => number[][]): Stroke[] {
  const width = pen.width ?? 2;
  const opacity = pen.opacity ?? 1;
  const out: Stroke[] = [];
  for (let u = 0; u < (pen.single ? 1 : 2); u++) {
    const o: Options = {
      seed: nonZero(seed + u),
      roughness: pen.roughness ?? 1,
      bowing: pen.bowing ?? 1,
      strokeWidth: u ? width * SKETCH.pass2Width : width,
      disableMultiStroke: true,
      preserveVertices: true,
    };
    const rand = lcg(nonZero(nonZero(seed) + u * SKETCH.passPrime));
    const drawn = compose(gen, o);
    let lines = joinLines((Array.isArray(drawn) ? drawn : [drawn]).flatMap((d) => flatten(d.sets).lines));
    if (post) lines = joinLines(post(lines));
    const w = u ? q4(width * SKETCH.pass2Width) : width;
    const a = u ? opacity * SKETCH.pass2Opacity : opacity;
    for (const ln of lines) {
      const s = makeStroke(ln, w, a, u as 0 | 1, rand);
      if (s) out.push(s);
    }
  }
  return out;
}

const seedOf = (seed: string | number): number => (typeof seed === 'number' ? nonZero(seed) : hashSeed(seed));
const keyOf = (kind: string, args: unknown, seed: string | number, pen: SketchPen): string => `${kind}|${seed}|${JSON.stringify(args)}|${pen.width ?? 2},${pen.opacity ?? 1},${pen.single ? 1 : 0},${pen.roughness ?? 1},${pen.bowing ?? 1}`;
const asPts = (pts: readonly Pt[]): [number, number][] => pts.map(([x, y]) => [x, y]);
const smallPen = (w: number, h: number, pen: SketchPen): SketchPen => (Math.min(Math.abs(w), Math.abs(h)) <= SKETCH.small ? { ...pen, roughness: Math.min(pen.roughness ?? 1, SKETCH.smallRough) } : pen);

/** An open polyline (a line when two points). */
export function sketchLine(pts: readonly Pt[], seed: string | number, pen: SketchPen = {}): Stroke[] {
  if (pts.length < 2) return [];
  return remember(keyOf('line', pts, seed, pen), () =>
    strokes(seedOf(seed), (g, o) => (pts.length === 2 ? g.line(pts[0]![0], pts[0]![1], pts[1]![0], pts[1]![1], o) : g.linearPath(asPts(pts), o)), pen),
  );
}

/** A closed polygon. */
export function sketchPolygon(pts: readonly Pt[], seed: string | number, pen: SketchPen = {}): Stroke[] {
  if (pts.length < 2) return [];
  return remember(keyOf('poly', pts, seed, pen), () => strokes(seedOf(seed), (g, o) => g.polygon(asPts(pts), o), pen));
}

/** A rectangle (small ones less rough). */
export function sketchRect(x: number, y: number, w: number, h: number, seed: string | number, pen: SketchPen = {}): Stroke[] {
  const p = smallPen(w, h, pen);
  return remember(keyOf('rect', [x, y, w, h], seed, p), () => strokes(seedOf(seed), (g, o) => g.rectangle(x, y, w, h, o), p));
}

/** An ellipse centred on (cx, cy), `w × h` (small ones less rough); starts near the top, overshoots a little. */
export function sketchEllipse(cx: number, cy: number, w: number, h: number, seed: string | number, pen: SketchPen = {}): Stroke[] {
  const p = smallPen(w, h, pen);
  return remember(keyOf('ell', [cx, cy, w, h], seed, p), () => strokes(seedOf(seed), (g, o) => g.ellipse(cx, cy, w, h, o), p));
}

/** An open elliptic arc from angle `a0` to `a1` (radians, clockwise on screen); roughness 0.8 by default. */
export function sketchArc(cx: number, cy: number, w: number, h: number, a0: number, a1: number, seed: string | number, pen: SketchPen = {}): Stroke[] {
  const p = { roughness: ROUGH.arc, ...pen };
  return remember(keyOf('arc', [cx, cy, w, h, a0, a1], seed, p), () => strokes(seedOf(seed), (g, o) => g.arc(cx, cy, w, h, a0, a1, false, o), p));
}

/**
 * An arrow along `pts` (a shaft polyline, the tip last) in ONE stroke: shaft → wing 1 → back along it to
 * the tip → wing 2 (OPS §4.5). Wings `clamp(shaft × 0.25, 8, 16)` long, 30° off the last leg.
 */
export function sketchArrow(pts: readonly Pt[], seed: string | number, pen: SketchPen = {}, wing?: number): Stroke[] {
  if (pts.length < 2) return [];
  return remember(keyOf('arrow', [pts, wing ?? null], seed, pen), () => {
    const tip = pts[pts.length - 1]!;
    const prev = pts[pts.length - 2]!;
    let shaft = 0;
    for (let i = 1; i < pts.length; i++) shaft += Math.hypot(pts[i]![0] - pts[i - 1]![0], pts[i]![1] - pts[i - 1]![1]);
    const len = wing ?? clamp(shaft * SKETCH.wingShare, SKETCH.wingMin, SKETCH.wingMax);
    const th = Math.atan2(tip[1] - prev[1], tip[0] - prev[0]);
    const w1: Pt = [tip[0] - len * Math.cos(th - SKETCH.wingAngle), tip[1] - len * Math.sin(th - SKETCH.wingAngle)];
    const w2: Pt = [tip[0] - len * Math.cos(th + SKETCH.wingAngle), tip[1] - len * Math.sin(th + SKETCH.wingAngle)];
    const [tx, ty] = [q10(tip[0]), q10(tip[1])];
    return strokes(
      seedOf(seed),
      (g, o) => [pts.length === 2 ? g.line(prev[0], prev[1], tip[0], tip[1], o) : g.linearPath(asPts(pts), o), g.line(tip[0], tip[1], w1[0], w1[1], o), g.line(tip[0], tip[1], w2[0], w2[1], o)],
      pen,
      (lines) => {
        if (lines.length < 2) return lines;
        const second = lines[lines.length - 1]!;
        const body = lines.slice(0, -1).flat();
        // the last time the pen was on the tip: walk back there along wing 1
        let at = -1;
        for (let i = body.length - 2; i >= 0; i -= 2)
          if (body[i] === tx && body[i + 1] === ty) {
            at = i;
            break;
          }
        if (at < 0) return lines;
        for (let i = body.length - 4; i >= at; i -= 2) body.push(body[i]!, body[i + 1]!);
        return [body, second];
      },
    );
  });
}

/** A kernel data curve: the points as they are, one pass, one width, no wobble. Not memoised (cheap). */
export function exactStroke(pts: readonly Pt[], width = 2, opacity = 1): Stroke[] {
  const s = makeStroke(pts.flatMap(([x, y]) => [x, y]), width, opacity, 0, null);
  return s ? [s] : [];
}

/** Total arc length of a list of strokes (both passes). */
export const strokesLength = (ss: readonly Stroke[]): number => ss.reduce((a, s) => a + s.total, 0);

/** Point and heading at arc length `d` of one stroke. */
export function strokePoint(s: Stroke, d: number): { x: number; y: number; angle: number } {
  const n = s.arc.length;
  if (n === 1 || d <= 0) return { x: s.xy[0]!, y: s.xy[1]!, angle: n > 1 ? Math.atan2(s.xy[3]! - s.xy[1]!, s.xy[2]! - s.xy[0]!) : 0 };
  if (d >= s.total) return { x: s.xy[2 * n - 2]!, y: s.xy[2 * n - 1]!, angle: Math.atan2(s.xy[2 * n - 1]! - s.xy[2 * n - 3]!, s.xy[2 * n - 2]! - s.xy[2 * n - 4]!) };
  let [lo, hi] = [0, n - 1];
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (s.arc[mid]! <= d) lo = mid;
    else hi = mid;
  }
  const f = (d - s.arc[lo]!) / Math.max(1e-9, s.arc[hi]! - s.arc[lo]!);
  const [x0, y0, x1, y1] = [s.xy[2 * lo]!, s.xy[2 * lo + 1]!, s.xy[2 * hi]!, s.xy[2 * hi + 1]!];
  return { x: x0 + (x1 - x0) * f, y: y0 + (y1 - y0) * f, angle: Math.atan2(y1 - y0, x1 - x0) };
}

/** Where the pen is when `p` of the strokes are drawn (both passes, in order); null for p ≤ 0. */
export function sketchTip(ss: readonly Stroke[], p: number): { x: number; y: number; angle: number } | null {
  if (p <= 0 || !ss.length) return null;
  let left = Math.min(1, p) * strokesLength(ss);
  for (const s of ss) {
    if (left <= s.total) return strokePoint(s, left);
    left -= s.total;
  }
  const last = ss[ss.length - 1]!;
  return strokePoint(last, last.total);
}

const pathOf = (xy: readonly number[], from: number, to: number, end?: { x: number; y: number }): string => {
  let d = '';
  for (let i = from; i <= to; i++) d += `${i === from ? 'M' : 'L'}${f2(xy[2 * i]!)} ${f2(xy[2 * i + 1]!)}`;
  if (end) d += `L${f2(end.x)} ${f2(end.y)}`;
  return d;
};

export interface SketchSvgOpts {
  /** extra attributes on every path */
  extra?: string;
  /** stroke width scale (a figure drawn smaller) */
  scale?: number;
}

/**
 * Markup of strokes drawn up to `p` (0 nothing, 1 all): the strokes one after another, both passes, each
 * cut at the exact point the pen has reached (no dash pattern), every width band its own path. The path
 * being drawn carries `data-tip="x y angle"`: where the pen is (the board's pen tip reads it).
 */
export function sketchSvg(ss: readonly Stroke[], p: number, color: string, o: SketchSvgOpts = {}): string {
  if (p <= 0 || !ss.length) return '';
  const extra = o.extra ?? '';
  const k = o.scale ?? 1;
  let left = p >= 1 ? Infinity : p * strokesLength(ss);
  let out = '';
  for (const s of ss) {
    if (left <= 0) break;
    const reach = Math.min(left, s.total);
    left -= s.total;
    const n = s.arc.length;
    const bands = s.widths.length;
    for (let b = 0; b < bands; b++) {
      const i0 = Math.floor((b * (n - 1)) / bands);
      const i1 = Math.floor(((b + 1) * (n - 1)) / bands);
      if (i1 <= i0) continue;
      if (s.arc[i0]! >= reach) break;
      const attrs = ` fill="none" stroke="${color}" stroke-width="${f2(s.widths[b]! * k)}"${s.opacity < 1 ? ` stroke-opacity="${f2(s.opacity)}"` : ''} stroke-linecap="round" stroke-linejoin="round"${extra}`;
      if (s.arc[i1]! <= reach) {
        out += `<path d="${pathOf(s.xy, i0, i1)}"${attrs}/>`;
        continue;
      }
      // the band the pen is in: up to the last point passed, then to the exact pen point
      let j = i0;
      while (j + 1 <= i1 && s.arc[j + 1]! <= reach) j++;
      const pt = strokePoint(s, reach);
      out += `<path d="${pathOf(s.xy, i0, j, pt)}"${attrs} data-tip="${f2(pt.x)} ${f2(pt.y)} ${f2(pt.angle)}"/>`;
      break;
    }
  }
  return out;
}

/** Plain path data of the first pass (for flashes and halos drawn along a sketched line). */
export function sketchD(ss: readonly Stroke[]): string {
  return ss.filter((s) => s.pass === 0).map((s) => pathOf(s.xy, 0, s.arc.length - 1)).join('');
}

/** The pen tip a renderer's markup carries (the last `data-tip`), in its own coordinates; null when none. */
export function readTip(svg: string): { x: number; y: number; angle: number } | null {
  const i = svg.lastIndexOf('data-tip="');
  if (i < 0) return null;
  const [x, y, a] = svg.slice(i + 10, svg.indexOf('"', i + 10)).split(' ').map(Number);
  return Number.isFinite(x) && Number.isFinite(y) ? { x: x!, y: y!, angle: Number.isFinite(a) ? a! : 0 } : null;
}

/** Mark for the pen tip on something that is not a stroke (a cell being written): an empty group. */
export const tipMark = (x: number, y: number, angle = 0): string => `<g data-tip="${f2(x)} ${f2(y)} ${f2(angle)}"/>`;
