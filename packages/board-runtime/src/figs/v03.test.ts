// @vitest-environment jsdom
// v0.3: the pedigree and mol3d figure kinds (docs/V03-ARCH.md §5) and the p05 / p06 golden lessons
// through the player.
//
// The first two blocks: the kinds are registered, their blocks have the specified heights, and both
// lessons play from start to end. The two "(acceptance)" blocks are the acceptance tests of builder
// `runtime` (docs/handoff/V03-DESIGN.md §4.4). They find elements by the `data-*` attributes listed
// in V03-ARCH §5.2 and §5.3.
import { describe, expect, it } from 'vitest';
import type { Op } from '@lt/contracts';
import { FakeClock } from '../clock';
import { golden, goldenMol, goldenPedigree } from '../golden';
import { collectItems } from '../layout';
import { ANSWER_TAIL_MS, Player } from '../player';
import { typesetMath } from '../typeset';
import { MOL_H, PED_PAD, PED_ROW, figPlaced, figRenderer, flashBasis, mol3dRenderer, pedigreeRenderer, type FigOp, type FigOps } from './index';

const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, ...o }) as unknown as FigOp;
const show = (fig: string, ...ents: string[]): FigOp => op({ k: 'fig.show', fig, ents });
const pulse = (fig: string, ...ents: string[]): FigOp => op({ id: 'qa.q1.u1.2', k: 'fig.pulse', fig, ents, dur: 1000 });
const meas = (fig: string, tex: string, ...ents: string[]): FigOp => op({ k: 'fig.meas', fig, ents, tex });

async function play(id: 'p05' | 'p06'): Promise<{ player: Player; board: HTMLElement }> {
  document.body.innerHTML = '<div id="b"></div><div id="m"></div>';
  const board = document.getElementById('b')!;
  const material = document.getElementById('m')!;
  const player = new Player({ board, material, clock: new FakeClock() });
  const loaded = player.load(golden(id), '/fixtures/golden/');
  material.querySelector('img')!.dispatchEvent(new Event('load'));
  await loaded;
  return { player, board };
}
const visible = (root: HTMLElement, sel: string): HTMLElement[] => [...root.querySelectorAll<HTMLElement>(sel)].filter((e) => e.style.display !== 'none');
const kinds = (id: 'p05' | 'p06'): string[] => golden(id).stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.map((o: Op) => o.k)));
/** every value of one attribute in the markup, in document order */
const attrs = (svg: string, name: string): string[] => [...svg.matchAll(new RegExp(`${name}="([^"]*)"`, 'g'))].map((m) => m[1]!);
/** the numeric attributes of the element that carries `key="value"` */
function nums(svg: string, key: string, value: string, ...names: string[]): number[] {
  const tag = svg.match(new RegExp(`<[^>]*${key}="${value.replace(/[()]/g, '\\$&')}"[^>]*>`))?.[0] ?? '';
  return names.map((n) => Number(tag.match(new RegExp(`${n}="(-?[\\d.]+)"`))?.[1] ?? NaN));
}

describe('v0.3 figure kinds in the registry', () => {
  it('registers a renderer for pedigree and for mol3d', () => {
    expect(figRenderer('pedigree')).toBe(pedigreeRenderer);
    expect(figRenderer('mol3d')).toBe(mol3dRenderer);
    expect([pedigreeRenderer.drag, mol3dRenderer.drag]).toEqual([null, 'rotate']); // molecules turn, a chart does not
  });

  it('gives both kinds the block height of the specification and a pure svg', () => {
    const ped = goldenPedigree();
    expect(pedigreeRenderer.height(ped)).toBe(PED_PAD + PED_ROW * 3);
    const mol = goldenMol();
    expect(mol3dRenderer.height(mol)).toBe(MOL_H);
    const pedOps: FigOps = [[show('G', 'chart'), 1]];
    const molOps: FigOps = [[show('M', 'mol(CH4)'), 1]];
    const pbox = { w: 560, h: pedigreeRenderer.height(ped), dyaw: 0, dpitch: 0 };
    const mbox = { w: 560, h: MOL_H, dyaw: 0, dpitch: 0 };
    expect(pedigreeRenderer.svg(ped, pedOps, pbox).length).toBeGreaterThan(20);
    expect(pedigreeRenderer.svg(ped, pedOps, pbox)).toBe(pedigreeRenderer.svg(ped, pedOps, pbox));
    expect(mol3dRenderer.svg(mol, molOps, mbox).length).toBeGreaterThan(20);
    expect(mol3dRenderer.svg(mol, molOps, mbox)).toBe(mol3dRenderer.svg(mol, molOps, mbox));
    expect(figPlaced(pedigreeRenderer, pedOps)).toBe(true);
    expect(figPlaced(mol3dRenderer, [[pulse('M', 'mol(CH4)'), 0.5]])).toBe(false);
  });
});

describe('formulas of the v0.3 lessons', () => {
  it('typesets every formula, tag and table cell the kernel writes for p05 and p06', () => {
    const texs = new Set<string>();
    for (const id of ['p05', 'p06'] as const) {
      const lesson = golden(id);
      for (const sec of [...lesson.stanzas, ...lesson.qas])
        for (const u of sec.utts)
          for (const o of u.ops) {
            if (o.k === 'text') for (const r of o.runs) if (r.t === 'math') texs.add(r.s);
            if (o.k === 'math' || o.k === 'fig.meas') texs.add(o.tex);
          }
    }
    const ped = goldenPedigree();
    for (const i of ped.inds) texs.add(i.tex);
    for (const g of ped.gens) texs.add(g);
    for (const row of ped.tables.t!.rows) for (const cell of row.cells) for (const r of cell) if (r.t === 'math') texs.add(r.s);
    for (const m of goldenMol().mols) texs.add(m.tex);
    // the shapes that are new in v0.3: Ⅱ-2, a genotype distribution, degrees and minutes, a hybridisation
    for (const tex of ['\\mathrm{II}\\text{-}2', '\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', "109^\\circ28'", 'sp^{3}', '\\ce{NH3}', 'X^{A}X^{a}']) texs.add(tex);
    expect(texs.size).toBeGreaterThan(40);
    for (const tex of texs) {
      const m = typesetMath(tex);
      expect(m.body, tex).not.toContain('<text'); // the monospace fallback of a TeX error
      expect(m.body, tex).not.toContain('merror');
      expect(m.w, tex).toBeGreaterThan(0.3);
    }
  });
});

describe('p05 and p06 in the player', () => {
  it('plays p05: the chart block, the cross table as a block of its own, every jot', async () => {
    const { player, board } = await play('p05');
    const items = collectItems(golden('p05').stanzas.flatMap((s) => s.utts));
    expect(items.filter((it) => it.kind === 'fig')).toHaveLength(1);
    expect(items.filter((it) => it.kind === 'table')).toHaveLength(1);
    expect(items.findIndex((it) => it.kind === 'fig')).toBeLessThan(items.findIndex((it) => it.kind === 'table')); // chart in b2, table in b4
    expect(visible(board, '.lt-block')).toHaveLength(0);
    player.seekStanza('b3');
    expect(visible(board, '.lt-fig-pedigree')).toHaveLength(1);
    expect(visible(board, '.lt-table')).toHaveLength(0);
    player.seek(player.duration);
    expect(visible(board, '.lt-fig-pedigree')).toHaveLength(1);
    expect(visible(board, '.lt-table')).toHaveLength(1);
    expect(board.querySelectorAll('.lt-table [data-cell]')).toHaveLength(9); // Aa × Aa: 3 × 3 with the headers
    expect(board.querySelector('.lt-fig-pedigree')!.getAttribute('title')).toBeNull(); // not draggable
    expect(visible(board, '.lt-text')).toHaveLength(kinds('p05').filter((k) => k === 'text').length);
    const end = board.innerHTML;
    player.seek(0);
    expect(visible(board, '.lt-block')).toHaveLength(0);
    player.seek(player.duration);
    expect(board.innerHTML).toBe(end); // a pure function of time
    expect(player.playQa('q5')).toBe(true); // `grid G.t` and `meas G.II2` in a qa branch
    expect(player.state).toBe('answering');
  });

  it('plays p06: one block for the four molecules, which can be turned', async () => {
    const { player, board } = await play('p06');
    player.seekStanza('b2');
    expect(visible(board, '.lt-fig-mol3d')).toHaveLength(0);
    player.seek(player.duration);
    expect(visible(board, '.lt-fig-mol3d')).toHaveLength(1);
    expect(board.querySelector('.lt-fig-mol3d')!.getAttribute('title')).toBe('拖动旋转，双击复位');
    expect(visible(board, '.lt-text')).toHaveLength(kinds('p06').filter((k) => k === 'text').length);
    expect(kinds('p06').filter((k) => k === 'fig.view')).toHaveLength(2); // `view M spin=25 pitch=30`, and back again before the bond angles
    const end = board.innerHTML;
    player.seek(0);
    player.seek(player.duration);
    expect(board.innerHTML).toBe(end);
    expect(player.playQa('q14')).toBe(true);
  });
});

describe('pedigree renderer (acceptance)', () => {
  const fig = goldenPedigree();
  const h = pedigreeRenderer.height(fig);
  const svg = (ops: FigOps): string => pedigreeRenderer.svg(fig, ops, { w: 560, h, dyaw: 0, dpitch: 0 });
  const ids = fig.inds.map((i) => i.id);
  const people = (s: string): string[] => attrs(s, 'data-ent').filter((e) => ids.includes(e));

  it('draws the whole chart: symbols by sex and phenotype, numbers, numerals, lines', () => {
    const s = svg([[show('G', 'chart'), 1]]);
    expect(people(s).sort()).toEqual([...ids].sort());
    for (const ind of fig.inds) {
      const tag = s.match(new RegExp(`<[^>]*data-ent="${ind.id}"[^>]*>`))![0];
      expect(tag, ind.id).toContain(`data-sex="${ind.sex}"`);
      expect(tag, ind.id).toContain(`data-pheno="${ind.pheno}"`);
    }
    expect(attrs(s, 'data-num').sort()).toEqual([...ids].sort());
    expect(attrs(s, 'data-gen')).toEqual(['1', '2', '3']);
    expect(attrs(s, 'data-ent').filter((e) => e.startsWith('pair('))).toEqual(['pair(I1,I2)', 'pair(II2,II3)']);
    expect(attrs(s, 'data-ent').filter((e) => e.startsWith('kids('))).toEqual(['kids(I1,I2)', 'kids(II2,II3)']);
    expect(s).not.toContain('data-meas=');
    expect(s).not.toContain('data-ent="legend"');
  });

  it('puts the symbols where the kernel laid them out', () => {
    const s = svg([[show('G', 'chart'), 1]]);
    const at = new Map(fig.inds.map((i) => [i.id, nums(s, 'data-ent', i.id, 'data-x', 'data-y')] as const));
    const [x0, y0] = at.get('I1')!;
    const unit = (at.get('I2')![0]! - x0!) / (fig.inds[1]!.x - fig.inds[0]!.x);
    expect(unit).toBeGreaterThan(50);
    for (const ind of fig.inds) {
      const [x, y] = at.get(ind.id)!;
      expect(x! - x0!, ind.id).toBeCloseTo(unit * (ind.x - fig.inds[0]!.x), 1); // one scale for the chart
      expect(y! - y0!, ind.id).toBeCloseTo(PED_ROW * (ind.gen - 1), 1); // one row per generation
      expect(x! > 30 && x! < 530 && y! > 20 && y! < h - 20, ind.id).toBe(true);
    }
  });

  it('shows a generation, a person, a line or the legend on its own', () => {
    const g1 = svg([[show('G', 'gen(1)'), 1]]);
    expect(people(g1)).toEqual(['I1', 'I2']);
    expect(attrs(g1, 'data-gen')).toEqual(['1']);
    expect(attrs(g1, 'data-ent')).toContain('pair(I1,I2)'); // the marriage line belongs to the generation
    expect(g1).not.toContain('kids(');
    expect(people(svg([[show('G', 'II2'), 1]]))).toEqual(['II2']);
    expect(attrs(svg([[show('G', 'kids(I1,I2)'), 1]]), 'data-ent')).toEqual(['kids(I1,I2)']);
    expect(attrs(svg([[show('G', 'pair(II3,II2)'), 1]]), 'data-ent')).toEqual(['pair(II2,II3)']); // either order
    expect(svg([[show('G', 'legend'), 1]])).toContain('data-ent="legend"');
    expect(svg([[show('G', 'chart'), 0.4]])).not.toBe(svg([[show('G', 'chart'), 1]])); // drawn generation by generation
    expect(people(svg([[show('G', 'chart'), 0.2]])).every((id) => id.startsWith('I') && !id.startsWith('II'))).toBe(true);
  });

  it('writes genotype tags under the symbols and keeps rings', () => {
    const base: FigOps = [[show('G', 'chart'), 1]];
    const tagged = svg([...base, [meas('G', '\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 1], [meas('G', 'Aa', 'I1', 'I2'), 1]]);
    expect(attrs(tagged, 'data-meas').sort()).toEqual(['I1', 'I2', 'II2']);
    const [, ty] = nums(tagged, 'data-meas', 'II2', 'data-x', 'data-y');
    const [, sy] = nums(tagged, 'data-ent', 'II2', 'data-x', 'data-y');
    expect(ty!).toBeGreaterThan(sy!); // under the symbol
    const ringed = svg([...base, [show('G', 'ring(II2)'), 1]]);
    expect(ringed).toContain('data-ent="ring(II2)"');
    expect(ringed.length).toBeGreaterThan(svg(base).length);
  });

  it('flashes without leaving a trace, and an early answer brings the chart with it', () => {
    const base: FigOps = [[show('G', 'chart'), 1]];
    const still = svg(base);
    expect(svg([...base, [pulse('G', 'II2', 'kids(I1,I2)'), 1]])).toBe(still);
    expect(svg([...base, [pulse('G', 'II2', 'kids(I1,I2)'), 0.25]])).not.toBe(still);
    const basis = (o: FigOp): string[] => {
      const b = flashBasis(fig, o, 0.2)![0];
      return b.k === 'fig.show' ? b.ents : [];
    };
    expect(basis(pulse('G', 'II2'))).toEqual(['chart']); // a symbol means nothing without its family
    expect(basis(pulse('G', 'I1', 'pair(I1,I2)'))).toEqual(['chart']);
    expect(basis(pulse('G', 'ring(II1)', 'legend', 'IX9'))).toEqual(['chart', 'ring(II1)', 'legend']); // unknown names are dropped
    expect(svg([...base, flashBasis(fig, pulse('G', 'II2'), 1)!, [pulse('G', 'II2'), 1]])).toBe(still);
  });

  it('draws the chart for an answer that comes before it, and takes it away again', async () => {
    const { player, board } = await play('p05');
    player.seekStanza('b1');
    player.play();
    expect(visible(board, '.lt-fig-pedigree')).toHaveLength(0);
    player.playQa('q3'); // 「父母为什么都是Aa」: show G.chart, then flashes
    const ms = golden('p05').qas.find((q) => q.id === 'q3')!.utts.reduce((t, u) => t + u.dur + 350, -350);
    (player.clock as FakeClock).advance(ms - 150);
    player.render();
    expect(visible(board, '.lt-fig-pedigree')).toHaveLength(1);
    expect(board.querySelectorAll('.lt-fig-pedigree [data-num]')).toHaveLength(6);
    (player.clock as FakeClock).advance(150 + ANSWER_TAIL_MS);
    player.render();
    expect(visible(board, '.lt-fig-pedigree')).toHaveLength(0);
  });
});

describe('mol3d renderer (acceptance)', () => {
  const fig = goldenMol();
  const svg = (ops: FigOps, dyaw = 0, dpitch = 0): string => mol3dRenderer.svg(fig, ops, { w: 560, h: MOL_H, dyaw, dpitch });
  const all: FigOps = [[show('M', 'mol(CH4)', 'mol(NH3)', 'mol(H2O)', 'mol(CO2)'), 1]];
  /** depth towards the viewer of a point, contracts/lesson.py camera convention */
  const depth = (p: readonly number[], yaw: number, pitch: number): number => {
    const [a, t] = [(yaw * Math.PI) / 180, (pitch * Math.PI) / 180];
    return -(p[0]! * Math.sin(a) + p[1]! * Math.cos(a)) * Math.cos(t) + p[2]! * Math.sin(t);
  };

  it('draws only the molecules that have been shown, each in its own cell', () => {
    const one = svg([[show('M', 'mol(CH4)'), 1]]);
    expect(attrs(one, 'data-mol')).toEqual(['CH4']);
    expect(attrs(one, 'data-atom')).toHaveLength(5);
    expect(attrs(one, 'data-bond')).toHaveLength(4);
    expect(attrs(one, 'data-formula')).toEqual(['CH4']);
    expect(one).not.toContain('data-lobe=');
    expect(one).not.toContain('data-shape=');
    const four = svg(all);
    expect(attrs(four, 'data-mol')).toEqual(['CH4', 'NH3', 'H2O', 'CO2']);
    const cx = fig.mols.map((m) => nums(four, 'data-mol', m.id, 'data-cx')[0]!);
    expect(cx.every((x, i) => x > 30 && x < 530 && (i === 0 || x - cx[i - 1]! > 90))).toBe(true); // side by side, left to right
    expect(nums(one, 'data-mol', 'CH4', 'data-cx')[0]).toBe(cx[0]); // a cell does not move when the others appear
    expect(svg([[show('M', 'mol(CH4)'), 0.5]])).not.toBe(one); // the model is built up
  });

  it('paints atoms back to front, with the element and the bond order', () => {
    for (const dyaw of [0, 65, 170]) {
      const s = svg(all, dyaw);
      for (const m of fig.mols) {
        const zs = [...s.matchAll(new RegExp(`data-atom="${m.id}:(\\d+)"[^>]*data-z="(-?[\\d.]+)"`, 'g'))].map((x) => [Number(x[1]), Number(x[2])] as const);
        expect(zs).toHaveLength(m.atoms.length);
        for (const [i, z] of zs) expect(z, `${m.id}:${i}`).toBeCloseTo(depth(m.atoms[i]!.pos, fig.camera.yaw + dyaw, fig.camera.pitch), 2);
        expect(zs.map(([, z]) => z), m.id).toEqual([...zs.map(([, z]) => z)].sort((a, b) => a - b)); // the far atoms first
      }
    }
    const s = svg(all);
    expect(s).toContain('data-atom="NH3:0" data-el="N"');
    expect(s).toContain('data-atom="H2O:1" data-el="H"');
    expect([...s.matchAll(/data-bond="CO2:0-\d" data-order="(\d)"/g)].map((m) => m[1])).toEqual(['2', '2']); // C=O
    expect([...s.matchAll(/data-bond="CH4:0-\d" data-order="(\d)"/g)].map((m) => m[1])).toEqual(['1', '1', '1', '1']);
  });

  it('turns every molecule with a drag and with a view op', () => {
    const still = svg(all);
    expect(svg(all, 40)).not.toBe(still);
    expect(svg(all, 0, 15)).not.toBe(still);
    const spun = svg([...all, [op({ k: 'fig.view', fig: 'M', spin: 40 }), 1]]);
    expect(spun).toBe(svg(all, 40)); // a finished spin is the same picture as that drag
    expect(svg([...all, [op({ k: 'fig.view', fig: 'M', spin: 40 }), 0.5]])).not.toBe(spun);
    expect(nums(spun, 'data-mol', 'NH3', 'data-cx')).toEqual(nums(still, 'data-mol', 'NH3', 'data-cx')); // in place
  });

  it('draws lone pairs, angle arcs with their value, cages and shape names', () => {
    const base: FigOps = [...all];
    const lobes = svg([...base, [show('M', 'lp(NH3)', 'lp(H2O)'), 1]]);
    expect(attrs(lobes, 'data-lobe')).toEqual(['NH3:0', 'H2O:1', 'H2O:0']); // water: the lobe that points away is painted first (FIX3 §7)
    const arc = svg([...base, [show('M', 'ang(NH3)'), 1], [meas('M', '107^\\circ', 'ang(NH3)'), 1]]);
    expect(attrs(arc, 'data-ent')).toContain('ang(NH3)');
    expect(attrs(arc, 'data-meas')).toEqual(['ang(NH3)']);
    expect(arc).toContain('<svg '); // MathJax output of the value
    const straight = svg([...base, [show('M', 'ang(CO2)'), 1]]); // 180°: a half circle, not a degenerate arc
    expect(attrs(straight, 'data-ent')).toContain('ang(CO2)');
    expect(straight).not.toContain('NaN');
    const cage = svg([...base, [show('M', 'cage(CH4)'), 1]]);
    expect(attrs(cage, 'data-ent')).toContain('cage(CH4)');
    const named = svg([...base, [show('M', 'shape(NH3)'), 1]]);
    expect(attrs(named, 'data-shape')).toEqual(['NH3']);
    expect(named).toContain('三角锥形');
    for (const s of [lobes, arc, cage, named]) expect(s.length).toBeGreaterThan(svg(base).length);
  });

  it('flashes without leaving a trace, and an early answer brings the molecule with it', () => {
    const base: FigOps = [...all, [show('M', 'lp(NH3)'), 1]];
    const still = svg(base);
    expect(svg([...base, [pulse('M', 'mol(CH4)', 'lp(NH3)'), 1]])).toBe(still);
    expect(svg([...base, [pulse('M', 'mol(CH4)', 'lp(NH3)'), 0.25]])).not.toBe(still);
    const basis = (o: FigOp): string[] => {
      const b = flashBasis(fig, o, 0.2)![0];
      return b.k === 'fig.show' ? b.ents : [];
    };
    expect(basis(pulse('M', 'mol(CH4)'))).toEqual(['mol(CH4)']);
    expect(basis(pulse('M', 'lp(NH3)'))).toEqual(['mol(NH3)', 'lp(NH3)']); // a lobe needs its molecule
    expect(basis(pulse('M', 'ang(H2O)', 'cage(H2O)', 'mol(SO2)'))).toEqual(['mol(H2O)', 'ang(H2O)', 'cage(H2O)']);
    expect(svg([...base, flashBasis(fig, pulse('M', 'lp(NH3)'), 1)!, [pulse('M', 'lp(NH3)'), 1]])).toBe(still);
  });

  it('draws a molecule for an answer that comes before it, and takes it away again', async () => {
    const { player, board } = await play('p06');
    player.seekStanza('b1');
    player.play();
    expect(visible(board, '.lt-fig-mol3d')).toHaveLength(0);
    player.playQa('q14'); // 「二氧化碳为什么是直线形」 before any molecule is on the board
    const ms = golden('p06').qas.find((q) => q.id === 'q14')!.utts.reduce((t, u) => t + u.dur + 350, -350);
    (player.clock as FakeClock).advance(ms - 150);
    player.render();
    expect(visible(board, '.lt-fig-mol3d')).toHaveLength(1);
    expect([...board.querySelectorAll('.lt-fig-mol3d [data-mol]')].map((e) => e.getAttribute('data-mol'))).toEqual(['CO2']);
    expect(board.querySelector('.lt-fig-mol3d [data-shape="CO2"]')).not.toBeNull();
    (player.clock as FakeClock).advance(150 + ANSWER_TAIL_MS);
    player.render();
    expect(visible(board, '.lt-fig-mol3d')).toHaveLength(0);
  });
});
