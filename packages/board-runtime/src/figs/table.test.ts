// table renderer (`fig.grid`): ruling, cell placement, mixed text / math cells.
import { describe, expect, it } from 'vitest';
import type { FigTable } from '@lt/contracts';
import { goldenPlot } from '../golden';
import { TABLE_ROW_H, tableHeight, tableSvg } from './table';

const table = goldenPlot().tables.trend!;
const all = (t: FigTable, p = 1): Map<string, number> => new Map(t.rows.flatMap((r, i) => r.cells.map((_, j) => [`${i},${j}`, p] as [string, number])));

describe('table renderer', () => {
  it('rules the table as soon as one cell is there, one hand-drawn rule after another', () => {
    const one = tableSvg(table, new Map([['1,3', 0.5]]), 560);
    expect(one).toContain('data-rule');
    expect(one).toContain('data-tip'); // still ruling: the pen is on a rule
    expect(one.match(/data-cell=/g)).toHaveLength(1);
    expect(one).toContain('<g data-cell="1,3" opacity="0.5">');
    expect(tableSvg(table, new Map([['1,3', 0]]), 560)).toBe('');
    // all ruled: 4 horizontal and 7 vertical rules, each one stroke (its width bands join end to start)
    const full = tableSvg(table, new Map([['1,3', 1]]), 560);
    expect(full).not.toContain('data-tip');
    const paths = [...full.matchAll(/<path d="M([\d.-]+) ([\d.-]+)[^"]*?L([\d.-]+) ([\d.-]+)"[^>]*data-rule/g)];
    let rules = 0;
    let end = '';
    for (const m of paths) {
      if (`${m[1]} ${m[2]}` !== end) rules++;
      end = `${m[3]} ${m[4]}`;
    }
    expect(rules).toBe(4 + 7);
  });

  it('centres every cell inside its column and row', () => {
    const s = tableSvg(table, all(table), 560);
    const h = tableHeight(table);
    expect(h).toBe(3 * TABLE_ROW_H + 12);
    const cells = [...s.matchAll(/<g data-cell="(\d),(\d)" opacity="1">(.*?)<\/g>(?=<g data-cell|$)/g)];
    expect(cells).toHaveLength(18);
    const lefts: number[][] = [[], [], []];
    for (const [, r, c, body] of cells) {
      const first = /<(?:svg|text) x="([\d.]+)" y="([\d.]+)"/.exec(body!)!;
      lefts[Number(r)]![Number(c)] = Number(first[1]);
      expect(Number(first[2])).toBeGreaterThan(6 + Number(r) * TABLE_ROW_H);
      expect(Number(first[2])).toBeLessThan(6 + (Number(r) + 1) * TABLE_ROW_H);
    }
    for (const row of lefts) {
      expect(row[0]).toBeGreaterThan(16);
      for (let c = 1; c < row.length; c++) expect(row[c]!).toBeGreaterThan(row[c - 1]!); // columns do not overlap
      expect(row[5]).toBeLessThan(560 - 16);
    }
    // text and math runs side by side in one cell
    const max = cells.find(([, r, c]) => r === '2' && c === '2')![3]!;
    expect(max).toMatch(/<text [^>]*>极大值 <\/text><svg /);
  });

  it('shrinks a cell that is too wide and grows a row that is too tall', () => {
    const wide: FigTable = { rows: [{ key: 'x', cells: [[{ t: 'math', s: 'x' }], [{ t: 'text', s: '这一格的内容比一列要宽得多得多' }]] }, { key: 'y', cells: [[{ t: 'math', s: 'y' }], [{ t: 'math', s: '\\dfrac{\\sqrt{6}}{3}' }]] }] };
    const s = tableSvg(wide, all(wide), 300);
    const size = Number(/data-cell="0,1"[^>]*><text [^>]*font-size="([\d.]+)"/.exec(s)![1]);
    expect(size).toBeLessThan(16);
    expect(15 * size).toBeLessThanOrEqual(300 - 32 - 54 + 0.5);
    expect(tableHeight(wide)).toBeGreaterThan(2 * TABLE_ROW_H + 12);
  });
});
