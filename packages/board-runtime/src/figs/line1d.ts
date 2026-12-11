// line1d: number lines (v0.5, docs/V05-ARCH.md §2.3.2; OPS §10). Entities: `axis` (the axis, its
// arrow, every tick and tick number), `set(s)` (every segment of set s), `A` (a point: the dot, its
// name above and its exact value under the axis). The kernel chooses the window and the ticks
// (every finite end and every point is a tick); the client maps them and never computes values.
//
// Fixes of the spec's defects (OPS §10.6): ticks carry numbers; a number that would collide with
// its neighbour is dropped every other one (the numbers of set ends and points are always kept);
// an infinite end runs to the edge of the axis with an arrow head; nothing is drawn outside the box.
import type { LineFig, LineSeg } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { typesetMath } from '../typeset';
import { clamp01, easeOut, f2 } from '../util';
import { HALO, PULSE, arrowHead, haloMath, nameLabel, polyD, type Pt } from './draw';
import { ROUGH, sketchArrow, sketchLine, sketchSvg } from './sketch';
import type { FigOps, FigRenderer } from './registry';

export const LINE_H = 96;
/** the window maps onto [LINE_X0, LINE_X1]; the axis reaches a little further on both sides */
export const LINE_X0 = 44;
export const LINE_X1 = 516;
/** px between stacked sets above the axis, and between the axis and the first set */
export const SET_STEP = 9;
const TICK_SIZE = 14;
const AXIS = '#3b455c';
export const SET_COLORS = ['#1c6fd1', '#e8590c', '#2b8a3e', '#ae3ec9'];

export type LineEnt = { t: 'axis' } | { t: 'set'; s: string } | { t: 'pt'; p: string };

/** Parses an entity string against the figure; null for anything the figure does not have. */
export function parseLineEnt(fig: LineFig, s: string): LineEnt | null {
  if (s === 'axis') return { t: 'axis' };
  const m = /^set\(([^()]+)\)$/.exec(s);
  if (m) return fig.sets[m[1]!] ? { t: 'set', s: m[1]! } : null;
  return fig.pts[s] ? { t: 'pt', p: s } : null;
}

export interface LineFrame {
  sx(v: number): number;
  axisY: number;
  /** y of the n-th set (in the order of `fig.sets`) */
  setY(i: number): number;
  /** y of the point names */
  nameY: number;
  h: number;
}

export function lineHeight(fig: LineFig): number {
  return LINE_H + Math.max(0, Object.keys(fig.sets).length - 2) * SET_STEP;
}

export function lineFrame(fig: LineFig, w = 560): LineFrame {
  const n = Object.keys(fig.sets).length;
  const h = lineHeight(fig);
  const axisY = h - 40;
  const [x0, x1] = fig.window[1] > fig.window[0] ? fig.window : [fig.window[0], fig.window[0] + 1];
  const [l, r] = [LINE_X0, w - (560 - LINE_X1)];
  return {
    sx: (v) => l + ((v - x0) / (x1 - x0)) * (r - l),
    axisY,
    setY: (i) => axisY - SET_STEP - SET_STEP * i,
    nameY: axisY - SET_STEP - SET_STEP * Math.max(1, n) - 9,
    h,
  };
}

const near = (a: number, b: number): boolean => Math.abs(a - b) < 1e-9;

/**
 * Which tick numbers are written. All of them when they fit; else every other one (then every third
 * …) — but the numbers of set ends and points always, and an ordinary number that would touch one
 * of those is dropped. Deterministic: depends only on the figure.
 */
export function tickLabels(fig: LineFig, fr: LineFrame): number[] {
  const prio = new Set<number>();
  const ends = Object.values(fig.sets).flatMap((segs) => segs.flatMap((s) => [s.lo, s.hi])).filter((v): v is number => v != null);
  const ptx = Object.values(fig.pts).map((p) => p.x);
  const boxes = fig.ticks.map((t, i) => {
    const w = typesetMath(t.tex).w * TICK_SIZE;
    if (ends.some((v) => near(v, t.v)) || ptx.some((v) => near(v, t.v))) prio.add(i);
    return { l: fr.sx(t.v) - w / 2, r: fr.sx(t.v) + w / 2 };
  });
  const hit = (a: number, b: number): boolean => boxes[a]!.r + 4 > boxes[b]!.l && boxes[b]!.r + 4 > boxes[a]!.l;
  for (let stride = 1; stride <= Math.max(1, fig.ticks.length); stride++) {
    const sel = fig.ticks.map((_, i) => i).filter((i) => prio.has(i) || i % stride === 0);
    const kept = sel.filter((i) => prio.has(i) || !sel.some((j) => prio.has(j) && j !== i && hit(i, j)));
    let ok = true;
    for (let k = 1; k < kept.length; k++) if (!(prio.has(kept[k]!) && prio.has(kept[k - 1]!)) && hit(kept[k - 1]!, kept[k]!)) ok = false;
    if (ok) return kept;
  }
  return [...prio].sort((a, b) => a - b);
}

interface LineState {
  shown: Map<string, { ent: LineEnt; p: number }>;
  pulses: { ent: LineEnt; v: number }[];
}

function lineState(fig: LineFig, ops: FigOps): LineState {
  const st: LineState = { shown: new Map(), pulses: [] };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents) {
        const ent = parseLineEnt(fig, s);
        if (ent) st.shown.set(s, { ent, p: Math.max(st.shown.get(s)?.p ?? 0, p) });
      }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0) for (const s of op.ents) {
        const ent = parseLineEnt(fig, s);
        if (ent) st.pulses.push({ ent, v });
      }
    }
  }
  return st;
}

/** Block x of the two ends of a segment (an infinite end at the edge of the axis). */
function segX(fr: LineFrame, seg: LineSeg, w: number): [number, number] {
  return [seg.lo == null ? LINE_X0 - 12 : fr.sx(seg.lo), seg.hi == null ? w - (560 - LINE_X1) + 12 : fr.sx(seg.hi)];
}

/** How the sets of the figure treat the value `x`: `closed` when some set takes it as an end (or a single
 * value), `open` when sets end there but none takes it, null when no set ends at `x`. */
export function pointEnd(fig: LineFig, x: number): 'open' | 'closed' | null {
  let open = false;
  for (const segs of Object.values(fig.sets)) {
    for (const seg of segs) {
      for (const [v, isOpen] of [[seg.lo, seg.lo_open], [seg.hi, seg.hi_open]] as const) {
        if (v == null || !near(v, x)) continue;
        if (!isOpen) return 'closed';
        open = true;
      }
    }
  }
  return open ? 'open' : null;
}

/** SVG markup of the number line in a `box.w × box.h` box. Pure. */
export function lineSvg(fig: LineFig, ops: FigOps, box: { w: number; h: number }): string {
  const fr = lineFrame(fig, box.w);
  const st = lineState(fig, ops);
  const names = Object.keys(fig.sets);
  const layer = { axis: [] as string[], sets: [] as string[], labels: [] as string[], points: [] as string[], flashes: [] as string[] };
  const axisL: Pt = [LINE_X0 - 18, fr.axisY];
  const axisR: Pt = [box.w - (560 - LINE_X1) + 22, fr.axisY];
  const shown = tickLabels(fig, fr);

  for (const [key, { ent: e, p }] of st.shown) {
    if (e.t === 'axis') {
      const pa = easeOut(clamp01(p / 0.6));
      const pl = clamp01((p - 0.5) / 0.5);
      // v0.6: the axis and its arrow head in one hand-drawn stroke (OPS §4.5)
      let body = sketchSvg(sketchArrow([axisL, axisR], 'line-axis', { roughness: ROUGH.axis, bowing: 0.3, width: 1.8 }, 8), pa, AXIS, { extra: ' data-axis' });
      for (const t of fig.ticks) body += `<line x1="${f2(fr.sx(t.v))}" y1="${f2(fr.axisY - 5)}" x2="${f2(fr.sx(t.v))}" y2="${f2(fr.axisY + 5)}" stroke="${AXIS}" stroke-width="1.4" opacity="${f2(pl)}"/>`;
      for (const i of shown) {
        const t = fig.ticks[i]!;
        const m = typesetMath(t.tex);
        body += `<g data-tick="${i}" opacity="${f2(pl)}">${haloMath(m, fr.sx(t.v) - (m.w * TICK_SIZE) / 2, fr.axisY + 9 + m.h * TICK_SIZE, TICK_SIZE, AXIS)}</g>`;
      }
      layer.axis.push(`<g data-ent="${key}">${body}</g>`);
    } else if (e.t === 'set') {
      const i = names.indexOf(e.s);
      const color = SET_COLORS[i % SET_COLORS.length]!;
      const y = fr.setY(i);
      const ps = easeOut(clamp01(p / 0.7));
      const pe = clamp01((p - 0.6) / 0.4);
      let body = '';
      fig.sets[e.s]!.forEach((seg, k) => {
        const [xa, xb] = segX(fr, seg, box.w);
        if (xb - xa > 0.5) body += sketchSvg(sketchLine([[xa, y], [xb, y]], `line-${e.s}-${k}`, { roughness: 0.35, bowing: 0.2, width: 3.6, opacity: 0.9, single: true }), ps, color);
        if (seg.lo == null && ps >= 1) body += `<path d="${arrowHead([xa, y], -1, 0, 7)}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`;
        if (seg.hi == null && ps >= 1) body += `<path d="${arrowHead([xb, y], 1, 0, 7)}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`;
        // a single value (lo == hi) is one dot
        const single = seg.lo != null && seg.hi != null && near(seg.lo, seg.hi);
        const ends = single ? ([[seg.lo, seg.lo_open && seg.hi_open, xa]] as const) : ([[seg.lo, seg.lo_open, xa], [seg.hi, seg.hi_open, xb]] as const);
        for (const [v, open, x] of ends) {
          if (v == null || pe <= 0) continue;
          body += `<line x1="${f2(x)}" y1="${f2(y)}" x2="${f2(x)}" y2="${f2(fr.axisY)}" stroke="${color}" stroke-width="1" stroke-dasharray="2 2" opacity="${f2(0.7 * pe)}"/>`;
          body += `<circle data-end="${open ? 'open' : 'closed'}" cx="${f2(x)}" cy="${f2(y)}" r="${f2(4 * easeOut(pe))}" fill="${open ? HALO : color}" stroke="${color}" stroke-width="1.8"/>`;
        }
      });
      layer.sets.push(`<g data-ent="${key}">${body}</g>`);
    } else {
      const pt = fig.pts[e.p]!;
      const x = fr.sx(pt.x);
      const po = clamp01(p * 2 - 0.4);
      // FIX5 #14: a point on an end a set does not take (an open circle) is drawn hollow too, so a filled
      // dot under the open circle never reads as a closed end
      const hollow = pointEnd(fig, pt.x) === 'open';
      let body = hollow
        ? `<circle data-pt="open" cx="${f2(x)}" cy="${f2(fr.axisY)}" r="${f2(3.6 * easeOut(clamp01(p * 2)))}" fill="${HALO}" stroke="${AXIS}" stroke-width="1.6"/>`
        : `<circle cx="${f2(x)}" cy="${f2(fr.axisY)}" r="${f2(3.6 * easeOut(clamp01(p * 2)))}" fill="${AXIS}" stroke="${HALO}" stroke-width="1"/>`;
      body += nameLabel(e.p, x, fr.nameY, po, 16);
      // the exact value goes under the dot, unless a tick already writes it there
      if (!fig.ticks.some((t, i) => near(t.v, pt.x) && shown.includes(i))) {
        const m = typesetMath(pt.tex);
        body += `<g opacity="${f2(po)}">${haloMath(m, x - (m.w * TICK_SIZE) / 2, fr.axisY + 9 + m.h * TICK_SIZE, TICK_SIZE, AXIS)}</g>`;
      }
      layer.points.push(`<g data-ent="${key}">${body}</g>`);
    }
  }

  const glow = (d: string, v: number, base: number): void => {
    layer.flashes.push(`<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 5 + 6 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"/>`,
      `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 1.4 * v)}" stroke-opacity="${f2(v)}" stroke-linecap="round" stroke-linejoin="round"/>`);
  };
  for (const { ent: e, v } of st.pulses) {
    if (e.t === 'axis') glow(polyD([axisL, axisR]), v, 1.8);
    else if (e.t === 'set') {
      const y = fr.setY(names.indexOf(e.s));
      for (const seg of fig.sets[e.s]!) {
        const [xa, xb] = segX(fr, seg, box.w);
        glow(polyD([[xa, y], [Math.max(xb, xa + 0.5), y]]), v, 3.6);
      }
    } else {
      const x = fr.sx(fig.pts[e.p]!.x);
      layer.flashes.push(`<circle cx="${f2(x)}" cy="${f2(fr.axisY)}" r="${f2(5 + 6 * v)}" fill="${PULSE}" fill-opacity="${f2(0.25 * v)}" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="1.6"/>`);
    }
  }
  return [...layer.axis, ...layer.sets, ...layer.flashes, ...layer.points, ...layer.labels].join('');
}

export const line1dRenderer: FigRenderer<'line1d'> = {
  kind: 'line1d',
  drag: null,
  height: (fig) => lineHeight(fig),
  svg: lineSvg,
  // a set or a point needs the axis under it
  basis: (fig, ents) => ['axis', ...ents.filter((s) => s !== 'axis' && parseLineEnt(fig, s))],
};
