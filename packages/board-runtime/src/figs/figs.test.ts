// @vitest-environment jsdom
// v0.2: figure renderers by kind, tables as board blocks, and the p03 / p04 golden lessons through
// the player (docs/V02-ARCH.md §5).
import { describe, expect, it } from 'vitest';
import type { Op } from '@lt/contracts';
import { FakeClock } from '../clock';
import { golden, goldenChem, goldenPlot, goldenSolid } from '../golden';
import { collectItems, estimateMeasurer, layoutColumn, tableItemId } from '../layout';
import { Player } from '../player';
import { cellProgress, chemRenderer, figPlaced, figRenderer, plot2dRenderer, solid3dRenderer, tableHeight, tableSvg, type FigOp, type FigOps, type GridOp } from './index';

const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, ...o }) as unknown as FigOp;
const show = (fig: string, ...ents: string[]): FigOp => op({ k: 'fig.show', fig, ents });
const box = { w: 560, h: 316, dyaw: 0, dpitch: 0 };

async function play(id: 'p03' | 'p04'): Promise<{ player: Player; board: HTMLElement }> {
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

describe('figure renderers', () => {
  it('has one renderer per figure kind and none for an unknown kind', () => {
    expect(figRenderer('solid3d')).toBe(solid3dRenderer);
    expect(figRenderer('plot2d')).toBe(plot2dRenderer);
    expect(figRenderer('chem')).toBe(chemRenderer);
    expect(figRenderer('pedigree')).toBeUndefined();
    expect([solid3dRenderer.drag, plot2dRenderer.drag, chemRenderer.drag]).toEqual(['rotate', null, null]);
  });

  it('keeps drawing v0.1 solids through the registry', () => {
    const fig = goldenSolid('p01');
    const ops: FigOps = [[show('F', 'body'), 1]];
    const svg = solid3dRenderer.svg(fig, ops, box);
    expect(svg.match(/<line /g)!.length).toBe(8);
    expect(solid3dRenderer.height(fig)).toBe(316);
    expect(figPlaced(solid3dRenderer, ops)).toBe(true);
    expect(figPlaced(solid3dRenderer, [[op({ k: 'fig.pulse', fig: 'F', ents: ['PC'] }), 0.5]])).toBe(false);
  });

  it('gives every v0.2 figure a block height and a pure svg', () => {
    const plot = goldenPlot();
    const plotOps: FigOps = [[show('G', 'axes', 'f'), 1]];
    const ph = plot2dRenderer.height(plot);
    expect(ph).toBeGreaterThan(100);
    expect(plot2dRenderer.svg(plot, plotOps, { ...box, h: ph }).length).toBeGreaterThan(20);
    expect(plot2dRenderer.svg(plot, plotOps, { ...box, h: ph })).toBe(plot2dRenderer.svg(plot, plotOps, { ...box, h: ph }));
    const chem = goldenChem();
    const chemOps: FigOps = [[show('R', 'eqn'), 0.5]];
    const ch = chemRenderer.height(chem);
    expect(ch).toBeGreaterThan(100);
    expect(chemRenderer.svg(chem, chemOps, { ...box, h: ch }).length).toBeGreaterThan(20);
    expect(chemRenderer.svg(chem, chemOps, { ...box, h: ch })).toBe(chemRenderer.svg(chem, chemOps, { ...box, h: ch }));
  });
});

describe('tables (fig.grid)', () => {
  const lesson = golden('p03');
  const utts = lesson.stanzas.flatMap((s) => s.utts);
  const table = goldenPlot().tables.trend!;

  it('is a board block of its own, placed by the first op that names it', () => {
    const items = collectItems(utts);
    const kinds = items.map((it) => it.kind);
    expect(kinds.filter((k) => k === 'table')).toHaveLength(1);
    expect(kinds.filter((k) => k === 'fig')).toHaveLength(1);
    const t = items.find((it) => it.kind === 'table')!;
    expect(t).toMatchObject({ id: tableItemId('G', 'trend'), fig: 'G', table: 'trend' });
    // the table is written in stanza b3, the graph is drawn in b4: the table comes first on the board
    expect(kinds.indexOf('table')).toBeLessThan(kinds.indexOf('fig'));
    const laid = layoutColumn(items.map((it) => (it.kind === 'table' ? { ...it, h: 150 } : it)), estimateMeasurer);
    expect(laid.blocks.find((b) => b.kind === 'table')).toMatchObject({ h: 150, fig: 'G', table: 'trend' });
  });

  it('reveals cells by the largest progress of the ops that name them', () => {
    const grid = (cells: [number, number][]): GridOp => ({ id: 'x.1', at: 0, t: 0, dur: 400, k: 'fig.grid', fig: 'G', table: 'trend', cells });
    const p = cellProgress([[grid([[0, 0], [0, 1]]), 1], [grid([[0, 0], [1, 1]]), 0.25]]);
    expect([...p.entries()]).toEqual([['0,0', 1], ['0,1', 1], ['1,1', 0.25]]);
    expect(tableHeight(table)).toBeGreaterThan(90);
    expect(tableSvg(table, new Map(), 560)).toBe('');
    expect(tableSvg(table, p, 560)).toBe(tableSvg(table, p, 560));
  });
});

describe('p03 and p04 in the player', () => {
  it('plays p03: table block, then the graph block, every jot and formula', async () => {
    const { player, board } = await play('p03');
    const kinds = golden('p03').stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.map((o: Op) => o.k)));
    expect(visible(board, '.lt-block')).toHaveLength(0);
    player.seekStanza('b4');
    expect(visible(board, '.lt-table')).toHaveLength(1);
    expect(visible(board, '.lt-fig-plot2d')).toHaveLength(0); // nothing of the graph is shown yet
    player.seek(player.duration);
    expect(visible(board, '.lt-fig-plot2d')).toHaveLength(1);
    expect(visible(board, '.lt-table')).toHaveLength(1);
    expect(visible(board, '.lt-text')).toHaveLength(kinds.filter((k) => k === 'text').length);
    expect(visible(board, '.lt-math')).toHaveLength(kinds.filter((k) => k === 'math').length);
    const end = board.innerHTML;
    player.seek(0);
    expect(visible(board, '.lt-block')).toHaveLength(0);
    player.seek(player.duration);
    expect(board.innerHTML).toBe(end); // a pure function of time
  });

  it('plays p04: the reaction block appears with the skeleton and answers overlay it', async () => {
    const { player, board } = await play('p04');
    player.seekStanza('b2');
    expect(visible(board, '.lt-fig-chem')).toHaveLength(0);
    player.seek(player.duration);
    expect(visible(board, '.lt-fig-chem')).toHaveLength(1);
    expect(board.querySelector('.lt-fig-chem')!.getAttribute('title')).toBeNull(); // not draggable
    expect(player.playQa('q7')).toBe(true); // `show R.wire` in a qa branch
    expect(player.state).toBe('answering');
  });
});

describe('plot2d renderer', () => {
  const fig = goldenPlot();
  const svg = (ops: FigOps): string => plot2dRenderer.svg(fig, ops, { ...box, h: plot2dRenderer.height(fig) });

  it('draws only what has been shown', () => {
    const axes = svg([[show('G', 'axes'), 1]]);
    expect(axes).not.toContain('data-ent="f"');
    const curve = svg([[show('G', 'axes'), 1], [show('G', 'f'), 1]]);
    expect(curve).toContain('data-ent="f"');
    expect(curve.length).toBeGreaterThan(axes.length);
    for (const tick of fig.xticks) expect(axes).toContain(`data-tick="x${tick.v}"`);
  });

  it('draws a curve progressively and an arc only over its piece', () => {
    const half = svg([[show('G', 'f'), 0.5]]);
    const full = svg([[show('G', 'f'), 1]]);
    expect(half).not.toBe(full);
    const arcs = [1, 2, 3].map((i) => svg([[show('G', `arc(f,${i})`), 1]]));
    expect(new Set(arcs).size).toBe(3);
    for (const a of arcs) expect(a.length).toBeLessThan(full.length);
  });

  it('marks points, guides, tangents, levels, zones and the span', () => {
    const base = svg([[show('G', 'axes', 'f'), 1]]);
    for (const ent of ['A', 'drop(A)', 'tan(A)', 'level(A)', 'zone(f,2)', 'span']) {
      const s = svg([[show('G', 'axes', 'f'), 1], [show('G', ent), 1]]);
      expect(s, ent).toContain(`data-ent="${ent}"`);
      expect(s.length, ent).toBeGreaterThan(base.length);
    }
    const meas = svg([[show('G', 'A'), 1], [op({ k: 'fig.meas', fig: 'G', ents: ['A'], tex: '(-1,3)' }), 1]]);
    expect(meas).toContain('data-meas="A"');
  });

  it('pulses flash and leave nothing behind', () => {
    const still = svg([[show('G', 'axes', 'f', 'A'), 1]]);
    expect(svg([[show('G', 'axes', 'f', 'A'), 1], [op({ k: 'fig.pulse', fig: 'G', ents: ['A', 'arc(f,2)'] }), 1]])).toBe(still);
    expect(svg([[show('G', 'axes', 'f', 'A'), 1], [op({ k: 'fig.pulse', fig: 'G', ents: ['A', 'arc(f,2)'] }), 0.25]])).not.toBe(still);
  });
});

describe('chem renderer', () => {
  const fig = goldenChem();
  const svg = (ops: FigOps): string => chemRenderer.svg(fig, ops, { ...box, h: chemRenderer.height(fig) });

  it('writes the skeleton without coefficients, then reveals them one by one', () => {
    const eqn = svg([[show('R', 'eqn'), 1]]);
    for (const t of fig.terms) expect(eqn).toContain(`data-term="${t.id}"`);
    expect(eqn).not.toContain('data-coef=');
    const one = svg([[show('R', 'eqn'), 1], [show('R', 'coef(HCl)'), 1]]);
    expect(one.match(/data-coef=/g)).toHaveLength(1);
    const all = svg([[show('R', 'eqn'), 1], [show('R', 'coefs'), 1]]);
    expect(all.match(/data-coef=/g)).toHaveLength(fig.terms.filter((t) => t.coef !== 1).length);
    expect(svg([[show('R', 'eqn'), 1], [show('R', 'eqsign'), 1]])).not.toBe(eqn);
  });

  it('labels oxidation states over the right atoms', () => {
    const one = svg([[show('R', 'eqn'), 1], [show('R', 'ox(Mn,KMnO4)'), 1]]);
    expect(one.match(/data-ox=/g)).toHaveLength(1);
    const every = svg([[show('R', 'eqn'), 1], [show('R', 'ox(Cl)'), 1]]);
    expect(every.match(/data-ox=/g)).toHaveLength(4); // HCl, KCl, MnCl2, Cl2
  });

  it('draws the bridges with their labels, the gain bridge above and the loss bridge below', () => {
    const s = svg([[show('R', 'eqn'), 1], [show('R', 'bridge(Mn)', 'bridge(Cl)'), 1]]);
    expect(s).toContain('data-bridge="bridge(Mn)"');
    expect(s).toContain('data-bridge="bridge(Cl)"');
    expect(s).not.toContain('data-bridge="wire"');
    expect(svg([[show('R', 'eqn'), 1], [show('R', 'wire'), 1]])).toContain('data-bridge="wire"');
  });

  it('fits the whole equation into the column', () => {
    const s = svg([[show('R', 'eqn', 'coefs'), 1]]);
    const xs = [...s.matchAll(/data-term="[^"]+" data-x="([\d.]+)" data-w="([\d.]+)"/g)].map((m) => [Number(m[1]), Number(m[2])]);
    expect(xs).toHaveLength(fig.terms.length);
    for (const [x, w] of xs) expect(x! >= 8 && x! + w! <= 552).toBe(true);
  });
});

describe('table renderer', () => {
  const table = goldenPlot().tables.trend!;
  it('draws the grid lines with the first cell and typesets math cells', () => {
    const all = new Map(table.rows.flatMap((r, i) => r.cells.map((_, j) => [`${i},${j}`, 1] as [string, number])));
    const s = tableSvg(table, all, 560);
    expect(s.match(/data-cell=/g)).toHaveLength(18);
    expect(s).toContain('<svg '); // MathJax output for the math runs
    expect(s).toContain('极大值');
    expect(tableSvg(table, new Map([['0,0', 1]]), 560).match(/data-cell=/g)).toHaveLength(1);
  });
});
