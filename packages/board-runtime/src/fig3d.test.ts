import { describe, expect, it } from 'vitest';
import type { Op } from '@lt/contracts';
import { goldenSolid } from './golden';
import { classifySegs, figFit, figState, figSvg, frontFaces, parseEnt, project, pulseLevel, segKey, splitPts, viewDir, type FigOp } from './fig3d';

const p01 = goldenSolid('p01');
const p02 = goldenSolid('p02');
const k = (s: string) => segKey(...(splitPts(s) as [string, string]));
const pick = (c: Record<string, string>, names: string[]) => Object.fromEntries(names.map((n) => [n, c[k(n)]]));

describe('projection', () => {
  it('follows the contract camera convention', () => {
    // yaw 0, pitch 0: looking along +y; x to the right, z up, nearer = smaller y
    expect(project([1, 0, 0], { yaw: 0, pitch: 0 })).toMatchObject({ x: 1, y: 0 });
    expect(project([0, 0, 1], { yaw: 0, pitch: 0 }).y).toBeCloseTo(1);
    expect(project([0, -1, 0], { yaw: 0, pitch: 0 }).depth).toBeCloseTo(1);
    // pitch 90: looking straight down
    expect(project([0, 0, 1], { yaw: 0, pitch: 90 }).depth).toBeCloseTo(1);
    const d = viewDir({ yaw: -12, pitch: 18 });
    const q = project(d, { yaw: -12, pitch: 18 });
    expect(q.x).toBeCloseTo(0);
    expect(q.y).toBeCloseTo(0);
    expect(q.depth).toBeCloseTo(1);
  });

  it('parses entity strings', () => {
    expect(splitPts('A1M')).toEqual(['A1', 'M']);
    expect(parseEnt('P')).toEqual({ t: 'pt', p: 'P' });
    expect(parseEnt('A1M')).toEqual({ t: 'seg', a: 'A1', b: 'M' });
    expect(parseEnt('face(B,C,C1,B1)')).toEqual({ t: 'face', pts: ['B', 'C', 'C1', 'B1'] });
    expect(parseEnt('ang(B,E,D)')).toEqual({ t: 'ang', pts: ['B', 'E', 'D'] });
    expect(parseEnt('body')).toEqual({ t: 'body' });
    expect(parseEnt('nope')).toBeNull();
  });
});

describe('hidden-edge rule', () => {
  it('p01 default view matches the hand annotation', () => {
    // Seen from the front, slightly right and above: faces PAB and PBC face the viewer.
    expect(frontFaces(p01, p01.camera)).toEqual([false, true, true, false, false]);
    const c = classifySegs(p01);
    expect(pick(c, ['PA', 'PB', 'PC', 'AB', 'BC', 'PD', 'AD', 'CD'])).toEqual({
      PA: 'solid', PB: 'solid', PC: 'solid', AB: 'solid', BC: 'solid', // on a front face
      PD: 'dashed', AD: 'dashed', CD: 'dashed', // both neighbours face away
    });
    expect(pick(c, ['AC', 'BD', 'BE', 'DE'])).toEqual({
      AC: 'dashed', BD: 'dashed', // diagonals of the base, which faces down
      BE: 'solid', // B and E both lie on the front face PBC
      DE: 'dashed', // D is only on back faces
    });
    expect(Object.keys(c)).toHaveLength(12);
  });

  it('p02 default view matches the hand annotation', () => {
    const c = classifySegs(p02);
    expect(pick(c, ['AB', 'BC', 'AC', 'AA1', 'BB1', 'CC1', 'A1B1', 'B1C1', 'A1C1', 'AM', 'A1M'])).toEqual({
      AB: 'solid', BC: 'solid', AC: 'dashed', AA1: 'solid', BB1: 'solid', CC1: 'solid',
      A1B1: 'solid', B1C1: 'solid', A1C1: 'solid', AM: 'dashed', A1M: 'dashed',
    });
  });

  it('is recomputed for another view: from below the base is in front', () => {
    const c = classifySegs(p01, { yaw: -12, pitch: -40 });
    expect(pick(c, ['AD', 'CD', 'AC', 'BD'])).toEqual({ AD: 'solid', CD: 'solid', AC: 'solid', BD: 'solid' });
    // from behind and to the left, PCD and PDA face the viewer instead
    const back = classifySegs(p01, { yaw: 120, pitch: 18 });
    expect(pick(back, ['PD', 'AB', 'DE', 'BE'])).toEqual({ PD: 'solid', AB: 'dashed', DE: 'solid', BE: 'dashed' });
  });
});

describe('figState / figSvg', () => {
  const op = (o: Partial<Op> & { k: string }): FigOp => ({ id: 'x', at: 0, t: 0, dur: 1000, fig: 'F', ...o }) as FigOp;
  const body = op({ k: 'fig.show', ents: ['body'] });

  it('nothing is visible until shown; body shows every edge and vertex', () => {
    expect(figSvg(p01, figState(p01, []), { w: 560, h: 316 })).toBe('');
    const st = figState(p01, [[body, 1]]);
    expect(st.segs.size).toBe(8);
    expect([...st.pts.keys()].sort()).toEqual(['A', 'B', 'C', 'D', 'P']);
    const svg = figSvg(p01, st, { w: 560, h: 316 });
    expect(svg.match(/<line /g)).toHaveLength(8);
    expect(svg.match(/stroke-dasharray="5 4.5"/g)).toHaveLength(3); // PD, AD, CD
    expect(svg.match(/<text /g)).toHaveLength(5);
  });

  it('is a pure function of progress', () => {
    const half = figSvg(p01, figState(p01, [[body, 0.5]]), { w: 560, h: 316 });
    expect(half).toBe(figSvg(p01, figState(p01, [[body, 0.5]]), { w: 560, h: 316 }));
    expect(half).not.toBe(figSvg(p01, figState(p01, [[body, 1]]), { w: 560, h: 316 }));
  });

  it('pulses flash and leave nothing behind', () => {
    expect(pulseLevel(0)).toBe(0);
    expect(pulseLevel(1)).toBe(0);
    expect(pulseLevel(0.25)).toBeCloseTo(1);
    const pulse = op({ k: 'fig.pulse', ents: ['PC', 'face(P,A,C)'] });
    const done = figSvg(p01, figState(p01, [[body, 1], [pulse, 1]]), { w: 560, h: 316 });
    expect(done).toBe(figSvg(p01, figState(p01, [[body, 1]]), { w: 560, h: 316 }));
    const mid = figSvg(p01, figState(p01, [[body, 1], [pulse, 0.25]]), { w: 560, h: 316 });
    expect(mid).toContain('<polygon');
    expect(mid.length).toBeGreaterThan(done.length);
  });

  it('draws marks, measurements and the turned view', () => {
    const st = figState(p01, [
      [body, 1],
      [op({ k: 'fig.show', ents: ['BE', 'E', 'DE'] }), 1],
      [op({ k: 'fig.mark', rel: 'right', pts: ['B', 'E', 'P'] }), 1],
      [op({ k: 'fig.mark', rel: 'arc', pts: ['B', 'E', 'D'] }), 0.5],
      [op({ k: 'fig.meas', ents: ['BE', 'DE'], tex: '\\dfrac{2 \\sqrt{6}}{3}' }), 1],
      [op({ k: 'fig.view', spin: 20, yaw: null, pitch: null }), 1],
    ]);
    expect(st.cam).toEqual({ yaw: 8, pitch: 18 });
    expect(st.marks.size).toBe(2);
    expect([...st.meas.keys()]).toEqual([k('BE'), k('DE')]);
    const svg = figSvg(p01, st, { w: 560, h: 316 });
    expect(svg.match(/pathLength="1"/g)).toHaveLength(2);
    expect(svg.match(/<svg /g)).toHaveLength(2); // two measurement labels
    expect(svg).not.toBe(figSvg(p01, st, { w: 560, h: 316, dyaw: 30 }));
    // absolute view targets ease toward the given angles
    expect(figState(p01, [[op({ k: 'fig.view', yaw: 40, pitch: 30, spin: null }), 1]]).cam).toEqual({ yaw: 40, pitch: 30 });
  });

  it('writes a measurement at the middle of its projected segment and keeps it there as the view turns', () => {
    const meas = op({ k: 'fig.meas', ents: ['BD'], tex: '2\\sqrt{2}' });
    const at = (svg: string): { x: number; y: number } => {
      const m = svg.match(/data-meas="BD" data-x="([-\d.]+)" data-y="([-\d.]+)"/);
      expect(m).not.toBeNull();
      return { x: Number(m![1]), y: Number(m![2]) };
    };
    for (const view of [{}, { dyaw: 40 }, { dyaw: -70 }, { dyaw: 120, dpitch: 15 }]) {
      for (const turn of [null, 35]) {
        const ops: [FigOp, number][] = [[body, 1], [op({ k: 'fig.show', ents: ['BD'] }), 1], [meas, 1]];
        if (turn != null) ops.push([op({ k: 'fig.view', spin: turn, yaw: null, pitch: null }), 1]);
        const st = figState(p01, ops);
        const box = { w: 560, h: 316, ...view };
        const svg = figSvg(p01, st, box);
        // B and D on screen for this camera
        const cam = { yaw: st.cam.yaw + (box.dyaw ?? 0), pitch: st.cam.pitch + ((box as { dpitch?: number }).dpitch ?? 0) };
        const { scale, center, ox, oy } = figFit(p01, box.w, box.h);
        const c0 = project(center, cam);
        const S = (n: string) => {
          const q = project(p01.pts[n]!, cam);
          return { x: box.w / 2 + (q.x - c0.x + ox) * scale, y: box.h / 2 - (q.y - c0.y + oy) * scale };
        };
        const [b, d] = [S('B'), S('D')];
        const L = Math.hypot(d.x - b.x, d.y - b.y);
        const [ux, uy] = [(d.x - b.x) / L, (d.y - b.y) / L];
        const c = at(svg);
        const along = ((c.x - b.x) * ux + (c.y - b.y) * uy) / L;
        const across = Math.abs((c.x - b.x) * -uy + (c.y - b.y) * ux);
        expect(along, JSON.stringify(box)).toBeCloseTo(0.5, 2); // at the middle of BD as drawn now
        expect(across).toBeGreaterThan(5); // beside the line, not on it
        expect(across).toBeLessThan(40);
      }
    }
    // turning the camera moves the value with its segment
    const base: [FigOp, number][] = [[body, 1], [op({ k: 'fig.show', ents: ['BD'] }), 1], [meas, 1]];
    expect(at(figSvg(p01, figState(p01, base), { w: 560, h: 316, dyaw: 60 }))).not.toEqual(at(figSvg(p01, figState(p01, base), { w: 560, h: 316 })));
  });

  it('fits the figure inside its block for the default view, centred', () => {
    for (const fig of [p01, p02]) {
      const { scale, center, ox, oy } = figFit(fig, 560, 316);
      const c = project(center, fig.camera);
      const xs: number[] = [];
      const ys: number[] = [];
      for (const p of Object.values(fig.pts)) {
        const q = project(p, fig.camera);
        xs.push(280 + (q.x - c.x + ox) * scale);
        ys.push(158 - (q.y - c.y + oy) * scale);
      }
      expect(Math.min(...xs)).toBeGreaterThanOrEqual(54 - 0.01);
      expect(Math.max(...xs)).toBeLessThanOrEqual(560 - 54 + 0.01);
      expect(Math.min(...ys)).toBeGreaterThanOrEqual(32 - 0.01);
      expect(Math.max(...ys)).toBeLessThanOrEqual(316 - 32 + 0.01);
      expect(Math.min(...xs) + Math.max(...xs)).toBeCloseTo(560);
      expect(Math.min(...ys) + Math.max(...ys)).toBeCloseTo(316);
      expect(scale).toBeGreaterThan(80);
    }
  });
});
