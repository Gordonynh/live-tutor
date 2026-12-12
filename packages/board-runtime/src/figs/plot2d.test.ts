// plot2d renderer: window mapping, entity parsing, progressive curves, guides and labels.
import { describe, expect, it } from 'vitest';
import type { PlotFig } from '@lt/contracts';
import { goldenPlot } from '../golden';
import { PLOT_COLORS, curvePolylines, cutPolylines, parsePlotEnt, plot2dRenderer, plotFrame, segHitsRect, tickSpots } from './plot2d';
import { typesetMath } from '../typeset';
import type { FigOp, FigOps } from './registry';

const fig = goldenPlot();
const box = { w: 560, h: plot2dRenderer.height(fig), dyaw: 0, dpitch: 0 };
const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, fig: 'G', ...o }) as unknown as FigOp;
const show = (...ents: string[]): FigOp => op({ k: 'fig.show', ents });
const svg = (ops: FigOps, f: PlotFig = fig): string => plot2dRenderer.svg(f, ops, box);
/** markup of one entity group */
const group = (s: string, ent: string): string => {
  const at = s.indexOf(`<g data-ent="${ent}">`);
  expect(at, ent).toBeGreaterThanOrEqual(0);
  const next = s.indexOf('<g data-ent="', at + 1);
  return s.slice(at, next < 0 ? undefined : next);
};
const nums = (d: string): number[] => (d.match(/-?\d+(\.\d+)?/g) ?? []).map(Number);

describe('plot2d entities', () => {
  it('parses every entity form against the figure', () => {
    expect(parsePlotEnt(fig, 'axes')).toEqual({ t: 'axes' });
    expect(parsePlotEnt(fig, 'f')).toEqual({ t: 'curve', f: 'f' });
    expect(parsePlotEnt(fig, 'arc(f,3)')).toEqual({ t: 'arc', f: 'f', i: 3 });
    expect(parsePlotEnt(fig, 'zone(g,2)')).toEqual({ t: 'zone', f: 'g', i: 2 });
    expect(parsePlotEnt(fig, 'A')).toEqual({ t: 'pt', p: 'A' });
    expect(parsePlotEnt(fig, 'tan(B)')).toEqual({ t: 'tan', p: 'B' });
    expect(parsePlotEnt(fig, 'span')).toEqual({ t: 'span' });
    // not in the figure: ignored, never thrown
    for (const bad of ['h', 'arc(f,4)', 'arc(f,0)', 'zone(h,1)', 'Z', 'drop(Z)', 'body', 'face(A,B,C)', 'AB', '']) expect(parsePlotEnt(fig, bad), bad).toBeNull();
    expect(parsePlotEnt({ ...fig, span: null }, 'span')).toBeNull();
    expect(parsePlotEnt({ ...fig, pts: { A: { ...fig.pts.A!, slope: null } } }, 'tan(A)')).toBeNull();
    expect(svg([[show('Z', 'arc(f,9)', 'nonsense(1)'), 1]])).toBe('');
  });

  it('maps the window onto the block and keeps both axes inside it', () => {
    const fr = plotFrame(fig, box);
    expect(fr.sx(fig.window.x0)).toBeCloseTo(fr.left);
    expect(fr.sx(fig.window.x1)).toBeCloseTo(fr.right);
    expect(fr.sy(fig.window.y0)).toBeCloseTo(fr.bottom);
    expect(fr.sy(fig.window.y1)).toBeCloseTo(fr.top);
    expect(fr.left).toBeGreaterThan(20);
    expect(fr.right).toBeLessThan(box.w - 20);
    expect(fr.axisX).toBeCloseTo(fr.sx(0));
    expect(fr.axisY).toBeCloseTo(fr.sy(0));
    // a window that does not contain 0 pins the axis to its edge instead of drawing it outside
    const far = plotFrame({ ...fig, window: { x0: 2, x1: 6, y0: 1, y1: 5 } }, box);
    expect(far.axisX).toBeCloseTo(far.left);
    expect(far.axisY).toBeCloseTo(far.bottom);
  });
});

describe('plot2d curves', () => {
  const fr = plotFrame(fig, box);
  it('splits a curve into arcs that join exactly at the piece boundaries', () => {
    const whole = curvePolylines(fig, fr, 'f').flat();
    const arcs = [1, 2, 3].map((i) => {
      const p = fig.pieces.f![i - 1]!;
      return curvePolylines(fig, fr, 'f', [p.x0 ?? fig.window.x0, p.x1 ?? fig.window.x1]).flat();
    });
    expect(arcs[0]![arcs[0]!.length - 1]).toEqual(arcs[1]![0]); // the point A
    expect(arcs[1]![arcs[1]!.length - 1]).toEqual(arcs[2]![0]); // the point B
    expect(arcs[0]![arcs[0]!.length - 1]).toEqual([fr.sx(-1), fr.sy(3)]);
    expect(arcs.reduce((n, a) => n + a.length, 0)).toBe(whole.length + 2);
    // drawn as three arcs or as one curve: the same samples
    const one = nums(/ d="([^"]+)"/.exec(group(svg([[show('f'), 1]]), 'f'))![1]!);
    const three = [1, 2, 3].flatMap((i) => nums(/ d="([^"]+)"/.exec(group(svg([[show(`arc(f,${i})`), 1]]), `arc(f,${i})`))![1]!));
    expect(new Set(three.map(String))).toEqual(new Set(one.map(String)));
  });

  it('draws a curve from the left by length', () => {
    const lines = curvePolylines(fig, fr, 'f');
    const len = (ls: (readonly [number, number])[][]): number => ls.reduce((s, ln) => s + ln.slice(1).reduce((t, q, i) => t + Math.hypot(q[0] - ln[i]![0], q[1] - ln[i]![1]), 0), 0);
    expect(cutPolylines(lines, 0)).toEqual([]);
    expect(cutPolylines(lines, 1)).toBe(lines);
    const half = cutPolylines(lines, 0.5);
    expect(len(half)).toBeCloseTo(len(lines) / 2, 3);
    expect(half[0]![0]).toEqual(lines[0]![0]);
    // two branches (the derivative leaves and re-enters the window): the second starts only after the first
    const g = curvePolylines(fig, fr, 'g');
    expect(g).toHaveLength(2);
    expect(cutPolylines(g, 0.3)).toHaveLength(1);
    expect(cutPolylines(g, 0.8)).toHaveLength(2);
    const quarter = group(svg([[show('f'), 0.25]]), 'f');
    const full = group(svg([[show('f'), 1]]), 'f');
    expect(nums(/ d="([^"]+)"/.exec(quarter)![1]!).length).toBeLessThan(nums(/ d="([^"]+)"/.exec(full)![1]!).length / 2);
    // shown both as a whole and as an arc: both strokes are there, the further one covers the other
    const both = svg([[show('f'), 0.2], [show('arc(f,1)'), 1]]);
    expect(both).toContain('data-ent="f"');
    expect(both).toContain('data-ent="arc(f,1)"');
  });

  it('names a curve once its right end is drawn', () => {
    const label = 'data-latex="y=f(x)"';
    expect(svg([[show('f'), 0.5]])).not.toContain(label);
    expect(svg([[show('f'), 1]])).toContain(label);
    expect(svg([[show('arc(f,1)', 'arc(f,2)'), 1]])).not.toContain(label);
    expect(svg([[show('arc(f,3)'), 1]])).toContain(label);
  });
});

describe('plot2d guides and labels', () => {
  const fr = plotFrame(fig, box);
  const base: FigOps = [[show('axes', 'f'), 1]];

  it('draws the kernel ticks and nothing of its own', () => {
    const s = svg([[show('axes'), 1]]);
    expect(s.match(/data-tick=/g)).toHaveLength(fig.xticks.length + fig.yticks.length);
    for (const t of fig.yticks) expect(s).toContain(`data-tick="y${t.v}"`);
    // axes come in stages: the x axis first, the tick labels last
    expect(svg([[show('axes'), 0.2]])).toMatch(/data-tick="x1"[^>]*>/);
    expect(svg([[show('axes'), 0.2]])).toContain('<g opacity="0">');
  });

  it('keeps tick labels clear of the curve and of the guides that can run through a tick', () => {
    const spots = tickSpots(fig, fr);
    const size = (tex: string): [number, number] => {
      const m = typesetMath(tex);
      return [m.w * 12, (m.h + m.d) * 12];
    };
    const curve = curvePolylines(fig, fr, 'f');
    for (const t of fig.xticks) {
      const [w, h] = size(t.tex);
      const { x, y } = spots.get(`x${t.v}`)!;
      // every x tick of p03 has a drop line or an end of [-2, 2] on it: the label sits beside the tick, on the outer side
      expect(t.v < 0 ? x + w : x, `x${t.v}`).toSatisfy((edge: number) => (t.v < 0 ? edge <= fr.sx(t.v) - 4 : edge >= fr.sx(t.v) + 4));
      expect(y).toBeCloseTo(fr.axisY + 6, 5);
      for (const ln of curve) for (let i = 1; i < ln.length; i++) expect(segHitsRect(ln[i - 1]!, ln[i]!, x, y, x + w, y + h), `x${t.v}`).toBe(false);
    }
    for (const t of fig.yticks) {
      const [w, h] = size(t.tex);
      const { x, y } = spots.get(`y${t.v}`)!;
      expect(x + w).toBeCloseTo(fr.axisX - 7, 5);
      const level = Object.values(fig.pts).some((q) => q.y === t.v);
      // 3 and -1 carry the level lines through A and B: above / below the line; 1 and 2 stay centred
      if (level) expect(t.v > 0 ? y + h <= fr.sy(t.v) - 3 : y >= fr.sy(t.v) + 3, `y${t.v}`).toBe(true);
      else expect(y + h / 2).toBeCloseTo(fr.sy(t.v), 5);
    }
    // the labels are drawn where tickSpots says, whatever is shown
    const drawn = svg([[show('axes', 'f', 'span', 'level(A)'), 1]]);
    expect(drawn).toContain('data-tick="x-2"');
    // a tick nothing runs through stays centred under its mark
    const bare: PlotFig = { ...fig, pts: {}, span: null, curves: {}, pieces: {} };
    const [w2] = size('2');
    expect(tickSpots(bare, fr).get('x2')!.x).toBeCloseTo(fr.sx(2) - w2 / 2, 5);
  });

  it('tells whether a segment passes through a box', () => {
    expect(segHitsRect([0, 0], [10, 10], 4, 4, 6, 6)).toBe(true); // through the middle
    expect(segHitsRect([0, 0], [10, 0], 4, 4, 6, 6)).toBe(false); // passes above
    expect(segHitsRect([5, -20], [5, 20], 4, 4, 6, 6)).toBe(true); // a steep sample step that has no vertex inside
    expect(segHitsRect([0, 0], [3, 3], 4, 4, 6, 6)).toBe(false); // stops short
    expect(segHitsRect([5, 5], [5, 5], 4, 4, 6, 6)).toBe(true); // a point inside
  });

  it('draws a tangent of fixed screen length with the kernel slope', () => {
    const seg = (name: string): number[] => nums(/ d="([^"]+)"/.exec(group(svg([...base, [show(`tan(${name})`), 1]]), `tan(${name})`))![1]!);
    const [ax0, ay0, ax1, ay1] = seg('A');
    expect(ay0).toBeCloseTo(fr.sy(3), 1); // horizontal at the maximum
    expect(ay1).toBeCloseTo(fr.sy(3), 1);
    expect(ax1! - ax0!).toBeCloseTo(90, 1);
    expect((ax0! + ax1!) / 2).toBeCloseTo(fr.sx(-1), 1);
    const [cx0, cy0, cx1, cy1] = seg('C'); // slope 9 in maths units, not in pixels
    expect(Math.hypot(cx1! - cx0!, cy1! - cy0!)).toBeCloseTo(90, 0);
    expect((cy0! - cy1!) / (cx1! - cx0!)).toBeCloseTo((9 * (fr.sy(0) - fr.sy(1))) / (fr.sx(1) - fr.sx(0)), 1);
  });

  it('drops guides to both axes and labels a coordinate only where no tick says it', () => {
    const ticked = group(svg([...base, [show('drop(A)'), 1]]), 'drop(A)');
    expect(ticked.match(/stroke-dasharray/g)).toHaveLength(2);
    expect(ticked).not.toContain('<svg '); // -1 and 3 are ticks already
    const odd: PlotFig = { ...fig, pts: { ...fig.pts, E: { x: 0.5, y: -0.375, on: 'f', xtex: '\\dfrac{1}{2}', ytex: '-\\dfrac{3}{8}', slope: -2.25 } } };
    const labelled = group(svg([...base, [show('drop(E)'), 1]], odd), 'drop(E)');
    expect(labelled).toContain('data-latex="\\dfrac{1}{2}"');
    expect(labelled).toContain('data-latex="-\\dfrac{3}{8}"');
    // a point on an axis has only one guide
    const onAxis: PlotFig = { ...fig, pts: { ...fig.pts, E: { x: 1.5, y: 0, on: null, xtex: '\\dfrac{3}{2}', ytex: '0', slope: null } } };
    expect(group(svg([...base, [show('drop(E)'), 1]], onAxis), 'drop(E)').match(/stroke-dasharray/g)).toHaveLength(1);
  });

  it('marks the span with closed or open ends and tints zones by direction', () => {
    const closed = group(svg([[show('span'), 1]]), 'span');
    expect(closed.match(new RegExp(`<circle[^>]*fill="${PLOT_COLORS.span}"`, 'g'))).toHaveLength(2);
    const open = group(svg([[show('span'), 1]], { ...fig, span: { ...fig.span!, closed: [false, true] } }), 'span');
    expect(open.match(new RegExp(`<circle[^>]*fill="${PLOT_COLORS.span}"`, 'g'))).toHaveLength(1);
    const zones = [1, 2, 3].map((i) => group(svg([[show(`zone(f,${i})`), 1]]), `zone(f,${i})`));
    expect(zones.map((z) => /<rect[^>]*fill="(#[0-9a-f]+)"/.exec(z)![1])).toEqual([PLOT_COLORS.up, PLOT_COLORS.down, PLOT_COLORS.up]);
    expect(zones[0]).toContain('\\nearrow');
    expect(zones[1]).toContain('\\searrow');
    // an unbounded piece is clipped to the window
    const x = Number(/<rect x="([\d.]+)"/.exec(zones[0]!)![1]);
    expect(x).toBeCloseTo(fr.left, 1);
  });

  it('keeps a point name where it is whatever else is shown', () => {
    const name = (s: string, n: string): string => new RegExp(`<text x="([\\d.]+)" y="([\\d.]+)"[^>]*>${n}</text>`).exec(s)!.slice(1, 3).join(',');
    for (const n of ['A', 'B', 'C', 'D']) {
      const alone = name(svg([[show(n), 1]]), n);
      expect(name(svg([[show('axes', 'f', 'span', `tan(${n})`, `level(${n})`, 'A', 'B', 'C', 'D'), 1]]), n)).toBe(alone);
    }
    // the maximum is named above it, the minimum below... or wherever the curve is not: never on the dot
    const [ax, ay] = name(svg([[show('A'), 1]]), 'A').split(',').map(Number);
    expect(Math.hypot(ax! - fr.sx(-1), ay! - fr.sy(3))).toBeCloseTo(15, 1);
    expect(ay!).toBeLessThan(fr.sy(3));
  });

  it('writes a measurement at the point it names, beside its name, wherever the point is', () => {
    const at = (s: string, n: string): [number, number] => {
      const m = new RegExp(`data-meas="${n}" data-x="([-\\d.]+)" data-y="([-\\d.]+)"`).exec(s);
      expect(m, n).not.toBeNull();
      return [Number(m![1]), Number(m![2])];
    };
    const pts = fig.pts as Record<string, { x: number; y: number }>;
    for (const n of ['A', 'B', 'C', 'D']) {
      const s = svg([[show('axes', 'f', n), 1], [op({ k: 'fig.meas', ents: [n], tex: `y=${pts[n]!.y}` }), 1]]);
      const [mx, my] = at(s, n);
      const [px, py] = [fr.sx(pts[n]!.x), fr.sy(pts[n]!.y)];
      expect(Math.abs(my - py), n).toBeLessThan(26); // level with the point's name
      expect(Math.abs(mx - px), n).toBeLessThan(70); // next to it, not somewhere else on the curve
      expect(Math.abs(mx - px), n).toBeGreaterThan(8); // and not on the dot
    }
    // one value for two points is written at each of them
    const both = svg([[show('A', 'D'), 1], [op({ k: 'fig.meas', ents: ['A', 'D'], tex: 'y=3' }), 1]]);
    expect(at(both, 'A')[0]).toBeLessThan(at(both, 'D')[0]);
  });

  it('writes a measurement beside the point and flashes every kind of entity', () => {
    const s = svg([[show('A'), 1], [op({ k: 'fig.meas', ents: ['A', 'Z'], tex: '(-1,3)' }), 1]]);
    expect(s.match(/data-meas=/g)).toHaveLength(1);
    expect(s).toContain('data-latex="(-1,3)"');
    const still = svg(base);
    for (const ent of ['f', 'arc(f,2)', 'zone(f,1)', 'A', 'tan(A)', 'level(B)', 'drop(B)', 'span', 'axes']) {
      const mid = svg([...base, [op({ k: 'fig.pulse', ents: [ent] }), 0.3]]);
      expect(mid.length, ent).toBeGreaterThan(still.length);
      expect(svg([...base, [op({ k: 'fig.pulse', ents: [ent] }), 1]]), ent).toBe(still);
    }
  });
});

describe('one stroke per piece of curve', () => {
  const drawn = (s: string, ent: string): boolean => s.includes(`<g data-ent="${ent}">`);

  it('does not draw the whole curve again over its finished arcs, nor an arc over the whole curve', () => {
    const arcs = ['arc(f,1)', 'arc(f,2)', 'arc(f,3)'];
    // an answer sketches `f` on a board that already has the three arcs: nothing is added
    const both = svg([[show('axes', ...arcs), 1], [show('f'), 0.5]]);
    expect(drawn(both, 'f')).toBe(false);
    expect(both).toBe(svg([[show('axes', ...arcs), 1]]));
    // while an arc is missing the whole curve is drawn, and the arcs it covers are not
    const part = svg([[show('axes', 'arc(f,1)', 'arc(f,2)'), 1], [show('f'), 1]]);
    expect([drawn(part, 'f'), drawn(part, 'arc(f,1)'), drawn(part, 'arc(f,2)')]).toEqual([true, false, false]);
    // the whole curve first, then a flash that brings an arc along
    expect(drawn(svg([[show('axes', 'f'), 1], [show('arc(f,2)'), 0.4]]), 'arc(f,2)')).toBe(false);
    // the usual case is untouched: arcs one after the other
    const main = svg([[show('axes', 'arc(f,1)'), 1], [show('arc(f,2)'), 0.5]]);
    expect([drawn(main, 'arc(f,1)'), drawn(main, 'arc(f,2)')]).toEqual([true, true]);
  });

  it('flashes a stroke only as far as it has been drawn', () => {
    const flash = (p: number): number[] => {
      const s = svg([[show('axes'), 1], [show('f'), p], [op({ k: 'fig.pulse', ents: ['f'] }), 0.3]]);
      const d = new RegExp(`<path d="([^"]+)" fill="none" stroke="#f76707"`).exec(s)![1]!;
      return nums(d);
    };
    const fr = plotFrame(fig, box);
    const right = (p: number): number => Math.max(...flash(p).filter((_, i) => i % 2 === 0));
    expect(right(0.3)).toBeLessThan(fr.sx(0)); // the stroke has not reached the y axis, neither has the flash
    expect(right(1)).toBeGreaterThan(fr.sx(1.5));
    // something that is not shown at all still flashes whole (a lesson's own pulse)
    const bare = svg([[show('axes'), 1], [op({ k: 'fig.pulse', ents: ['f'] }), 0.3]]);
    expect(nums(new RegExp(`<path d="([^"]+)" fill="none" stroke="#f76707"`).exec(bare)![1]!).length).toBe(flash(1).length);
  });
});
