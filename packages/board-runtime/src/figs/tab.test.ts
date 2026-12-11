// `tab` renderer (v0.5): two-phase column widths, wrapping, pair style, staged reveal.
import { describe, expect, it } from 'vitest';
import type { Run } from '@lt/contracts';
import { estimateMeasurer } from '../layout';
import { typesetMath } from '../typeset';
import { PAIR_COL, PAIR_GAP, TAB_CELL, TAB_MIN_ROW, TAB_PAD, TAB_W, cellWindows, tabColumnWidths, tabGeom, tabHeight, tabSvg } from './tab';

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
  it('draws nothing at 0, the frame first, then the cells in reading order', () => {
    expect(tabSvg(SERIES, 0)).toBe('');
    const early = tabSvg(SERIES, 0.2);
    expect(early).toContain('pathLength="1"');
    expect(early).not.toContain('data-cell');
    const win = cellWindows(tabGeom(SERIES), 0.25);
    expect(win.get('0,0')![0]).toBe(0.25);
    expect(win.get('1,3')![1]).toBeCloseTo(1);
    expect(win.get('0,1')![0]).toBeCloseTo(win.get('0,0')![1]);
    const mid = tabSvg(SERIES, (win.get('0,2')![0] + win.get('0,2')![1]) / 2);
    expect(mid).toMatch(/data-cell="0,1" opacity="1"/);
    expect(mid).toMatch(/data-cell="0,2" opacity="0\.5"/);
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
