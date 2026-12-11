// The fake-pen mask of written lines (v0.6, docs/V05-ARCH.md §4.2 "假笔迹遮罩揭示" and "公式按字形块揭示";
// RENDER §15). The words are typeset whole; a very wide zigzag stroke moves over each reveal unit and only
// what it has covered shows — it looks as if the pen writes the line, at none of the cost of real stroke
// order. One row of a block is ONE polyline, every unit owning an arc interval of it:
//
//   Latin word / number   one peak and one valley per letter: peak 0.68 of the font size for capitals,
//                         b d f h k l t and digits, −0.14 for g j p q y, 0.42 otherwise; valley 0.06
//   CJK character         five points in an N: (left, mid) → (22 %, top) → (48 %, bottom) →
//                         (74 %, top + 12 %) → (right, mid); top = base − size × (0.7 + 0.08 E),
//                         bottom = base − size × 0.08 E, E = code point × 2654435761 (32 bit) / 2³²
//   formula glyph run     five points over the run's box (0.2 / 0.85 / 0.55 of the line box)
//   other characters      as a CJK character
//
// A unit's box takes the space after it (no gap in the reveal); the first and last unit of a row reach
// half a font size beyond the ink. The mask stroke is twice the row height wide; a front clip (x < the
// pen) keeps the zigzag from showing the right of a character first. Units take time by kind (text
// 120 ms, glyph run 90 ms), so the mapping progress → arc is piecewise linear and monotone.
//
// Pure: same units → same path; nothing here touches the DOM.
import { clamp01, f2 } from './util';

export const SWEEP = {
  peakTall: 0.68,
  peakDeep: -0.14,
  peakMid: 0.42,
  valley: 0.06,
  /** y of the joints between units: base − size × mid */
  mid: 0.32,
  cjkTop: 0.7,
  cjkBottom: 0.08,
  cjkJitter: 0.08,
  /** ms of one text unit / one formula glyph run (REVEAL_COST, §5.2) */
  textMs: 120,
  glyphMs: 90,
  /** mask stroke width = row height × this */
  girth: 2,
} as const;

/** One reveal unit of a row: a Latin word or number, one CJK (or other) character, or a formula glyph run. */
export interface SweepUnit {
  kind: 'word' | 'char' | 'glyph';
  /** the characters (empty for a glyph run) */
  s: string;
  /** ink extent, block coordinates */
  x0: number;
  x1: number;
}

/** One row (a laid-out line) of a block. */
export interface SweepRow {
  /** baseline */
  base: number;
  /** font size, px */
  size: number;
  /** ink box of the row */
  top: number;
  h: number;
  units: SweepUnit[];
  /** ink extent of the whole row when it reaches beyond its units (punctuation belongs to no unit) */
  x0?: number;
  x1?: number;
}

export interface Sweep {
  /** flat polyline [x0, y0, x1, y1, …]; x never decreases */
  xy: number[];
  arc: number[];
  total: number;
  /** arc interval of every unit: contiguous, [0, …] to […, total] */
  spans: [number, number][];
  /** ms of every unit */
  ms: number[];
  /** mask stroke width */
  girth: number;
  /** box the mask covers (front clip box) */
  left: number;
  right: number;
  top: number;
  h: number;
}

const TALL = /[A-Zbdfhklt0-9]/;
const DEEP = /[gjpqy]/;

/** Peak height of a Latin letter, relative to the font size. */
export function letterPeak(c: string): number {
  return TALL.test(c) ? SWEEP.peakTall : DEEP.test(c) ? SWEEP.peakDeep : SWEEP.peakMid;
}

/** Knuth's multiplicative hash of a code point, in [0, 1): the jitter of a CJK character's N. */
export function cjkJitter(cp: number): number {
  return (Math.imul(cp, 2654435761 | 0) >>> 0) / 4294967296;
}

/** Splits text into reveal units: Latin words and numbers (3.14, don't) whole, white space dropped, everything else one code point each. */
export function textUnits(s: string): { s: string; i: number }[] {
  const out: { s: string; i: number }[] = [];
  const re = /[A-Za-z0-9]+(?:['’.][A-Za-z0-9]+)*|\s+|[^]/gu;
  let m: RegExpExecArray | null;
  while ((m = re.exec(s))) if (!/^\s+$/.test(m[0])) out.push({ s: m[0], i: m.index });
  return out;
}

const unitMs = (u: SweepUnit): number => (u.kind === 'glyph' ? SWEEP.glyphMs : SWEEP.textMs);

/** The sweep polyline of one row. A row without units gets a single straight pass over its box. */
export function sweepRow(row: SweepRow): Sweep {
  const { base, size, top, h } = row;
  const units = row.units.filter((u) => Number.isFinite(u.x0) && Number.isFinite(u.x1) && u.x1 >= u.x0);
  const c = size / 2;
  const midY = base - size * SWEEP.mid;
  const xy: number[] = [];
  const marks: number[] = []; // index (in points) where every unit ends
  let lastX = -Infinity;
  const push = (x: number, y: number): void => {
    x = Math.max(x, lastX);
    const n = xy.length;
    if (n && Math.abs(xy[n - 2]! - x) < 0.01 && Math.abs(xy[n - 1]! - y) < 0.01) return;
    xy.push(x, y);
    lastX = x;
  };
  const left = units.length ? Math.min(units[0]!.x0, row.x0 ?? Infinity) - c : 0;
  const right = units.length ? Math.max(units[units.length - 1]!.x1, row.x1 ?? -Infinity) + c : 0;
  if (!units.length) {
    // nothing to write but punctuation: one straight pass over the row
    const [a, b] = [(row.x0 ?? 0) - c, (row.x1 ?? 1) + c];
    xy.push(a, midY, b, midY);
    return finish(xy, [1], [SWEEP.textMs], size, top, h, a, b);
  }
  push(left, midY);
  units.forEach((u, k) => {
    const boxR = k === units.length - 1 ? right : Math.max(u.x1, units[k + 1]!.x0);
    const w = u.x1 - u.x0;
    if (u.kind === 'word') {
      const letters = [...u.s];
      const step = w / Math.max(1, letters.length);
      letters.forEach((ch, i) => {
        const [a, b] = [u.x0 + step * i, u.x0 + step * (i + 1)];
        push((a + b) / 2, base - size * letterPeak(ch));
        push(b, base - size * SWEEP.valley);
      });
    } else if (u.kind === 'char') {
      const e = cjkJitter(u.s.codePointAt(0) ?? 0);
      const yTop = base - size * (SWEEP.cjkTop + SWEEP.cjkJitter * e);
      const yBot = base - size * SWEEP.cjkBottom * e;
      push(u.x0, midY);
      push(u.x0 + 0.22 * w, yTop);
      push(u.x0 + 0.48 * w, yBot);
      push(u.x0 + 0.74 * w, yTop + 0.12 * (yBot - yTop));
      push(u.x1, midY);
    } else {
      push(u.x0, top + 0.55 * h);
      push(u.x0 + 0.22 * w, top + 0.2 * h);
      push(u.x0 + 0.48 * w, top + 0.85 * h);
      push(u.x0 + 0.74 * w, top + 0.25 * h);
      push(u.x1, top + 0.55 * h);
    }
    push(boxR, midY);
    marks.push(xy.length / 2 - 1);
  });
  return finish(xy, marks, units.map(unitMs), size, top, h, left, right);
}

function finish(xy: number[], marks: number[], ms: number[], size: number, top: number, h: number, left: number, right: number): Sweep {
  const arc = [0];
  for (let i = 2; i < xy.length; i += 2) arc.push(arc[arc.length - 1]! + Math.hypot(xy[i]! - xy[i - 2]!, xy[i + 1]! - xy[i - 1]!));
  const total = arc[arc.length - 1]!;
  const spans: [number, number][] = [];
  let a = 0;
  marks.forEach((m, k) => {
    const b = k === marks.length - 1 ? total : arc[Math.min(m, arc.length - 1)]!;
    spans.push([a, Math.max(a, b)]);
    a = Math.max(a, b);
  });
  return { xy, arc, total, spans, ms, girth: Math.max(h, size) * SWEEP.girth, left, right, top, h };
}

/** Arc length reached when a fraction `f` (0..1, by unit time) of the row is written. Monotone. */
export function sweepArc(s: Sweep, f: number): number {
  if (f <= 0) return 0;
  if (f >= 1) return s.total;
  const all = s.ms.reduce((a, b) => a + b, 0) || 1;
  let t = f * all;
  for (let k = 0; k < s.spans.length; k++) {
    const d = s.ms[k]!;
    if (t <= d) {
      const [a, b] = s.spans[k]!;
      return a + (b - a) * (d > 0 ? t / d : 1);
    }
    t -= d;
  }
  return s.total;
}

/** Point and heading on the sweep at arc length `d`. */
export function sweepPoint(s: Sweep, d: number): { x: number; y: number; angle: number } {
  const n = s.arc.length;
  if (n < 2) return { x: s.xy[0] ?? 0, y: s.xy[1] ?? 0, angle: 0 };
  const dd = Math.max(0, Math.min(s.total, d));
  let i = 1;
  while (i < n - 1 && s.arc[i]! < dd) i++;
  const [a0, a1] = [s.arc[i - 1]!, s.arc[i]!];
  const f = a1 > a0 ? (dd - a0) / (a1 - a0) : 1;
  const [x0, y0, x1, y1] = [s.xy[2 * i - 2]!, s.xy[2 * i - 1]!, s.xy[2 * i]!, s.xy[2 * i + 1]!];
  return { x: x0 + (x1 - x0) * f, y: y0 + (y1 - y0) * f, angle: Math.atan2(y1 - y0, x1 - x0) };
}

/** The front: x of the pen at arc `d` (the mask never shows anything right of it). */
export const sweepFront = (s: Sweep, d: number): number => (d >= s.total ? s.right : sweepPoint(s, d).x);

/** Path data of the sweep polyline. */
export function sweepD(s: Sweep): string {
  let d = '';
  for (let i = 0; i < s.xy.length; i += 2) d += `${i ? 'L' : 'M'}${f2(s.xy[i]!)} ${f2(s.xy[i + 1]!)}`;
  return d;
}

/** The rows of a block, with the progress at which each row starts (by unit time). */
export interface SweepPlan {
  rows: Sweep[];
  /** progress at the start of every row, and 1 at the end */
  at: number[];
  /** units of all rows before each row */
  before: number[];
  units: number;
}

export function sweepPlan(rows: Sweep[]): SweepPlan {
  const ms = rows.map((r) => r.ms.reduce((a, b) => a + b, 0));
  const all = ms.reduce((a, b) => a + b, 0) || 1;
  const at = [0];
  const before = [0];
  rows.forEach((r, i) => {
    at.push(at[i]! + ms[i]! / all);
    before.push(before[i]! + r.spans.length);
  });
  at[at.length - 1] = 1;
  return { rows, at, before, units: before[before.length - 1]! };
}

/** Where the pen is in a block at progress `p`. */
export interface SweepState {
  /** row being written (rows.length when all are written) */
  row: number;
  /** arc reached on that row */
  arc: number;
  /** x of the front on that row */
  front: number;
  /** reveal units written, fractional (global unit index + progress of the current one) */
  done: number;
}

export function sweepState(plan: SweepPlan, p: number): SweepState {
  const n = plan.rows.length;
  if (p >= 1 || !n) return { row: n, arc: 0, front: Infinity, done: plan.units };
  const q = Math.max(0, p);
  let r = 0;
  while (r < n - 1 && q >= plan.at[r + 1]!) r++;
  const row = plan.rows[r]!;
  const f = clamp01((q - plan.at[r]!) / Math.max(1e-9, plan.at[r + 1]! - plan.at[r]!));
  const arc = sweepArc(row, f);
  // units done: by time inside the row
  const all = row.ms.reduce((a, b) => a + b, 0) || 1;
  let t = f * all;
  let done = plan.before[r]!;
  for (const d of row.ms) {
    if (t >= d) {
      done += 1;
      t -= d;
    } else {
      done += d > 0 ? t / d : 0;
      break;
    }
  }
  return { row: r, arc, front: q <= 0 ? -Infinity : sweepFront(row, arc), done };
}
