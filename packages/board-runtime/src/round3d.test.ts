// Solids of revolution (2026-12): rims, silhouettes and hidden lines of a cylinder / cone, and the lateral surface
// unrolling (`net(PA)`). The unrolled surface at t = 1 is the kernel's plane net (kernel/plane.py unfold_round): a
// cylinder r = 1, h = π half a turn from A to B gives AB = √(π² + π²); a cone r = 1, l = 3 gives a 120° sector and
// AA' = 3√3. Every intermediate pose is an isometry of the surface (generatrices keep their length).
import { describe, expect, it } from 'vitest';
import type { Fig, Op, PlaneFig, Vec3 } from '@lt/contracts';
import { classifySegs, figState, figSvg, parseEnt, type FigOp } from './fig3d';
import { roundGeo, roundSegVisible, rimRuns, sideCut, sideNames, sidePose, silhouettes, toViewer } from './round3d';
import { plane2dRenderer } from './figs/plane2d';
import type { FigOps } from './figs/registry';

const PI = Math.PI;
const cyl: Fig = {
  kind: 'solid3d',
  convex: true,
  pts: { O: [0, 0, 0], O1: [0, 0, PI], A: [1, 0, 0], A1: [1, 0, PI], B: [-1, 0, PI] },
  faces: [],
  segs: { OO1: ['O', 'O1'], AA1: ['A', 'A1'], OA: ['O', 'A'], O1B: ['O1', 'B'] },
  camera: { yaw: -24, pitch: 18 },
  round: { kind: 'cylinder', bottom: 'O', top: 'O1', r: 1, r2: 1, pts: ['O', 'O1', 'A', 'A1', 'B'] },
};
const h = 2 * Math.SQRT2; // r = 1, l = 3
const cone: Fig = {
  kind: 'solid3d',
  convex: true,
  pts: { O: [0, 0, 0], P: [0, 0, h], A: [1, 0, 0], M: [0.5, 0, h / 2] },
  faces: [],
  segs: { OP: ['O', 'P'], PA: ['P', 'A'], OA: ['O', 'A'] },
  camera: { yaw: -24, pitch: 18 },
  round: { kind: 'cone', bottom: 'O', top: 'P', r: 1, r2: 0, pts: ['O', 'P', 'A'] },
};
const dist = (a: Vec3, b: Vec3): number => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const show = (ents: string[]): FigOp => ({ k: 'fig.show', id: 's', t: 0, dur: 1000, fig: 'F', ents } as unknown as Extract<Op, { k: 'fig.show' }>);
const at = (pose: NonNullable<ReturnType<typeof sidePose>>, name: string): Vec3 => pose.pts.find((p) => p.name === name)!.at;

describe('rims, silhouettes and hidden lines', () => {
  const d = toViewer(cyl.camera);
  it('draws two silhouettes and dashes the back half of the base rim only', () => {
    const g = roundGeo(cyl)!;
    expect(silhouettes(g, d)).toHaveLength(2);
    const base = rimRuns(g, 0, d);
    expect(base.some((r) => r.vis) && base.some((r) => !r.vis)).toBe(true);
    expect(rimRuns(g, 1, d).every((r) => r.vis)).toBe(true); // looking down: the top disc is seen whole
  });
  it('classifies segments by where their midpoint lies', () => {
    const seen = classifySegs(cyl);
    expect(seen['O-O1']).toBe('dashed'); // the axis is inside
    expect(seen['A-O']).toBe('dashed'); // a radius on the base disc, seen from above
    expect(seen['B-O1']).toBe('solid'); // a radius on the top disc
    // the generatrix at A (angle 0) faces the viewer at yaw -24: visible; the one opposite is not
    expect(roundSegVisible(cyl, 'A', 'A1', d)).toBe(true);
    const back: Fig = { ...cyl, pts: { ...cyl.pts, C: [-1, 0, 0] } };
    expect(roundSegVisible(back, 'C', 'B', d)).toBe(false);
    expect(classifySegs(cone)['O-P']).toBe('dashed');
  });
  it('renders the body as rims and silhouettes with the named points', () => {
    const svg = figSvg(cyl, figState(cyl, [[show(['body']), 1]]), { w: 400, h: 300 });
    expect(svg.match(/data-rim="0"/g)!.length).toBeGreaterThanOrEqual(2);
    expect(svg).toContain('data-rim="1"');
    expect(svg.match(/data-silhouette/g)).toHaveLength(2);
    expect(svg).toContain('stroke-dasharray="5 4.5"');
    for (const name of ['O', 'A', 'B']) expect(svg).toContain(`>${name}<`);
    const cone1 = figSvg(cone, figState(cone, [[show(['body']), 1]]), { w: 400, h: 300 });
    expect(cone1).not.toContain('data-rim="1"');
  });
});

describe('the lateral surface unrolling (net(PA))', () => {
  it('reads the cut and the names as boardscript/net.py does', () => {
    expect(parseEnt('net(AA1)')).toEqual({ t: 'net', faces: [['A', 'A1']] });
    expect(sideCut(cyl, ['A1', 'A'])).toEqual(['A', 'A1']);
    expect(sideCut(cyl, ['A', 'B'])).toBeNull();
    expect(sideCut(cone, ['A', 'P'])).toEqual(['P', 'A']);
    expect(sideCut(cone, ['O', 'A'])).toBeNull();
    expect(sideNames(cyl, ['A', 'A1']).map((p) => p.name)).toEqual(['A', 'A1', 'B', "A'", "A1'"]);
    expect(sideNames(cone, ['P', 'A']).map((p) => p.name)).toEqual(['P', 'A', 'M', "A'", "M'"]);
  });
  it('starts on the solid and ends as the plane net (cylinder: AB = √2·π)', () => {
    const p0 = sidePose(cyl, ['A', 'A1'], 0)!;
    expect(dist(at(p0, 'A'), cyl.pts.A!)).toBeLessThan(1e-9);
    expect(dist(at(p0, "A'"), cyl.pts.A!)).toBeLessThan(1e-9);
    const p1 = sidePose(cyl, ['A', 'A1'], 1)!;
    expect(dist(at(p1, 'A'), at(p1, 'B'))).toBeCloseTo(Math.SQRT2 * PI, 9);
    expect(dist(at(p1, 'A'), at(p1, "A'"))).toBeCloseTo(2 * PI, 9);
    // flat, facing the default camera, to the right of the solid, A on the left
    const right: Vec3 = [Math.cos((-24 * PI) / 180), -Math.sin((-24 * PI) / 180), 0];
    expect(dot(sub(at(p1, "A'"), at(p1, 'A')), right)).toBeCloseTo(2 * PI, 6);
    expect(dot(sub(at(p1, 'A'), cyl.pts.O!), right)).toBeGreaterThan(1);
  });
  it('keeps the surface isometric on the way (cone: the generatrices keep length 3)', () => {
    for (const t of [0, 0.3, 0.7, 1]) {
      const p = sidePose(cone, ['P', 'A'], t)!;
      expect(dist(at(p, 'P'), at(p, 'A'))).toBeCloseTo(3, 9);
      expect(dist(at(p, 'P'), at(p, "A'"))).toBeCloseTo(3, 9);
      expect(dist(at(p, 'P'), at(p, 'M'))).toBeCloseTo(1.5, 9);
    }
    const flat = sidePose(cone, ['P', 'A'], 1)!;
    const [u, v] = [sub(at(flat, 'A'), at(flat, 'P')), sub(at(flat, "A'"), at(flat, 'P'))];
    expect((Math.acos(dot(u, v) / 9) * 180) / PI).toBeCloseTo(120, 6);
    expect(dist(at(flat, 'A'), at(flat, "A'"))).toBeCloseTo(3 * Math.sqrt(3), 9);
    // the sector hangs from its apex: the fixed generatrix points straight down
    const mid = sub(at(flat, 'M'), at(flat, "M'"));
    expect(Math.abs(mid[2])).toBeLessThan(1e-9);
  });
  it('draws the unrolling surface and labels its points, keeping room for it from the start', () => {
    const half = figSvg(cone, figState(cone, [[show(['body']), 1], [show(['net(PA)']), 1]]), { w: 500, h: 320 });
    expect(half).toContain('data-net="PA"');
    expect(half).toContain(`>A<tspan font-style="normal">′</tspan>`);
    const before = figSvg(cone, figState(cone, [[show(['body']), 1]]), { w: 500, h: 320, used: new Set(['net(PA)']) });
    const plain = figSvg(cone, figState(cone, [[show(['body']), 1]]), { w: 500, h: 320 });
    expect(before).not.toEqual(plain); // the fit leaves room for the flat sector
  });
});

describe('plane2d sector items (the kernel net of a cone)', () => {
  const fig: PlaneFig = {
    kind: 'plane2d', w: 300, h: 200, scale: 50, window: { x0: -3, x1: 3, y0: -3, y1: 1 }, axes: false, xticks: [], yticks: [],
    pts: {
      P: { x: 150, y: 150, tex: 'P', side: 'n', xtex: '0', ytex: '0' },
      A: { x: 20, y: 75, tex: 'A', side: 'w', xtex: '', ytex: '' },
      "A'": { x: 280, y: 75, tex: "A'", side: 'e', xtex: '', ytex: '' },
    },
    items: {
      "PAA'": { kind: 'sector', pts: ['P', 'A', "A'"], path: [[[150, 150], [20, 75], [80, 20], [150, 0], [220, 20], [280, 75], [150, 150]]], r: null, right: false, label: null, at: null, side: null, arcs: [1] },
    },
  };
  const ops = (ents: string[]): FigOps => [[{ k: 'fig.show', id: 's', t: 0, dur: 500, fig: 'N', ents } as unknown as FigOp, 1]];
  it('draws the outline and takes its straight sides as segments, not the arc', () => {
    const svg = plane2dRenderer.svg(fig, ops(["PAA'"]), { w: 360, h: 260, dyaw: 0, dpitch: 0 });
    expect(svg).toContain(`data-ent="PAA'"`);
    const chord = plane2dRenderer.svg(fig, ops(["PAA'", "AA'"]), { w: 360, h: 260, dyaw: 0, dpitch: 0 });
    expect(chord).toContain(`data-ent="AA'"`); // the chord is drawn: the arc is not that edge
    const side = plane2dRenderer.svg(fig, ops(["PAA'", 'PA']), { w: 360, h: 260, dyaw: 0, dpitch: 0 });
    expect(side).not.toContain('data-ent="PA"'); // a straight side is the sector's own stroke
  });
});
