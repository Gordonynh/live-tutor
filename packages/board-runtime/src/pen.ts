// The pen tip (v0.6, docs/V05-ARCH.md §4.2 "笔尖"; RENDER §14): a small pen that rides on whatever is being
// written. It is a pure function of the clock — no state, no integration over frames — so seeking, pausing,
// replaying and interrupting need nothing special: same time, same pen.
//
//   one pen      the bake queues every op that takes the pen (§5.2): at any time at most one is writing
//                (should two overlap, the one that started last holds the pen)
//   flight       the first clamp(distance / 1.8, 60, 120) ms of an op (never more than 40 % of it) the pen
//                flies from where the previous op ended to the point being written: straight, lifted on a
//                parabola 6 × (size / 22) × 4f(1 − f) px, at opacity 0.65
//   writing      the rest of the op: on the op's path at arc = total × ease(progress), or through the
//                path's own progress → arc table (a written line: the sweep's units)
//   idle         after an op the pen rests on its end for 120 ms, then it is hidden
//
// Board coordinates; the board draws the pen 24 px on screen whatever the zoom, and not at all under
// reduced motion.
import { clamp, clamp01 } from './util';

export const PEN = {
  /** flight speed, px per ms (1800 px/s) */
  flySpeed: 1.8,
  flyMin: 60,
  flyMax: 120,
  /** a flight takes at most this share of its op */
  flyShare: 0.4,
  /** apex of the lift, px at the reference size */
  lift: 6,
  refSize: 22,
  flyAlpha: 0.65,
  /** ms the pen stays visible after its op ends */
  idle: 120,
  /** screen size of the pen, CSS px; the tip sits at (4, 20) of the 24 × 24 sprite */
  icon: 24,
  tipX: 4,
  tipY: 20,
  /** a new path starting this close to the pen is a continuation: no flight */
  touch: 0.5,
} as const;

/** A path the pen follows: a polyline with arc lengths, optionally a progress → arc table. */
export interface PenPath {
  xy: number[];
  arc: number[];
  total: number;
  /** piecewise-linear map from write progress (f, increasing 0..1) to arc length (a, non-decreasing) */
  knots?: { f: number[]; a: number[] };
}

/** One op that takes the pen, in the pen queue (sorted by t0). */
export interface PenSeg {
  id: string;
  /** ms, any clock as long as all segments share it */
  t0: number;
  t1: number;
  path: PenPath;
  /** font size of what is written (scales the lift); default 22 */
  size?: number;
}

export interface PenTip {
  /** id of the segment holding the pen */
  id: string;
  x: number;
  y: number;
  angle: number;
  alpha: number;
  phase: 'fly' | 'write' | 'rest';
}

/** A pen path through points (no table: the pen moves at eased arc speed). */
export function penPath(pts: readonly (readonly [number, number])[], knots?: PenPath['knots']): PenPath {
  const xy: number[] = [];
  for (const [x, y] of pts) if (Number.isFinite(x) && Number.isFinite(y)) xy.push(x, y);
  const arc = [0];
  for (let i = 2; i < xy.length; i += 2) arc.push(arc[arc.length - 1]! + Math.hypot(xy[i]! - xy[i - 2]!, xy[i + 1]! - xy[i - 1]!));
  return { xy, arc, total: arc[arc.length - 1]!, ...(knots ? { knots } : {}) };
}

/** Ease of the pen along a path: a quick start, a soft landing. */
export const penEase = (f: number): number => {
  const x = clamp01(f);
  return x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2;
};

/** Arc length on `path` when `f` of it is written. */
export function pathArc(path: PenPath, f: number): number {
  const x = clamp01(f);
  const k = path.knots;
  if (!k || k.f.length < 2) return path.total * penEase(x);
  if (x <= k.f[0]!) return k.a[0]!;
  for (let i = 1; i < k.f.length; i++) {
    if (x <= k.f[i]!) {
      const [f0, f1, a0, a1] = [k.f[i - 1]!, k.f[i]!, k.a[i - 1]!, k.a[i]!];
      return f1 > f0 ? a0 + ((a1 - a0) * (x - f0)) / (f1 - f0) : a1;
    }
  }
  return k.a[k.a.length - 1]!;
}

/** Point and heading on a path at arc length `d`. */
export function pathPoint(path: PenPath, d: number): { x: number; y: number; angle: number } {
  const n = path.arc.length;
  if (n < 2) return { x: path.xy[0] ?? 0, y: path.xy[1] ?? 0, angle: 0 };
  const dd = clamp(d, 0, path.total);
  let [lo, hi] = [0, n - 1];
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (path.arc[mid]! <= dd) lo = mid;
    else hi = mid;
  }
  const [a0, a1] = [path.arc[lo]!, path.arc[hi]!];
  const f = a1 > a0 ? (dd - a0) / (a1 - a0) : 1;
  const [x0, y0, x1, y1] = [path.xy[2 * lo]!, path.xy[2 * lo + 1]!, path.xy[2 * hi]!, path.xy[2 * hi + 1]!];
  return { x: x0 + (x1 - x0) * f, y: y0 + (y1 - y0) * f, angle: Math.atan2(y1 - y0, x1 - x0) };
}

const endOf = (p: PenPath): { x: number; y: number } => ({ x: p.xy[p.xy.length - 2] ?? 0, y: p.xy[p.xy.length - 1] ?? 0 });

/** Length of the flight onto `seg` from `from` (ms); 0 without a previous point or when the pen is already there. */
export function flightMs(seg: PenSeg, from: { x: number; y: number } | null): number {
  if (!from || seg.path.xy.length < 2) return 0;
  const [x, y] = [seg.path.xy[0]!, seg.path.xy[1]!];
  const dist = Math.hypot(x - from.x, y - from.y);
  if (dist <= PEN.touch) return 0;
  return Math.min(clamp(dist / PEN.flySpeed, PEN.flyMin, PEN.flyMax), Math.max(0, seg.t1 - seg.t0) * PEN.flyShare);
}

/**
 * The pen at time `t`, or null when it is hidden. Stateless: a function of (segments, t) only. While an op
 * writes, its writing position is where its ink front is (progress = (t − t0) / (t1 − t0)); during the
 * flight the pen heads for that moving point, so the flight ends exactly on the front.
 */
export function penAt(segs: readonly PenSeg[], t: number): PenTip | null {
  // the segment holding the pen: the last one started by t
  let k = -1;
  for (let i = 0; i < segs.length; i++) if (segs[i]!.t0 <= t) k = i;
  if (k < 0) return null;
  const seg = segs[k]!;
  if (seg.path.xy.length < 2) return null;
  const dur = Math.max(0, seg.t1 - seg.t0);
  if (t >= seg.t1) {
    if (t - seg.t1 > PEN.idle) return null;
    const e = endOf(seg.path);
    const pt = pathPoint(seg.path, seg.path.total);
    return { id: seg.id, x: e.x, y: e.y, angle: pt.angle, alpha: 1, phase: 'rest' };
  }
  const f = dur > 0 ? (t - seg.t0) / dur : 1;
  const at = pathPoint(seg.path, pathArc(seg.path, f));
  const prev = k > 0 ? segs[k - 1]! : null;
  const from = prev && prev.path.xy.length >= 2 ? endOf(prev.path) : null;
  const fly = flightMs(seg, from);
  const local = t - seg.t0;
  if (from && fly > 0 && local < fly) {
    const g = local / fly;
    const lift = PEN.lift * ((seg.size ?? PEN.refSize) / PEN.refSize) * 4 * g * (1 - g);
    const x = from.x + (at.x - from.x) * g;
    const y = from.y + (at.y - from.y) * g - lift;
    return { id: seg.id, x, y, angle: Math.atan2(at.y - from.y, at.x - from.x), alpha: PEN.flyAlpha, phase: 'fly' };
  }
  return { id: seg.id, x: at.x, y: at.y, angle: at.angle, alpha: 1, phase: 'write' };
}

/** Sprite of the pen (24 × 24, a pen pointing down-left, its tip at (4, 20)), drawn in `color`. */
export function penSprite(color: string): string {
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${PEN.icon}" height="${PEN.icon}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">` +
    `<g fill="none" stroke="${color}" stroke-linecap="round" stroke-linejoin="round">` +
    `<path d="M6 18L19 5" stroke-width="2"/><path d="M9 15L19 5" stroke-width="4"/></g>` +
    `<path d="M4 20L8 14L10 16Z" fill="${color}"/></svg>`
  );
}
