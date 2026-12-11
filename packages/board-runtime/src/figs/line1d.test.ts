// line1d renderer (v0.5): open / closed ends, infinite ends, tick numbers that do not collide.
import { describe, expect, it } from 'vitest';
import type { LineFig, Op } from '@lt/contracts';
import { figRenderer, flashBasis } from './index';
import { LINE_H, LINE_X0, LINE_X1, SET_STEP, line1dRenderer, lineFrame, lineHeight, lineSvg, parseLineEnt, pointEnd, tickLabels } from './line1d';
import type { FigOp } from './registry';

const ticks = (vs: number[]) => vs.map((v) => ({ v, tex: String(v) }));
// x² − 3x − 4 < 0 → (−1, 4); its complement with closed ends; the point A = 3/2
const FIG: LineFig = {
  kind: 'line1d',
  window: [-2, 5],
  ticks: ticks([-2, -1, 0, 1, 2, 3, 4, 5]),
  sets: {
    s: [{ lo: -1, hi: 4, lo_open: true, hi_open: true, lo_tex: '-1', hi_tex: '4' }],
    c: [
      { lo: null, hi: -1, lo_open: true, hi_open: false, lo_tex: null, hi_tex: '-1' },
      { lo: 4, hi: null, lo_open: false, hi_open: true, lo_tex: '4', hi_tex: null },
    ],
  },
  pts: { A: { x: 1.5, tex: '\\frac{3}{2}' } },
};
const show = (ents: string[], id = 'b1.u1.1'): FigOp => ({ id, at: 0, t: 0, dur: 1000, k: 'fig.show', fig: 'N', ents });
const all = (p = 1): [FigOp, number][] => [[show(['axis', 'set(s)', 'set(c)', 'A']), p]];
const box = { w: 560, h: LINE_H, dyaw: 0, dpitch: 0 };

describe('line1d', () => {
  it('is registered, 96 high (taller with more than two sets), and knows its entities', () => {
    expect(figRenderer('line1d')).toBe(line1dRenderer);
    expect(lineHeight(FIG)).toBe(LINE_H);
    expect(lineHeight({ ...FIG, sets: { a: [], b: [], c: [], d: [] } })).toBe(LINE_H + 2 * SET_STEP);
    expect(parseLineEnt(FIG, 'axis')).toEqual({ t: 'axis' });
    expect(parseLineEnt(FIG, 'set(s)')).toEqual({ t: 'set', s: 's' });
    expect(parseLineEnt(FIG, 'A')).toEqual({ t: 'pt', p: 'A' });
    expect(parseLineEnt(FIG, 'set(x)')).toBeNull();
    expect(parseLineEnt(FIG, 'B')).toBeNull();
  });

  it('maps the window onto the axis and keeps everything inside the box', () => {
    const fr = lineFrame(FIG);
    expect(fr.sx(-2)).toBe(LINE_X0);
    expect(fr.sx(5)).toBe(LINE_X1);
    const svg = lineSvg(FIG, all(), box);
    for (const [, x] of svg.matchAll(/cx="([-\d.]+)"/g)) expect(Number(x)).toBeGreaterThan(0), expect(Number(x)).toBeLessThan(560);
  });

  it('draws a point on an end no set takes hollow, so it never reads as a closed end (FIX5 #14)', () => {
    const only = { ...FIG, sets: { s: FIG.sets.s! }, pts: { A: { x: -1, tex: '-1' }, B: { x: 4, tex: '4' }, C: { x: 1.5, tex: '1.5' } } };
    expect(pointEnd(only, -1)).toBe('open');
    expect(pointEnd(only, 1.5)).toBeNull();
    expect(pointEnd(FIG, -1)).toBe('closed'); // set c takes -1
    const svg = lineSvg(only, [[show(['axis', 'set(s)', 'A', 'B', 'C']), 1]], box);
    for (const name of ['A', 'B']) {
      const g = new RegExp(`<g data-ent="${name}">(.*?)</g>(?=<g data-ent|$)`).exec(svg)![1]!;
      expect(g).toContain('data-pt="open"');
    }
    const c = /<g data-ent="C">(.*?)<\/g>(?=<g data-ent|$)/.exec(svg)![1]!;
    expect(c).not.toContain('data-pt="open"');
  });

  it('draws open ends hollow, closed ends filled, infinite ends as arrows to the edge', () => {
    const svg = lineSvg(FIG, all(), box);
    const s = /<g data-ent="set\(s\)">(.*?)<\/g>(?=<g data-ent|$)/.exec(svg)![1]!;
    expect(s.match(/data-end="open"/g)).toHaveLength(2);
    expect(s).not.toContain('data-end="closed"');
    const c = /<g data-ent="set\(c\)">(.*?)<\/g>(?=<g data-ent|$)/.exec(svg)![1]!;
    expect(c.match(/data-end="closed"/g)).toHaveLength(2);
    expect(c.match(/<path d="M[^"]*" fill="none" stroke="#e8590c" stroke-width="2"/g)).toHaveLength(2); // two arrow heads
    // the two sets sit at different heights above the axis
    const fr = lineFrame(FIG);
    expect(s).toContain(`cy="${fr.setY(0)}"`);
    expect(c).toContain(`cy="${fr.setY(1)}"`);
  });

  it('writes a single value as one dot', () => {
    const one: LineFig = { ...FIG, sets: { r: [{ lo: 1, hi: 1, lo_open: false, hi_open: false, lo_tex: '1', hi_tex: '1' }, { lo: 3, hi: 3, lo_open: false, hi_open: false, lo_tex: '3', hi_tex: '3' }] } };
    const svg = lineSvg(one, [[show(['axis', 'set(r)']), 1]], box);
    expect(svg.match(/data-end="closed"/g)).toHaveLength(2);
  });

  it('numbers every tick when they fit; else every other one, always keeping set ends and points', () => {
    const fr = lineFrame(FIG);
    expect(tickLabels(FIG, fr)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    const dense: LineFig = { ...FIG, window: [-100, 100], ticks: Array.from({ length: 41 }, (_, i) => ({ v: -100 + 5 * i, tex: String(-100 + 5 * i) })), sets: { s: [{ lo: -15, hi: 40, lo_open: true, hi_open: false, lo_tex: '-15', hi_tex: '40' }] }, pts: {} };
    const kept = tickLabels(dense, lineFrame(dense));
    expect(kept.length).toBeLessThan(41);
    const vs = kept.map((i) => dense.ticks[i]!.v);
    expect(vs).toContain(-15);
    expect(vs).toContain(40);
    expect(tickLabels(dense, lineFrame(dense))).toEqual(kept); // deterministic
    const svg = lineSvg(dense, [[show(['axis']), 1]], box);
    expect(svg.match(/data-tick=/g)).toHaveLength(kept.length);
  });

  it('writes a point value under the dot unless a tick already says it', () => {
    const svg = lineSvg(FIG, all(), box);
    const a = /<g data-ent="A">(.*?)<\/g>(?=<g data-ent|$)/.exec(svg)![1]!;
    expect(a).toContain('<svg'); // 3/2 is not a tick: written under the dot
    const onTick: LineFig = { ...FIG, pts: { B: { x: 2, tex: '2' } } };
    const b = /<g data-ent="B">(.*?)$/.exec(lineSvg(onTick, [[show(['axis', 'B']), 1]], box))![1]!;
    expect(b).not.toContain('<svg');
  });

  it('reveals the axis before its numbers, and flashes need the axis', () => {
    const early = lineSvg(FIG, [[show(['axis']), 0.3]], box);
    expect(early).toMatch(/data-tick="0" opacity="0"/);
    expect(lineSvg(FIG, [], box)).toBe('');
    const pulse: Op = { id: 'q.1', at: 0, t: 0, dur: 1000, k: 'fig.pulse', fig: 'N', ents: ['set(s)'] };
    expect(flashBasis(FIG, pulse as FigOp, 0.5)![0]).toMatchObject({ k: 'fig.show', ents: ['axis', 'set(s)'] });
    expect(lineSvg(FIG, [...all(), [pulse as FigOp, 0.25]], box)).toContain('stroke="#f76707"');
  });

  it('matches the snapshot', () => {
    expect(lineSvg(FIG, all(), box)).toMatchSnapshot();
  });
});
