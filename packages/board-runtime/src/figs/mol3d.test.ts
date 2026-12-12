// mol3d renderer beyond the acceptance tests of figs/v03.test.ts: the painter's order of sticks,
// lobes that point away, straight angles from every side, where the value of an angle is written,
// and molecules larger than the four of p06.
import { describe, expect, it } from 'vitest';
import type { Mol, MolFig, Vec3 } from '@lt/contracts';
import { project } from '../fig3d';
import { goldenMol } from '../golden';
import { MOL_H, mol3dRenderer, molCells, parseMolEnt, type FigOp, type FigOps } from './index';
import { drawnMol } from './mol3d';

const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, fig: 'M', ...o }) as unknown as FigOp;
const show = (...ents: string[]): FigOp => op({ k: 'fig.show', ents });
const pulse = (...ents: string[]): FigOp => op({ k: 'fig.pulse', ents, dur: 1000 });
const meas = (tex: string, ...ents: string[]): FigOp => op({ k: 'fig.meas', ents, tex });
const view = (o: { yaw?: number; pitch?: number; spin?: number }): FigOp => op({ k: 'fig.view', yaw: null, pitch: null, spin: null, ...o });
const W = 560;
const svgOf = (fig: MolFig, ops: FigOps, dyaw = 0, dpitch = 0): string => mol3dRenderer.svg(fig, ops, { w: W, h: MOL_H, dyaw, dpitch });
const attrs = (svg: string, name: string): string[] => [...svg.matchAll(new RegExp(`${name}="([^"]*)"`, 'g'))].map((m) => m[1]!);
const tagOf = (svg: string, key: string, value: string): string => svg.match(new RegExp(`<[^>]*${key}="${value.replace(/[()]/g, '\\$&')}"[^>]*>`))?.[0] ?? '';
const num = (tag: string, name: string): number => Number(tag.match(new RegExp(`${name}="(-?[\\d.]+)"`))?.[1] ?? NaN);
/** markup of one molecule's group */
const molOf = (svg: string, id: string): string => {
  const start = svg.indexOf(`<g data-mol="${id}"`);
  const next = svg.indexOf('<g data-mol=', start + 1);
  return start < 0 ? '' : svg.slice(start, next < 0 ? undefined : next);
};

const R: Record<string, number> = { H: 0.22, S: 0.38, P: 0.38, Cl: 0.38 };
/** A molecule AXn from its bond and lone-pair directions (what the kernel's templates give). */
function axn(id: string, centre: string, around: string, dirs: Vec3[], lobes: Vec3[] = [], order: 1 | 2 | 3 = 1, edges: [number, number][] = []): Mol {
  return {
    id, tex: `\\ce{${id}}`, shape: '形状',
    atoms: [{ el: centre, pos: [0, 0, 0], r: R[centre] ?? 0.32 }, ...dirs.map((pos) => ({ el: around, pos, r: R[around] ?? 0.32 }))],
    bonds: dirs.map((_, i) => ({ a: 0, b: i + 1, order })),
    lobes: lobes.map((dir) => ({ at: 0, dir })),
    angle: { a: 1, v: 0, b: 2 },
    cage: { pts: [...dirs, ...lobes], edges },
  };
}
const OCTA: Vec3[] = [[0, 0, 1], [1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1]];
const SF6 = axn('SF6', 'S', 'F', OCTA, [], 1, [[0, 1], [0, 2], [0, 3], [0, 4], [1, 2], [1, 4], [1, 5], [2, 3], [2, 5], [3, 4], [3, 5], [4, 5]]);
const HCN3 = axn('X2', 'C', 'N', [[1, 0, 0], [-1, 0, 0]], [], 3); // a triple bond on each side
const figOf = (...mols: Mol[]): MolFig => ({ kind: 'mol3d', camera: { yaw: -20, pitch: 18 }, mols });
const everything = (fig: MolFig): FigOps => [[show(...fig.mols.flatMap((m) => [`mol(${m.id})`, `lp(${m.id})`, `ang(${m.id})`, `cage(${m.id})`, `shape(${m.id})`])), 1]];

describe('mol3d cells', () => {
  it('gives every molecule a cell of its own at one scale, whatever their number', () => {
    for (const n of [1, 2, 3, 4, 6]) {
      const fig = figOf(...Array.from({ length: n }, (_, i) => ({ ...SF6, id: `M${i}` })));
      const cells = molCells(fig, { w: W, h: MOL_H });
      expect(cells).toHaveLength(n);
      const cw = W / n;
      cells.forEach((c, i) => {
        expect(c.scale).toBe(cells[0]!.scale);
        expect(c.cx).toBeCloseTo(cw * (i + 0.5), 6);
        expect(c.reach).toBeLessThanOrEqual(cw / 2 - 6); // turned any way, a model stays in its cell
        expect(c.cy - c.reach).toBeGreaterThanOrEqual(6);
        expect(c.formulaY).toBeGreaterThan(c.cy + c.reach + 16);
        expect(c.shapeY).toBeLessThan(MOL_H - 8);
      });
    }
    expect(molCells(figOf(), { w: W, h: MOL_H })).toEqual([]);
    expect(svgOf(figOf(), [])).toBe('');
  });

  it('keeps every ball inside the block while the models turn', () => {
    const fig = figOf(SF6, axn('PCl5', 'P', 'Cl', [[0, 0, 1], [1, 0, 0], [-0.5, 0.866025, 0], [-0.5, -0.866025, 0], [0, 0, -1]]), goldenMol().mols[1]!, goldenMol().mols[3]!);
    const cells = molCells(fig, { w: W, h: MOL_H });
    for (const [dyaw, dpitch] of [[0, 0], [45, 30], [90, -60], [200, 80]] as const) {
      const s = svgOf(fig, everything(fig), dyaw, dpitch);
      expect(s).not.toContain('NaN');
      fig.mols.forEach((m, i) => {
        const g = molOf(s, m.id);
        expect([...g.matchAll(/data-atom="[^"]*"[^>]*transform="translate\((-?[\d.]+) (-?[\d.]+)\)"><circle r="([\d.]+)"/g)]).toHaveLength(m.atoms.length);
        for (const t of g.matchAll(/data-atom="[^"]*"[^>]*transform="translate\((-?[\d.]+) (-?[\d.]+)\)"><circle r="([\d.]+)"/g)) {
          const [x, y, r] = [Number(t[1]), Number(t[2]), Number(t[3])];
          expect(Math.abs(x - cells[i]!.cx) + r, m.id).toBeLessThanOrEqual(W / 8 + 0.01);
          expect(y - r, m.id).toBeGreaterThan(0);
          expect(y + r, m.id).toBeLessThan(cells[i]!.formulaY - 14);
        }
      });
    }
  });
});

describe('mol3d painting', () => {
  const fig = goldenMol();
  const all: FigOps = [[show('mol(CH4)', 'mol(NH3)', 'mol(H2O)', 'mol(CO2)'), 1]];

  it('paints every stick between the two balls it joins', () => {
    const big = figOf(SF6, ...fig.mols);
    for (const dyaw of [0, 37, 90, 151, 222, 305]) {
      for (const dpitch of [0, 40, -50]) {
        const s = svgOf(big, [[show(...big.mols.map((m) => `mol(${m.id})`)), 1]], dyaw, dpitch);
        for (const m of big.mols) {
          const order = [...molOf(s, m.id).matchAll(/data-(atom|bond)="[^":]*:([\d-]+)"/g)].map((x) => `${x[1]}:${x[2]}`);
          expect(order).toHaveLength(m.atoms.length + m.bonds.length);
          for (const b of m.bonds) {
            const [ia, ib, is] = [order.indexOf(`atom:${b.a}`), order.indexOf(`atom:${b.b}`), order.indexOf(`bond:${b.a}-${b.b}`)];
            expect(is, `${m.id} ${b.a}-${b.b} @${dyaw},${dpitch}`).toBeGreaterThan(Math.min(ia, ib));
            expect(is, `${m.id} ${b.a}-${b.b} @${dyaw},${dpitch}`).toBeLessThan(Math.max(ia, ib));
          }
        }
      }
    }
  });

  it('builds a model up: the centre, then the sticks, then the atoms at their ends and the formula', () => {
    const at = (p: number): string => svgOf(fig, [[show('mol(CH4)'), p]]);
    expect(attrs(at(0.15), 'data-atom')).toEqual(['CH4:0']);
    expect(attrs(at(0.15), 'data-bond')).toEqual([]);
    expect(attrs(at(0.5), 'data-atom')).toEqual(['CH4:0']);
    expect(attrs(at(0.5), 'data-bond')).toHaveLength(4);
    expect(attrs(at(1), 'data-atom')).toHaveLength(5);
    expect(tagOf(at(0.5), 'data-formula', 'CH4')).not.toBe('');
    expect(at(0.5)).toMatch(/<g opacity="0">[^<]*<svg[^>]*data-formula="CH4"/); // not written yet
    expect(at(1)).toMatch(/<g opacity="1">[^<]*<svg[^>]*data-formula="CH4"/);
    for (const p of [0.1, 0.4, 0.7, 1]) expect(at(p)).toBe(at(p));
  });

  it('draws as many sticks as the bond order and one shaded fill per element on the board', () => {
    const strands = (s: string, bond: string): number => (s.slice(s.indexOf(`data-bond="${bond}"`)).split('</g>')[0]!.match(/stroke="#343a40"/g) ?? []).length;
    const s = svgOf(fig, all);
    expect(strands(s, 'CH4:0-1')).toBe(1);
    expect(strands(s, 'CO2:0-1')).toBe(2);
    expect(strands(svgOf(figOf(HCN3), [[show('mol(X2)'), 1]]), 'X2:0-2')).toBe(3);
    expect(attrs(s, 'id').sort()).toEqual(['lt-ball-C', 'lt-ball-H', 'lt-ball-N', 'lt-ball-O']);
    expect(attrs(svgOf(fig, [[show('mol(H2O)'), 1]]), 'id').sort()).toEqual(['lt-ball-H', 'lt-ball-O']);
    // an element without a colour of its own still gets a ball
    const odd = svgOf(figOf(axn('XeF2', 'Xx', 'F', [[1, 0, 0], [-1, 0, 0]])), [[show('mol(XeF2)'), 1]]);
    expect(odd).toContain('id="lt-ball-Xx"');
    expect(odd).toContain('>Xx</text>');
  });

  it('follows fig.view like a solid does, and clamps the pitch of a drag', () => {
    const still = svgOf(fig, all);
    expect(svgOf(fig, [...all, [view({ yaw: 40 }), 1]])).toBe(svgOf(fig, all, 60)); // a target, from -20
    expect(svgOf(fig, [...all, [view({ pitch: 48 }), 1]])).toBe(svgOf(fig, all, 0, 30));
    expect(svgOf(fig, [...all, [view({ spin: 360 }), 1]]).length).toBe(still.length);
    expect(svgOf(fig, all, 0, 500)).toBe(svgOf(fig, all, 0, 71)); // 18 + 71 = 89
    const z = (s: string): number => num(tagOf(s, 'data-atom', 'CH4:1'), 'data-z');
    expect(z(svgOf(fig, all, 30))).toBeCloseTo(project(fig.mols[0]!.atoms[1]!.pos, { yaw: 10, pitch: 18 }).depth, 3);
  });
});

describe('mol3d lone pairs, angles and outlines', () => {
  const fig = goldenMol();
  const all: FigOps = [[show('mol(CH4)', 'mol(NH3)', 'mol(H2O)', 'mol(CO2)'), 1]];

  it('starts a lobe that points away at the rim of its atom, and hides one that is right behind it', () => {
    const lobe = (s: string, key: string): string => s.slice(s.indexOf(`data-lobe="${key}"`)).split('</g>')[0]!;
    const near = lobe(svgOf(fig, [...all, [show('lp(NH3)'), 1]]), 'NH3:0'); // (0,0,1) seen from above the horizon
    expect(near).toContain('<path');
    expect(near.match(/<circle/g)).toHaveLength(2); // the two electrons
    const cell = molCells(fig, { w: W, h: MOL_H })[1]!;
    const start = (g: string): [number, number] => g.match(/d="M(-?[\d.]+) (-?[\d.]+)/)!.slice(1, 3).map(Number) as [number, number];
    const rpx = 0.32 * cell.scale;
    // seen from below, the lobe points away: it comes out from behind the ball, at its rim
    const away = lobe(svgOf(fig, [...all, [show('lp(NH3)'), 1]], 0, -60), 'NH3:0');
    const [ax, ay] = start(away);
    expect(Math.hypot(ax - cell.cx, ay - cell.cy)).toBeCloseTo(rpx, 0);
    const [nx, ny] = start(near);
    expect(Math.hypot(nx - cell.cx, ny - cell.cy)).toBeLessThan(rpx - 0.5); // on the face of the ball
    // seen from straight below it is hidden by its atom: the group is there, with nothing in it
    const hidden = svgOf(fig, [...all, [show('lp(NH3)'), 1]], 0, -500);
    expect(hidden).toMatch(/<g data-lobe="NH3:0" data-z="-[\d.]+"><\/g>/);
    expect(parseMolEnt(fig, 'lp(CH4)')).toBeNull();
    expect(parseMolEnt(fig, 'lp(H2O)')).toEqual({ t: 'lp', m: 2 });
    expect(svgOf(fig, [...all, [show('lp(CH4)', 'lp(CO2)', 'mol(SO2)', 'NH3'), 1]])).toBe(svgOf(fig, all));
  });

  it('paints the lobes in depth order with the balls (FIX3 §7)', () => {
    const order = (s: string, mol: string): string[] => {
      const g = s.slice(s.indexOf(`data-mol="${mol}"`), s.indexOf('data-formula="' + mol));
      return [...g.matchAll(/data-(atom|lobe)="([^"]+)"/g)].map((m) => `${m[1]}:${m[2]!.split(':')[1]}`);
    };
    const zs = (s: string, mol: string): number[] => {
      const g = s.slice(s.indexOf(`data-mol="${mol}"`), s.indexOf('data-formula="' + mol));
      return [...g.matchAll(/data-(?:atom|lobe)="[^"]+"[^>]*?data-z="(-?[\d.]+)"/g)].map((m) => Number(m[1]));
    };
    const shown: FigOps = [...all, [show('lp(NH3)', 'lp(H2O)'), 1]];
    // water at the default camera: one lobe points away (under the oxygen), the other at the viewer (over it)
    const water = order(svgOf(fig, shown), 'H2O');
    expect(water.indexOf('lobe:1')).toBeLessThan(water.indexOf('atom:0'));
    expect(water.indexOf('lobe:0')).toBeGreaterThan(water.indexOf('atom:0'));
    // turned half way round they change places
    const back = order(svgOf(fig, shown, 180), 'H2O');
    expect(back.indexOf('lobe:0')).toBeLessThan(back.indexOf('atom:0'));
    expect(back.indexOf('lobe:1')).toBeGreaterThan(back.indexOf('atom:0'));
    // from any side: balls and lobes never go back in depth
    for (const [dyaw, dpitch] of [[0, 0], [50, 0], [130, 20], [200, -40], [300, 60], [0, -100]] as const) {
      for (const mol of ['NH3', 'H2O']) {
        const z = zs(svgOf(fig, shown, dyaw, dpitch), mol);
        expect(z.length, `${mol} ${dyaw},${dpitch}`).toBe(mol === 'NH3' ? 5 : 5);
        for (let i = 1; i < z.length; i++) expect(z[i]!, `${mol} ${dyaw},${dpitch}`).toBeGreaterThanOrEqual(z[i - 1]! - 1e-9);
      }
    }
    // seen from below, ammonia's lobe points away and a hydrogen is in front of it: the lobe is painted before that ball
    const below = order(svgOf(fig, shown, 0, -60), 'NH3');
    expect(below[0]).toBe('lobe:0');
    // a lobe without its molecule is still drawn (an answer that only shows lp)
    expect(svgOf(fig, [[show('lp(H2O)'), 1]])).toContain('data-lobe="H2O:0"');
  });

  it('draws a straight angle as a half circle from every side', () => {
    const cell = molCells(fig, { w: W, h: MOL_H })[3]!;
    for (const [dyaw, dpitch] of [[0, 0], [110, 0], [110, -18], [20, 71], [290, -40]] as const) {
      const s = svgOf(fig, [...all, [show('ang(CO2)'), 1], [meas('180^\\circ', 'ang(CO2)'), 1]], dyaw, dpitch);
      expect(s, `${dyaw},${dpitch}`).not.toContain('NaN');
      expect(s).toContain('data-ent="ang(CO2)"');
      expect(Number.isFinite(num(tagOf(s, 'data-meas', 'ang(CO2)'), 'data-x'))).toBe(true);
    }
    // from the default side the arc goes over the carbon, and the value is written above it
    const s = svgOf(fig, [...all, [show('ang(CO2)'), 1], [meas('180^\\circ', 'ang(CO2)'), 1]]);
    const ys = [...molOf(s, 'CO2').slice(molOf(s, 'CO2').indexOf('data-ent="ang(CO2)"')).match(/d="([^"]*)"/)![1]!.matchAll(/[ML](-?[\d.]+) (-?[\d.]+)/g)].map((m) => Number(m[2]));
    expect(Math.min(...ys)).toBeLessThan(cell.cy - 0.4 * cell.scale);
    expect(Math.max(...ys)).toBeLessThan(cell.cy + 0.25 * cell.scale);
    expect(num(tagOf(s, 'data-meas', 'ang(CO2)'), 'data-y')).toBeLessThan(Math.min(...ys));
  });

  it('writes the value of an angle beside its arc, clear of the balls', () => {
    const tex = ["109^\\circ28'", '107^\\circ', '105^\\circ', '180^\\circ'];
    const cells = molCells(fig, { w: W, h: MOL_H });
    for (const spin of [0, 50, 140, 260]) {
      const ops: FigOps = [...all, [view({ spin }), 1], [show(...fig.mols.map((m) => `ang(${m.id})`)), 1], ...fig.mols.map((m, i) => [meas(tex[i]!, `ang(${m.id})`), 1] as const)];
      const s = svgOf(fig, ops);
      expect(attrs(s, 'data-meas')).toEqual(fig.mols.map((m) => `ang(${m.id})`));
      fig.mols.forEach((m, i) => {
        const t = tagOf(s, 'data-meas', `ang(${m.id})`);
        const [x, y] = [num(t, 'data-x'), num(t, 'data-y')];
        const c = cells[i]!;
        expect(Math.hypot(x - c.cx, y - c.cy), `${m.id} @${spin}`).toBeLessThan(c.reach + 30); // near its own model
        expect(y, `${m.id} @${spin}`).toBeLessThan(c.formulaY - 20);
        for (const a of m.atoms) {
          const q = project(a.pos, { yaw: fig.camera.yaw + spin, pitch: fig.camera.pitch });
          expect(Math.hypot(x - (c.cx + q.x * c.scale), y - (c.cy - q.y * c.scale)), `${m.id} @${spin} / ${a.el}`).toBeGreaterThan(a.r * c.scale); // the middle of the label is not on a ball
        }
      });
    }
    // a later value replaces the earlier one
    const twice = svgOf(fig, [...all, [meas('105^\\circ', 'ang(H2O)'), 1], [meas('104.5^\\circ', 'ang(H2O)'), 1]]);
    expect(twice).toBe(svgOf(fig, [...all, [meas('104.5^\\circ', 'ang(H2O)'), 1]]));
    expect(attrs(svgOf(fig, [...all, [meas('1', 'mol(H2O)', 'H2O', 'lp(H2O)'), 1]]), 'data-meas')).toEqual([]); // only an angle carries a value
  });

  it('splits the outline into the edges behind the model and those in front of it', () => {
    const big = figOf(SF6);
    const s = svgOf(big, [[show('mol(SF6)', 'cage(SF6)'), 1]]);
    const lines = (g: string): number => (g.split('</g>')[0]!.match(/<line /g) ?? []).length;
    const [far, near] = [s.slice(s.indexOf('data-ent="cage(SF6)"')), s.slice(s.indexOf('data-near="cage(SF6)"'))];
    expect(lines(far) + lines(near)).toBe(12);
    expect(lines(far)).toBeGreaterThan(0);
    expect(lines(near)).toBeGreaterThan(0);
    expect(s.indexOf('data-ent="cage(SF6)"')).toBeLessThan(s.indexOf('data-atom='));
    expect(s.indexOf('data-near="cage(SF6)"')).toBeGreaterThan(s.lastIndexOf('data-atom='));
    expect(attrs(s, 'data-ent')).toEqual(['cage(SF6)']); // one element answers to the entity
    // the axis of a linear molecule runs through its atoms: one edge, behind them
    const co2 = svgOf(goldenMol(), [[show('mol(CO2)', 'cage(CO2)'), 1]]);
    expect(lines(co2.slice(co2.indexOf('data-ent="cage(CO2)"')))).toBe(1);
    expect(co2).not.toContain('data-near=');
  });

  it('draws what is shown of a molecule that is not on the board itself, and flashes every kind of entity', () => {
    const alone = svgOf(fig, [[show('cage(NH3)', 'lp(NH3)', 'ang(NH3)', 'shape(NH3)'), 1]]);
    expect(attrs(alone, 'data-mol')).toEqual(['NH3']);
    expect(attrs(alone, 'data-atom')).toEqual([]);
    expect(attrs(alone, 'data-ent')).toEqual(['cage(NH3)', 'ang(NH3)']);
    expect(attrs(alone, 'data-lobe')).toEqual(['NH3:0']);
    expect(attrs(alone, 'data-shape')).toEqual(['NH3']);
    const base: FigOps = [...all, [show('lp(H2O)', 'ang(H2O)', 'cage(H2O)', 'shape(H2O)'), 1]];
    const still = svgOf(fig, base);
    for (const ent of ['mol(H2O)', 'lp(H2O)', 'ang(H2O)', 'cage(H2O)', 'shape(H2O)']) {
      const lit = svgOf(fig, [...base, [pulse(ent), 0.25]]);
      expect(lit, ent).not.toBe(still);
      expect(lit, ent).toContain('#f76707');
      expect(attrs(lit, 'data-atom'), ent).toEqual(attrs(still, 'data-atom')); // a flash adds no second model
      expect(attrs(lit, 'data-lobe'), ent).toEqual(attrs(still, 'data-lobe'));
      expect(svgOf(fig, [...base, [pulse(ent), 1]]), ent).toBe(still);
    }
    expect(mol3dRenderer.basis!(fig, ['lp(CH4)', 'shape(CO2)', 'CO2'])).toEqual(['mol(CO2)', 'shape(CO2)']);
  });
});

describe('mol3d crowded molecules', () => {
  // the electron-pair templates of the kernel (services/kernel/kernel/mol_data.py TEMPLATES (5, 0) and (6, 0))
  const [c15, s15, h] = [Math.cos(Math.PI / 12), Math.sin(Math.PI / 12), Math.SQRT1_2];
  const PCL5 = axn('PCl5', 'P', 'Cl', [[0, 0, 1], [c15, s15, 0], [-h, h, 0], [-s15, -c15, 0], [0, 0, -1]]);
  const SF6K = axn('SF6', 'S', 'F', [[0, 0, 1], [h, -h, 0], [h, h, 0], [-h, h, 0], [-h, -h, 0], [0, 0, -1]]);
  /** the balls as drawn: centre px, depth px, radius px; [0] is the central atom */
  const balls = (fig: MolFig, dyaw: number, dpitch: number): { x: number; y: number; z: number; r: number }[] => {
    const { scale } = molCells(fig, { w: W, h: MOL_H })[0]!;
    const s = svgOf(fig, [[show(`mol(${fig.mols[0]!.id})`), 1]], dyaw, dpitch);
    return [...s.matchAll(/data-atom="[^:"]+:(\d+)"[^>]*data-z="(-?[\d.]+)" transform="translate\((-?[\d.]+) (-?[\d.]+)\)"><circle r="([\d.]+)"/g)]
      .sort((a, b) => Number(a[1]) - Number(b[1]))
      .map((m) => ({ x: Number(m[3]), y: Number(m[4]), z: Number(m[2]) * scale, r: Number(m[5]) }));
  };
  // the kernel's camera (yaw -20°, pitch 18°) and turns of it that see every ball (at the kernel's sizes none of them does)
  const turns: [number, number][] = [[0, 0], [0, 10], [0, -40], [10, -40], [-50, 10], [-60, 15], [-120, 10], [-170, 10]];

  for (const mol of [PCL5, SF6K]) {
    it(`draws the balls of ${mol.id} clear of each other, in space and on the board`, () => {
      const fig = figOf(mol);
      for (const [dy, dp] of turns) {
        const b = balls(fig, dy, dp);
        expect(b).toHaveLength(mol.atoms.length);
        for (let i = 0; i < b.length; i++)
          for (let j = i + 1; j < b.length; j++) {
            const [p, q] = [b[i]!, b[j]!];
            const flat = Math.hypot(p.x - q.x, p.y - q.y);
            if (i > 0) expect(Math.hypot(flat, p.z - q.z), `${mol.id} ${dy}/${dp}: ${i}-${j} in space`).toBeGreaterThan(p.r + q.r);
            expect(flat, `${mol.id} ${dy}/${dp}: ${i}-${j} on the board`).toBeGreaterThan(p.r + q.r);
          }
      }
    });
  }

  it('keeps the ball sizes of molecules with four atoms round the centre or fewer', () => {
    const fig = goldenMol();
    expect(fig.mols.map(drawnMol)).toEqual(fig.mols);
    expect(drawnMol(PCL5).atoms.map((a) => a.r)).toEqual(PCL5.atoms.map((a) => a.r * 0.6));
  });
});
