import { describe, expect, it } from 'vitest';
import type { Op, Run, Utt } from '@lt/contracts';
import { golden } from './golden';
import { COLUMN_W, DEFAULT_LAYOUT, GLOSS_ROW, TERM, VET_MARK_W, VET_ROW, collectItems, estimateMeasurer, fragProgress, layoutColumn, picBox, type BoardItem } from './layout';

const utts = (id: 'p01' | 'p02') => golden(id).stanzas.flatMap((b) => b.utts);
const text = (runs: Run[], role: 'derive' | 'headline' = 'derive'): BoardItem => ({ id: 't', kind: 'text', role, runs });

describe('collectItems', () => {
  it('lists board items in order of first appearance; a figure is placed by its first op', () => {
    const items = collectItems(utts('p01'));
    // the formula and its "= value" are two lines: the value waits for the word that says it
    expect(items.map((i) => i.kind)).toEqual(['fig', 'text', 'text', 'math', 'math', 'text']);
    expect(items[0]).toMatchObject({ id: 'fig:F', fig: 'F' });
    expect(items[1]!.id).toBe('b2.u4.1');
    expect(items[5]).toMatchObject({ kind: 'text', role: 'conclusion' });
  });
});

describe('layoutColumn', () => {
  const layout = layoutColumn(collectItems(utts('p01')), estimateMeasurer);

  it('is a pure function of its input', () => {
    expect(layoutColumn(collectItems(utts('p01')), estimateMeasurer)).toEqual(layout);
  });

  it('stacks blocks top to bottom inside the 560-px column', () => {
    expect(layout.w).toBe(COLUMN_W);
    let y = 0;
    for (const b of layout.blocks) {
      expect(b.y).toBeGreaterThanOrEqual(y);
      y = b.y + b.h;
      expect(b.right).toBeLessThanOrEqual(COLUMN_W);
      for (const line of b.lines) for (const f of line.frags) expect(f.x).toBeGreaterThanOrEqual(DEFAULT_LAYOUT.padX - 0.01);
    }
    expect(layout.h).toBeGreaterThanOrEqual(y);
    expect(layout.blocks[0]).toMatchObject({ kind: 'fig', h: DEFAULT_LAYOUT.figH });
  });

  it('wraps a long line and never starts a line with closing punctuation', () => {
    const long = '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面，所以它垂直于底面内的每一条直线。';
    const b = layoutColumn([text([{ t: 'text', s: long }])], estimateMeasurer).blocks[0]!;
    expect(b.lines.length).toBeGreaterThan(1);
    for (const line of b.lines) {
      const first = line.frags[0]!.s[0]!;
      expect('，。；').not.toContain(first);
      const right = Math.max(...line.frags.map((f) => f.x + f.w));
      expect(right).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX + 23 + 0.01); // at most one hanging punctuation mark
    }
    expect(b.lines.map((l) => l.frags.map((f) => f.s).join('')).join('')).toBe(long);
    expect(b.lines[1]!.y).toBeGreaterThan(b.lines[0]!.y + 23);
  });

  it('keeps Latin words and formulas unbroken and mixes them on one baseline', () => {
    const b = layoutColumn([text([{ t: 'math', s: '\\angle BED' }, { t: 'text', s: ' 是二面角 ' }, { t: 'math', s: 'B\\text{-}PC\\text{-}D' }, { t: 'text', s: ' 的平面角' }])], estimateMeasurer).blocks[0]!;
    expect(b.lines).toHaveLength(1);
    expect(b.lines[0]!.frags.map((f) => f.kind)).toEqual(['math', 'text', 'math', 'text']);
    const fr = b.lines[0]!.frags;
    for (let i = 1; i < fr.length; i++) expect(fr[i]!.x).toBeCloseTo(fr[i - 1]!.x + fr[i - 1]!.w, 5);
    const narrow = layoutColumn([text([{ t: 'text', s: '所以 perpendicular bisector 很长很长很长很长很长很长很长很长' }])], estimateMeasurer, { w: 200 }).blocks[0]!;
    expect(narrow.lines.some((l) => l.frags.some((f) => f.s.includes('perpendicular')))).toBe(true);
    expect(narrow.lines.every((l) => !/perpendicula$|^r/.test(l.frags.map((f) => f.s).join('')))).toBe(true);
  });

  it('gives fragments consecutive reveal windows covering 0..1', () => {
    const b = layout.blocks[1]!; // the long derive line of b2.u4
    const frags = b.lines.flatMap((l) => l.frags);
    expect(frags[0]!.u0).toBe(0);
    expect(frags[frags.length - 1]!.u1).toBeCloseTo(1);
    for (let i = 1; i < frags.length; i++) expect(frags[i]!.u0).toBeCloseTo(frags[i - 1]!.u1);
    expect(fragProgress(frags[0]!, 0)).toBe(0);
    expect(fragProgress(frags[0]!, 1)).toBe(1);
    expect(fragProgress(frags[1]!, (frags[1]!.u0 + frags[1]!.u1) / 2)).toBeCloseTo(0.5);
  });

  it('centres a display formula and shrinks one that is too wide', () => {
    const m = layout.blocks.find((b) => b.kind === 'math')!;
    const f = m.lines[0]!.frags[0]!;
    expect(f.x + f.w / 2).toBeCloseTo(COLUMN_W / 2, 0);
    const wide = layoutColumn([{ id: 'm', kind: 'math', tex: 'a+b+c+d+e+f+g+h+i+j+k+l+m+n+o+p+q+r+s+t+u+v+w+x+y+z+a+b+c+d+e+f+g+h+i+j+k+l+m+n' }], estimateMeasurer).blocks[0]!;
    expect(wide.scale).toBeLessThan(1);
    expect(wide.right).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX + 0.01);
  });

  it('lays out p02 as well', () => {
    const l2 = layoutColumn(collectItems(utts('p02')), estimateMeasurer);
    expect(l2.blocks.map((b) => b.kind)).toEqual(['fig', 'text', 'text', 'math', 'math', 'text']);
  });
});

// ---------- v0.5 ----------

const op = (o: Record<string, unknown>, i: number): Op => ({ id: `b1.u1.${i + 1}`, at: 0, t: 0, dur: 300, ...o }) as unknown as Op;
const uttOf = (ops: Record<string, unknown>[]): Utt => ({ id: 'b1.u1', say: '', audio: null, dur: 1000, timing: 'interp', times: [], ops: ops.map(op) }) as unknown as Utt;

describe('collectItems (v0.5)', () => {
  it('collects tab and pic blocks, tags, vet marks, and hangs line marks on the block of their tag', () => {
    const items = collectItems([
      uttOf([
        { k: 'text', role: 'derive', runs: [{ t: 'text', s: '公差' }], tag: 'k1', vet: 'open', vet_why: 'text' },
        { k: 'line.mark', tag: 'k1', c0: 0, c1: 2, style: 'ring' },
        { k: 'line.mark', tag: 'nope', c0: 0, c1: 2, style: 'ring' },
        { k: 'tab', style: 'table', rows: [[[{ t: 'text', s: 'n' }]]], tag: 't', vet: 'ok' },
        { k: 'pic', material: 'D1', page: 0, quad: [0, 0, 1, 0, 1, 1, 0, 1], src: 'q1.fig1' },
        { k: 'fig.show', fig: 'N', ents: ['axis'], vet: 'ok' },
        { k: 'fig.show', fig: 'N', ents: ['set(s)'] },
      ]),
    ]);
    expect(items.map((i) => i.kind)).toEqual(['text', 'tab', 'pic', 'fig']);
    expect(items[0]).toMatchObject({ tag: 'k1', vet: 'open', vet_why: 'text', marks: [{ id: 'b1.u1.2' }] });
    expect(items[1]).toMatchObject({ kind: 'tab', tag: 't', vet: 'ok' });
    expect(items[2]).not.toHaveProperty('vet');
    expect(items[3]).toMatchObject({ kind: 'fig', fig: 'N', vet: 'ok' });
  });

  it('adds nothing to the items of an exact-tier lesson', () => {
    for (const it of collectItems(utts('p01'))) for (const k of ['vet', 'vet_why', 'tag', 'marks', 'gloss']) expect(it).not.toHaveProperty(k);
  });
});

describe('layoutColumn (v0.5)', () => {
  const term = (id: string, s: string, gloss: string): BoardItem => ({ id, kind: 'text', role: 'term', runs: [{ t: 'text', s }], gloss: [{ t: 'text', s: gloss }] });

  it('draws a term card: the term, its explanation smaller and dim under it, a frame round both', () => {
    const b = layoutColumn([term('a', '公差', '相邻两项的差')], estimateMeasurer).blocks[0]!;
    expect(b.card).toEqual({ x: TERM.left, w: 6 * 16 + 2 * TERM.padX });
    expect(b.lines).toHaveLength(2);
    expect(b.lines[1]).toMatchObject({ size: TERM.gloss, tone: 'dim' });
    expect(b.lines[1]!.frags[0]!.c0).toBe(-1); // the explanation is not part of the source
    expect(b.lines[0]!.frags[0]!.x).toBe(TERM.left + TERM.padX);
  });

  it('puts term cards side by side while the row has room, then starts a new row', () => {
    const items = Array.from({ length: 6 }, (_, i) => term(`t${i}`, '等差中项', '若 a, A, b 成等差数列，A 叫 a 与 b 的等差中项'));
    const blocks = layoutColumn(items, estimateMeasurer).blocks;
    const rows = new Map<number, string[]>();
    for (const b of blocks) rows.set(b.y, [...(rows.get(b.y) ?? []), b.id]);
    expect([...rows.values()].every((r) => r.length >= 1)).toBe(true);
    expect(rows.size).toBeGreaterThan(1);
    for (const ids of rows.values()) {
      const row = blocks.filter((b) => ids.includes(b.id));
      const last = row[row.length - 1]!;
      expect(last.card!.x + last.card!.w).toBeLessThanOrEqual(TERM.left + TERM.maxW);
      expect(new Set(row.map((b) => b.h)).size).toBe(1);
    }
    // a non-card block after a row starts below the tallest card
    const mixed = layoutColumn([term('a', '公差', '差'), term('b', '首项', '第一项'), { id: 'x', kind: 'text', role: 'derive', runs: [{ t: 'text', s: '下一行' }] }], estimateMeasurer).blocks;
    expect(mixed[1]!.y).toBe(mixed[0]!.y);
    expect(mixed[2]!.y).toBe(mixed[0]!.y + mixed[0]!.h + DEFAULT_LAYOUT.gap);
  });

  it('keeps room for vet marks: at a line end, right of a formula, in a row under a figure / tab / pic', () => {
    const wide = 'a+b+c+d+e+f+g+h+i+j+k+l+m+n+o+p+q+r+s+t+u+v+w+x+y+z+a+b+c+d+e+f+g+h+i+j+k+l+m+n';
    const m = layoutColumn([{ id: 'm', kind: 'math', tex: wide, vet: 'open' }], estimateMeasurer).blocks[0]!;
    expect(m.right).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX - VET_MARK_W.open + 0.01);
    const [fig, tab] = layoutColumn([{ id: 'f', kind: 'fig', fig: 'N', h: 96, vet: 'ok' }, { id: 't', kind: 'tab', rows: [], style: 'table', h: 50 }], estimateMeasurer).blocks;
    expect(fig!.h).toBe(96 + VET_ROW);
    expect(tab!.h).toBe(50);
    expect(GLOSS_ROW).toBe(22);
  });

  it('fits a picture card into 480 × 360, enlarging a small crop at most 1.5 times', () => {
    const big = picBox(1600, 900, [0, 0, 1, 0, 1, 1, 0, 1]);
    expect([big.w, big.h]).toEqual([480, 270]);
    expect(big.x).toBe(40);
    expect(big.blockH).toBe(270 + 24);
    const small = picBox(1600, 900, [0.1, 0.1, 0.2, 0.1, 0.2, 0.2, 0.1, 0.2]);
    expect([small.w, small.h]).toEqual([240, 135]);
    expect(small.crop).toEqual({ x: 160, y: 90, w: 160, h: 90 });
    const tall = picBox(1000, 4000, [0, 0, 1, 0, 1, 1, 0, 1]);
    expect(tall.h).toBe(360);
  });
});
