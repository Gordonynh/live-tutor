// plot2d: function graphs (docs/V02-ARCH.md §5.2). Entities: axes, f, arc(f,i), zone(f,i), A,
// drop(A), tan(A), level(A), span; `fig.meas` labels a point. The client maps `fig.window` onto the
// block and draws the kernel's samples; it never evaluates a function. Curves are drawn exactly
// (they are data), axes and guides with a seeded hand-drawn wobble.
//
// v0.8 slider (docs/handoff/V08-0.md §3.3, docs/handoff/V08-E.md): a curve that uses the figure's
// `param` carries `family` (its samples at every value). Moving the slider is local to the page:
// `slideTo(fig, i)` records the value index for that figure object and the next render draws
// `family.paths[i]` instead of `paths`. Nothing is sent, nothing is recompiled; points, pieces,
// tables, ticks and the window stay at the default value (what the narration says).
import type { PlotFamily, PlotFig, PlotPoint } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { mathMarkup, typesetMath } from '../typeset';
import { clamp, clamp01, easeOut, f2 } from '../util';
import { HALO, INK, PULSE, haloMath, nameLabel, polyD, type Pt } from './draw';
import { ROUGH, sketchArrow, sketchLine, sketchSvg, tipMark } from './sketch';
import type { FigBox, FigOps, FigRenderer } from './registry';

export const PLOT_H = 316;
export const PLOT_COLORS = {
  axis: '#3b455c',
  grid: '#e7e2d6',
  curve: INK,
  up: '#e8590c',
  down: '#1c7ed6',
  flat: '#7c8799',
  guide: '#7c8799',
  level: '#1c6fd1',
  tangent: '#c92a2a',
  span: '#0b7285',
  meas: '#0b7285',
};
/** margins around the mapped window: room for the axis names, arrow heads and tick labels */
const MARGIN = { l: 30, r: 30, t: 22, b: 26 };
const TICK_SIZE = 12;
const TAN_LEN = 90;

// ---------------------------------------------------------------- v0.8 slider (local only)

/** value index per figure object; absent = the default (`family.at`) */
const slides = new WeakMap<PlotFig, number>();
/** the figure with its curves switched to one value, per figure object and index (built once) */
const switched = new WeakMap<PlotFig, Map<number, PlotFig>>();

/** The slider of a figure: the family of its first curve that has one (one slider per figure); null = none. */
export function plotFamily(fig: PlotFig): PlotFamily | null {
  for (const c of Object.values(fig.curves)) if (c.family && c.family.values.length > 0) return c.family;
  return null;
}

/** The value index the figure is drawn at: what `slideTo` set, else the default. */
export function slideAt(fig: PlotFig): number {
  const fam = plotFamily(fig);
  if (!fam) return 0;
  return slides.get(fig) ?? fam.at;
}

/**
 * Moves the figure's slider to value `i` (rounded, clamped to the values) for this page only and
 * returns the index used. The caller redraws (`Player.render()`); no message, no recompile.
 */
export function slideTo(fig: PlotFig, i: number): number {
  const fam = plotFamily(fig);
  if (!fam) return 0;
  const k = Math.min(fam.values.length - 1, Math.max(0, Math.round(Number.isFinite(i) ? i : fam.at)));
  if (k === fam.at) slides.delete(fig);
  else slides.set(fig, k);
  return k;
}

/**
 * The figure as drawn at value index `i`: every curve with a family gets `paths = family.paths[i]`
 * (clamped); everything else is the same object. Pure; `i` = the default gives `fig` itself.
 */
export function familyFig(fig: PlotFig, i: number): PlotFig {
  const fam = plotFamily(fig);
  if (!fam) return fig;
  const k = Math.min(fam.values.length - 1, Math.max(0, Math.round(i)));
  if (k === fam.at) return fig;
  let cache = switched.get(fig);
  if (!cache) switched.set(fig, (cache = new Map()));
  let out = cache.get(k);
  if (!out) {
    const curves: PlotFig['curves'] = {};
    for (const [name, c] of Object.entries(fig.curves)) curves[name] = c.family ? { ...c, paths: c.family.paths[Math.min(k, c.family.paths.length - 1)] ?? [] } : c;
    out = { ...fig, curves };
    cache.set(k, out);
  }
  return out;
}

export type PlotEnt =
  | { t: 'axes' }
  | { t: 'span' }
  | { t: 'curve'; f: string }
  | { t: 'arc' | 'zone'; f: string; i: number }
  | { t: 'pt' | 'drop' | 'tan' | 'level'; p: string };

/** Parses an entity string against the figure; null for anything the figure does not have. */
export function parsePlotEnt(fig: PlotFig, s: string): PlotEnt | null {
  if (s === 'axes') return { t: 'axes' };
  if (s === 'span') return fig.span ? { t: 'span' } : null;
  let m = /^(arc|zone)\(([a-z]\d*),(\d+)\)$/.exec(s);
  if (m) {
    const i = Number(m[3]);
    return fig.curves[m[2]!] && i >= 1 && i <= (fig.pieces[m[2]!]?.length ?? 0) ? { t: m[1] as 'arc' | 'zone', f: m[2]!, i } : null;
  }
  m = /^(drop|tan|level)\(([A-Z]\d*)\)$/.exec(s);
  if (m) {
    const pt = fig.pts[m[2]!];
    return pt && (m[1] !== 'tan' || pt.slope != null) ? { t: m[1] as 'drop' | 'tan' | 'level', p: m[2]! } : null;
  }
  if (/^[A-Z]\d*$/.test(s)) return fig.pts[s] ? { t: 'pt', p: s } : null;
  if (/^[a-z]\d*$/.test(s)) return fig.curves[s] ? { t: 'curve', f: s } : null;
  return null;
}

export interface PlotFrame {
  /** maths → block coordinates */
  sx(x: number): number;
  sy(y: number): number;
  left: number;
  right: number;
  top: number;
  bottom: number;
  /** block y of the x axis and block x of the y axis (clamped into the window) */
  axisY: number;
  axisX: number;
}

/** The window mapped onto the block: not equal-scaled, it fills the block. */
export function plotFrame(fig: PlotFig, box: { w: number; h: number }): PlotFrame {
  const w = fig.window;
  const [left, right, top, bottom] = [MARGIN.l, box.w - MARGIN.r, MARGIN.t, box.h - MARGIN.b];
  const sx = (x: number): number => left + ((x - w.x0) / (w.x1 - w.x0 || 1)) * (right - left);
  const sy = (y: number): number => bottom - ((y - w.y0) / (w.y1 - w.y0 || 1)) * (bottom - top);
  return { sx, sy, left, right, top, bottom, axisY: sy(clamp(0, w.y0, w.y1)), axisX: sx(clamp(0, w.x0, w.x1)) };
}

/** x range of a monotonic piece, clipped to the window. */
function pieceRange(fig: PlotFig, f: string, i: number): [number, number] {
  const piece = fig.pieces[f]![i - 1]!;
  return [Math.max(piece.x0 ?? -Infinity, fig.window.x0), Math.min(piece.x1 ?? Infinity, fig.window.x1)];
}

/** Sampled polylines of curve `f` in block coordinates, optionally only the samples with x in [x0, x1]. */
export function curvePolylines(fig: PlotFig, fr: PlotFrame, f: string, range?: [number, number]): Pt[][] {
  const eps = 1e-6;
  const out: Pt[][] = [];
  for (const path of fig.curves[f]?.paths ?? []) {
    const pts = (range ? path.filter(([x]) => x >= range[0] - eps && x <= range[1] + eps) : path).map(([x, y]) => [fr.sx(x), fr.sy(y)] as const);
    if (pts.length >= 2) out.push(pts);
  }
  return out;
}

/** The first `p` (0..1) of the polylines by drawn length, left to right. */
export function cutPolylines(lines: Pt[][], p: number): Pt[][] {
  if (p >= 1) return lines;
  const seg = (a: Pt, b: Pt): number => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const total = lines.reduce((s, ln) => s + ln.slice(1).reduce((t, q, i) => t + seg(ln[i]!, q), 0), 0);
  let left = total * clamp01(p);
  const out: Pt[][] = [];
  for (const ln of lines) {
    if (left <= 0) break;
    const cut: Pt[] = [ln[0]!];
    for (let i = 1; i < ln.length; i++) {
      const d = seg(ln[i - 1]!, ln[i]!);
      if (d <= left) {
        cut.push(ln[i]!);
        left -= d;
      } else {
        const k = left / (d || 1);
        cut.push([ln[i - 1]![0] + (ln[i]![0] - ln[i - 1]![0]) * k, ln[i - 1]![1] + (ln[i]![1] - ln[i - 1]![1]) * k]);
        left = 0;
        break;
      }
    }
    if (cut.length >= 2) out.push(cut);
  }
  return out;
}

function distToSeg(px: number, py: number, a: Pt, b: Pt): number {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const t = clamp(((px - a[0]) * dx + (py - a[1]) * dy) / (dx * dx + dy * dy || 1), 0, 1);
  return Math.hypot(px - a[0] - t * dx, py - a[1] - t * dy);
}

/** Unit screen direction of the tangent at a point (x grows right, y grows down). */
function tangentDir(fig: PlotFig, fr: PlotFrame, pt: PlotPoint): [number, number] {
  const [dx, dy] = [fr.sx(1) - fr.sx(0), fr.sy(pt.slope ?? 0) - fr.sy(0)];
  const n = Math.hypot(dx, dy) || 1;
  return [dx / n, dy / n];
}

/** Where the ↗ / ↘ glyph of a zone sits: top of the band, moved off the y axis. */
function zoneGlyph(fig: PlotFig, fr: PlotFrame, f: string, i: number): Pt {
  const [x0, x1] = pieceRange(fig, f, i);
  let cx = (fr.sx(x0) + fr.sx(x1)) / 2;
  if (Math.abs(cx - fr.axisX) < 22) cx = fr.axisX + (fr.sx(x1) - fr.axisX >= 44 ? 24 : -24);
  return [cx, fr.top + 13];
}

/** Whether segment a–b passes through the rectangle [x0, x1] × [y0, y1] (Liang–Barsky). */
export function segHitsRect(a: Pt, b: Pt, x0: number, y0: number, x1: number, y1: number): boolean {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  let [t0, t1] = [0, 1];
  for (const [p, q] of [[-dx, a[0] - x0], [dx, x1 - a[0]], [-dy, a[1] - y0], [dy, y1 - a[1]]] as const) {
    if (p === 0) {
      if (q < 0) return false;
      continue;
    }
    const r = q / p;
    if (p < 0) t0 = Math.max(t0, r);
    else t1 = Math.min(t1, r);
    if (t0 > t1) return false;
  }
  return true;
}

/** Top-left corner of the label of every tick, by its `data-tick` key (`x-2`, `y3`). */
export type TickSpots = Map<string, { x: number; y: number }>;

/**
 * Where the tick labels go. Fixed per figure, like the point names (a label never jumps when a
 * guide appears later). A label is centred on its tick unless something of the figure runs
 * through that spot: a vertical guide for an x tick (the drop line of a point, an end of the span),
 * a horizontal one for a y tick (a level or drop line), or a curve. Then it moves beside the tick:
 * away from the origin first, to the other side when a curve is in the way there too.
 */
export function tickSpots(fig: PlotFig, fr: PlotFrame): TickSpots {
  const out: TickSpots = new Map();
  const same = (a: number, b: number): boolean => Math.abs(a - b) < 1e-9;
  const lines = Object.keys(fig.curves).flatMap((f) => curvePolylines(fig, fr, f));
  const pts = Object.values(fig.pts);
  /** how many curve segments cross the box (with a margin for the stroke and the halo) */
  const crossings = (x: number, y: number, w: number, h: number): number => {
    let n = 0;
    for (const ln of lines) for (let i = 1; i < ln.length; i++) if (segHitsRect(ln[i - 1]!, ln[i]!, x - 3, y - 2, x + w + 3, y + h + 2)) n++;
    return n;
  };
  const pick = (cands: { x: number; y: number; guide: boolean }[], w: number, h: number): { x: number; y: number } => {
    let best = cands[0]!;
    let cost = Infinity;
    for (const [k, c] of cands.entries()) {
      const v = crossings(c.x, c.y, w, h) * 10 + (c.guide ? 5 : 0) + k * 0.01;
      if (v < cost) [best, cost] = [c, v];
    }
    return { x: best.x, y: best.y };
  };
  for (const t of fig.xticks) {
    const m = typesetMath(t.tex);
    const [w, h] = [m.w * TICK_SIZE, (m.h + m.d) * TICK_SIZE];
    const [x, top] = [fr.sx(t.v), fr.axisY + 6];
    const guide = pts.some((q) => same(q.x, t.v)) || (fig.span != null && (same(fig.span.x0, t.v) || same(fig.span.x1, t.v)));
    const [far, near] = x < fr.axisX ? [x - 5 - w, x + 5] : [x + 5, x - 5 - w];
    out.set(`x${t.v}`, pick([{ x: x - w / 2, y: top, guide }, { x: far, y: top, guide: false }, { x: near, y: top, guide: false }], w, h));
  }
  for (const t of fig.yticks) {
    const m = typesetMath(t.tex);
    const [w, h] = [m.w * TICK_SIZE, (m.h + m.d) * TICK_SIZE];
    const [left, y] = [fr.axisX - 7 - w, fr.sy(t.v)];
    const guide = pts.some((q) => same(q.y, t.v));
    const [far, near] = y < fr.axisY ? [y - 4 - h, y + 4] : [y + 4, y - 4 - h];
    out.set(`y${t.v}`, pick([{ x: left, y: y - h / 2, guide }, { x: left, y: far, guide: false }, { x: left, y: near, guide: false }], w, h));
  }
  return out;
}

/**
 * Where the name of every point goes. Fixed per figure (it does not depend on what is shown yet,
 * so a name never jumps): of 8 directions, the one farthest from the point's curve, the axes,
 * every guide that can pass through it and the other points.
 */
function nameSpots(fig: PlotFig, fr: PlotFrame, box: FigBox): Map<string, { x: number; y: number; ux: number; uy: number }> {
  const out = new Map<string, { x: number; y: number; ux: number; uy: number }>();
  const names = Object.keys(fig.pts);
  const levels = names.map((n) => fr.sy(fig.pts[n]!.y));
  const verts = fig.span ? [fr.sx(fig.span.x0), fr.sx(fig.span.x1)] : [];
  for (const name of names) {
    const pt = fig.pts[name]!;
    const [qx, qy] = [fr.sx(pt.x), fr.sy(pt.y)];
    const lines = pt.on ? curvePolylines(fig, fr, pt.on) : [];
    const [tx, ty] = tangentDir(fig, fr, pt);
    const glyphs = pt.on ? (fig.pieces[pt.on] ?? []).map((_, k) => zoneGlyph(fig, fr, pt.on!, k + 1)) : [];
    let best = { score: -Infinity, x: qx, y: qy - 15, ux: 0, uy: -1 };
    for (let k = 0; k < 8; k++) {
      // start from "up" so that a tie between up and down goes to up
      const a = -Math.PI / 2 + (k * Math.PI) / 4;
      const [ux, uy] = [Math.cos(a), Math.sin(a)];
      const [cx, cy] = [qx + ux * 15, qy + uy * 15];
      let score = 26;
      for (const ln of lines) for (let i = 1; i < ln.length; i++) score = Math.min(score, distToSeg(cx, cy, ln[i - 1]!, ln[i]!));
      score = Math.min(score, Math.abs(cy - fr.axisY) + 2, Math.abs(cx - fr.axisX) + 2);
      for (const ly of levels) score = Math.min(score, Math.abs(cy - ly) + 3);
      for (const vx of verts) score = Math.min(score, Math.abs(cx - vx) + 3);
      if (pt.slope != null) score = Math.min(score, distToSeg(cx, cy, [qx - tx * TAN_LEN / 2, qy - ty * TAN_LEN / 2], [qx + tx * TAN_LEN / 2, qy + ty * TAN_LEN / 2]) + 1);
      for (const g of glyphs) score = Math.min(score, Math.hypot(cx - g[0], cy - g[1]) - 6);
      for (const other of names) if (other !== name) score = Math.min(score, Math.hypot(cx - fr.sx(fig.pts[other]!.x), cy - fr.sy(fig.pts[other]!.y)) - 4);
      if (cx < 10 || cx > box.w - 10 || cy < 10 || cy > box.h - 10) score -= 30;
      score -= k * 0.01; // deterministic tie-break
      if (score > best.score) best = { score, x: cx, y: cy, ux, uy };
    }
    out.set(name, best);
  }
  return out;
}

interface PlotState {
  /** reveal progress per shown entity string (largest of the ops that show it), in first-shown order */
  shown: Map<string, { ent: PlotEnt; p: number }>;
  meas: Map<string, { tex: string; p: number }>;
  pulses: { ent: PlotEnt; v: number }[];
}

function plotState(fig: PlotFig, ops: FigOps): PlotState {
  const st: PlotState = { shown: new Map(), meas: new Map(), pulses: [] };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents) {
        const ent = parsePlotEnt(fig, s);
        if (ent) st.shown.set(s, { ent, p: Math.max(st.shown.get(s)?.p ?? 0, p) });
      }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0)
        for (const s of op.ents) {
          const ent = parsePlotEnt(fig, s);
          if (ent) st.pulses.push({ ent, v });
        }
    } else if (op.k === 'fig.meas') {
      for (const s of op.ents) if (fig.pts[s]) st.meas.set(s, { tex: op.tex, p });
    }
  }
  return st;
}

const dashed = (d: string, color: string, p: number, width = 1.3, dash = '5 4'): string =>
  `<path d="${d}" fill="none" stroke="${color}" stroke-width="${width}" stroke-dasharray="${dash}" stroke-linecap="round" opacity="${f2(clamp01(p))}"/>`;

/**
 * SVG markup of the graph in a `box.w × box.h` box. Pure: same (fig, ops, box, slider index) → same
 * string. v0.8: the curves are drawn at the figure's slider value (`slideAt`); the point names and
 * tick labels keep the places they have at the default value, so nothing but the curves moves.
 */
export function plotSvg(base: PlotFig, ops: FigOps, box: FigBox): string {
  const fig = familyFig(base, slideAt(base));
  return plotSvgAt(base, fig, ops, box);
}

function plotSvgAt(base: PlotFig, fig: PlotFig, ops: FigOps, box: FigBox): string {
  const C = PLOT_COLORS;
  const fr = plotFrame(fig, box);
  const st = plotState(fig, ops);
  const spots = nameSpots(base, fr, box);
  const ticks = tickSpots(base, fr);
  const P = (name: string): Pt => [fr.sx(fig.pts[name]!.x), fr.sy(fig.pts[name]!.y)];
  const layer = { zones: [] as string[], guides: [] as string[], axes: [] as string[], curves: [] as string[], marks: [] as string[], ticks: [] as string[], points: [] as string[], labels: [] as string[] };
  const ent = (name: string, body: string): string => `<g data-ent="${name}">${body}</g>`;

  // geometry of the line-like entities, shared by show and pulse
  const tanSeg = (name: string, k = 1): [Pt, Pt] => {
    const [qx, qy] = P(name);
    const [tx, ty] = tangentDir(fig, fr, fig.pts[name]!);
    const half = (TAN_LEN / 2) * k;
    return [[qx - tx * half, qy - ty * half], [qx + tx * half, qy + ty * half]];
  };
  const dropLines = (name: string): [Pt, Pt][] => {
    const q = P(name);
    return [[q, [q[0], fr.axisY]], [q, [fr.axisX, q[1]]]];
  };

  for (const [key, { ent: e, p }] of st.shown) {
    if (e.t === 'axes') {
      // x axis, then y axis, then the ticks and names
      const [px, py, pl] = [clamp01(p / 0.45), clamp01((p - 0.3) / 0.45), clamp01((p - 0.6) / 0.4)];
      const xEnd: Pt = [fr.right + 16, fr.axisY];
      const yEnd: Pt = [fr.axisX, fr.top - 14];
      let body = '';
      for (const t of fig.xticks) body += `<line x1="${f2(fr.sx(t.v))}" y1="${f2(fr.top)}" x2="${f2(fr.sx(t.v))}" y2="${f2(fr.bottom)}" stroke="${C.grid}" stroke-width="1" opacity="${f2(pl)}"/>`;
      for (const t of fig.yticks) body += `<line x1="${f2(fr.left)}" y1="${f2(fr.sy(t.v))}" x2="${f2(fr.right)}" y2="${f2(fr.sy(t.v))}" stroke="${C.grid}" stroke-width="1" opacity="${f2(pl)}"/>`;
      // v0.6: each axis and its arrow head in one hand-drawn stroke (axes are not kernel data: they may wobble)
      body += sketchSvg(sketchArrow([[fr.left - 8, fr.axisY], xEnd], 'plot-x', { roughness: ROUGH.axis, bowing: 0.3, width: 1.7 }, 8), easeOut(px), C.axis, { extra: ' data-axis="x"' });
      body += sketchSvg(sketchArrow([[fr.axisX, fr.bottom + 8], yEnd], 'plot-y', { roughness: ROUGH.axis, bowing: 0.3, width: 1.7 }, 8), easeOut(py), C.axis, { extra: ' data-axis="y"' });
      for (const t of fig.xticks) body += `<line x1="${f2(fr.sx(t.v))}" y1="${f2(fr.axisY - 4)}" x2="${f2(fr.sx(t.v))}" y2="${f2(fr.axisY)}" stroke="${C.axis}" stroke-width="1.4" opacity="${f2(pl)}"/>`;
      for (const t of fig.yticks) body += `<line x1="${f2(fr.axisX)}" y1="${f2(fr.sy(t.v))}" x2="${f2(fr.axisX + 4)}" y2="${f2(fr.sy(t.v))}" stroke="${C.axis}" stroke-width="1.4" opacity="${f2(pl)}"/>`;
      body += nameLabel('x', xEnd[0] - 2, fr.axisY + 13, pl, 16, C.axis) + nameLabel('y', fr.axisX - 13, yEnd[1] + 3, pl, 16, C.axis) + nameLabel('O', fr.axisX - 10, fr.axisY + 11, pl, 15, C.axis);
      layer.axes.push(ent(key, body));
      // tick labels go on top of the curves, each on a small halo
      for (const t of [...fig.xticks.map((t) => ({ ...t, key: `x${t.v}` })), ...fig.yticks.map((t) => ({ ...t, key: `y${t.v}` }))]) {
        const m = typesetMath(t.tex);
        const spot = ticks.get(t.key)!;
        layer.ticks.push(`<g opacity="${f2(pl)}">${haloMath(m, spot.x, spot.y + m.h * TICK_SIZE, TICK_SIZE, C.axis, ` data-tick="${t.key}"`)}</g>`);
      }
    } else if (e.t === 'curve' || e.t === 'arc') {
      // one stroke per piece of curve: the whole curve is not drawn again over its finished arcs
      // (an answer sketching `f` on a board that already has them), nor an arc over the whole curve
      const done = (key: string): boolean => (st.shown.get(key)?.p ?? 0) >= 1;
      const arcs = (fig.pieces[e.f] ?? []).map((_, k) => `arc(${e.f},${k + 1})`);
      if (e.t === 'curve' ? arcs.length > 0 && arcs.every(done) : done(e.f) && !arcs.every(done)) continue;
      const lines = cutPolylines(curvePolylines(fig, fr, e.f, e.t === 'arc' ? pieceRange(fig, e.f, e.i) : undefined), p);
      // kernel data: the exact polyline, never sketched; the pen rides on its front while it is drawn
      const front = p < 1 ? lines[lines.length - 1]?.[lines[lines.length - 1]!.length - 1] : undefined;
      layer.curves.push(ent(key, lines.map((ln) => `<path d="${polyD(ln)}" fill="none" stroke="${C.curve}" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>`).join('') + (front ? tipMark(front[0], front[1]) : '')));
    } else if (e.t === 'zone') {
      const [x0, x1] = pieceRange(fig, e.f, e.i);
      const dir = fig.pieces[e.f]![e.i - 1]!.dir;
      const color = C[dir];
      const [gx, gy] = zoneGlyph(fig, fr, e.f, e.i);
      const glyph = typesetMath(dir === 'up' ? '\\nearrow' : dir === 'down' ? '\\searrow' : '\\rightarrow');
      const size = 20;
      layer.zones.push(ent(key,
        `<rect x="${f2(fr.sx(x0))}" y="${f2(fr.top)}" width="${f2(fr.sx(x1) - fr.sx(x0))}" height="${f2(fr.bottom - fr.top)}" fill="${color}" fill-opacity="${f2(0.1 * easeOut(p))}"/>` +
          `<g opacity="${f2(clamp01(p * 1.5 - 0.3))}">${mathMarkup(glyph, gx - (glyph.w * size) / 2, gy + ((glyph.h - glyph.d) * size) / 2, size, color)}</g>`));
    } else if (e.t === 'pt') {
      const [qx, qy] = P(e.p);
      const spot = spots.get(e.p)!;
      layer.points.push(ent(key, `<circle cx="${f2(qx)}" cy="${f2(qy)}" r="${f2(3.4 * easeOut(clamp01(p * 2)))}" fill="${C.curve}" stroke="${HALO}" stroke-width="1"/>` + nameLabel(e.p, spot.x, spot.y, clamp01(p * 2 - 0.4))));
    } else if (e.t === 'drop') {
      const pt = fig.pts[e.p]!;
      const [qx, qy] = P(e.p);
      let body = dropLines(e.p).map(([a, b]) => (Math.hypot(b[0] - a[0], b[1] - a[1]) < 1 ? '' : dashed(polyD([a, [a[0] + (b[0] - a[0]) * easeOut(p), a[1] + (b[1] - a[1]) * easeOut(p)]]), C.guide, 1))).join('');
      // the coordinates on the axes, unless a tick already says so
      const pl = clamp01(p * 2 - 1);
      if (!fig.xticks.some((t) => Math.abs(t.v - pt.x) < 1e-9) && Math.abs(qx - fr.axisX) > 1) body += coordLabel(pt.xtex, qx, fr.axisY, 'x', pl, qy > fr.axisY);
      if (!fig.yticks.some((t) => Math.abs(t.v - pt.y) < 1e-9) && Math.abs(qy - fr.axisY) > 1) body += coordLabel(pt.ytex, fr.axisX, qy, 'y', pl, qx < fr.axisX);
      layer.guides.push(ent(key, body));
    } else if (e.t === 'level') {
      const y = P(e.p)[1];
      layer.guides.push(ent(key, dashed(polyD([[fr.left, y], [fr.left + (fr.right - fr.left) * easeOut(p), y]]), C.level, 1, 1.4, '7 5')));
    } else if (e.t === 'tan') {
      const [a, b] = tanSeg(e.p, easeOut(p));
      layer.marks.push(ent(key, `<path d="${polyD([a, b])}" fill="none" stroke="${C.tangent}" stroke-width="2" stroke-linecap="round"/>` + (p < 1 ? tipMark(b[0], b[1]) : '')));
    } else if (e.t === 'span') {
      const sp = fig.span!;
      const [xa, xb] = [fr.sx(sp.x0), fr.sx(sp.x1)];
      const e1 = easeOut(clamp01(p / 0.6));
      const pe = clamp01((p - 0.5) / 0.5);
      const body =
        dashed(polyD([[xa, fr.bottom], [xa, fr.bottom - (fr.bottom - fr.top) * e1]]), C.span, 1, 1.3) +
        dashed(polyD([[xb, fr.bottom], [xb, fr.bottom - (fr.bottom - fr.top) * e1]]), C.span, 1, 1.3) +
        sketchSvg(sketchLine([[xa, fr.axisY], [xb, fr.axisY]], 'plot-span', { roughness: ROUGH.curve, bowing: 0.2, width: 4, opacity: 0.85, single: true }), e1, C.span) +
        [[xa, sp.closed[0]], [xb, sp.closed[1]]].map(([x, closed]) => `<circle cx="${f2(x as number)}" cy="${f2(fr.axisY)}" r="${f2(4.2 * easeOut(pe))}" fill="${closed ? C.span : HALO}" stroke="${C.span}" stroke-width="1.8"/>`).join('');
      layer.marks.push(ent(key, body));
    }
  }

  // the name of a curve beside its right end, once the stroke has got there; a later name steps
  // down when two curves leave the window side by side
  const named: { x: number; y: number; w: number }[] = [];
  for (const [name, curve] of Object.entries(fig.curves)) {
    const last = curve.paths[curve.paths.length - 1];
    const end = last?.[last.length - 1];
    if (!end) continue;
    const m = typesetMath(`y=${curve.tex}`);
    const size = 14;
    const [ex, ey] = [fr.sx(end[0]), fr.sy(end[1])];
    const w = m.w * size;
    const x = ex + 8 + w <= box.w - 2 ? ex + 8 : ex - 8 - w;
    let y = clamp(ey + 4, 14, box.h - 6);
    while (named.some((o) => Math.abs(o.y - y) < 17 && x < o.x + o.w + 4 && o.x < x + w + 4)) y += 17;
    named.push({ x, y, w }); // reserved whether or not it is shown, so a name never moves
    let p = st.shown.get(name)?.p ?? 0;
    (fig.pieces[name] ?? []).forEach((_, k) => {
      const arc = st.shown.get(`arc(${name},${k + 1})`);
      const [r0, r1] = pieceRange(fig, name, k + 1);
      if (arc && end[0] >= r0 - 1e-6 && end[0] <= r1 + 1e-6) p = Math.max(p, arc.p);
    });
    const o = clamp01((p - 0.85) / 0.15);
    if (o > 0) layer.labels.push(`<g opacity="${f2(o)}">${haloMath(m, x, y, size, C.curve)}</g>`);
  }

  // measurements: the value beside the point's name, on the side the name is on (`data-meas` names
  // the point; the compiler has checked the value is one of its coordinates)
  for (const [name, m] of st.meas) {
    const spot = spots.get(name)!;
    const t = typesetMath(m.tex);
    const size = 14;
    const [w, h] = [t.w * size, (t.h + t.d) * size];
    let x = spot.ux >= -0.01 ? spot.x + 9 : spot.x - 9 - w;
    x = clamp(x, 4, box.w - w - 4);
    const y = clamp(spot.y - h / 2, 2, box.h - h - 2) - (1 - easeOut(m.p)) * 4;
    layer.labels.push(
      `<g data-meas="${name}" data-x="${f2(x + w / 2)}" data-y="${f2(y + h / 2)}" opacity="${f2(clamp01(m.p * 1.5))}"><rect x="${f2(x - 3)}" y="${f2(y - 2)}" width="${f2(w + 6)}" height="${f2(h + 4)}" rx="4" fill="${HALO}" fill-opacity="0.88"/>` +
        mathMarkup(t, x, y + t.h * size, size, C.meas) + '</g>',
    );
  }

  // pulses: the entity again, thicker and in the flash colour; nothing is left at progress 0 or 1
  const flashes: string[] = [];
  const glow = (d: string, v: number, base = 2.3): void => {
    flashes.push(`<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 5 + 6 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"/>`,
      `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 1.4 * v)}" stroke-opacity="${f2(v)}" stroke-linecap="round" stroke-linejoin="round"/>`);
  };
  for (const { ent: e, v } of st.pulses) {
    if (e.t === 'curve' || e.t === 'arc') {
      // a stroke that is still being drawn flashes as far as it has got
      const key = e.t === 'arc' ? `arc(${e.f},${e.i})` : e.f;
      const lines = curvePolylines(fig, fr, e.f, e.t === 'arc' ? pieceRange(fig, e.f, e.i) : undefined);
      for (const ln of cutPolylines(lines, st.shown.get(key)?.p ?? 1)) glow(polyD(ln), v);
    }
    else if (e.t === 'zone') {
      const [x0, x1] = pieceRange(fig, e.f, e.i);
      flashes.push(`<rect x="${f2(fr.sx(x0))}" y="${f2(fr.top)}" width="${f2(fr.sx(x1) - fr.sx(x0))}" height="${f2(fr.bottom - fr.top)}" fill="${PULSE}" fill-opacity="${f2(0.2 * v)}" stroke="${PULSE}" stroke-opacity="${f2(0.8 * v)}" stroke-width="1.5"/>`);
    } else if (e.t === 'pt') {
      const [qx, qy] = P(e.p);
      flashes.push(`<circle cx="${f2(qx)}" cy="${f2(qy)}" r="${f2(5 + 6 * v)}" fill="${PULSE}" fill-opacity="${f2(0.25 * v)}" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="1.6"/>`);
    } else if (e.t === 'tan') glow(polyD(tanSeg(e.p)), v, 2);
    else if (e.t === 'level') glow(polyD([[fr.left, P(e.p)[1]], [fr.right, P(e.p)[1]]]), v, 1.4);
    else if (e.t === 'drop') for (const ln of dropLines(e.p)) glow(polyD(ln), v, 1.3);
    else if (e.t === 'span') glow(polyD([[fr.sx(fig.span!.x0), fr.axisY], [fr.sx(fig.span!.x1), fr.axisY]]), v, 4);
    else if (e.t === 'axes') {
      glow(polyD([[fr.left - 8, fr.axisY], [fr.right + 16, fr.axisY]]), v, 1.7);
      glow(polyD([[fr.axisX, fr.bottom + 8], [fr.axisX, fr.top - 14]]), v, 1.7);
    }
  }

  return [...layer.zones, ...layer.guides, ...layer.axes, ...layer.curves, ...layer.marks, ...layer.ticks, ...flashes, ...layer.points, ...layer.labels].join('');

  /** A coordinate that is not a tick, written by `drop`: under the x axis or left of the y axis (`flip`: the other side). */
  function coordLabel(tex: string, x: number, y: number, axis: 'x' | 'y', opacity: number, flip = false): string {
    const m = typesetMath(tex);
    const [w, h] = [m.w * TICK_SIZE, (m.h + m.d) * TICK_SIZE];
    const lx = axis === 'x' ? x - w / 2 : flip ? x + 7 : x - 7 - w;
    const top = axis === 'x' ? (flip ? y - 6 - h : y + 6) : y - h / 2;
    return `<g opacity="${f2(opacity)}">${haloMath(m, lx, top + m.h * TICK_SIZE, TICK_SIZE, PLOT_COLORS.axis)}</g>`;
  }
}

export const plot2dRenderer: FigRenderer<'plot2d'> = {
  kind: 'plot2d',
  drag: null,
  height: () => PLOT_H,
  svg: plotSvg,
  // a flash needs the axes; a point, and a line through one, also the curve the point lies on;
  // a band also its piece of curve
  basis: (fig, ents) => {
    const out = new Set<string>(['axes']);
    for (const s of ents) {
      const e = parsePlotEnt(fig, s);
      if (!e) continue;
      if (e.t === 'pt' || e.t === 'drop' || e.t === 'tan' || e.t === 'level') {
        const on = fig.pts[e.p]!.on;
        if (on && fig.curves[on]) out.add(on);
        out.add(e.p);
      } else if (e.t === 'zone') out.add(`arc(${e.f},${e.i})`);
      out.add(s);
    }
    return [...out];
  },
};
