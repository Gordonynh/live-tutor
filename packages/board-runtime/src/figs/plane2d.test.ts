// plane2d renderer (WP8-D, docs/handoff/V08-D.md): the kernel's construction mapped into the block (uniform fit, y
// flipped), hand-drawn strokes revealed by arc length, relation marks, values, flashes, axes; and the label check:
// with the kernel's sides no point name crosses a drawn line or another name (snapshot of the whole figure).
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Lesson, PlaneFig, PlaneItem } from '@lt/contracts';
import { figRenderer } from './index';
import {
  PLANE_PAD,
  angleArc,
  boxesOverlap,
  itemLabelBox,
  parsePlaneEnts,
  plane2dHeight,
  plane2dRenderer,
  plane2dSvg,
  planeFrame,
  pointLabelBox,
  rightSquare,
  segHitsBox,
  shownLines,
  type Box,
} from './plane2d';
import type { FigOp, FigOps } from './registry';

const item = (kind: PlaneItem['kind'], pts: string[], extra: Partial<PlaneItem> = {}): PlaneItem => ({ kind, pts, path: [], r: null, right: false, label: null, at: null, side: null, ...extra });
// the circumcircle of p10: centre (7, 33/8) maths → (179.9, 179.9) px at scale 17.86, r = 65/8 → 145.1 px
const ring = Array.from({ length: 73 }, (_, i) => [Math.round((179.9 + 145.1 * Math.cos((i % 72) * (Math.PI / 36))) * 10) / 10, Math.round((179.9 + 145.1 * Math.sin((i % 72) * (Math.PI / 36))) * 10) / 10] as [number, number]);
// fixtures/golden/p10.lesson.json as the plane kernel laid it out (13-14-15 triangle, altitude AD, midpoints M, N)
const P10: PlaneFig = {
  kind: 'plane2d',
  w: 359.9,
  h: 359.9,
  scale: 17.86,
  window: { x0: -3.075, x1: 17.075, y0: -5.95, y1: 14.2 },
  axes: false,
  xticks: [],
  yticks: [],
  pts: {
    B: { x: 54.9, y: 106.3, tex: 'B', side: 'sw', xtex: '0', ytex: '0' },
    C: { x: 305, y: 106.3, tex: 'C', side: 'se', xtex: '14', ytex: '0' },
    A: { x: 144.2, y: 320.6, tex: 'A', side: 'n', xtex: '5', ytex: '12' },
    D: { x: 144.2, y: 106.3, tex: 'D', side: 'sw', xtex: '5', ytex: '0' },
    M: { x: 179.9, y: 106.3, tex: 'M', side: 's', xtex: '7', ytex: '0' },
    N: { x: 224.6, y: 213.4, tex: 'N', side: 'ne', xtex: '\\dfrac{19}{2}', ytex: '6' },
  },
  items: {
    ABC: item('poly', ['A', 'B', 'C']),
    AD: item('seg', ['A', 'D']),
    DM: item('seg', ['D', 'M']),
    MN: item('seg', ['M', 'N']),
    th: item('angle', ['A', 'D', 'C'], { right: true }),
    al: item('angle', ['B', 'A', 'C']),
    c1: item('circ', [], { path: [ring], r: 145.1, label: [{ t: 'math', s: 'c_1' }], at: [282.5, 282.5], side: 'ne' }),
  },
};
// an analytic figure: axes, a clipped line, an ellipse-like curve
const AX: PlaneFig = {
  kind: 'plane2d',
  w: 400,
  h: 300,
  scale: 40,
  window: { x0: -5, x1: 5, y0: -3.75, y1: 3.75 },
  axes: true,
  xticks: [{ v: -4, tex: '-4' }, { v: 2, tex: '2' }, { v: 4, tex: '4' }],
  yticks: [{ v: 2, tex: '2' }],
  pts: { F: { x: 280, y: 150, tex: 'F', side: 'ne', xtex: '2', ytex: '0' }, P: { x: 200, y: 230, tex: 'P', side: 'nw', xtex: '0', ytex: '2' } },
  items: {
    FP: item('line', ['F', 'P'], { path: [[[40, 290], [380, 30]]] }),
    k: item('curve', [], { path: [[[40, 150], [120, 250], [200, 270], [280, 250], [360, 150]], [[40, 150], [200, 30], [360, 150]]], label: [{ t: 'math', s: '\\frac{x^2}{16}+y^2=1' }], at: [330, 240], side: 'ne' }),
  },
};

let n = 0;
const op = (k: FigOp['k'], extra: Record<string, unknown>, p = 1): [FigOp, number] => [{ id: `b1.u1.${++n}`, at: 0, t: 0, dur: 1000, k, fig: 'P', ...extra } as FigOp, p];
const show = (ents: string[], p = 1) => op('fig.show', { ents }, p);
const box = (fig: PlaneFig) => ({ w: 560, h: plane2dHeight(fig), dyaw: 0, dpitch: 0 });
const ALL: FigOps = [show(['all'])];

describe('plane2d frame and entities', () => {
  it('is registered; the block is the drawing plus PLANE_PAD above and below', () => {
    expect(figRenderer('plane2d')).toBe(plane2dRenderer);
    expect(plane2dHeight(P10)).toBe(Math.round(359.9 + 2 * PLANE_PAD));
  });

  it('centres the drawing, flips y, and keeps the kernel scale when it fits', () => {
    const fr = planeFrame(P10, box(P10));
    expect(fr.k).toBe(1);
    expect(fr.map([0, 0])).toEqual([(560 - 359.9) / 2, (plane2dHeight(P10) + 359.9) / 2]);
    expect(fr.map([0, 359.9])[1]).toBeCloseTo((plane2dHeight(P10) - 359.9) / 2);
    // the maths origin B(0, 0) lands where the kernel put B
    const [bx, by] = fr.math(0, 0);
    expect(bx).toBeCloseTo(fr.map([54.9, 106.3])[0], 0);
    expect(by).toBeCloseTo(fr.map([54.9, 106.3])[1], 0);
  });

  it('fits uniformly into a box that is too small (same scale on both axes, centred)', () => {
    const fr = planeFrame(AX, { w: 300, h: 200 });
    expect(fr.k).toBeCloseTo(Math.min((300 - 48) / 400, (200 - 48) / 300));
    const [a, b] = [fr.map([0, 0]), fr.map([400, 300])];
    expect((b[0] - a[0]) / 400).toBeCloseTo((a[1] - b[1]) / 300);
    expect((a[0] + b[0]) / 2).toBeCloseTo(150);
  });

  it('parses entities: all, items, points, a segment written backwards, polygon edges', () => {
    expect(parsePlaneEnts(P10, 'all').map((e) => (e.t === 'item' || e.t === 'pt' ? e.name : e.t))).toEqual(['ABC', 'AD', 'DM', 'MN', 'th', 'al', 'c1', 'B', 'C', 'A', 'D', 'M', 'N']);
    expect(parsePlaneEnts(AX, 'all')[0]).toEqual({ t: 'axes' });
    expect(parsePlaneEnts(P10, 'DA')).toEqual([{ t: 'item', name: 'AD' }]);
    expect(parsePlaneEnts(P10, 'BC')).toEqual([{ t: 'edge', a: 'B', b: 'C' }]);
    expect(parsePlaneEnts(P10, 'axes')).toEqual([]);
    expect(parsePlaneEnts(P10, 'XY')).toEqual([]);
  });
});

describe('plane2d drawing', () => {
  it('draws nothing before a show, is pure, and reveals strokes by arc length with the pen on the front', () => {
    const b = box(P10);
    expect(plane2dSvg(P10, [], b)).toBe('<g data-plane2d="" aria-label="平面构图"></g>');
    const half = plane2dSvg(P10, [show(['ABC'], 0.4)], b);
    expect(half).toBe(plane2dSvg(P10, [show(['ABC'], 0.4)], b));
    expect(half).toContain('data-tip="');
    const done = plane2dSvg(P10, [show(['ABC'])], b);
    expect(done).not.toContain('data-tip="');
    expect(done.length).toBeGreaterThan(half.length);
    // two passes of hand-drawn strokes, several width bands: more than one path per polygon
    expect((done.match(/<path/g) ?? []).length).toBeGreaterThan(2);
  });

  it('shows a point as a dot then its name, on the kernel side', () => {
    const b = box(P10);
    const early = plane2dSvg(P10, [show(['A'], 0.15)], b);
    expect(early).toContain('<circle');
    expect(early).toContain('opacity="0"');
    const fr = planeFrame(P10, b);
    const lb = pointLabelBox(P10, fr, 'A');
    const [ax, ay] = fr.map([144.2, 320.6]);
    expect(lb.y + lb.h).toBeLessThan(ay); // 'n': above the dot
    expect(lb.x + lb.w / 2).toBeCloseTo(ax);
  });

  it('draws a polygon edge on its own only while the polygon is not shown', () => {
    const b = box(P10);
    expect(plane2dSvg(P10, [show(['BC'])], b)).toContain('data-ent="BC"');
    expect(plane2dSvg(P10, [show(['ABC']), show(['BC'])], b)).not.toContain('data-ent="BC"');
  });

  it('draws the circle along the kernel polyline first and writes its label in the last 30 %', () => {
    const b = box(P10);
    expect(plane2dSvg(P10, [show(['c1'], 0.6)], b)).not.toContain('data-ent-label');
    const done = plane2dSvg(P10, [show(['c1'])], b);
    expect(done).toContain('data-ent-label="c1"');
    // the strokes stay on the circle: every drawn coordinate is within a few px of radius 145.1
    const fr = planeFrame(P10, b);
    const [cx, cy] = fr.map([179.9, 179.9]);
    const ds = [...done.matchAll(/[ML]([\d.]+) ([\d.]+)/g)].map((m) => Math.hypot(Number(m[1]) - cx, Number(m[2]) - cy));
    expect(ds.length).toBeGreaterThan(50);
    for (const d of ds.slice(0, 200)) expect(Math.abs(d - 145.1)).toBeLessThan(4);
  });

  it('draws an angle arc on the smaller angle and a right-angle square in the corner', () => {
    const fr = planeFrame(P10, box(P10));
    const at = (n: string) => fr.map([P10.pts[n]!.x, P10.pts[n]!.y]);
    const sq = rightSquare(at('A'), at('D'), at('C'));
    const D = at('D');
    expect(sq[0]![0]).toBeCloseTo(D[0]); // up the altitude
    expect(sq[0]![1]).toBeLessThan(D[1]);
    expect(sq[2]![1]).toBeCloseTo(D[1]); // along DC
    expect(sq[2]![0]).toBeGreaterThan(D[0]);
    const arc = angleArc(at('B'), at('A'), at('C'));
    expect(arc.pts.every(([x, y]) => y > at('A')[1])).toBe(true); // inside the triangle, below A
  });

  it('draws relation marks: one square, numbered ticks and chevrons, the same relation once', () => {
    const b = box(P10);
    const ops: FigOps = [
      show(['all']),
      op('fig.mark', { rel: 'right', pts: ['A', 'D', 'B'] }),
      op('fig.mark', { rel: 'right', pts: ['B', 'D', 'A'] }),
      op('fig.mark', { rel: 'equal', pts: ['B', 'M', 'M', 'C'] }),
      op('fig.mark', { rel: 'equal', pts: ['C', 'M', 'M', 'B'] }),
      op('fig.mark', { rel: 'equal', pts: ['A', 'N', 'N', 'C'] }),
      op('fig.mark', { rel: 'parallel', pts: ['M', 'N', 'A', 'B'] }),
      op('fig.mark', { rel: 'arc', pts: ['B', 'A', 'C'] }),
    ];
    const svg = plane2dSvg(P10, ops, b);
    expect(svg.match(/data-mark="right"/g)).toHaveLength(1);
    expect(svg.match(/data-mark="equal"/g)).toHaveLength(2);
    expect(svg.match(/data-mark="parallel"/g)).toHaveLength(1);
    expect(svg).toContain('data-mark="arc"');
    // the second equal pair has two ticks per segment: twice the paths of the first (first pass only counted)
    const marks = [...svg.matchAll(/<g data-mark="equal">(.*?)<\/g>/g)].map((m) => (m[1]!.match(/<path/g) ?? []).length);
    expect(marks[1]).toBe(2 * marks[0]!);
  });

  it('points the parallel chevrons of both segments the same way, written either way round', () => {
    const b = box(P10);
    const tips = (pts: string[]) => {
      const svg = plane2dSvg(P10, [op('fig.mark', { rel: 'parallel', pts })], b);
      return [...svg.matchAll(/d="M([\d.]+) ([\d.]+)L([\d.]+) ([\d.]+)L/g)].map((m) => (Number(m[3]) > Number(m[1]) ? 1 : -1));
    };
    for (const pts of [['M', 'N', 'A', 'B'], ['M', 'N', 'B', 'A'], ['N', 'M', 'A', 'B']]) {
      const s = tips(pts);
      expect(s.length).toBeGreaterThanOrEqual(2);
      expect(new Set(s).size).toBe(1);
    }
  });

  it('writes values beside segments, points and angles, off the drawn lines and the names', () => {
    const b = box(P10);
    const ops: FigOps = [
      ...ALL,
      op('fig.meas', { ents: ['AD'], tex: '12' }),
      op('fig.meas', { ents: ['DM'], tex: '2' }),
      op('fig.meas', { ents: ['MN'], tex: '\\dfrac{13}{2}' }),
      op('fig.meas', { ents: ['N'], tex: '(\\tfrac{19}{2},6)' }),
      op('fig.meas', { ents: ['al'], tex: '\\alpha' }),
    ];
    const svg = plane2dSvg(P10, ops, b);
    const rects: Box[] = [...svg.matchAll(/<g data-meas=""[^>]*><rect x="([\d.-]+)" y="([\d.-]+)" width="([\d.]+)" height="([\d.]+)"/g)].map((m) => ({ x: +m[1]!, y: +m[2]!, w: +m[3]!, h: +m[4]! }));
    expect(rects).toHaveLength(5);
    const fr = planeFrame(P10, b);
    const lines = shownLines(P10, fr, parsePlaneEnts(P10, 'all')).filter(([p, q]) => Math.hypot(q[0] - p[0], q[1] - p[1]) > 8); // circle pieces are short
    const names = Object.keys(P10.pts).map((k) => pointLabelBox(P10, fr, k));
    for (const r of rects.slice(0, 4)) {
      expect(lines.some(([p, q]) => segHitsBox(p, q, r))).toBe(false);
      expect(names.some((nb) => boxesOverlap(nb, r))).toBe(false);
    }
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) expect(boxesOverlap(rects[i]!, rects[j]!)).toBe(false);
  });

  it('flashes with two blinks and leaves nothing behind', () => {
    const b = box(P10);
    const base = plane2dSvg(P10, ALL, b);
    const mid = plane2dSvg(P10, [...ALL, op('fig.pulse', { ents: ['AD', 'D', 'th', 'BC'] }, 0.25)], b);
    expect(mid.length).toBeGreaterThan(base.length);
    expect(mid).toContain('stroke="#f76707"');
    expect(plane2dSvg(P10, [...ALL, op('fig.pulse', { ents: ['AD'] }, 1)], b)).toBe(base);
  });

  it('draws axes with ticks and names, a clipped line, and the curve exactly as the kernel gave it', () => {
    const b = box(AX);
    const svg = plane2dSvg(AX, [show(['all'])], b);
    expect(svg).toContain('data-axis="x"');
    expect(svg).toContain('data-axis="y"');
    expect(svg.match(/data-tick="/g)).toHaveLength(4);
    expect(svg).toContain('data-ent-label="k"');
    const fr = planeFrame(AX, b);
    const [x0, y0] = fr.map([40, 150]);
    expect(svg).toContain(`M${Math.round(x0 * 100) / 100} ${Math.round(y0 * 100) / 100}L`);
    const half = plane2dSvg(AX, [show(['axes'], 0.3)], b);
    expect(half).toContain('data-axis="x"');
    expect(half).not.toContain('data-tick');
  });

  it('gives a flash what it stands on (basis)', () => {
    expect(plane2dRenderer.basis!(P10, ['th'])).toEqual(['th', 'A', 'D', 'C']);
    expect(plane2dRenderer.basis!(P10, ['BC'])).toEqual(['BC', 'B', 'C']);
    expect(plane2dRenderer.basis!(AX, ['F'])).toEqual(['F', 'axes']);
  });
});

/** Every name box against every drawn line and every other name and dot. */
function labelClashes(fig: PlaneFig): string[] {
  const fr = planeFrame(fig, box(fig));
  const lines = shownLines(fig, fr, parsePlaneEnts(fig, 'all'));
  const out: string[] = [];
  const boxes = Object.keys(fig.pts).map((k) => [k, pointLabelBox(fig, fr, k)] as const);
  const dots = Object.entries(fig.pts).map(([k, p]) => [k, fr.map([p.x, p.y])] as const);
  for (const [k, b] of boxes) {
    if (lines.some(([p, q]) => segHitsBox(p, q, b))) out.push(`${k} crosses a line`);
    for (const [k2, b2] of boxes) if (k2 > k && boxesOverlap(b, b2)) out.push(`${k} overlaps ${k2}`);
    for (const [k2, [x, y]] of dots) if (k2 !== k && boxesOverlap(b, { x: x - 2.6, y: y - 2.6, w: 5.2, h: 5.2 })) out.push(`${k} covers the dot ${k2}`);
  }
  for (const [name, it] of Object.entries(fig.items)) {
    const lb = itemLabelBox(it, fr);
    if (lb && boxes.some(([, b]) => boxesOverlap(b, lb))) out.push(`label of ${name} overlaps a name`);
  }
  return out;
}

describe('plane2d labels keep off the lines (snapshot)', () => {
  it('p10 as laid out by the kernel: no name crosses a line, another name or a dot', () => {
    expect(labelClashes(P10)).toEqual([]);
    expect(plane2dSvg(P10, [...ALL, op('fig.mark', { rel: 'equal', pts: ['B', 'M', 'M', 'C'] }), op('fig.mark', { rel: 'parallel', pts: ['M', 'N', 'A', 'B'] }), op('fig.meas', { ents: ['AD'], tex: '12' })], box(P10))).toMatchSnapshot();
  });

  it('a wrong side is caught by the same check (the check is not vacuous)', () => {
    const bad: PlaneFig = { ...P10, pts: { ...P10.pts, A: { ...P10.pts.A!, side: 's' }, M: { ...P10.pts.M!, side: 'n' } } };
    expect(labelClashes(bad)).toEqual(expect.arrayContaining(['A crosses a line', 'M crosses a line']));
  });

  const goldenFile = resolve(import.meta.dirname, '../../../../fixtures/golden/p10.lesson.json');
  it.runIf(existsSync(goldenFile))('the golden p10 lesson: same check on the real kernel output, every figure op renders', () => {
    const lesson = JSON.parse(readFileSync(goldenFile, 'utf8')) as Lesson;
    const fig = lesson.figs.P as PlaneFig;
    expect(fig.kind).toBe('plane2d');
    expect(labelClashes(fig)).toEqual([]);
    const ops = lesson.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops)).filter((o): o is FigOp => 'fig' in o && o.fig === 'P');
    const svg = plane2dSvg(fig, ops.map((o) => [o, 1] as const), box(fig));
    expect(svg.match(/<circle/g)).toHaveLength(Object.keys(fig.pts).length);
    expect(svg).toContain('data-mark="equal"');
    expect(svg).toContain('data-mark="parallel"');
    expect(svg.match(/data-meas/g)).toHaveLength(3);
  });
});
