import { describe, expect, it } from 'vitest';
import type { Op, Run, Utt } from '@lt/contracts';
import { golden } from './golden';
import { COLUMN_W, DEFAULT_LAYOUT, GLOSS_ROW, SPACING, TERM, VET_MARK_W, VET_ROW, collectItems, estimateMeasurer, fragProgress, layoutColumn, picBox, type BoardItem } from './layout';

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
    const wide = frags.find((f) => f.u1 > f.u0 && f.u0 > 0)!; // v0.6: a lone punctuation mark has an empty window
    expect(fragProgress(wide, (wide.u0 + wide.u1) / 2)).toBeCloseTo(0.5);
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
    expect(mixed[2]!.y).toBe(mixed[0]!.y + mixed[0]!.h + Math.max(SPACING.term[1], SPACING.derive[0]));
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

// ---------- v0.6: breaking, units, metrics, spacing, pages, swap, poll card, digest ----------

import { readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Lesson } from '@lt/contracts';
import { layoutDigest } from './digest';
import { FONT_METRICS, MEASURE_CACHE, OBJ, POLL, REVEAL_COST, breakLines, breakPoints, graphemeEnds, inkUnits, lineBox, pageHeight, prefixWidths, type Block, type ColumnLayout } from './layout';
import { boardText, contextMeasurer } from './measure';

const cps = (s: string): string[] => [...s];
/** Lines of `s` broken at `maxW` with the estimate (CJK 1 em at size 1). */
const broken = (s: string, maxW: number, size = 1): string[] => {
  const chars = cps(s);
  const p = prefixWidths(estimateMeasurer, s, size);
  return breakLines(chars, p, maxW).map((l) => chars.slice(l.from, l.inkTo).join(''));
};

describe('inkUnits (OPS §5.6)', () => {
  it('makes one unit per CJK character and one per Latin word or number, joiners inside', () => {
    const s = "我说 don't e-mail 3.14 1,000 snake_case，好";
    const u = inkUnits(cps(s)).map((x) => [x.kind, cps(s).slice(x.from, x.to).join('')]);
    expect(u).toEqual([
      ['glyph', '我'], ['glyph', '说'], ['word', "don't"], ['word', 'e-mail'], ['word', '3.14'], ['word', '1,000'], ['word', 'snake_case'], ['glyph', '好'],
    ]);
  });
  it('leaves punctuation, spaces and the stand-in of a formula out; a joiner at a word end is not part of it', () => {
    expect(inkUnits(cps(`，。 ${OBJ} ！`))).toEqual([]);
    expect(inkUnits(cps('abc.')).map((x) => x.to)).toEqual([3]);
    expect(inkUnits(cps('x-')).map((x) => x.to)).toEqual([1]);
  });
  it('keeps combining marks with their base', () => {
    expect(inkUnits(cps('e\u0301字')).map((x) => [x.from, x.to])).toEqual([[0, 2], [2, 3]]);
  });
});

describe('graphemeEnds', () => {
  it('does not split an emoji sequence or a combining mark', () => {
    const s = cps('a\u{1f44d}\u{1f3fd}b\u{1f468}\u200d\u{1f469}\u200d\u{1f467}e\u0301');
    const ends = graphemeEnds(s);
    expect(ends[0]).toBe(1);
    expect(ends[ends.length - 1]).toBe(s.length);
    // 👍🏽 is one cluster of two code points; the family is one cluster of five; e + U+0301 one of two
    expect(ends).toEqual([1, 3, 4, 9, 11]);
  });
});

describe('breakPoints (UAX #14 + clusters + words + Chinese rules)', () => {
  it('never breaks inside a word, before closing punctuation or after an opening one', () => {
    const s = cps('他说（甲）：“好。”e-mail');
    const brk = breakPoints(s);
    const at = (i: number): number => brk[i]!;
    expect(at(s.length)).toBe(2);
    expect(at(s.indexOf('甲'))).toBe(0); // after （
    expect(at(s.indexOf('）'))).toBe(0);
    expect(at(s.indexOf('：'))).toBe(0);
    expect(at(s.indexOf('。'))).toBe(0);
    expect(at(s.indexOf('-') + 1)).toBe(0); // e-|mail
    expect(at(1)).toBe(1); // 他|说
  });
  it('allows a break on both sides of an inline formula but not before the comma after it', () => {
    const s = cps(`即${OBJ}，故${OBJ}为`);
    const brk = breakPoints(s);
    expect(brk[1]).toBe(1);
    expect(brk[2]).toBe(0); // before ，
    expect(brk[4]).toBe(1);
    expect(brk[5]).toBe(1);
  });
  it('drops the Chinese rules outside zh / ja', () => {
    // UAX #14 already keeps most of them; the fullwidth tilde is one it lets start a line
    const s = cps('甲～乙');
    expect(breakPoints(s)[1]).toBe(0);
    expect(breakPoints(s, { locale: 'en' })[1]).toBe(1);
  });
  it('marks a required break and gives one entry for empty text', () => {
    expect(Array.from(breakPoints([]))).toEqual([2]);
    expect(breakPoints(cps('a\nb'))[2]).toBe(2);
  });
});

describe('breakLines (greedy fill)', () => {
  it('fills lines greedily, keeps closing punctuation off a line start and never cuts a word', () => {
    expect(broken('甲乙丙丁戊己', 3)).toEqual(['甲乙丙', '丁戊己']);
    // 丙 would end the line and 。 start the next: 丙 moves down with it
    expect(broken('甲乙丙。丁', 3)).toEqual(['甲乙', '丙。丁']);
    expect(broken('（甲）乙丙', 2)).toEqual(['（甲）', '乙丙']); // a run that cannot break overflows rather than breaking the rules
    const words = broken('see perpendicular bisector', 8 * 0.52);
    expect(words).toEqual(['see', 'perpendicular', 'bisector']);
  });
  it('gives trailing white space no width and skips it at the start of the next line', () => {
    const chars = cps('ab cd');
    const p = prefixWidths(estimateMeasurer, 'ab cd', 1);
    const lines = breakLines(chars, p, 2 * 0.52 + 0.01);
    expect(lines).toEqual([{ from: 0, to: 3, inkTo: 2 }, { from: 3, to: 5, inkTo: 5 }]);
  });
  it('returns one empty line for empty or blank text', () => {
    expect(breakLines([], [0], 10)).toEqual([{ from: 0, to: 0, inkTo: 0 }]);
    expect(breakLines(cps('  '), [0, 1, 2], 10)).toHaveLength(1);
  });
  it('stops a line at a required break', () => {
    expect(broken('甲\n乙', 10)).toEqual(['甲', '乙']);
  });
});

describe('prefix widths and the measuring cache (OPS §5.5)', () => {
  it('repeats the width before a cluster inside it and matches the sum of the estimate', () => {
    const p = prefixWidths(estimateMeasurer, 'a字e\u0301', 10);
    expect(p).toEqual([0, 5.2, 15.2, 15.2, 25.6]);
    const generic = prefixWidths({ text: estimateMeasurer.text, math: estimateMeasurer.math }, 'a字e\u0301', 10);
    expect(generic).toEqual(p);
  });
  it('caches by size and text, evicts the oldest past the limit, and measures again once the font is ready', () => {
    let calls = 0;
    let ready = false;
    const ctx = { font: '', measureText: (s: string) => (calls++, { width: [...s].length * (ready ? 2 : 1) }) };
    const m = contextMeasurer(ctx, () => ready, 3);
    expect(m.text('ab', 10)).toBe(2);
    expect(m.text('ab', 10)).toBe(2);
    expect(calls).toBe(1); // cached (measured with the fallback font, which is still the only one)
    expect(ctx.font).toContain('10px');
    ready = true;
    expect(m.text('ab', 10)).toBe(4); // the web font arrived: measured again
    expect(m.text('ab', 10)).toBe(4);
    expect(calls).toBe(2);
    m.text('c', 10);
    m.text('d', 10);
    m.text('e', 10); // the cache holds 3: 'ab' goes
    expect(m.cache.size).toBe(3);
    expect(m.cache.has('w|10|ab')).toBe(false);
    expect(m.prefix!('ab', 10)).toEqual([0, 2, 4]);
    expect(MEASURE_CACHE).toBe(2000);
  });
  it('touches an entry it returns, so the least recently used one goes first', () => {
    const ctx = { font: '', measureText: (s: string) => ({ width: s.length }) };
    const m = contextMeasurer(ctx, () => true, 2);
    m.text('a', 1);
    m.text('b', 1);
    m.text('a', 1);
    m.text('c', 1);
    expect([...m.cache.keys()]).toEqual(['w|1|a', 'w|1|c']);
  });
});

describe('line metrics (OPS §5.3)', () => {
  it('derives line height and baseline from the board font', () => {
    expect(FONT_METRICS).toMatchObject({ upm: 2048, asc: 1900, desc: -500 });
    expect(lineBox(23)).toEqual({ lineH: 31, base: 23.25 });
    expect(lineBox(28)).toEqual({ lineH: 37.75, base: 28.5 });
    const b = layoutColumn([text([{ t: 'text', s: '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面，所以它垂直于底面内的每一条直线。' }])], estimateMeasurer).blocks[0]!;
    expect(b.lines.length).toBeGreaterThan(1);
    expect(b.lines[1]!.y - b.lines[0]!.y).toBe(31);
    expect(b.lines[0]).toMatchObject({ asc: 23.25, desc: 7.75 });
  });
  it('grows a line for a tall inline formula', () => {
    const b = layoutColumn([text([{ t: 'text', s: '所以 ' }, { t: 'math', s: '\\dfrac{2\\sqrt{6}}{3}' }])], estimateMeasurer).blocks[0]!;
    expect(b.lines[0]!.asc!).toBeGreaterThan(23.25);
    expect(b.lines[0]!.desc!).toBeGreaterThan(7.75);
  });
});

describe('ink units of a block', () => {
  const b = layoutColumn([text([{ t: 'text', s: '已知 ' }, { t: 'math', s: 'a_{10}=29' }, { t: 'text', s: '，所以 S_n 最大 ok' }])], estimateMeasurer).blocks[0]!;
  it('lists the units left to right with their x inside their fragments', () => {
    const u = b.units!;
    expect(u.map((x) => x.kind)).toEqual(['glyph', 'glyph', 'math', 'math', 'math', 'glyph', 'glyph', 'word', 'glyph', 'glyph', 'word']);
    for (let i = 1; i < u.length; i++) expect(u[i]!.x0).toBeGreaterThanOrEqual(u[i - 1]!.x1 - 0.01);
    for (const x of u) {
      const f = b.lines[x.line]!.frags[x.frag]!;
      expect(x.x0).toBeGreaterThanOrEqual(f.x - 0.01);
      expect(x.x1).toBeLessThanOrEqual(f.x + f.w + 0.01);
      if (f.kind === 'text') expect([...f.s].slice(x.i0, x.i1).join('')).toMatch(/^(已|知|所|以|最|大|S_n|ok)$/);
    }
  });
  it('gives each unit its share of the reveal: a glyph run of a formula 90 ms, a word or character 120 ms', () => {
    const u = b.units!;
    expect(u[0]!.u0).toBe(0);
    expect(u[u.length - 1]!.u1).toBeCloseTo(1);
    for (let i = 1; i < u.length; i++) expect(u[i]!.u0).toBeCloseTo(u[i - 1]!.u1);
    const len = (x: (typeof u)[number]): number => x.u1 - x.u0;
    expect(len(u[2]!) / len(u[0]!)).toBeCloseTo(REVEAL_COST.math / REVEAL_COST.text);
    // a fragment spans its units
    const f = b.lines[0]!.frags[1]!;
    expect(f.kind).toBe('math');
    expect(f.u0).toBeCloseTo(u[2]!.u0);
    expect(f.u1).toBeCloseTo(u[4]!.u1);
  });
  it('splits a display formula into its glyph runs', () => {
    const m = layoutColumn([{ id: 'm', kind: 'math', tex: 'a_n=a_1+(n-1)d' }], estimateMeasurer).blocks[0]!;
    expect(m.units!.length).toBeGreaterThan(4);
    expect(m.units!.every((x) => x.kind === 'math')).toBe(true);
    const f = m.lines[0]!.frags[0]!;
    expect(m.units![0]!.x0).toBeGreaterThanOrEqual(f.x - 0.01);
    expect(m.units![m.units!.length - 1]!.x1).toBeLessThanOrEqual(f.x + f.w + 0.01);
  });
});

describe('SPACING (OPS §4.2)', () => {
  const jot = (id: string, role: 'headline' | 'derive' | 'remark' | 'conclusion'): BoardItem => ({ id, kind: 'text', role, runs: [{ t: 'text', s: '一行' }] });
  it('puts max(below of the upper, above of the lower) between two blocks', () => {
    const items: BoardItem[] = [jot('h', 'headline'), jot('d', 'derive'), { id: 'm', kind: 'math', tex: 'x=1' }, jot('r', 'remark'), { id: 'f', kind: 'fig', fig: 'F', h: 100 }, jot('c', 'conclusion')];
    const bs = layoutColumn(items, estimateMeasurer).blocks;
    const gaps = bs.slice(1).map((b, i) => Math.round((b.y - bs[i]!.y - bs[i]!.h) * 100) / 100);
    expect(gaps).toEqual([12, 12, 8, 16, 14]);
    expect(bs.map((b) => b.above)).toEqual([DEFAULT_LAYOUT.padTop, ...gaps]);
    expect(SPACING).toMatchObject({ headline: [24, 12], derive: [10, 6], remark: [6, 4], conclusion: [14, 10], term: [8, 8], math: [12, 8], fig: [16, 12], tab: [16, 12], poll: [14, 10] });
  });
  it('keeps the flat gap when the caller gives one (the live answer box)', () => {
    const bs = layoutColumn([jot('h', 'headline'), jot('d', 'derive')], estimateMeasurer, { padTop: 6, gap: 4 }).blocks;
    expect(bs[1]!.y - bs[0]!.y - bs[0]!.h).toBe(4);
  });
});

describe('pages (V05 §4.2, §4.4)', () => {
  const line = (id: string): BoardItem => ({ id, kind: 'text', role: 'derive', runs: [{ t: 'text', s: '一行字' }] });
  it('clamps the page height to the viewport', () => {
    expect(pageHeight(900)).toBe(852);
    expect(pageHeight(300)).toBe(560);
    expect(pageHeight(4000)).toBe(1600);
    expect(pageHeight()).toBe(1600);
    expect(pageHeight(Number.NaN)).toBe(1600);
  });
  it('starts a new page at a page op, pinning the figures the new page refers to', () => {
    const items: BoardItem[] = [{ id: 'fig:F', kind: 'fig', fig: 'F', h: 200, refs: ['F'] }, line('a'), { id: 'p1', kind: 'page' }, { ...line('b'), refs: ['F'] } as BoardItem, line('c')];
    const l = layoutColumn(items, estimateMeasurer);
    expect(l.pages!.map((p) => [p.n, p.op, p.first, p.pins])).toEqual([[0, null, 'fig:F', []], [1, 'p1', 'b', ['F']]]);
    const pin = l.blocks.find((b) => b.pin)!;
    expect(pin).toMatchObject({ kind: 'fig', fig: 'F', page: 1, y: DEFAULT_LAYOUT.padTop, h: 200, id: 'pin:F:1' });
    const b = l.blocks.find((x) => x.id === 'b')!;
    expect(b.page).toBe(1);
    expect(b.y).toBe(pin.y + pin.h + Math.max(SPACING.fig[1], SPACING.derive[0]));
    expect(l.h).toBe(Math.max(...l.pages!.map((p) => p.h)));
  });
  it('ignores a page op before anything is written and a second one in a row', () => {
    const l = layoutColumn([{ id: 'p0', kind: 'page' }, line('a'), { id: 'p1', kind: 'page' }, { id: 'p2', kind: 'page' }, line('b')], estimateMeasurer);
    expect(l.pages!.map((p) => p.op)).toEqual([null, 'p1']);
    expect(l.blocks.map((b) => b.page)).toEqual([0, 1]);
  });
  it('moves a block that does not fit the page to the next one; a block taller than a page stays', () => {
    const items = Array.from({ length: 30 }, (_, i) => line(`l${i}`));
    const l = layoutColumn(items, estimateMeasurer, { pageH: 560 });
    expect(l.pages!.length).toBeGreaterThan(1);
    for (const b of l.blocks) expect(b.y + b.h).toBeLessThanOrEqual(560 - 16 + 0.01);
    expect(l.pages!.every((p) => p.op === null)).toBe(true);
    const tall = layoutColumn([line('a'), { id: 'f', kind: 'fig', fig: 'F', h: 900 }], estimateMeasurer, { pageH: 560 });
    expect(tall.pages).toHaveLength(1);
    // no page height: one page, as before v0.6
    expect(layoutColumn(items, estimateMeasurer).pages).toHaveLength(1);
  });
  it('collects page items and the figures each item refers to', () => {
    const items = collectItems([
      uttOf([
        { k: 'fig.show', fig: 'F', ents: ['a'] },
        { k: 'text', role: 'derive', runs: [{ t: 'text', s: '甲' }] },
        { k: 'fig.pulse', fig: 'F', ents: ['a'] },
        { k: 'page' },
        { k: 'text', role: 'derive', runs: [{ t: 'text', s: '乙' }] },
        { k: 'fig.mark', fig: 'F', ents: ['a'] },
      ]),
    ]);
    expect(items.map((i) => [i.kind, 'refs' in i ? i.refs : undefined])).toEqual([['fig', ['F']], ['text', ['F']], ['page', undefined], ['text', ['F']]]);
  });
});

describe('swap: the block keeps room for its tallest content (V05 §4.4)', () => {
  it('lays out what each swap writes and reserves max(old, new)', () => {
    const items = collectItems([
      uttOf([
        { k: 'math', tex: 'a_n=3n-1', tag: 'k1' },
        { k: 'text', role: 'derive', runs: [{ t: 'text', s: '短' }], tag: 'k2' },
        { k: 'swap', tag: 'k1', tex: 'a_n=\\dfrac{3n-1}{2}', vet: 'ok' },
        { k: 'swap', tag: 'k2', runs: [{ t: 'text', s: '一句很长很长的话，长到要折成两行才写得下，所以这一块要留出两行的高度给它用。' }] },
        { k: 'swap', tag: 'nope', tex: 'x' },
        { k: 'text', role: 'derive', runs: [{ t: 'text', s: '下面' }] },
      ]),
    ]);
    expect(items.map((i) => i.kind)).toEqual(['math', 'text', 'text']);
    const [m, t, below] = layoutColumn(items, estimateMeasurer).blocks;
    expect(m!.swaps).toHaveLength(1);
    expect(m!.swaps![0]).toMatchObject({ op: 'b1.u1.3', vet: 'ok' });
    expect(m!.h).toBe(m!.swaps![0]!.h);
    expect(m!.h).toBeGreaterThan(m!.lines[0]!.asc! + m!.lines[0]!.desc!);
    expect(t!.swaps![0]!.lines.length).toBe(2);
    expect(t!.h).toBe(t!.swaps![0]!.h);
    expect(below!.y).toBe(t!.y + t!.h + Math.max(SPACING.derive[1], SPACING.derive[0]));
    expect(t!.swaps![0]!.units.length).toBeGreaterThan(20);
  });
});

describe('the choice card of a poll', () => {
  const card = (opts: { letter: string; tex: string }[]): Block =>
    layoutColumn(collectItems([uttOf([{ k: 'poll', poll: 'k2', stem: [{ t: 'text', s: '这个不等式的解集是哪一个？' }], opts: opts.map((o) => ({ ...o, spoken: '' })) }])]), estimateMeasurer).blocks[0]!;
  it('writes the stem in the first half, then the option boxes one by one in the second half', () => {
    const b = card([{ letter: 'A', tex: '(1,3)' }, { letter: 'B', tex: '(-1,4)' }, { letter: 'C', tex: '(-\\infty,1)' }]);
    expect(b.kind).toBe('poll');
    expect(b.units!.length).toBe(12); // the CJK characters of the stem; ？ is no unit
    expect(b.units![b.units!.length - 1]!.u1).toBeCloseTo(0.5);
    const o = b.poll!.opts;
    expect(o.map((x) => x.letter)).toEqual(['A', 'B', 'C']);
    expect(o.map((x) => [x.u0, x.u1])).toEqual([[0.5, 0.5 + 0.5 / 3], [0.5 + 0.5 / 3, 0.5 + 1 / 3], [0.5 + 1 / 3, 1]]);
    // short options: two to a row
    expect(o[0]!.y).toBe(o[1]!.y);
    expect(o[2]!.y).toBeGreaterThan(o[0]!.y);
    expect(o[1]!.x).toBeGreaterThan(o[0]!.x + o[0]!.w);
    for (const x of o) expect(x.x + x.w).toBeLessThanOrEqual(b.poll!.card.x + b.poll!.card.w - POLL.padX + 0.01);
    expect(b.h).toBeGreaterThan(o[2]!.y + o[2]!.h);
    expect(JSON.stringify(b)).not.toMatch(/"(key|expect|why)"/);
  });
  it('puts a long option on a row of its own', () => {
    const b = card([{ letter: 'A', tex: 'x^2-3x-4<0\\text{ 且 }x^2+x+1>0\\text{ 且 }x\\neq 2' }, { letter: 'B', tex: '1' }]);
    expect(b.poll!.opts[1]!.y).toBeGreaterThan(b.poll!.opts[0]!.y);
  });
  it('lets boardText load the stem characters', () => {
    expect(boardText({ stanzas: [], qas: [], polls: [{ ask: [{ ops: [{ k: 'poll', stem: [{ t: 'text', s: '解集' }] }] }], hint: [] }] })).toContain('解');
  });
});

describe('layoutDigest', () => {
  const lessons = readdirSync(resolve(import.meta.dirname, '../../../fixtures/golden')).filter((f) => /^p\d\d\.lesson\.json$/.test(f)).map((f) => f.slice(0, 3)).sort();
  const lay = (id: string): ColumnLayout => layoutColumn(collectItems(golden(id as 'p01').stanzas.flatMap((b) => b.utts)), estimateMeasurer);
  it('is stable for the same input and changes when the layout changes', () => {
    const a = lay('p01');
    expect(layoutDigest(a)).toMatch(/^[0-9a-f]{8}$/);
    expect(layoutDigest(lay('p01'))).toBe(layoutDigest(a));
    const moved = { ...a, blocks: a.blocks.map((b, i) => (i === 1 ? { ...b, y: b.y + 0.5 } : b)) };
    expect(layoutDigest(moved)).not.toBe(layoutDigest(a));
    const noise = { ...a, blocks: a.blocks.map((b, i) => (i === 1 ? { ...b, y: b.y + 1e-9 } : b)) };
    expect(layoutDigest(noise)).toBe(layoutDigest(a));
  });
  it('matches the snapshot of every golden lesson (exact tier p01–p06, general tier p08 / p09, v0.8 demos p10 / p11)', () => {
    expect(lessons).toEqual(expect.arrayContaining(['p01', 'p02', 'p03', 'p04', 'p05', 'p06', 'p08', 'p09', 'p10', 'p11']));
    const out: Record<string, string> = {};
    for (const id of lessons) out[id] = layoutDigest(lay(id));
    expect(out).toMatchSnapshot();
  });
  it('lays out every golden lesson so no text line runs past its column (one long word aside)', () => {
    for (const id of lessons) {
      const l = lay(id) as ColumnLayout & { lesson?: Lesson };
      for (const b of l.blocks)
        for (const ln of b.lines) {
          if (b.kind !== 'text') continue;
          const end = Math.max(0, ...ln.frags.map((f) => f.x + f.w));
          const single = ln.frags.length === 1 && b.units!.filter((u) => b.lines[u.line] === ln).length <= 1;
          if (!single) expect(end, `${id} ${b.id}`).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX + 0.01);
        }
    }
  });
});

describe('FIX6 #12 line breaks around arrows and relations', () => {
  const lines = (s: string, w: number): string[] => {
    const chars = Array.from(s);
    const prefix = [0];
    for (const c of chars) prefix.push(prefix[prefix.length - 1]! + (c === ' ' ? 5 : 20));
    return breakLines(chars, prefix, w).map((l) => chars.slice(l.from, l.inkTo).join(''));
  };
  it('never starts a line with an arrow', () => {
    for (let w = 60; w <= 400; w += 7)
      for (const ln of lines('标价态 → 列变化 → 求总数 → 配系数 → 查守恒', w)) {
        expect(ln.startsWith('→')).toBe(false);
        expect(['标价', '列变', '求总', '配系', '查守'].some((cut) => ln.endsWith(cut))).toBe(false); // never inside a step
      }
  });
  it('never ends a line with a relation written in text', () => {
    for (let w = 40; w <= 200; w += 5) for (const ln of lines('所以 BD ⊥ 平面 PAC', w).slice(0, -1)) expect(/[⊥=]$/.test(ln.trimEnd())).toBe(false);
  });
  it('keeps a relation with both operands and 「平面」 with its name at a narrow width', () => {
    // before the fix: 「BD⊥平 | 面PAC」 at 2.6 em, 「BD⊥平面 | PAC」 at 3.6 em
    expect(broken('BD⊥平面PAC', 2.6)).toEqual(['BD⊥平面PAC']);
    expect(broken('BD⊥平面PAC', 3.6)).toEqual(['BD⊥平面PAC']);
    expect(broken('AE∥平面BCF', 2.6)).toEqual(['AE∥平面BCF']);
    expect(broken('所以BD⊥平面PAC', 4.6)).toEqual(['所以', 'BD⊥平面PAC']);
    expect(broken('因为A₁B⊥平面ABC', 5.1)).toEqual(['因为', 'A₁B⊥平面ABC']);
    for (const s of ['所以 BD⊥平面 PAC', '所以 BD ⊥ 平面 PAC', '又 AE∥平面BCF，且直线 AB⊂平面 ABC'])
      for (let w = 0.5; w <= 12; w += 0.1)
        for (const ln of broken(s, w)) {
          expect(/^\s*[⊥∥⊂=]|[⊥∥⊂=]\s*$/.test(ln)).toBe(false);
          expect(/平$|^面|平面\s*$|直$|^线|直线\s*$/.test(ln)).toBe(false);
          expect(/^(AC|C|BC|CF|F|BF|B|PA|A)\b/.test(ln)).toBe(false);
        }
  });
  it('keeps a formula that starts with a relation on the line of what comes before it', () => {
    const variants: Run[][] = [
      [{ t: 'text', s: '所以 ' }, { t: 'math', s: 'BD' }, { t: 'text', s: ' ' }, { t: 'math', s: '\\perp' }, { t: 'text', s: ' 平面 ' }, { t: 'math', s: 'PAC' }],
      [{ t: 'text', s: '所以 ' }, { t: 'math', s: 'BD' }, { t: 'text', s: '⊥平面' }, { t: 'math', s: 'PAC' }],
    ];
    for (const runs of variants)
      for (let w = 60; w <= 400; w += 10) {
        const lines = layoutColumn([text(runs)], estimateMeasurer, { w }).blocks[0]!.lines.map((l) => l.frags);
        lines.forEach((fr, i) => {
          if (i > 0) expect(fr[0]!.s.trim()).not.toMatch(/^(\\perp|⊥|平面|PAC)/);
          expect(fr[fr.length - 1]!.s.trim()).not.toMatch(/(BD|⊥|平面|平)$/);
        });
      }
  });
});
