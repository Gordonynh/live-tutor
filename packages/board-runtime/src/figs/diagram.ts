// diagram: sketches (v0.5, docs/V05-ARCH.md §2.3.3; OPS §7, §8). The kernel has already normalised the
// whole drawing into one coordinate system (≤ 496 × 240 board px, origin bottom-left, y up) and chosen
// the side of every label; the client only flips y, centres the drawing in the block and draws.
//
// Entities: an item name (`car`, with its label), a point name (`A`: the dot and its name), `all`
// (every item and point in declaration order). A small 示意 sits in the top right corner from the
// first op on: a sketch is never to scale. With a label, the shape takes the first 70 % of an
// entity's reveal and the label the last 30 % (OPS §7.5).
import type { DiagramFig, DiagramItem, LabelSide, Run } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { typesetMath, type MathSvg } from '../typeset';
import { clamp01, easeOut, f2 } from '../util';
import { HALO, INK, PULSE, boardText, haloMath, measureRuns, nameLabel, type Pt } from './draw';
import { ROUGH, exactStroke, sketchArrow, sketchD, sketchEllipse, sketchLine, sketchPolygon, sketchRect, sketchSvg, type Stroke } from './sketch';
import type { FigOps, FigRenderer } from './registry';

/** room above and below the drawing (labels, the 示意 tag) */
export const DIAGRAM_PAD = 28;
export const DIAGRAM_MIN_H = 96;
export const LABEL_SIZE = 16;
/** gap between a label's anchor and its box */
export const LABEL_GAP = 4;
const SCHEMATIC = '示意';
const SCHEMATIC_COLOR = '#868e96';
const SHAPE = INK;

export type DiagramEnt = { t: 'item'; name: string } | { t: 'pt'; name: string };

/** Parses an entity string; `all` expands to every item and point. Unknown names give []. */
export function parseDiagramEnts(fig: DiagramFig, s: string): DiagramEnt[] {
  if (s === 'all') return [...Object.keys(fig.items).map((name) => ({ t: 'item' as const, name })), ...Object.keys(fig.pts).map((name) => ({ t: 'pt' as const, name }))];
  if (fig.items[s]) return [{ t: 'item', name: s }];
  if (fig.pts[s]) return [{ t: 'pt', name: s }];
  return [];
}

export const diagramHeight = (fig: DiagramFig): number => Math.max(DIAGRAM_MIN_H, Math.ceil(fig.h + 2 * DIAGRAM_PAD));

export interface DiagramFrame {
  /** figure coordinates (y up) → block coordinates (y down) */
  map(p: readonly [number, number]): Pt;
  left: number;
  top: number;
}

export function diagramFrame(fig: DiagramFig, box: { w: number; h: number }): DiagramFrame {
  const left = (box.w - fig.w) / 2;
  const top = (box.h - fig.h) / 2;
  return { map: ([x, y]) => [left + x, top + fig.h - y], left, top };
}

/**
 * Top-left corner of a `w × h` label box placed on `side` of the anchor (block coordinates): c centred
 * on it, n above, ne above right, e right, … with `LABEL_GAP` between the anchor and the box.
 */
export function labelBox(side: LabelSide, at: Pt, w: number, h: number): { x: number; y: number } {
  const g = LABEL_GAP;
  const [ax, ay] = at;
  const hx = side.includes('e') ? ax + g : side.includes('w') ? ax - g - w : ax - w / 2;
  const vy = side === 'c' ? ay - h / 2 : side.startsWith('n') ? ay - g - h : side.startsWith('s') ? ay + g : ay - h / 2;
  return { x: hx, y: vy };
}

/** Markup of a label's runs with a halo, top-left at (x, y). */
function labelMarkup(runs: readonly Run[], x: number, y: number, opacity: number): string {
  const box = measureRuns(runs, LABEL_SIZE);
  const base = y + box.h;
  let cx = x;
  let out = '';
  for (const r of runs) {
    if (r.t === 'math') {
      const m: MathSvg = typesetMath(r.s);
      out += haloMath(m, cx, base, LABEL_SIZE, INK);
      cx += m.w * LABEL_SIZE;
    } else {
      out += boardText(r.s, cx, base, LABEL_SIZE, INK, ` stroke="${HALO}" stroke-width="3.5" stroke-linejoin="round" paint-order="stroke"`);
      cx += measureRuns([r], LABEL_SIZE).w;
    }
  }
  return `<g data-label opacity="${f2(opacity)}">${out}</g>`;
}

const unit = (a: Pt, b: Pt): Pt => {
  const n = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
  return [(b[0] - a[0]) / n, (b[1] - a[1]) / n];
};

/**
 * The strokes of an item (block coordinates), or null for a label. `seed` keeps its wobble. v0.6: hand-drawn
 * through sketch.ts — two passes, width bands, the arrow in one stroke; angle marks are exact.
 */
export function itemStrokes(item: DiagramItem, fr: DiagramFrame, seed: string): Stroke[] | null {
  const P = item.pts.map((p) => fr.map(p));
  const width = item.kind === 'angle' ? 1.4 : 1.8;
  switch (item.kind) {
    case 'box': {
      const [a, b] = [P[0]!, P[1] ?? P[0]!];
      const [x0, x1, y0, y1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[1], b[1])];
      return sketchRect(x0, y0, x1 - x0, y1 - y0, seed, { roughness: ROUGH.arc, bowing: 0.4, width });
    }
    case 'oval': {
      const [a, b] = [P[0]!, P[1] ?? P[0]!];
      return sketchEllipse((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1]), seed, { roughness: ROUGH.axis, bowing: 0.5, width });
    }
    case 'line':
      return sketchLine([P[0]!, P[1] ?? P[0]!], seed, { roughness: ROUGH.axis, bowing: 0.4, width });
    case 'arrow':
      // one stroke: shaft, first wing, back to the tip, second wing (OPS §4.5)
      return sketchArrow([P[0]!, P[1] ?? P[0]!], seed, { roughness: 0.5, bowing: 0.3, width });
    case 'poly':
      return P.length ? sketchPolygon(P, seed, { roughness: 0.7, bowing: 0.4, width }) : null;
    case 'arc':
      return P.length >= 2 ? sketchLine(P, seed, { roughness: 0.3, bowing: 0.1, width }) : null;
    case 'angle': {
      const [p, v, q] = [P[0]!, P[1]!, P[2]!];
      const [u1, u2] = [unit(v, p), unit(v, q)];
      const reach = Math.min(Math.hypot(p[0] - v[0], p[1] - v[1]), Math.hypot(q[0] - v[0], q[1] - v[1]));
      if (item.right) {
        const s = Math.max(4, Math.min(10, reach * 0.35));
        return exactStroke([[v[0] + u1[0] * s, v[1] + u1[1] * s], [v[0] + (u1[0] + u2[0]) * s, v[1] + (u1[1] + u2[1]) * s], [v[0] + u2[0] * s, v[1] + u2[1] * s]], width);
      }
      const r = Math.max(6, Math.min(16, reach * 0.4));
      const [a1, a2] = [Math.atan2(u1[1], u1[0]), Math.atan2(u2[1], u2[0])];
      let d = a2 - a1;
      while (d > Math.PI) d -= 2 * Math.PI;
      while (d < -Math.PI) d += 2 * Math.PI;
      const pts: Pt[] = [];
      for (let i = 0; i <= 12; i++) pts.push([v[0] + r * Math.cos(a1 + (d * i) / 12), v[1] + r * Math.sin(a1 + (d * i) / 12)]);
      return exactStroke(pts, width);
    }
    case 'label':
      return null;
  }
}

/** The first pass of an item's strokes as path data (flashes, halos), or null for a label. */
export function itemPath(item: DiagramItem, fr: DiagramFrame, seed: string): string | null {
  const ss = itemStrokes(item, fr, seed);
  return ss ? sketchD(ss) : null;
}

/** Where a point's name goes: 14 px from the dot, away from the centre of the drawing (NE at the centre). */
function nameSpot(fig: DiagramFig, fr: DiagramFrame, name: string): Pt {
  const [x, y] = fr.map(fig.pts[name]!);
  const [cx, cy] = fr.map([fig.w / 2, fig.h / 2]);
  let [ux, uy] = [x - cx, y - cy];
  const n = Math.hypot(ux, uy);
  [ux, uy] = n < 1e-6 ? [Math.SQRT1_2, -Math.SQRT1_2] : [ux / n, uy / n];
  return [x + ux * 14, y + uy * 14];
}

interface DiagramState {
  shown: Map<string, { ent: DiagramEnt; p: number }>;
  pulses: { ent: DiagramEnt; v: number }[];
}

function diagramState(fig: DiagramFig, ops: FigOps): DiagramState {
  const st: DiagramState = { shown: new Map(), pulses: [] };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents)
        for (const ent of parseDiagramEnts(fig, s)) {
          const key = `${ent.t}:${ent.name}`;
          st.shown.set(key, { ent, p: Math.max(st.shown.get(key)?.p ?? 0, p) });
        }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0) for (const s of op.ents) for (const ent of parseDiagramEnts(fig, s)) st.pulses.push({ ent, v });
    }
  }
  return st;
}

/** SVG markup of the sketch in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function diagramSvg(fig: DiagramFig, ops: FigOps, box: { w: number; h: number }): string {
  const fr = diagramFrame(fig, box);
  const st = diagramState(fig, ops);
  const shapes: string[] = [];
  const points: string[] = [];
  const labels: string[] = [];
  const flashes: string[] = [];
  // 示意 belongs to the block: there as soon as the figure is
  const nw = measureRuns([{ t: 'text', s: SCHEMATIC }], 12).w;
  const tag = boardText(SCHEMATIC, box.w - 26 - nw, 16, 12, SCHEMATIC_COLOR, ' data-schematic');
  // declaration order, whatever order the ops showed things in
  const order = [...Object.keys(fig.items).map((n) => `item:${n}`), ...Object.keys(fig.pts).map((n) => `pt:${n}`)];
  for (const key of order) {
    const s = st.shown.get(key);
    if (!s) continue;
    const { ent, p } = s;
    if (ent.t === 'item') {
      const item = fig.items[ent.name]!;
      const path = itemStrokes(item, fr, `dia-${ent.name}`);
      const hasLabel = !!item.label?.length && path !== null;
      const ps = hasLabel ? clamp01(p / 0.7) : p;
      if (path) shapes.push(`<g data-ent="${ent.name}">${sketchSvg(path, easeOut(ps), SHAPE)}</g>`);
      if (item.label?.length) {
        const pl = path === null ? p : clamp01((p - 0.7) / 0.3);
        if (pl > 0) {
          const at = fr.map(item.at ?? item.pts[0] ?? [0, 0]);
          const b = measureRuns(item.label, LABEL_SIZE);
          const spot = labelBox(item.side ?? 'c', at, b.w, b.h + b.d);
          labels.push(`<g data-ent-label="${ent.name}">${labelMarkup(item.label, spot.x, spot.y, pl)}</g>`);
        }
      }
    } else {
      const [x, y] = fr.map(fig.pts[ent.name]!);
      const [nx, ny] = nameSpot(fig, fr, ent.name);
      points.push(`<g data-ent="${ent.name}"><circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(2.8 * easeOut(clamp01(p * 2)))}" fill="${INK}"/>${nameLabel(ent.name, nx, ny, clamp01(p * 2 - 0.4), 16)}</g>`);
    }
  }
  for (const { ent, v } of st.pulses) {
    if (ent.t === 'item') {
      const path = itemPath(fig.items[ent.name]!, fr, `dia-${ent.name}`);
      if (path) flashes.push(`<path d="${path}" fill="none" stroke="${PULSE}" stroke-width="${f2(1.8 + 5 + 6 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"/>`);
    } else {
      const [x, y] = fr.map(fig.pts[ent.name]!);
      flashes.push(`<circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(5 + 6 * v)}" fill="${PULSE}" fill-opacity="${f2(0.25 * v)}" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="1.6"/>`);
    }
  }
  return tag + [...flashes, ...shapes, ...points, ...labels].join('');
}

export const diagramRenderer: FigRenderer<'diagram'> = {
  kind: 'diagram',
  drag: null,
  height: (fig) => diagramHeight(fig),
  svg: diagramSvg,
};
