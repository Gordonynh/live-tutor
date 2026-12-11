// `tab` (v0.5, docs/V05-ARCH.md §2.3, §4.2; OPS §11, §12.1; RENDER §20): a table the script writes,
// a board block of its own (a kernel-made table is `fig.grid`, see table.ts). Row 0 is the head row.
//
//   table   a ruled grid, 520 wide; the head row is shaded and written heavier. Column widths in two
//           phases: every column first gets its longest unbreakable piece (a Latin word, a number,
//           a formula, one CJK character) + 16; what is left of the 520 is shared by amount of text.
//           A cell wider than its column wraps; a piece wider than the column shrinks the cell.
//   pair    two columns side by side (甲 | 乙) with a divider, 236 + 48 + 236; row 0 are the headings.
//
// Reveal (RENDER §20): the frame first, then the head row, then the cells in reading order, each
// for a share of the time by its amount of text. Pure: same (op, progress, width) → same string.
import type { Run, TabStyle } from '@lt/contracts';
import { estimateMeasurer } from '../layout';
import { mathMarkup, typesetMath } from '../typeset';
import { clamp, clamp01, easeOut, esc, f2 } from '../util';
import { BOARD_FONT } from '../font';
import { INK, roughLine, strokeReveal } from './draw';

export const TAB_W = 520;
export const TAB_CELL = 18;
/** a cell's padding on each side: a column is at least its longest piece + 2 × this */
export const TAB_PAD = 8;
export const TAB_MIN_ROW = 34;
/** pair: column width and the gap with the divider in its middle (OPS §12.1) */
export const PAIR_COL = 236;
export const PAIR_GAP = 48;
const TOP = 4;
const RULE = '#5c677d';
const HEAD_FILL = '#e9ecf2';
const LINE_GAP = 4;

export interface TabLike {
  id: string;
  rows: Run[][][];
  style: TabStyle;
}

/** One unbreakable piece of a cell. */
interface Piece {
  t: 'text' | 'math';
  s: string;
  w: number;
  space: boolean;
}

function pieces(runs: readonly Run[], size: number): Piece[] {
  const out: Piece[] = [];
  for (const r of runs) {
    if (r.t === 'math') {
      out.push({ t: 'math', s: r.s, w: typesetMath(r.s).w * size, space: false });
      continue;
    }
    for (const s of r.s.match(/[A-Za-z0-9.]+|\s+|[^]/g) ?? []) {
      const space = /^\s+$/.test(s);
      const t = space ? ' ' : s;
      out.push({ t: 'text', s: t, w: estimateMeasurer.text(t, size), space });
    }
  }
  return out;
}

/** Width of the longest unbreakable piece of a cell, and of the whole cell on one line. */
function cellNeeds(runs: readonly Run[], size: number): { unit: number; total: number } {
  const ps = pieces(runs, size);
  return { unit: Math.max(0, ...ps.filter((p) => !p.space).map((p) => p.w)), total: ps.reduce((a, p) => a + p.w, 0) };
}

/**
 * Column widths of a `table` (two phases, OPS §11.4): minimum = the longest unbreakable piece of the
 * column + 2 × padding; the rest of `w` by each column's amount of text (the width of all its cells
 * on one line). When the minimums alone are wider than `w`, they are scaled down to fit.
 */
export function tabColumnWidths(rows: readonly (readonly Run[][])[], w = TAB_W, size = TAB_CELL): number[] {
  const cols = Math.max(1, ...rows.map((r) => r.length));
  const min = new Array<number>(cols).fill(2 * TAB_PAD);
  const amount = new Array<number>(cols).fill(0);
  for (const row of rows)
    row.forEach((cell, c) => {
      const n = cellNeeds(cell, size);
      min[c] = Math.max(min[c]!, n.unit + 2 * TAB_PAD);
      amount[c]! += n.total;
    });
  const sumMin = min.reduce((a, b) => a + b, 0);
  if (sumMin >= w) return min.map((m) => (m * w) / sumMin);
  const rest = w - sumMin;
  const sumAmount = amount.reduce((a, b) => a + b, 0);
  return min.map((m, c) => m + (sumAmount > 0 ? (rest * amount[c]!) / sumAmount : rest / cols));
}

/** A laid-out line of a cell: runs to draw at `x` (cell-relative), baseline `y` (cell-relative). */
interface CellLine {
  runs: Run[];
  w: number;
  y: number;
}

export interface CellGeom {
  size: number;
  lines: CellLine[];
  /** ink width (widest line) and height of the cell's text */
  w: number;
  h: number;
  /** reveal weight: characters, a formula counts 2 */
  weight: number;
}

/** Lines of a cell inside `inner` px (greedy, pieces unbroken); shrinks the size when a piece is wider than `inner`. */
function layoutCell(runs: readonly Run[], inner: number, base: number): CellGeom {
  const widest = cellNeeds(runs, base).unit;
  const size = widest > inner && widest > 0 ? Math.max(10, (base * inner) / widest) : base;
  const rows: Piece[][] = [[]];
  let x = 0;
  for (const p of pieces(runs, size)) {
    const row = rows[rows.length - 1]!;
    if (row.length && x + p.w > inner + 0.01 && !p.space && !(p.t === 'text' && '，。、；：！？）,.;:!?)'.includes(p.s))) {
      while (row.length && row[row.length - 1]!.space) row.pop();
      rows.push([p]);
      x = p.w;
    } else if (!(p.space && !row.length)) {
      row.push(p);
      x += p.w;
    }
  }
  const lines: CellLine[] = [];
  let y = 0;
  let w = 0;
  for (const row of rows) {
    if (!row.length) continue;
    const runsOut: Run[] = [];
    let asc = size * 0.88;
    let desc = size * 0.24;
    for (const p of row) {
      if (p.t === 'math') {
        const m = typesetMath(p.s);
        asc = Math.max(asc, m.h * size);
        desc = Math.max(desc, m.d * size);
        runsOut.push({ t: 'math', s: p.s });
      } else {
        const last = runsOut[runsOut.length - 1];
        if (last?.t === 'text') last.s += p.s;
        else runsOut.push({ t: 'text', s: p.s });
      }
    }
    const lw = row.reduce((a, p) => a + p.w, 0);
    if (lines.length) y += LINE_GAP;
    lines.push({ runs: runsOut, w: lw, y: y + asc });
    y += asc + desc;
    w = Math.max(w, lw);
  }
  const weight = runs.reduce((a, r) => a + (r.t === 'math' ? 2 : [...r.s.replace(/\s+/g, '')].length), 0);
  return { size, lines, w, h: y, weight: Math.max(1, weight) };
}

export interface TabGeom {
  style: TabStyle;
  /** left edge and width of every column (block coordinates) */
  cols: { x: number; w: number }[];
  /** top edge of every row, plus the bottom edge of the last */
  ys: number[];
  cells: CellGeom[][];
  /** pair: x of the divider */
  divider?: number;
  h: number;
}

/** Geometry of a tab in a block `w` wide (the table is centred, 520 wide). */
export function tabGeom(tab: Pick<TabLike, 'rows' | 'style'>, w = 560): TabGeom {
  const x0 = (w - TAB_W) / 2;
  const nCols = Math.max(1, ...tab.rows.map((r) => r.length));
  let cols: { x: number; w: number }[];
  let divider: number | undefined;
  if (tab.style === 'pair') {
    cols = [{ x: x0, w: PAIR_COL }, { x: x0 + PAIR_COL + PAIR_GAP, w: PAIR_COL }];
    divider = x0 + PAIR_COL + PAIR_GAP / 2;
  } else {
    let x = x0;
    cols = tabColumnWidths(tab.rows).map((cw) => {
      const c = { x, w: cw };
      x += cw;
      return c;
    });
  }
  const cells = tab.rows.map((row, r) =>
    Array.from({ length: tab.style === 'pair' ? 2 : nCols }, (_, c) => layoutCell(row[c] ?? [], cols[c]!.w - 2 * TAB_PAD, tab.style === 'pair' && r === 0 ? TAB_CELL + 2 : TAB_CELL)),
  );
  const ys = [TOP];
  for (const row of cells) ys.push(ys[ys.length - 1]! + Math.max(TAB_MIN_ROW, ...row.map((c) => c.h + 2 * TAB_PAD)));
  return { style: tab.style, cols, ys, cells, ...(divider !== undefined ? { divider } : {}), h: ys[ys.length - 1]! + TOP };
}

/** Block height of a tab (without the room of a vet mark). */
export const tabHeight = (tab: Pick<TabLike, 'rows' | 'style'>): number => tabGeom(tab).h;

/** Reveal windows of the cells in reading order inside [from, 1], by weight; keyed `"r,c"`. */
export function cellWindows(g: TabGeom, from: number): Map<string, [number, number]> {
  const keys: [string, number][] = [];
  g.cells.forEach((row, r) => row.forEach((cell, c) => keys.push([`${r},${c}`, cell.weight])));
  const total = keys.reduce((a, [, k]) => a + k, 0) || 1;
  const out = new Map<string, [number, number]>();
  let acc = 0;
  for (const [key, k] of keys) {
    out.set(key, [from + ((1 - from) * acc) / total, from + ((1 - from) * (acc + k)) / total]);
    acc += k;
  }
  return out;
}

function cellMarkup(cell: CellGeom, left: number, top: number, colW: number, rowH: number, align: 'centre' | 'left', head: boolean): string {
  const y0 = top + (rowH - cell.h) / 2;
  let out = '';
  for (const ln of cell.lines) {
    let x = align === 'centre' ? left + (colW - ln.w) / 2 : left + TAB_PAD;
    for (const r of ln.runs) {
      if (r.t === 'math') {
        const m = typesetMath(r.s);
        out += mathMarkup(m, x, y0 + ln.y, cell.size, INK);
        x += m.w * cell.size;
      } else {
        out += `<text x="${f2(x)}" y="${f2(y0 + ln.y)}" font-size="${f2(cell.size)}" fill="${INK}"${head ? ' font-weight="600"' : ''} style="font-family:${esc(BOARD_FONT)};white-space:pre">${esc(r.s)}</text>`;
        x += estimateMeasurer.text(r.s, cell.size);
      }
    }
  }
  return out;
}

/** Inner SVG markup of a tab at reveal progress `p` in a `w`-wide block. */
export function tabSvg(tab: TabLike, p: number, w = 560): string {
  if (p <= 0) return '';
  const g = tabGeom(tab, w);
  const out: string[] = [];
  const left = g.cols[0]!.x;
  const right = g.cols[g.cols.length - 1]!.x + g.cols[g.cols.length - 1]!.w;
  const [top, bottom] = [g.ys[0]!, g.ys[g.ys.length - 1]!];
  let from: number;
  if (g.style === 'table') {
    // frame [0, 0.3]: horizontals then verticals, each from its start; the head row's tint follows
    const e = easeOut(clamp01(p / 0.3));
    const tint = clamp01((p - 0.15) / 0.15);
    if (tint > 0 && g.ys.length > 2) out.push(`<rect data-head x="${f2(left)}" y="${f2(top)}" width="${f2(right - left)}" height="${f2(g.ys[1]! - top)}" fill="${HEAD_FILL}" fill-opacity="${f2(0.9 * tint)}"/>`);
    g.ys.forEach((y, i) => out.push(strokeReveal(roughLine([[left, y], [right, y]], `${tab.id}-h${i}`, { roughness: 0.45, bowing: 0.25 }), e, RULE, i === 0 || i === g.ys.length - 1 ? 1.5 : i === 1 ? 1.3 : 1)));
    const xs = [...g.cols.map((c) => c.x), right];
    xs.forEach((x, i) => out.push(strokeReveal(roughLine([[x, top], [x, bottom]], `${tab.id}-v${i}`, { roughness: 0.45, bowing: 0.25 }), e, RULE, i === 0 || i === xs.length - 1 ? 1.5 : 1)));
    from = 0.25;
  } else {
    // pair: the divider [0, 0.4]; a short rule under the headings
    const e = easeOut(clamp01(p / 0.4));
    out.push(strokeReveal(roughLine([[g.divider!, top], [g.divider!, bottom]], `${tab.id}-d`, { roughness: 0.5, bowing: 0.3 }), e, RULE, 1.5));
    if (g.ys.length > 2) for (const [i, c] of g.cols.entries()) out.push(strokeReveal(roughLine([[c.x, g.ys[1]! - 3], [c.x + c.w, g.ys[1]! - 3]], `${tab.id}-u${i}`, { roughness: 0.5, bowing: 0.3 }), e, RULE, 1.1));
    from = 0.2;
  }
  const win = cellWindows(g, from);
  g.cells.forEach((row, r) =>
    row.forEach((cell, c) => {
      const [a, b] = win.get(`${r},${c}`)!;
      const q = b > a ? clamp01((p - a) / (b - a)) : p >= b ? 1 : 0;
      if (q <= 0 || !cell.lines.length) return;
      const col = g.cols[c]!;
      const body = cellMarkup(cell, col.x, g.ys[r]!, col.w, g.ys[r + 1]! - g.ys[r]!, g.style === 'pair' ? 'left' : 'centre', r === 0);
      out.push(`<g data-cell="${r},${c}" opacity="${f2(clamp(q, 0, 1))}">${body}</g>`);
    }),
  );
  return out.join('');
}
