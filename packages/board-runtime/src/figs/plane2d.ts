// plane2d: exact plane constructions (v0.8, docs/V05-ARCH.md §2.3 精确平面构图, §9.4 WP8-D; handoff
// docs/handoff/V08-0.md §3.2, §6 and docs/handoff/V08-D.md).
//
// The kernel (WP8-C) has done all the geometry: every point is built and laid out in one coordinate system (board px,
// origin bottom-left, y up, at most 520 × 360, one quantised scale), circles and curves are polylines, lines are
// clipped, and every name already has its side among the 8 compass directions. The page never constructs, intersects
// or samples; it only maps and draws:
//
//   fit          the drawing is centred in the block with PLANE_PAD around it and scaled uniformly (k ≤ 1) only when
//                the box is too small for it; y is flipped (planeFrame)
//   strokes      segments, polygons and clipped lines hand-drawn through sketch.ts (two passes, width bands, revealed
//                by arc length with the pen tip on the front); circles are sketched along the kernel's polyline at
//                curve roughness, implicit curves are kernel data and drawn exactly; angle arcs and right-angle squares
//                are exact
//   entities     a point (`A`: dot, then its name), an item by name (`AB` `ABC` `c1` `k` `th`), an edge of a polygon
//                (`AB`, drawn on its own when the polygon is not shown), `axes`, `all`; with a label (circle, curve,
//                line) the shape takes the first 70 % of the reveal and the label the last 30 %
//   fig.mark     right (a small square at the vertex), arc (an arc with a light wedge), equal (ticks across the
//                middle of both segments) and parallel (chevrons along both, pointing the same way); the n-th distinct
//                equal / parallel mark of a figure gets n ticks / chevrons (at most 3), so pairs stay told apart
//   fig.meas     a value beside a point (opposite its name), at the middle of a segment (the side and place along it
//                that cross the fewest lines and names) or on the bisector of an angle item
//   fig.pulse    a glow along the entity (two blinks, nothing left behind)
//
// Pure: same (fig, ops, box) → same string; nothing is kept between frames.
import type { AnyFig, LabelSide, MarkRel, PlaneFig, PlaneItem, Run } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { mathMarkup, typesetMath, type MathSvg } from '../typeset';
import { clamp, clamp01, easeOut, esc, f2 } from '../util';
import { labelBox } from './diagram';
import { HALO, INK, PULSE, boardText, haloMath, measureRuns, nameLabel, type Pt } from './draw';
import { ROUGH, exactStroke, sketchArrow, sketchD, sketchLine, sketchPolygon, sketchSvg, type Stroke } from './sketch';
import type { FigBox, FigOps, FigRenderer } from './registry';

/** room around the drawing in the block (names on the outer sides, meas boxes, the axis arrow heads) */
export const PLANE_PAD = 24;
export const PLANE_COLORS = { ink: INK, axis: '#3b455c', mark: '#d9480f', meas: '#0b7285', pulse: PULSE } as const;
/** size of a point name (italic serif, as on solids and diagrams) and of the box it is placed by */
export const NAME_SIZE = 17;
export const LABEL_SIZE = 16;
const MEAS_SIZE = 14;
const TICK_SIZE = 12;
/** share of an entity's reveal that draws the shape when it has a label */
const SHAPE_SHARE = 0.7;

export type PlaneEnt = { t: 'pt'; name: string } | { t: 'item'; name: string } | { t: 'edge'; a: string; b: string } | { t: 'axes' };

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

const POINT_RUN = /^(?:[A-Z]\d*'*)+$/; // primes: the moved copy of a vertex in an unfolded net (D')
const splitPoints = (s: string): string[] | null => (POINT_RUN.test(s) ? s.match(/[A-Z]\d*'*/g) : null);
const entKey = (e: PlaneEnt): string => (e.t === 'pt' ? `pt:${e.name}` : e.t === 'item' ? `item:${e.name}` : e.t === 'edge' ? `edge:${[e.a, e.b].sort().join(',')}` : 'axes');

/** Parses an entity string against the figure; `all` expands to the axes, every item and every point. Unknown → []. */
export function parsePlaneEnts(fig: PlaneFig, s: string): PlaneEnt[] {
  if (s === 'all') return [...(fig.axes ? [{ t: 'axes' as const }] : []), ...Object.keys(fig.items).map((name) => ({ t: 'item' as const, name })), ...Object.keys(fig.pts).map((name) => ({ t: 'pt' as const, name }))];
  if (s === 'axes') return fig.axes ? [{ t: 'axes' }] : [];
  if (fig.items[s]) return [{ t: 'item', name: s }];
  if (fig.pts[s]) return [{ t: 'pt', name: s }];
  const run = splitPoints(s);
  if (run?.length === 2 && fig.pts[run[0]!] && fig.pts[run[1]!]) {
    // a seg / line item written backwards, else an edge of a polygon
    for (const [name, it] of Object.entries(fig.items)) if ((it.kind === 'seg' || it.kind === 'line') && it.pts[0] === run[1] && it.pts[1] === run[0]) return [{ t: 'item', name }];
    return [{ t: 'edge', a: run[0]!, b: run[1]! }];
  }
  return [];
}

export const plane2dHeight = (fig: PlaneFig): number => Math.round(fig.h + 2 * PLANE_PAD);

export interface PlaneFrame {
  /** uniform scale of the kernel's px into the block (1 unless the box is too small) */
  k: number;
  left: number;
  top: number;
  /** figure px (y up) → block coordinates (y down) */
  map(p: readonly [number, number]): Pt;
  /** maths coordinates → block coordinates (through `fig.window`) */
  math(x: number, y: number): Pt;
}

export function planeFrame(fig: PlaneFig, box: { w: number; h: number }): PlaneFrame {
  const fit = (room: number, size: number): number => (size > 0 ? room / size : 1);
  const k = clamp(Math.min(1, fit(box.w - 2 * PLANE_PAD, fig.w), fit(box.h - 2 * PLANE_PAD, fig.h)), 0.1, 1);
  const left = (box.w - k * fig.w) / 2;
  const top = (box.h - k * fig.h) / 2;
  const map = ([x, y]: readonly [number, number]): Pt => [left + k * x, top + k * (fig.h - y)];
  const win = fig.window;
  const math = (x: number, y: number): Pt => map([((x - win.x0) / (win.x1 - win.x0 || 1)) * fig.w, ((y - win.y0) / (win.y1 - win.y0 || 1)) * fig.h]);
  return { k, left, top, map, math };
}

/** Width and height of the box a point's name is placed by: one italic capital, a smaller subscript per digit. */
export function nameSize(name: string): { w: number; h: number } {
  const primes = name.length - name.replace(/'+$/, '').length;
  const digits = name.length - 1 - primes;
  return { w: 12 + 7 * digits + 5 * primes, h: 16 };
}

/** The box of a point's name in block coordinates: on the kernel's side of the dot, LABEL_GAP away (diagram.ts). */
export function pointLabelBox(fig: PlaneFig, fr: PlaneFrame, name: string): Box {
  const p = fig.pts[name]!;
  const { w, h } = nameSize(name);
  const at = fr.map([p.x, p.y]);
  const { x, y } = labelBox(p.side === 'c' ? 'ne' : p.side, at, w, h);
  return { x, y, w, h };
}

/** Whether the segment ab crosses (or lies in) the box; Liang–Barsky. */
export function segHitsBox(a: Pt, b: Pt, box: Box): boolean {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  let [t0, t1] = [0, 1];
  for (const [p, q] of [[-dx, a[0] - box.x], [dx, box.x + box.w - a[0]], [-dy, a[1] - box.y], [dy, box.y + box.h - a[1]]] as const) {
    if (p === 0) {
      if (q < 0) return false;
      continue;
    }
    const t = q / p;
    if (p < 0) t0 = Math.max(t0, t);
    else t1 = Math.min(t1, t);
    if (t0 > t1) return false;
  }
  return true;
}

export const boxesOverlap = (a: Box, b: Box): boolean => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

const unit = (a: Pt, b: Pt): Pt => {
  const n = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
  return [(b[0] - a[0]) / n, (b[1] - a[1]) / n];
};
const dist = (a: Pt, b: Pt): number => Math.hypot(b[0] - a[0], b[1] - a[1]);

/** The two arms of the angle at V (unit vectors) and the signed turn from the first to the second (|d| ≤ π). */
function arms(P: Pt, V: Pt, Q: Pt): { u1: Pt; u2: Pt; a1: number; d: number; reach: number } {
  const [u1, u2] = [unit(V, P), unit(V, Q)];
  const a1 = Math.atan2(u1[1], u1[0]);
  let d = Math.atan2(u2[1], u2[0]) - a1;
  while (d > Math.PI) d -= 2 * Math.PI;
  while (d < -Math.PI) d += 2 * Math.PI;
  return { u1, u2, a1, d, reach: Math.min(dist(V, P), dist(V, Q)) };
}

function arcPts(V: Pt, r: number, a1: number, d: number): Pt[] {
  const n = Math.max(6, Math.ceil(Math.abs(d) / (Math.PI / 24)));
  return Array.from({ length: n + 1 }, (_, i) => [V[0] + r * Math.cos(a1 + (d * i) / n), V[1] + r * Math.sin(a1 + (d * i) / n)] as Pt);
}

/** A right-angle square at V between the arms towards P and Q (block coordinates). */
export function rightSquare(P: Pt, V: Pt, Q: Pt): Pt[] {
  const { u1, u2, reach } = arms(P, V, Q);
  const s = clamp(reach * 0.25, 7, 12);
  return [[V[0] + u1[0] * s, V[1] + u1[1] * s], [V[0] + (u1[0] + u2[0]) * s, V[1] + (u1[1] + u2[1]) * s], [V[0] + u2[0] * s, V[1] + u2[1] * s]];
}

/** The arc of the (smaller) angle PVQ, radius by the shorter arm. */
export function angleArc(P: Pt, V: Pt, Q: Pt, grow = 0): { pts: Pt[]; r: number; mid: number } {
  const { a1, d, reach } = arms(P, V, Q);
  const r = clamp(reach * 0.3, 12, 22) + grow;
  return { pts: arcPts(V, r, a1, d), r, mid: a1 + d / 2 };
}

/** Block coordinates of the named points of an item (only those the figure has). */
const ptsOf = (fig: PlaneFig, fr: PlaneFrame, names: readonly string[]): Pt[] => names.filter((n) => fig.pts[n]).map((n) => fr.map([fig.pts[n]!.x, fig.pts[n]!.y]));

/** The strokes of an item (block coordinates); null when there is nothing to draw. `seed` keeps its wobble. */
export function itemStrokes(fig: PlaneFig, item: PlaneItem, fr: PlaneFrame, seed: string): Stroke[] | null {
  const P = ptsOf(fig, fr, item.pts);
  switch (item.kind) {
    case 'seg':
      return P.length === 2 ? sketchLine(P, seed, { roughness: 0.6, bowing: 0.4, width: 1.8 }) : null;
    case 'poly':
      return P.length >= 3 ? sketchPolygon(P, seed, { roughness: 0.7, bowing: 0.4, width: 1.9 }) : null;
    case 'line': {
      const ends = item.path[0];
      return ends && ends.length >= 2 ? sketchLine([fr.map(ends[0]!), fr.map(ends[ends.length - 1]!)], seed, { roughness: 0.5, bowing: 0.3, width: 1.7 }) : null;
    }
    case 'sector': {
      // the lateral net of a cone / frustum (2026-12): the kernel's outline, straight pieces and arcs in one ring
      const ring = item.path[0];
      return ring && ring.length >= 3 ? sketchLine(ring.map((p) => fr.map(p)), seed, { roughness: ROUGH.curve, bowing: 0.2, width: 1.9 }) : null;
    }
    case 'circ': {
      const ring = item.path[0];
      return ring && ring.length >= 3 ? sketchLine(ring.map((p) => fr.map(p)), seed, { roughness: ROUGH.curve, bowing: 0.2, width: 1.8 }) : null;
    }
    case 'curve': {
      // kernel data: the zero set exactly as computed, one stroke per polyline, no wobble
      const out = item.path.flatMap((line) => exactStroke(line.map((p) => fr.map(p)), 2));
      return out.length ? out : null;
    }
    case 'angle': {
      if (P.length !== 3) return null;
      return exactStroke(item.right ? rightSquare(P[0]!, P[1]!, P[2]!) : angleArc(P[0]!, P[1]!, P[2]!).pts, 1.5);
    }
  }
}

/** Strokes of one polygon edge drawn on its own. */
const edgeStrokes = (fig: PlaneFig, fr: PlaneFrame, a: string, b: string): Stroke[] | null => {
  const P = ptsOf(fig, fr, [a, b]);
  return P.length === 2 ? sketchLine(P, `pl-edge-${[a, b].sort().join('')}`, { roughness: 0.6, bowing: 0.4, width: 1.9 }) : null;
};

/** Markup of a label's runs with a halo, top-left at (x, y). */
function runsLabel(runs: readonly Run[], x: number, y: number, opacity: number, attr: string): string {
  const b = measureRuns(runs, LABEL_SIZE);
  const base = y + b.h;
  let cx = x;
  let out = '';
  for (const r of runs) {
    if (r.t === 'math') {
      const m: MathSvg = typesetMath(r.s);
      out += haloMath(m, cx, base, LABEL_SIZE, PLANE_COLORS.ink);
      cx += m.w * LABEL_SIZE;
    } else {
      out += boardText(r.s, cx, base, LABEL_SIZE, PLANE_COLORS.ink, ` stroke="${HALO}" stroke-width="3.5" stroke-linejoin="round" paint-order="stroke"`);
      cx += measureRuns([r], LABEL_SIZE).w;
    }
  }
  return `<g ${attr} opacity="${f2(opacity)}">${out}</g>`;
}

/** The box of an item's label (circle, curve, line), block coordinates; null without a label. */
export function itemLabelBox(item: PlaneItem, fr: PlaneFrame): Box | null {
  if (!item.label?.length || !item.at) return null;
  const b = measureRuns(item.label, LABEL_SIZE);
  const [w, h] = [b.w, b.h + b.d];
  const { x, y } = labelBox(item.side ?? 'ne', fr.map(item.at), w, h);
  return { x, y, w, h };
}

interface Shown {
  ent: PlaneEnt;
  p: number;
}

interface PlaneState {
  shown: Map<string, Shown>;
  marks: Map<string, { rel: MarkRel; pts: string[]; p: number }>;
  meas: Map<string, { ent: PlaneEnt; tex: string; p: number }>;
  pulses: { ent: PlaneEnt; v: number }[];
}

function planeState(fig: PlaneFig, ops: FigOps): PlaneState {
  const st: PlaneState = { shown: new Map(), marks: new Map(), meas: new Map(), pulses: [] };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents)
        for (const ent of parsePlaneEnts(fig, s)) {
          const key = entKey(ent);
          st.shown.set(key, { ent, p: Math.max(st.shown.get(key)?.p ?? 0, p) });
        }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0) for (const s of op.ents) for (const ent of parsePlaneEnts(fig, s)) st.pulses.push({ ent, v });
    } else if (op.k === 'fig.mark') {
      if (!op.pts.every((n) => fig.pts[n])) continue;
      const key = `${op.rel}:${markKey(op.rel, op.pts)}`;
      st.marks.set(key, { rel: op.rel, pts: op.pts, p: Math.max(st.marks.get(key)?.p ?? 0, p) });
    } else if (op.k === 'fig.meas') {
      for (const s of op.ents) {
        const ent = parsePlaneEnts(fig, s)[0];
        if (ent && ent.t !== 'axes') st.meas.set(entKey(ent), { ent, tex: op.tex, p });
      }
    }
  }
  return st;
}

/** The same relation however it is written: eq(AB,CD) = eq(DC,BA); rt(X,V,Y) = rt(Y,V,X). */
function markKey(rel: MarkRel, pts: readonly string[]): string {
  if (rel === 'right' || rel === 'arc') return [pts[0]!, pts[2]!].sort().join(',') + `@${pts[1]}`;
  const segs = [[pts[0]!, pts[1]!].sort().join(''), [pts[2]!, pts[3]!].sort().join('')].sort();
  return segs.join('|');
}

/** Markup of the relation marks; equal / parallel marks are numbered per kind in the order they first appear. */
function marksSvg(fig: PlaneFig, fr: PlaneFrame, st: PlaneState): string {
  const C = PLANE_COLORS;
  const P = (n: string): Pt => fr.map([fig.pts[n]!.x, fig.pts[n]!.y]);
  const count = { equal: 0, parallel: 0 };
  let out = '';
  for (const m of st.marks.values()) {
    const e = easeOut(m.p);
    if (m.rel === 'right') {
      out += `<g data-mark="right">${sketchSvg(exactStroke(rightSquare(P(m.pts[0]!), P(m.pts[1]!), P(m.pts[2]!)), 1.6), e, C.mark)}</g>`;
    } else if (m.rel === 'arc') {
      const V = P(m.pts[1]!);
      const arc = angleArc(P(m.pts[0]!), V, P(m.pts[2]!), 3);
      const wedge = `M${f2(V[0])} ${f2(V[1])}` + arc.pts.map(([x, y]) => `L${f2(x)} ${f2(y)}`).join('') + 'Z';
      out += `<g data-mark="arc"><path d="${wedge}" fill="${C.mark}" fill-opacity="${f2(0.14 * e)}" stroke="none"/>${sketchSvg(exactStroke(arc.pts, 1.6), e, C.mark)}</g>`;
    } else if (m.pts.length === 4) {
      const n = Math.min(3, ++count[m.rel === 'equal' ? 'equal' : 'parallel']);
      const [a, b, c, d] = m.pts.map(P) as [Pt, Pt, Pt, Pt];
      const t1 = unit(a, b);
      let t2 = unit(c, d);
      if (t1[0] * t2[0] + t1[1] * t2[1] < 0) t2 = [-t2[0], -t2[1]]; // parallel chevrons point the same way
      const ss: Stroke[] = [];
      for (const [p, q, t] of [[a, b, t1], [c, d, t2]] as const) {
        const mid: Pt = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
        for (let i = 0; i < n; i++) {
          const o = (i - (n - 1) / 2) * 4.5; // spread along the segment
          const [cx, cy] = [mid[0] + t[0] * o, mid[1] + t[1] * o];
          if (m.rel === 'equal') ss.push(...exactStroke([[cx - t[1] * 6, cy + t[0] * 6], [cx + t[1] * 6, cy - t[0] * 6]], 1.6));
          else ss.push(...exactStroke([[cx - t[0] * 4 - t[1] * 4.5, cy - t[1] * 4 + t[0] * 4.5], [cx + t[0] * 2, cy + t[1] * 2], [cx - t[0] * 4 + t[1] * 4.5, cy - t[1] * 4 - t[0] * 4.5]], 1.6));
        }
      }
      out += `<g data-mark="${m.rel}">${sketchSvg(ss, e, C.mark)}</g>`;
    }
  }
  return out;
}

/** The two block points of a segment-like entity (seg / line item, edge), or null. */
function segEnds(fig: PlaneFig, fr: PlaneFrame, ent: PlaneEnt): [Pt, Pt] | null {
  const names = ent.t === 'edge' ? [ent.a, ent.b] : ent.t === 'item' && (fig.items[ent.name]?.kind === 'seg' || fig.items[ent.name]?.kind === 'line') ? fig.items[ent.name]!.pts : null;
  if (!names) return null;
  const P = ptsOf(fig, fr, names);
  return P.length === 2 ? [P[0]!, P[1]!] : null;
}

const OPPOSITE: Record<LabelSide, LabelSide> = { n: 's', ne: 'sw', e: 'w', se: 'nw', s: 'n', sw: 'ne', w: 'e', nw: 'se', c: 'c' };
/** unit steps of the compass sides in block coordinates (y down) */
const COMPASS: Record<LabelSide, Pt> = { n: [0, -1], ne: [1, -1], e: [1, 0], se: [1, 1], s: [0, 1], sw: [-1, 1], w: [-1, 0], nw: [-1, -1], c: [0, 0] };

/** Where a meas box goes (top-left), given what is drawn (`lines`) and the boxes already taken (`busy`). */
function measSpot(fig: PlaneFig, fr: PlaneFrame, ent: PlaneEnt, w: number, h: number, lines: readonly [Pt, Pt][], busy: readonly Box[], mid: PlaneFig = fig): Box | null {
  const score = (b: Box): number => lines.filter(([p, q]) => segHitsBox(p, q, b)).length * 10 + busy.filter((o) => boxesOverlap(o, b)).length * 10;
  if (ent.t === 'pt') {
    const p = fig.pts[ent.name];
    if (!p) return null;
    const at = fr.map([p.x, p.y]);
    const first = OPPOSITE[p.side] === 'c' ? 'se' : OPPOSITE[p.side];
    let best: Box | null = null;
    let bestScore = Infinity;
    // next to the dot on the side opposite its name first; at a crowded point (a midpoint on a side, say) one step
    // further out, past the name
    for (const far of [0, 20])
      for (const side of [first, 'se', 'sw', 'ne', 'nw', 'e', 'w', 's', 'n'] as LabelSide[]) {
        const [dx, dy] = COMPASS[side];
        const { x, y } = labelBox(side, [at[0] + dx * far, at[1] + dy * far], w, h);
        const b = { x, y, w, h };
        const s = score(b) + (side === first ? 0 : 1) + (far ? 3 : 0);
        if (s < bestScore) [best, bestScore] = [b, s];
      }
    return best;
  }
  if (ent.t === 'item' && fig.items[ent.name]?.kind === 'angle') {
    const P = ptsOf(fig, fr, fig.items[ent.name]!.pts);
    if (P.length !== 3) return null;
    const arc = angleArc(P[0]!, P[1]!, P[2]!);
    const r = arc.r + 6 + Math.hypot(w, h) / 2;
    const [cx, cy] = [P[1]![0] + r * Math.cos(arc.mid), P[1]![1] + r * Math.sin(arc.mid)];
    return { x: cx - w / 2, y: cy - h / 2, w, h };
  }
  const ends = segEnds(fig, fr, ent);
  if (!ends) return null;
  const [a, b] = ends;
  const L = dist(a, b) || 1;
  let [nx, ny] = [-(b[1] - a[1]) / L, (b[0] - a[0]) / L];
  // away from the middle of the figure first
  const cs = Object.values(mid.pts).map((p) => fr.map([p.x, p.y]));
  const [mx, my] = cs.length ? [cs.reduce((s, p) => s + p[0], 0) / cs.length, cs.reduce((s, p) => s + p[1], 0) / cs.length] : [0, 0];
  if (nx * ((a[0] + b[0]) / 2 - mx) + ny * ((a[1] + b[1]) / 2 - my) < 0) [nx, ny] = [-nx, -ny];
  const off = 5 + (Math.abs(nx) * w) / 2 + (Math.abs(ny) * h) / 2;
  let best: Box | null = null;
  let bestScore = Infinity;
  for (const [side, along, cost] of [[1, 0.5, 0], [-1, 0.5, 2], [1, 0.35, 3], [1, 0.65, 3], [-1, 0.35, 5], [-1, 0.65, 5]] as const) {
    const [cx, cy] = [a[0] + (b[0] - a[0]) * along + nx * off * side, a[1] + (b[1] - a[1]) * along + ny * off * side];
    const box = { x: cx - w / 2, y: cy - h / 2, w, h };
    const s = score(box) + cost;
    if (s < bestScore) [best, bestScore] = [box, s];
  }
  return best;
}

/** The straight pieces of everything shown (for meas placement and the label tests), block coordinates. */
export function shownLines(fig: PlaneFig, fr: PlaneFrame, ents: Iterable<PlaneEnt>): [Pt, Pt][] {
  const out: [Pt, Pt][] = [];
  for (const ent of ents) {
    if (ent.t === 'edge') {
      const e = segEnds(fig, fr, ent);
      if (e) out.push(e);
    } else if (ent.t === 'item') {
      const it = fig.items[ent.name];
      if (!it) continue;
      if (it.kind === 'seg' || it.kind === 'line') {
        const e = it.kind === 'line' && it.path[0]?.length ? ([fr.map(it.path[0][0]!), fr.map(it.path[0][it.path[0].length - 1]!)] as [Pt, Pt]) : segEnds(fig, fr, ent);
        if (e) out.push(e);
      } else if (it.kind === 'poly') {
        const P = ptsOf(fig, fr, it.pts);
        P.forEach((p, i) => out.push([p, P[(i + 1) % P.length]!]));
      } else if (it.kind === 'circ' || it.kind === 'curve' || it.kind === 'sector') {
        for (const line of it.path) for (let i = 1; i < line.length; i++) out.push([fr.map(line[i - 1]!), fr.map(line[i]!)]);
      }
    }
  }
  return out;
}

/** Axes, ticks and their labels, revealed x first then y (`p`), ticks fading in over the second half. */
function axesSvg(fig: PlaneFig, fr: PlaneFrame, p: number): string {
  const C = PLANE_COLORS;
  const w = fig.window;
  const [x0, x1, y0, y1] = [w.x0, w.x1, w.y0, w.y1];
  const oy = clamp(0, y0, y1);
  const ox = clamp(0, x0, x1);
  const [xs, xe] = [fr.math(x0, oy), fr.math(x1, oy)];
  const [ys, ye] = [fr.math(ox, y0), fr.math(ox, y1)];
  const xEnd: Pt = [xe[0] + 14, xe[1]];
  const yEnd: Pt = [ye[0], ye[1] - 12];
  const [px, py, pl] = [clamp01(p * 2), clamp01(p * 2 - 0.5), clamp01(p * 2 - 1)];
  let out = sketchSvg(sketchArrow([xs, xEnd], 'pl-axis-x', { roughness: ROUGH.axis, bowing: 0.3, width: 1.6 }, 8), easeOut(px), C.axis, { extra: ' data-axis="x"' });
  out += sketchSvg(sketchArrow([ys, yEnd], 'pl-axis-y', { roughness: ROUGH.axis, bowing: 0.3, width: 1.6 }, 8), easeOut(py), C.axis, { extra: ' data-axis="y"' });
  if (pl <= 0) return out;
  const O = fr.math(ox, oy);
  for (const t of fig.xticks) {
    const [x, y] = fr.math(t.v, oy);
    const m = typesetMath(t.tex);
    out += `<line x1="${f2(x)}" y1="${f2(y - 3)}" x2="${f2(x)}" y2="${f2(y)}" stroke="${C.axis}" stroke-width="1.3" opacity="${f2(pl)}"/>`;
    out += `<g opacity="${f2(pl)}">${haloMath(m, x - (m.w * TICK_SIZE) / 2, y + 5 + m.h * TICK_SIZE, TICK_SIZE, C.axis, ` data-tick="x${t.v}"`)}</g>`;
  }
  for (const t of fig.yticks) {
    const [x, y] = fr.math(ox, t.v);
    const m = typesetMath(t.tex);
    out += `<line x1="${f2(x)}" y1="${f2(y)}" x2="${f2(x + 3)}" y2="${f2(y)}" stroke="${C.axis}" stroke-width="1.3" opacity="${f2(pl)}"/>`;
    out += `<g opacity="${f2(pl)}">${haloMath(m, x - 5 - m.w * TICK_SIZE, y + ((m.h - m.d) * TICK_SIZE) / 2, TICK_SIZE, C.axis, ` data-tick="y${t.v}"`)}</g>`;
  }
  out += nameLabel('x', xEnd[0] - 2, xEnd[1] + 13, pl, 16, C.axis) + nameLabel('y', yEnd[0] - 12, yEnd[1] + 3, pl, 16, C.axis) + nameLabel('O', O[0] - 10, O[1] + 11, pl, 15, C.axis);
  return out;
}

/** SVG markup of the construction in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function plane2dSvg(fig: PlaneFig, ops: FigOps, box: { w: number; h: number; fitFrom?: AnyFig }): string {
  // v1.1: with a live answer's additions merged in, the middle values move away from is the lesson figure's
  const mid = box.fitFrom?.kind === 'plane2d' ? box.fitFrom : fig;
  const C = PLANE_COLORS;
  const fr = planeFrame(fig, box);
  const st = planeState(fig, ops);
  const layer = { axes: '', flashes: [] as string[], shapes: [] as string[], points: [] as string[], labels: [] as string[], meas: [] as string[] };
  const P = (n: string): Pt => fr.map([fig.pts[n]!.x, fig.pts[n]!.y]);
  const shownPolys = Object.entries(fig.items).filter(([name, it]) => (it.kind === 'poly' || it.kind === 'sector') && st.shown.has(`item:${name}`)).map(([, it]) => it);
  const isPolyEdge = (a: string, b: string): boolean => shownPolys.some(({ pts: ps, arcs }) => ps.some((x, i) => { const y = ps[(i + 1) % ps.length]!; return !arcs?.includes(i) && ((x === a && y === b) || (x === b && y === a)); }));

  // declaration order, whatever order the ops showed things in: axes, items, edges, points
  const axes = st.shown.get('axes');
  if (axes) layer.axes = `<g data-ent="axes">${axesSvg(fig, fr, axes.p)}</g>`;
  for (const [name, item] of Object.entries(fig.items)) {
    const s = st.shown.get(`item:${name}`);
    if (!s) continue;
    const ss = itemStrokes(fig, item, fr, `pl-${name}`);
    const lb = itemLabelBox(item, fr);
    const ps = lb ? clamp01(s.p / SHAPE_SHARE) : s.p;
    if (ss) layer.shapes.push(`<g data-ent="${esc(name)}">${sketchSvg(ss, easeOut(ps), C.ink)}</g>`);
    if (lb && item.label) {
      const pl = clamp01((s.p - SHAPE_SHARE) / (1 - SHAPE_SHARE));
      if (pl > 0) layer.labels.push(runsLabel(item.label, lb.x, lb.y, pl, `data-ent-label="${esc(name)}"`));
    }
  }
  for (const s of st.shown.values()) {
    if (s.ent.t !== 'edge' || isPolyEdge(s.ent.a, s.ent.b)) continue;
    const ss = edgeStrokes(fig, fr, s.ent.a, s.ent.b);
    if (ss) layer.shapes.push(`<g data-ent="${s.ent.a}${s.ent.b}">${sketchSvg(ss, easeOut(s.p), C.ink)}</g>`);
  }
  const labelBoxes: Box[] = [];
  for (const name of Object.keys(fig.pts)) {
    const s = st.shown.get(`pt:${name}`);
    if (!s) continue;
    const [x, y] = P(name);
    const lb = pointLabelBox(fig, fr, name);
    labelBoxes.push(lb);
    layer.points.push(`<g data-ent="${esc(name)}"><circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(2.6 * easeOut(clamp01(s.p * 2)))}" fill="${C.ink}"/>${nameLabel(name, lb.x + lb.w / 2, lb.y + lb.h / 2, clamp01(s.p * 2 - 0.4), NAME_SIZE)}</g>`);
  }

  // values: beside what they measure, clear of the drawn lines and the names
  const lines = shownLines(fig, fr, [...[...st.shown.values()].map((s) => s.ent)]);
  const busy = [...labelBoxes];
  for (const m of st.meas.values()) {
    const t = typesetMath(m.tex);
    const [bw, bh] = [t.w * MEAS_SIZE, (t.h + t.d) * MEAS_SIZE];
    const spot = measSpot(fig, fr, m.ent, bw + 6, bh + 4, lines, busy, mid);
    if (!spot) continue;
    busy.push(spot);
    const dy = (1 - easeOut(m.p)) * 4;
    layer.meas.push(
      `<g data-meas="" opacity="${f2(clamp01(m.p * 1.5))}"><rect x="${f2(spot.x)}" y="${f2(spot.y - dy)}" width="${f2(spot.w)}" height="${f2(spot.h)}" rx="4" fill="${HALO}" fill-opacity="0.88"/>` +
        mathMarkup(t, spot.x + 3, spot.y - dy + 2 + t.h * MEAS_SIZE, MEAS_SIZE, C.meas) + '</g>',
    );
  }

  // flashes: a glow along the entity, under the ink
  for (const { ent, v } of st.pulses) {
    const glow = (d: string, w = 1.8): void => void layer.flashes.push(`<path d="${d}" fill="none" stroke="${C.pulse}" stroke-width="${f2(w + 5 + 6 * v)}" stroke-opacity="${f2(0.28 * v)}" stroke-linecap="round" stroke-linejoin="round"/>`);
    if (ent.t === 'pt') {
      const [x, y] = P(ent.name);
      layer.flashes.push(`<circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(5 + 6 * v)}" fill="${C.pulse}" fill-opacity="${f2(0.25 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="1.6"/>`);
    } else if (ent.t === 'edge') {
      const ss = edgeStrokes(fig, fr, ent.a, ent.b);
      if (ss) glow(sketchD(ss));
    } else if (ent.t === 'item') {
      const it = fig.items[ent.name]!;
      if (it.kind === 'angle') {
        const Q = ptsOf(fig, fr, it.pts);
        if (Q.length === 3) {
          const arc = angleArc(Q[0]!, Q[1]!, Q[2]!, 2);
          layer.flashes.push(`<path d="M${f2(Q[1]![0])} ${f2(Q[1]![1])}${arc.pts.map(([x, y]) => `L${f2(x)} ${f2(y)}`).join('')}Z" fill="${C.pulse}" fill-opacity="${f2(0.35 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="1.5"/>`);
        }
      } else {
        const ss = itemStrokes(fig, it, fr, `pl-${ent.name}`);
        if (ss) glow(sketchD(ss));
      }
    } else {
      const w = fig.window;
      const [oy, ox] = [clamp(0, w.y0, w.y1), clamp(0, w.x0, w.x1)];
      const [a, b, c, d] = [fr.math(w.x0, oy), fr.math(w.x1, oy), fr.math(ox, w.y0), fr.math(ox, w.y1)];
      glow(`M${f2(a[0])} ${f2(a[1])}L${f2(b[0] + 14)} ${f2(b[1])}M${f2(c[0])} ${f2(c[1])}L${f2(d[0])} ${f2(d[1] - 12)}`, 1.6);
    }
  }

  return `<g data-plane2d="" aria-label="${esc('平面构图')}">${layer.axes}${layer.flashes.join('')}${layer.shapes.join('')}${marksSvg(fig, fr, st)}${layer.points.join('')}${layer.labels.join('')}${layer.meas.join('')}</g>`;
}

export const plane2dRenderer: FigRenderer<'plane2d'> = {
  kind: 'plane2d',
  drag: null,
  height: (fig) => plane2dHeight(fig),
  svg: (fig, ops, box: FigBox) => plane2dSvg(fig, ops, box),
  // what a flash needs on the board: the entity, the points it stands on, and the axes under an analytic figure
  basis: (fig, ents) => {
    const out = new Set<string>();
    for (const s of ents) {
      if (s === 'all') {
        out.add('all');
        continue;
      }
      for (const ent of parsePlaneEnts(fig, s)) {
        if (ent.t === 'axes') out.add('axes');
        else if (ent.t === 'pt') out.add(ent.name);
        else if (ent.t === 'edge') [`${ent.a}${ent.b}`, ent.a, ent.b].forEach((x) => out.add(x));
        else [ent.name, ...fig.items[ent.name]!.pts].forEach((x) => out.add(x));
      }
      if (fig.axes) out.add('axes');
    }
    return [...out];
  },
};
