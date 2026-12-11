// `tab` renderer (v0.5): two-phase column widths, wrapping, pair style, staged reveal.
import { describe, expect, it } from 'vitest';
import type { Run } from '@lt/contracts';
import { estimateMeasurer } from '../layout';
import { typesetMath } from '../typeset';
import { PAIR_COL, PAIR_GAP, TAB_CELL, TAB_MIN_ROW, TAB_PAD, TAB_W, cellWindows, pollCardGeom, pollCardHeight, pollCardSvg, tabColumnWidths, tabGeom, tabHeight, tabSvg } from './tab';

const t = (s: string): Run[] => [{ t: 'text', s }];
const mth = (s: string): Run[] => [{ t: 'math', s }];
// `@1 tab #t := n | 1 | 2 | 3 / a_n | {=W.a1} | {=W.a2} | {=W.a3}` after compiling
const SERIES = { id: 'b2.u1.3', style: 'table' as const, rows: [[mth('n'), mth('1'), mth('2'), mth('3')], [mth('a_n'), mth('2'), mth('5'), mth('8')]] };
const r = (n: number): number => Math.round(n * 100) / 100;

describe('tab column widths (two phases)', () => {
  it('gives every column its longest unbreakable piece + 16, the rest by amount of text, 520 in all', () => {
    const rows = [[t('性质'), t('等差数列')], [t('定义'), t('从第二项起，每一项与它的前一项的差都等于同一个常数')]];
    const w = tabColumnWidths(rows);
    expect(r(w[0]! + w[1]!)).toBe(TAB_W);
    expect(w[1]!).toBeGreaterThan(w[0]! * 3);
    const one = estimateMeasurer.text('性', TAB_CELL);
    expect(w[0]!).toBeGreaterThanOrEqual(one + 2 * TAB_PAD);
    // a long Latin word or a formula is never broken: its column is at least that wide
    const wide = tabColumnWidths([[t('x'), mth('\\dfrac{\\sqrt{6}}{3}+\\dfrac{1}{2}')], [t('supercalifragilistic'), t('y')]]);
    expect(wide[0]!).toBeGreaterThanOrEqual(estimateMeasurer.text('supercalifragilistic', TAB_CELL) + 2 * TAB_PAD - 0.01);
    expect(wide[1]!).toBeGreaterThanOrEqual(typesetMath('\\dfrac{\\sqrt{6}}{3}+\\dfrac{1}{2}').w * TAB_CELL + 2 * TAB_PAD - 0.01);
  });

  it('shares equally when there is no text and scales the minimums down when they alone are too wide', () => {
    expect(tabColumnWidths([[[], []]])).toEqual([260, 260]);
    const crowded = tabColumnWidths([Array.from({ length: 12 }, () => t('abcdefgh'))]);
    expect(r(crowded.reduce((a, b) => a + b, 0))).toBe(TAB_W);
    expect(new Set(crowded.map(r)).size).toBe(1);
  });
});

describe('tab geometry', () => {
  it('centres a 520-wide table in the column; rows at least 34 high', () => {
    const g = tabGeom(SERIES);
    expect(g.cols[0]!.x).toBe(20);
    expect(r(g.cols[3]!.x + g.cols[3]!.w)).toBe(540);
    for (let i = 1; i < g.ys.length; i++) expect(g.ys[i]! - g.ys[i - 1]!).toBeGreaterThanOrEqual(TAB_MIN_ROW);
    expect(tabHeight(SERIES)).toBe(g.h);
  });

  it('wraps a long cell inside its column and grows the row', () => {
    const rows = [[t('定义'), t('从第二项起，每一项与它的前一项的差都等于同一个常数，这个常数叫做公差，通常用字母 d 表示')]];
    const g = tabGeom({ rows, style: 'table' });
    const cell = g.cells[0]![1]!;
    expect(cell.lines.length).toBeGreaterThan(1);
    for (const ln of cell.lines) expect(ln.w).toBeLessThanOrEqual(g.cols[1]!.w - 2 * TAB_PAD + 0.01);
    expect(g.ys[1]! - g.ys[0]!).toBeGreaterThan(TAB_MIN_ROW);
  });

  it('pair: two 236 columns with the divider in the 48 px gap; headings a little larger', () => {
    const g = tabGeom({ style: 'pair', rows: [[t('甲'), t('乙')], [t('公差为正'), t('公差为负')]] });
    expect(g.cols.map((c) => [c.x, c.w])).toEqual([[20, PAIR_COL], [20 + PAIR_COL + PAIR_GAP, PAIR_COL]]);
    expect(g.divider).toBe(20 + PAIR_COL + PAIR_GAP / 2);
    expect(g.cells[0]![0]!.size).toBe(TAB_CELL + 2);
    expect(g.cells[1]![0]!.size).toBe(TAB_CELL);
  });
});

describe('tab reveal (frame → head → cells)', () => {
  it('draws nothing at 0, the frame first (one rule after another), then the cells in reading order', () => {
    expect(tabSvg(SERIES, 0)).toBe('');
    const early = tabSvg(SERIES, 0.2);
    expect(early).toContain('data-rule');
    expect(early).toContain('data-tip'); // the pen is on the rule being drawn
    expect(early).not.toContain('data-cell');
    // rules come one after another: early on, the first rule is drawn and the last is not
    const first = tabSvg(SERIES, 0.03);
    expect(first.match(/data-rule/g)!.length).toBeLessThan(early.match(/data-rule/g)!.length);
    const win = cellWindows(tabGeom(SERIES), 0.25);
    expect(win.get('0,0')![0]).toBe(0.25);
    expect(win.get('1,3')![1]).toBeCloseTo(1);
    expect(win.get('0,1')![0]).toBeCloseTo(win.get('0,0')![1]);
    const mid = tabSvg(SERIES, (win.get('0,2')![0] + win.get('0,2')![1]) / 2);
    // a written cell shows whole; the one being written is cut at its front, where the pen is
    expect(mid).toMatch(/<g data-cell="0,1">/);
    expect(mid).toMatch(/<g data-cell="0,2" clip-path="url\(#lt-b2_u1_3-c0-2\)">/);
    expect(mid).toMatch(/data-cell="0,2"[^]*data-tip=/);
    expect(mid).not.toContain('data-cell="1,0"');
    const done = tabSvg(SERIES, 1);
    expect(done.match(/data-cell=/g)).toHaveLength(8);
    expect(done).toContain('data-head');
    expect(tabSvg(SERIES, 1)).toBe(done);
  });

  it('writes the head row heavier (table) and the headings left-aligned (pair)', () => {
    const s = tabSvg({ id: 'x', style: 'table', rows: [[t('性质'), t('结论')], [t('甲'), t('乙')]] }, 1);
    expect(s).toMatch(/data-cell="0,0"[^>]*><text [^>]*font-weight="600"/);
    expect(s).not.toMatch(/data-cell="1,0"[^>]*><text [^>]*font-weight/);
    const p = tabSvg({ id: 'y', style: 'pair', rows: [[t('甲'), t('乙')]] }, 1);
    expect(p).toMatch(/data-cell="0,0"[^>]*><text x="28"/);
    expect(p).not.toContain('data-head');
  });

  it('matches the snapshot', () => {
    expect(tabSvg(SERIES, 1)).toMatchSnapshot();
  });
});

describe('choice card (v0.6 OpPoll): question first, then the options one by one', () => {
  const CARD = {
    id: 'poll.k2.ask.u1.1',
    stem: t('不等式的解集是？'),
    opts: [
      { letter: 'A', tex: '(1,3)', spoken: '一到三的开区间' },
      { letter: 'B', tex: '(-1,4)', spoken: '负一到四的开区间' },
      { letter: 'C', tex: '(-\\infty,1)', spoken: '负无穷到一' },
    ],
  };

  it('lays the options under the question, each box at least 40 high', () => {
    const g = pollCardGeom(CARD);
    expect(g.opts.map((o) => o.letter)).toEqual(['A', 'B', 'C']);
    for (const o of g.opts) expect(o.h).toBeGreaterThanOrEqual(40);
    expect(g.opts[0]!.y).toBeGreaterThan(g.stem.h);
    expect(g.opts[1]!.y).toBeGreaterThan(g.opts[0]!.y + g.opts[0]!.h);
    expect(pollCardHeight(CARD)).toBe(g.h);
  });

  it('writes the question in the first half and the options after it, in order', () => {
    expect(pollCardSvg(CARD, 0)).toBe('');
    const q = pollCardSvg(CARD, 0.25);
    expect(q).toContain('data-stem');
    expect(q).toContain('clip-path'); // the question is being written
    expect(q).not.toContain('data-opt');
    const a = pollCardSvg(CARD, 0.6);
    expect(a).toContain('data-opt="A"');
    expect(a).not.toContain('data-opt="B"');
    const all = pollCardSvg(CARD, 1);
    expect(all.match(/data-opt=/g)).toHaveLength(3);
    expect(all).not.toContain('data-tip');
    expect(pollCardSvg(CARD, 1)).toBe(all);
    // no right / wrong anywhere on the card: that is session state
    expect(all).not.toMatch(/right|correct/);
  });
});
