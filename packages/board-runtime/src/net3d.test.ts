// Unfolding nets in the 3D view (2026-12, 展开图): `net(EBC,ECD)` on a solid3d figure. The names match
// boardscript/net.py (tests/test_net.py pins the same examples); the turn keeps every face rigid and ends with the
// whole chain in the first face's plane, so the flat distances are the net's (octahedron of side 2: BD' = 2√3).
import { describe, expect, it } from 'vitest';
import type { Fig, Op, PlaneFig, Vec3 } from '@lt/contracts';
import { figState, figSvg, parseEnt, splitPts, type FigOp } from './fig3d';
import { netHinge, netMoved, netNames, netPose } from './net3d';
import { solid3dRenderer } from './figs/solid3d';
import { nameSize, parsePlaneEnts, plane2dHeight, plane2dRenderer } from './figs/plane2d';
import type { FigOps } from './figs/registry';

const r2 = Math.SQRT2;
// two square pyramids on base ABCD (side 2), apexes at height √2: every edge is 2 (lesson lb85c40b0f2, option C)
const octa: Fig = {
  kind: 'solid3d',
  convex: true,
  pts: { A: [0, 0, 0], B: [2, 0, 0], C: [2, 2, 0], D: [0, 2, 0], E: [1, 1, r2], F: [1, 1, -r2] },
  faces: [['E', 'A', 'B'], ['E', 'B', 'C'], ['E', 'C', 'D'], ['E', 'D', 'A'], ['F', 'B', 'A'], ['F', 'C', 'B'], ['F', 'D', 'C'], ['F', 'A', 'D']],
  segs: {},
  camera: { yaw: -20, pitch: 20 },
};
const cube: Fig = {
  kind: 'solid3d',
  convex: true,
  pts: { A: [0, 0, 0], B: [2, 0, 0], C: [2, 2, 0], D: [0, 2, 0], A1: [0, 0, 2], B1: [2, 0, 2], C1: [2, 2, 2], D1: [0, 2, 2] },
  faces: [['A', 'D', 'C', 'B'], ['A1', 'B1', 'C1', 'D1'], ['A', 'B', 'B1', 'A1'], ['B', 'C', 'C1', 'B1'], ['C', 'D', 'D1', 'C1'], ['D', 'A', 'A1', 'D1']],
  segs: {},
  camera: { yaw: -20, pitch: 20 },
};
const dist = (a: Vec3, b: Vec3): number => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const at = (pose: ReturnType<typeof netPose>, name: string): Vec3 => {
  for (const f of pose.faces) {
    const i = f.names.indexOf(name);
    if (i >= 0) return f.pts[i]!;
  }
  throw new Error(name);
};
const show = (ents: string[]): FigOp => ({ k: 'fig.show', id: 's', t: 0, dur: 1000, fig: 'F', ents } as unknown as Extract<Op, { k: 'fig.show' }>);

describe('names and hinges (same rule as boardscript/net.py)', () => {
  it('primes every vertex a later face brings', () => {
    expect(netNames([['E', 'B', 'C'], ['E', 'C', 'D']])).toEqual([['E', 'B', 'C'], ['E', 'C', "D'"]]);
    expect(netNames([['E', 'A', 'B'], ['E', 'B', 'C'], ['E', 'C', 'D']])).toEqual([['E', 'A', 'B'], ['E', 'B', "C'"], ['E', "C'", "D'"]]);
    const strip = netNames([['A', 'B', 'B1', 'A1'], ['B', 'C', 'C1', 'B1'], ['C', 'D', 'D1', 'C1'], ['D', 'A', 'A1', 'D1']]);
    expect([...new Set(strip.flat())]).toEqual(['A', 'B', 'B1', 'A1', "C'", "C1'", "D'", "D1'", "A'", "A1'"]);
  });
  it('finds the shared edge', () => {
    expect(netHinge(['E', 'B', 'C'], ['E', 'C', 'D'])).toEqual(['E', 'C']);
    expect(netHinge(['E', 'A', 'B'], ['E', 'C', 'D'])).toBeNull();
  });
  it('parses the entity and point runs with primes', () => {
    expect(parseEnt('net(EBC,ECD)')).toEqual({ t: 'net', faces: [['E', 'B', 'C'], ['E', 'C', 'D']] });
    expect(parseEnt('net(ABB1A1,BCC1B1)')).toEqual({ t: 'net', faces: [['A', 'B', 'B1', 'A1'], ['B', 'C', 'C1', 'B1']] });
    expect(splitPts("BD'")).toEqual(['B', "D'"]);
    expect(splitPts("A1''C")).toEqual(["A1''", 'C']);
  });
});

describe('the turn', () => {
  const chain = [['E', 'B', 'C'], ['E', 'C', 'D']];
  it('starts folded and ends flat: octahedron, BD\' = 2√3 and ∠BED\' = 120°', () => {
    expect(at(netPose(octa, chain, 0), "D'")).toEqual(octa.pts.D);
    const flat = netPose(octa, chain, 1);
    const [B, C, E, D1] = [at(flat, 'B'), at(flat, 'C'), at(flat, 'E'), at(flat, "D'")];
    expect(dist(B, D1)).toBeCloseTo(2 * Math.sqrt(3), 9);
    const u = sub(B, E);
    const w = sub(D1, E);
    expect((Math.acos(dot(u, w) / (dist(B, E) * dist(D1, E))) * 180) / Math.PI).toBeCloseTo(120, 9);
    // in the plane of EBC, on the other side of EC from B
    const n = cross(sub(B, E), sub(C, E));
    expect(dot(sub(D1, E), n)).toBeCloseTo(0, 9);
    expect(dot(cross(sub(C, E), sub(B, E)), cross(sub(C, E), sub(D1, E)))).toBeLessThan(0);
    // the outside turn: π minus the dihedral angle along EC (cos of the dihedral of a regular octahedron is −1/3)
    expect(Math.abs(flat.angles[1]!)).toBeCloseTo(Math.PI - Math.acos(-1 / 3), 9);
  });
  it('keeps each face rigid on the way', () => {
    for (const t of [0.25, 0.5, 0.75]) {
      const p = netPose(octa, chain, t);
      expect(dist(at(p, "D'"), at(p, 'E'))).toBeCloseTo(2, 9);
      expect(dist(at(p, "D'"), at(p, 'C'))).toBeCloseTo(2, 9);
      expect(at(p, 'B')).toEqual(octa.pts.B); // the first face never moves
    }
  });
  it('rolls a cube\'s lateral strip out into one 8 × 2 rectangle', () => {
    const strip = [['A', 'B', 'B1', 'A1'], ['B', 'C', 'C1', 'B1'], ['C', 'D', 'D1', 'C1'], ['D', 'A', 'A1', 'D1']];
    const flat = netPose(cube, strip, 1);
    expect(dist(at(flat, 'A'), at(flat, "A'"))).toBeCloseTo(8, 9);
    expect(dist(at(flat, 'A'), at(flat, "A1'"))).toBeCloseTo(2 * Math.sqrt(17), 9);
    for (const f of flat.faces) for (const q of f.pts) expect(q[1]).toBeCloseTo(0, 9); // all in the plane y = 0 of ABB1A1
    expect(netMoved(flat).map((m) => m.name)).toEqual(["C'", "C1'", "D'", "D1'", "A'", "A1'"]);
  });
});

describe('drawing', () => {
  it('draws the chain and names the moved vertex D′ when the turn is done', () => {
    const done = figSvg(octa, figState(octa, [[show(['net(EBC,ECD)']), 1]]), { w: 560, h: 316 });
    expect(done).toContain('data-net="EBC"');
    expect(done).toContain(`data-net="ECD'"`);
    expect(done).toMatch(/>D<tspan font-style="normal">′<\/tspan><\/text>/);
    const early = figSvg(octa, figState(octa, [[show(['net(EBC,ECD)']), 0.3]]), { w: 560, h: 316 });
    expect(early).not.toContain('′'); // the name comes with the end of the turn
    expect(early).not.toBe(done);
  });
  it('keeps room for the flat faces from the start (no jump in scale when the turn begins)', () => {
    const used = new Set(['body', 'net(EBC,ECD)']);
    const body = show(['body']);
    const before = figSvg(octa, figState(octa, [[body, 1]]), { w: 560, h: 316, used });
    const plain = figSvg(octa, figState(octa, [[body, 1]]), { w: 560, h: 316 });
    expect(before).not.toBe(plain); // the solid sits where it will once the net is out
    const turning = figSvg(octa, figState(octa, [[body, 1], [show(['net(EBC,ECD)']), 0.01]]), { w: 560, h: 316, used });
    const pt = (svg: string) => svg.match(/<circle cx="([\d.]+)" cy="([\d.]+)"/)?.slice(1);
    expect(pt(turning)).toEqual(pt(before));
  });
  it('a flash of the net needs its faces\' points on the board', () => {
    expect(new Set(solid3dRenderer.basis!(octa, ['net(EBC,ECD)']))).toEqual(new Set(['body', 'E', 'B', 'C', 'D']));
  });
});

// the kernel's flat net of the same chain (plane2d, `net F EBC ECD h=…`): primed names in entities and labels
describe('the flat net (plane2d)', () => {
  const P = (x: number, y: number, side: 'n' | 's' | 'e' | 'w') => ({ x, y, tex: '', side, xtex: '0', ytex: '0' });
  const item = (kind: 'poly' | 'seg', pts: string[]) => ({ kind, pts, path: [], r: null, right: false, label: null, at: null, side: null });
  const net = {
    kind: 'plane2d', w: 520, h: 342.7, scale: 121.05, window: { x0: -2.15, x1: 2.15, y0: -0.42, y1: 2.42 }, axes: false, xticks: [], yticks: [],
    pts: { C: { ...P(260, 50.3, 's'), tex: 'C' }, E: { ...P(260, 292.4, 'n'), tex: 'E' }, B: { ...P(50.3, 171.4, 'w'), tex: 'B' }, "D'": { ...P(469.6, 171.4, 'e'), tex: "D'" } },
    items: { EBC: item('poly', ['E', 'B', 'C']), "ECD'": item('poly', ['E', 'C', "D'"]), "BD'": item('seg', ['B', "D'"]) },
  } as unknown as PlaneFig;
  it('reads entities with primes', () => {
    expect(parsePlaneEnts(net, "BD'")).toEqual([{ t: 'item', name: "BD'" }]);
    expect(parsePlaneEnts(net, "D'B")).toEqual([{ t: 'item', name: "BD'" }]);
    expect(parsePlaneEnts(net, "ED'")).toEqual([{ t: 'edge', a: 'E', b: "D'" }]);
    expect(parsePlaneEnts(net, "D'")).toEqual([{ t: 'pt', name: "D'" }]);
  });
  it('writes D′ with an upright prime', () => {
    const op = { k: 'fig.show', id: 'n', t: 0, dur: 1000, fig: 'N', ents: ['all'] } as unknown as FigOps[number][0];
    const svg = plane2dRenderer.svg(net, [[op, 1]], { w: 560, h: plane2dHeight(net), dyaw: 0, dpitch: 0 });
    expect(svg).toMatch(/>D<tspan font-style="normal">′<\/tspan><\/text>/);
    expect(nameSize("D'").w).toBeGreaterThan(nameSize('D').w);
  });
});
