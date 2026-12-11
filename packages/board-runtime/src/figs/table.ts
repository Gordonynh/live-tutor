// Kernel-made tables (`fig.grid`): a board block of its own, cells revealed by op progress
// (docs/V02-ARCH.md §5.4). A cell is a list of text / math runs; the ruling is hand-drawn and
// appears with the first cell.
import type { FigTable, Op } from '@lt/contracts';
import { easeOut, f2 } from '../util';
import { INK, measureRuns, runsMarkup } from './draw';
import { ROUGH, sketchLine, sketchSvg } from './sketch';

export const TABLE_ROW_H = 40;
const PAD_X = 16;
const PAD_Y = 6;
const CELL_SIZE = 16;
const RULE = '#5c677d';

export type GridOp = Extract<Op, { k: 'fig.grid' }>;

interface TableGeom {
  /** left edge of every column, plus the right edge of the last */
  xs: number[];
  /** top edge of every row, plus the bottom edge of the last */
  ys: number[];
}

function rowHeights(table: FigTable): number[] {
  return table.rows.map((row) => Math.max(TABLE_ROW_H, ...row.cells.map((runs) => { const b = measureRuns(runs, CELL_SIZE); return b.h + b.d + 14; })));
}

function geometry(table: FigTable, w: number): TableGeom {
  const cols = Math.max(1, ...table.rows.map((r) => r.cells.length));
  // the header column is as wide as its widest label needs; the rest share what is left
  const head = Math.min(96, Math.max(54, ...table.rows.map((r) => measureRuns(r.cells[0] ?? [], CELL_SIZE).w + 22)));
  const inner = w - 2 * PAD_X;
  const each = cols > 1 ? (inner - head) / (cols - 1) : inner;
  const xs = [PAD_X];
  for (let c = 0; c < cols; c++) xs.push(xs[c]! + (cols > 1 && c === 0 ? head : each));
  const ys = [PAD_Y];
  for (const h of rowHeights(table)) ys.push(ys[ys.length - 1]! + h);
  return { xs, ys };
}

export function tableHeight(table: FigTable): number {
  return rowHeights(table).reduce((a, b) => a + b, 0) + 2 * PAD_Y;
}

/** Reveal progress per cell, keyed `"row,col"`: the largest progress of any op that names the cell. */
export function cellProgress(ops: readonly (readonly [GridOp, number])[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const [op, p] of ops) for (const [r, c] of op.cells) out.set(`${r},${c}`, Math.max(out.get(`${r},${c}`) ?? 0, p));
  return out;
}

/** Inner SVG markup of the table in a `w × tableHeight` box. Pure: same (table, cells, w) → same string. */
export function tableSvg(table: FigTable, cells: Map<string, number>, w: number): string {
  const any = Math.max(0, ...cells.values());
  if (any <= 0) return '';
  const { xs, ys } = geometry(table, w);
  const [x0, x1, y0, y1] = [xs[0]!, xs[xs.length - 1]!, ys[0]!, ys[ys.length - 1]!];
  const out: string[] = [];
  // ruling (v0.6): horizontals, then verticals, one hand-drawn rule after another
  const e = easeOut(any);
  const pen = (width: number) => ({ roughness: ROUGH.grid, bowing: 0.25, width, single: true });
  const rules = [
    ...ys.flatMap((y, i) => sketchLine([[x0, y], [x1, y]], `tab-h${i}`, pen(i === 0 || i === ys.length - 1 ? 1.5 : 1.1))),
    ...xs.flatMap((x, i) => sketchLine([[x, y0], [x, y1]], `tab-v${i}`, pen(i === 0 || i === xs.length - 1 ? 1.5 : i === 1 ? 1.4 : 1.1))),
  ];
  out.push(sketchSvg(rules, e, RULE, { extra: ' data-rule' }));
  table.rows.forEach((row, r) =>
    row.cells.forEach((runs, c) => {
      const p = cells.get(`${r},${c}`) ?? 0;
      if (p <= 0) return;
      const cw = xs[c + 1]! - xs[c]!;
      const box = measureRuns(runs, CELL_SIZE);
      const size = box.w > cw - 8 ? (CELL_SIZE * (cw - 8)) / box.w : CELL_SIZE;
      const k = size / CELL_SIZE;
      const x = (xs[c]! + xs[c + 1]!) / 2 - (box.w * k) / 2;
      // centre the ink box of the line between the rules
      const base = (ys[r]! + ys[r + 1]!) / 2 + ((box.h - box.d) * k) / 2;
      out.push(`<g data-cell="${r},${c}" opacity="${f2(p)}">${runsMarkup(runs, x, base, size, INK)}</g>`);
    }),
  );
  return out.join('');
}
