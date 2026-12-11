// pedigree renderer beyond the acceptance tests of figs/v03.test.ts: charts of four generations,
// crowded rows, tags that have to move, and the corners of the layout rules.
import { describe, expect, it } from 'vitest';
import type { PedFig, PedInd } from '@lt/contracts';
import { goldenPedigree } from '../golden';
import { typesetMath } from '../typeset';
import { PED_PAD, PED_ROW, PED_UNIT_MIN, parsePedEnt, pedLayout, pedigreeRenderer, type FigOp, type FigOps } from './index';

const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, ...o }) as unknown as FigOp;
const show = (...ents: string[]): FigOp => op({ k: 'fig.show', fig: 'G', ents });
const pulse = (...ents: string[]): FigOp => op({ k: 'fig.pulse', fig: 'G', ents, dur: 1000 });
const meas = (tex: string, ...ents: string[]): FigOp => op({ k: 'fig.meas', fig: 'G', ents, tex });
const W = 560;
const svgOf = (fig: PedFig, ops: FigOps): string => pedigreeRenderer.svg(fig, ops, { w: W, h: pedigreeRenderer.height(fig), dyaw: 0, dpitch: 0 });
const attrs = (svg: string, name: string): string[] => [...svg.matchAll(new RegExp(`${name}="([^"]*)"`, 'g'))].map((m) => m[1]!);
const tagOf = (svg: string, key: string, value: string): string => svg.match(new RegExp(`<[^>]*${key}="${value.replace(/[()]/g, '\\$&')}"[^>]*>`))?.[0] ?? '';
const num = (tag: string, name: string): number => Number(tag.match(new RegExp(`${name}="(-?[\\d.]+)"`))?.[1] ?? NaN);
/** the markup of the group that carries `key="value"`, up to the next group with a data-ent / data-meas */
const groupOf = (svg: string, key: string, value: string): string => {
  const start = svg.indexOf(`${key}="${value}"`);
  const next = [svg.indexOf('<g data-ent=', start), svg.indexOf('<g data-meas=', start)].filter((i) => i > 0);
  return start < 0 ? '' : svg.slice(start, next.length ? Math.min(...next) : undefined);
};

const ROMAN = ['I', 'II', 'III', 'IV', 'V'];
function chart(rows: [sex: PedInd['sex'], pheno: PedInd['pheno'], x: number][][], unions: [a: string, b: string, ...kids: string[]][]): PedFig {
  const inds = rows.flatMap((row, g) => row.map(([sex, pheno, x], k) => ({ id: `${ROMAN[g]}${k + 1}`, gen: g + 1, num: k + 1, sex, pheno, x, tex: `\\mathrm{${ROMAN[g]}}\\text{-}${k + 1}` })));
  return { kind: 'pedigree', inds, unions: unions.map(([a, b, ...kids]) => ({ a, b, kids })), gens: rows.map((_, g) => `\\mathrm{${ROMAN[g]}}`), tables: {} };
}

/** Four generations, nineteen people, two founding couples; laid out by the rules of V03-ARCH §4.1. */
const FOUR = chart(
  [
    [['male', 'normal', 1], ['female', 'affected', 2], ['male', 'normal', 5], ['female', 'normal', 6]],
    [['female', 'normal', 0], ['male', 'affected', 1], ['female', 'normal', 2], ['male', 'normal', 3], ['female', 'affected', 5], ['male', 'normal', 6], ['female', 'normal', 7]],
    [['male', 'normal', 1.5], ['female', 'normal', 2.5], ['male', 'affected', 3.5], ['female', 'normal', 6], ['male', 'normal', 7], ['female', 'normal', 8]],
    [['unknown', 'unknown', 7], ['female', 'affected', 8]],
  ],
  [['I1', 'I2', 'II1', 'II2', 'II3'], ['I3', 'I4', 'II4', 'II5', 'II6'], ['II3', 'II4', 'III1', 'III2', 'III3'], ['II6', 'II7', 'III4', 'III5'], ['III5', 'III6', 'IV1', 'IV2']],
);
/** One generation of twelve: more than fits at the smallest unit. */
const WIDE = chart([Array.from({ length: 12 }, (_, k) => [k % 2 ? 'female' : 'male', k % 5 ? 'normal' : 'affected', k] as [PedInd['sex'], PedInd['pheno'], number])], [['I1', 'I2'], ['I5', 'I6']]);

interface Rect { x0: number; y0: number; x1: number; y1: number }
const overlap = (a: Rect, b: Rect, gap = 0): boolean => a.x0 < b.x1 + gap && b.x0 < a.x1 + gap && a.y0 < b.y1 + gap && b.y0 < a.y1 + gap;
function symbolRects(fig: PedFig, svg: string): Map<string, Rect> {
  const s = pedLayout(fig, W).s;
  return new Map(fig.inds.map((i) => {
    const t = tagOf(svg, 'data-ent', i.id);
    const [x, y, r] = [num(t, 'data-x'), num(t, 'data-y'), i.sex === 'unknown' ? s * 1.2 : s];
    return [i.id, { x0: x - r, y0: y - r, x1: x + r, y1: y + r }] as const;
  }));
}
function tagRects(fig: PedFig, svg: string, tex: Map<string, string>): Map<string, Rect> {
  const out = new Map<string, Rect>();
  for (const [id, t] of tex) {
    const g = tagOf(svg, 'data-meas', id);
    const inner = groupOf(svg, 'data-meas', id);
    const w = Math.max(...[...inner.matchAll(/<svg [^>]*width="([\d.]+)"/g)].map((m) => Number(m[1])));
    const [x, y] = [num(g, 'data-x'), num(g, 'data-y')];
    const m = typesetMath(t);
    const hh = (((m.h + m.d) * w) / m.w) / 2;
    out.set(id, { x0: x - w / 2, y0: y - hh, x1: x + w / 2, y1: y + hh });
  }
  return out;
}

describe('pedigree layout', () => {
  it('lays out four generations without anything running into anything else', () => {
    const h = pedigreeRenderer.height(FOUR);
    expect(h).toBe(PED_PAD + PED_ROW * 4);
    const s = svgOf(FOUR, [[show('chart', 'legend'), 1]]);
    const lay = pedLayout(FOUR, W);
    expect(lay.unit).toBeGreaterThanOrEqual(PED_UNIT_MIN);
    expect(attrs(s, 'data-gen')).toEqual(['1', '2', '3', '4']);
    expect(attrs(s, 'data-num')).toHaveLength(19);
    const rects = [...symbolRects(FOUR, s)];
    for (const [id, r] of rects) expect(r.x0 > 44 && r.x1 < W - 8 && r.y0 > 8 && r.y1 < h - 8, id).toBe(true);
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) expect(overlap(rects[i]![1], rects[j]![1], 8), `${rects[i]![0]} ${rects[j]![0]}`).toBe(false);
    // the legend found a corner that the chart does not use (top right is taken by I-3 and I-4)
    const L = lay.legend;
    const box = { x0: L.x, y0: L.y, x1: L.x + L.w, y1: L.y + L.h };
    expect(L.rows.map((r) => r.label)).toEqual(['正常男性、女性', '患病男性、女性', '待求个体']);
    expect(box.x0 >= 44 && box.x1 <= W - 8 && box.y0 >= 8 && box.y1 <= h - 8).toBe(true);
    for (const [id, r] of rects) expect(overlap(box, r, 4), id).toBe(false);
    // every descent line starts between its couple and every child hangs from it
    for (const g of lay.unions) {
      expect(g.barY).toBeGreaterThan(g.mid[1] + 30);
      for (const k of g.kids) expect(k.top).toBeGreaterThan(g.barY + 10);
    }
  });

  it('keeps tags clear of each other and of the descent lines', () => {
    // a tag under everybody; three of the second generation carry a distribution, two of them a couple
    const wide = new Set(['II3', 'II4', 'II6', 'III5']);
    const tex = new Map(FOUR.inds.map((i) => [i.id, wide.has(i.id) ? '\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa' : i.pheno === 'affected' ? 'aa' : i.gen === 3 ? 'X^{A}X^{a}' : 'Aa']));
    const ops: FigOps = [[show('chart'), 1], ...[...tex].map(([id, t]) => [meas(t, id), 1] as const)];
    const s = svgOf(FOUR, ops);
    const lay = pedLayout(FOUR, W);
    const tags = tagRects(FOUR, s, tex);
    const syms = symbolRects(FOUR, s);
    expect(tags.size).toBe(19);
    const h = pedigreeRenderer.height(FOUR);
    for (const [id, r] of tags) {
      expect(r.x0 >= 0 && r.x1 <= W && r.y1 < h, id).toBe(true);
      expect(r.y0, id).toBeGreaterThan(syms.get(id)!.y1); // under its symbol
      for (const [other, o] of tags) if (other < id) expect(overlap(r, o, 2), `${id} ${other}`).toBe(false);
      // no descent line of this row runs through the tag
      for (const g of lay.unions) if (g.kids.length && g.mid[1] < r.y0 && g.barY > r.y1) expect(r.x0 > g.mid[0] + 2 || r.x1 < g.mid[0] - 2, `${id} / ${g.key}`).toBe(true);
      // and no sibship bar: the tags end above it
      for (const g of lay.unions) if (g.kids.length && g.mid[1] < r.y0) expect(r.y1 < g.barY || r.y0 > g.barY + 20, `${id} / bar ${g.key}`).toBe(true);
    }
    // a tag that had room stays centred under its symbol
    const only = svgOf(FOUR, [[show('chart'), 1], [meas('Aa', 'III1'), 1]]);
    expect(num(tagOf(only, 'data-meas', 'III1'), 'data-x')).toBeCloseTo(num(tagOf(only, 'data-ent', 'III1'), 'data-x'), 1);
  });

  it('scales a crowded chart down instead of letting it run out of the block', () => {
    const s = svgOf(WIDE, [[show('chart'), 1]]);
    const lay = pedLayout(WIDE, W);
    expect(lay.unit).toBeLessThan(PED_UNIT_MIN);
    expect(lay.s).toBeLessThan(15);
    const rects = [...symbolRects(WIDE, s)];
    for (const [id, r] of rects) expect(r.x0 > 40 && r.x1 < W - 4, id).toBe(true);
    for (let i = 1; i < rects.length; i++) expect(overlap(rects[i - 1]![1], rects[i]![1], 4)).toBe(false);
    expect(attrs(s, 'data-ent').filter((e) => e.startsWith('pair('))).toEqual(['pair(I1,I2)', 'pair(I5,I6)']); // couples without children
    expect(s).not.toContain('kids(');
    expect(parsePedEnt(WIDE, 'kids(I1,I2)')).toBeNull();
  });

  it('steps a sibship bar down when two would run into each other, and draws a marriage across generations', () => {
    // one man, two wives, the children interleaved (a kernel would not lay it out so; the renderer must still cope)
    const fig = chart(
      [[['female', 'normal', 0], ['male', 'normal', 1], ['female', 'normal', 2]], [['male', 'normal', 0], ['female', 'normal', 1], ['male', 'normal', 2], ['female', 'normal', 3]]],
      [['I1', 'I2', 'II1', 'II3'], ['I2', 'I3', 'II2', 'II4'], ['I3', 'II4']],
    );
    const lay = pedLayout(fig, W);
    expect(lay.unions[1]!.barY).toBeGreaterThan(lay.unions[0]!.barY + 5);
    expect(lay.unions[1]!.barY).toBeLessThan(lay.unions[1]!.kids[0]!.top - 6);
    const slanted = lay.unions[2]!.pair;
    expect(slanted[1][1] - slanted[0][1]).toBeGreaterThan(60);
    const s = svgOf(fig, [[show('gen(1)', 'gen(2)'), 1]]);
    expect(attrs(s, 'data-ent').filter((e) => e.startsWith('pair('))).toEqual(['pair(I1,I2)', 'pair(I2,I3)']); // not the one across generations
    expect(attrs(svgOf(fig, [[show('chart'), 1]]), 'data-ent')).toContain('pair(I3,II4)');
    expect(svgOf(fig, [[show('chart'), 1]])).not.toContain('NaN');
  });
});

describe('pedigree symbols and states', () => {
  const fig = goldenPedigree();
  const base: FigOps = [[show('chart'), 1]];

  it('fills the affected, puts a question mark in the unknown, and draws a shape per sex', () => {
    const s = svgOf(fig, base);
    const [aff, norm, unk] = [groupOf(s, 'data-ent', 'II1'), groupOf(s, 'data-ent', 'I1'), groupOf(s, 'data-ent', 'III1')];
    expect(aff).toContain('fill="#1f2a44" fill-opacity="0.92"');
    expect(norm).not.toContain('fill-opacity="0.92"');
    expect(unk).toContain('>?</text>');
    expect(norm).not.toContain('>?</text>');
    // a square reaches its corners (√2 × the half side from the centre), a circle stays round
    const spread = (g: string): number => {
      const [cx, cy] = [Number(/data-x="([\d.-]+)"/.exec(g)![1]), Number(/data-y="([\d.-]+)"/.exec(g)![1])];
      const pts = [...g.matchAll(/<path d="([^"]*)" fill="none"/g)].flatMap((m) => [...m[1]!.matchAll(/[ML]([\d.-]+) ([\d.-]+)/g)].map((q) => Math.hypot(Number(q[1]) - cx, Number(q[2]) - cy)));
      return Math.max(...pts) / Math.min(...pts);
    };
    expect(spread(norm)).toBeGreaterThan(1.3);
    expect(spread(groupOf(s, 'data-ent', 'I2'))).toBeLessThan(1.25);
    expect(groupOf(s, 'data-num', 'II3')).toContain('>3</text>');
  });

  it('draws the chart generation by generation, lines after the symbols they join', () => {
    const at = (p: number): string[] => attrs(svgOf(fig, [[show('chart'), p]]), 'data-ent');
    expect(at(0.04)).toEqual(['I1']); // the first symbol is being drawn; the second has not started
    expect(at(0.19).sort()).toEqual(['I1', 'I2', 'pair(I1,I2)']);
    expect(at(0.3).sort()).toEqual(['I1', 'I2', 'kids(I1,I2)', 'pair(I1,I2)']);
    expect(at(0.5)).toContain('II3');
    expect(at(0.5)).not.toContain('III1');
    expect(at(1)).toHaveLength(6 + 2 + 2);
    for (const p of [0.05, 0.33, 0.61, 0.97]) expect(svgOf(fig, [[show('chart'), p]])).toBe(svgOf(fig, [[show('chart'), p]]));
  });

  it('gives a row its numeral as soon as somebody stands in it', () => {
    expect(attrs(svgOf(fig, [[show('II2'), 1]]), 'data-gen')).toEqual(['2']);
    expect(attrs(svgOf(fig, [[show('gen(1)'), 1], [show('kids(I1,I2)', 'II1', 'II2'), 0.6]]), 'data-gen')).toEqual(['1', '2']); // p05 b2.u2
    expect(attrs(svgOf(fig, [[show('kids(I1,I2)', 'legend'), 1]]), 'data-gen')).toEqual([]);
  });

  it('replaces a tag by a later one, fading from one to the other', () => {
    const first: FigOps = [...base, [meas('Aa', 'II2'), 1]];
    const mid = svgOf(fig, [...first, [meas('\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 0.3]]);
    const done = svgOf(fig, [...first, [meas('\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 1]]);
    expect(attrs(mid, 'data-meas')).toEqual(['II2']);
    expect(groupOf(mid, 'data-meas', 'II2').match(/<g opacity=/g)).toHaveLength(2); // the old one going, the new one coming
    expect(groupOf(done, 'data-meas', 'II2').match(/<g opacity=/g)).toHaveLength(1);
    expect(done).toBe(svgOf(fig, [...base, [meas('\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 1]])); // nothing of the old tag is left
    expect(svgOf(fig, [...base, [meas('Aa', 'IX9', 'pair(I1,I2)'), 1]])).toBe(svgOf(fig, base)); // only people carry tags
  });

  it('stacks a distribution that is wider than one person\'s room, so it stays under its symbol (FIX3 §10)', () => {
    const dist = '\\tfrac{2}{3}X^{A}X^{A},\\ \\tfrac{1}{3}X^{A}X^{a}';
    const widthsOf = (s: string, id: string): number[] => [...groupOf(s, 'data-meas', id).matchAll(/<svg [^>]*width="([\d.]+)"/g)].map((m) => Number(m[1]));
    // six people in a row: a unit is about 60 px, the distribution on one line about 115
    const six = chart([Array.from({ length: 6 }, (_, k) => [k % 2 ? 'female' : 'male', 'normal', k] as [PedInd['sex'], PedInd['pheno'], number])], [['I1', 'I2']]);
    const ops: FigOps = [[show('chart'), 1], [meas('X^{A}Y', 'I1'), 1], [meas(dist, 'I2'), 1], [meas('X^{a}Y', 'I3'), 1]];
    const s = svgOf(six, ops);
    const lay = pedLayout(six, W);
    const tag = tagOf(s, 'data-meas', 'I2');
    expect(typesetMath(dist).w * 14).toBeGreaterThan(lay.unit); // one line would not fit
    expect(num(tag, 'data-lines')).toBe(2);
    expect(groupOf(s, 'data-meas', 'I2').match(/<g opacity=/g)).toHaveLength(2); // one group per line
    // centred under Ⅰ-2 and inside her own cell: nothing of it is under Ⅰ-1's or Ⅰ-3's number
    const [x1, x2, x3] = ['I1', 'I2', 'I3'].map((id) => lay.at.get(id)![0]) as [number, number, number];
    const half = Math.max(...widthsOf(s, 'I2')) / 2;
    expect(num(tag, 'data-x')).toBeCloseTo(x2, 1);
    expect(num(tag, 'data-x') - half).toBeGreaterThan((x1 + x2) / 2);
    expect(num(tag, 'data-x') + half).toBeLessThan((x2 + x3) / 2);
    expect(num(tag, 'data-y')).toBeLessThan(lay.rowY(1) + PED_ROW - 30); // and the two lines end well above the next row
    // a tag that is one thing is never stacked; p05's ⅓AA, ⅔Aa has room on one line and stays as it was
    expect(num(tagOf(s, 'data-meas', 'I1'), 'data-lines')).toBe(1);
    const p05 = svgOf(fig, [...base, [meas('\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 1]]);
    expect(num(tagOf(p05, 'data-meas', 'II2'), 'data-lines')).toBe(1);
    // twelve in a row (a unit under 30 px): stacked it is narrower than the one line at its smallest size
    const wide = svgOf(WIDE, ops);
    expect(num(tagOf(wide, 'data-meas', 'I2'), 'data-lines')).toBe(2);
    expect(Math.max(...widthsOf(wide, 'I2'))).toBeLessThan(typesetMath(dist).w * 9);
    expect(Math.abs(num(tagOf(wide, 'data-meas', 'I2'), 'data-x') - pedLayout(WIDE, W).at.get('I2')![0])).toBeLessThanOrEqual(pedLayout(WIDE, W).unit * 0.35 + 0.01);
  });

  it('keeps the wide tag of II-2 off the line that comes down beside him', () => {
    const s = svgOf(fig, [...base, [meas('\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa', 'II2'), 1], [meas('Aa', 'II3'), 1], [meas('aa', 'II1'), 1]]);
    const tex = new Map([['II2', '\\tfrac{1}{3}AA,\\ \\tfrac{2}{3}Aa'], ['II3', 'Aa'], ['II1', 'aa']]);
    const tags = tagRects(fig, s, tex);
    const stem = pedLayout(fig, W).unions[1]!.mid[0];
    expect(tags.get('II2')!.x1).toBeLessThan(stem - 2);
    expect(tags.get('II3')!.x0).toBeGreaterThan(stem + 2);
    expect(overlap(tags.get('II1')!, tags.get('II2')!, 4)).toBe(false);
  });

  it('flashes every kind of entity and leaves nothing behind', () => {
    const all: FigOps = [...base, [show('ring(II2)', 'legend'), 1]];
    const still = svgOf(fig, all);
    for (const ent of ['chart', 'gen(2)', 'III1', 'pair(I1,I2)', 'kids(II2,II3)', 'kids(II3,II2)', 'ring(II2)', 'legend']) {
      expect(svgOf(fig, [...all, [pulse(ent), 0.25]]), ent).not.toBe(still);
      expect(svgOf(fig, [...all, [pulse(ent), 0.25]]), ent).toContain('#f76707');
      expect(svgOf(fig, [...all, [pulse(ent), 1]]), ent).toBe(still);
    }
    expect(svgOf(fig, [...all, [pulse('ring(IX1)', 'gen(7)', 'pair(I1,II1)', 'kids(I1)'), 0.25]])).toBe(still); // not on this chart
    expect(parsePedEnt(fig, 'pair(II3,II2)')).toEqual({ t: 'pair', u: 1 });
    expect(parsePedEnt(fig, 'gen(0)')).toBeNull();
    expect(pedigreeRenderer.basis!(fig, ['IX9', 'gen(9)'])).toEqual([]);
    expect(pedigreeRenderer.basis!(fig, ['legend'])).toEqual(['chart', 'legend']);
  });
});
