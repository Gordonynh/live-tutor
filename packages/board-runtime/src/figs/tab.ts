// `tab` (v0.5, docs/V05-ARCH.md §2.3, §4.2; OPS §11, §12.1; RENDER §20): a table the script writes,
// a board block of its own (a kernel-made table is `fig.grid`, see table.ts). Row 0 is the head row.
//
//   table   a ruled grid, 520 wide; the head row is shaded and written heavier. Column widths in two
//           phases: every column first gets its longest unbreakable piece (a Latin word, a number,
//           a formula, one CJK character) + 16; what is left of the 520 is shared by amount of text.
//           A cell wider than its column wraps; a piece wider than the column shrinks the cell.
//   pair    two columns side by side (甲 | 乙) with a divider, 236 + 48 + 236; row 0 are the headings.
//
// Reveal (RENDER §20): the frame first — its rules one hand-drawn stroke after another, horizontals then
// verticals (v0.6) — then the head row's tint, then the cells in reading order, each for a share of the
// time by its amount of text and written left to right behind a front (v0.6; v0.5 faded them in). The
// stroke or cell being written carries `data-tip` (the board's pen rides on it).
//
// v0.6 choice card (`OpPoll`, OPS §13.1, RENDER §20.3): the question in the first half, then the option
// boxes one by one in the second (each: its frame, then its letter and value). The card only shows; the
// page's PollCard takes the taps. Pure: same (op, progress, width) → same string.
import type { OpPoll, Run, TabStyle } from '@lt/contracts';
import { estimateMeasurer } from '../layout';
import { mathMarkup, typesetMath } from '../typeset';
import { clamp, clamp01, easeOut, esc, f2 } from '../util';
import { BOARD_FONT } from '../font';
import { INK } from './draw';
import { ROUGH, sketchLine, sketchSvg, type Stroke, tipMark } from './sketch';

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

/** The rules of a table frame (horizontals, then verticals) as strokes, with their widths. */
function frameStrokes(tab: TabLike, g: TabGeom): Stroke[] {
  const left = g.cols[0]!.x;
  const right = g.cols[g.cols.length - 1]!.x + g.cols[g.cols.length - 1]!.w;
  const [top, bottom] = [g.ys[0]!, g.ys[g.ys.length - 1]!];
  const out: Stroke[] = [];
  const pen = (width: number) => ({ roughness: ROUGH.grid, bowing: 0.25, width, single: true });
  if (g.style === 'table') {
    g.ys.forEach((y, i) => out.push(...sketchLine([[left, y], [right, y]], `${tab.id}-h${i}`, pen(i === 0 || i === g.ys.length - 1 ? 1.5 : i === 1 ? 1.3 : 1))));
    const xs = [...g.cols.map((c) => c.x), right];
    xs.forEach((x, i) => out.push(...sketchLine([[x, top], [x, bottom]], `${tab.id}-v${i}`, pen(i === 0 || i === xs.length - 1 ? 1.5 : 1))));
  } else {
    out.push(...sketchLine([[g.divider!, top], [g.divider!, bottom]], `${tab.id}-d`, pen(1.5)));
    if (g.ys.length > 2) for (const [i, c] of g.cols.entries()) out.push(...sketchLine([[c.x, g.ys[1]! - 3], [c.x + c.w, g.ys[1]! - 3]], `${tab.id}-u${i}`, pen(1.1)));
  }
  return out;
}

/** An id fit for a clip path, made of `s`. */
const clipId = (s: string): string => `lt-${s.replace(/[^\w-]/g, '_')}`;

/** Content written left to right behind a front: `q` of its width [x0, x1] shows; the front carries the pen tip. */
function written(body: string, q: number, id: string, x0: number, x1: number, top: number, h: number, attrs = ''): string {
  if (q <= 0) return '';
  if (q >= 1) return `<g${attrs}>${body}</g>`;
  const fx = x0 + (x1 - x0) * q;
  return `<clipPath id="${id}"><rect x="${f2(x0 - 4)}" y="${f2(top - 4)}" width="${f2(fx - x0 + 4)}" height="${f2(h + 8)}"/></clipPath><g${attrs} clip-path="url(#${id})">${body}</g>${tipMark(fx, top + h * 0.6)}`;
}

/** Inner SVG markup of a tab at reveal progress `p` in a `w`-wide block. */
export function tabSvg(tab: TabLike, p: number, w = 560): string {
  if (p <= 0) return '';
  const g = tabGeom(tab, w);
  const out: string[] = [];
  const left = g.cols[0]!.x;
  const right = g.cols[g.cols.length - 1]!.x + g.cols[g.cols.length - 1]!.w;
  const top = g.ys[0]!;
  const frame = frameStrokes(tab, g);
  let from: number;
  if (g.style === 'table') {
    // frame [0, 0.3]: one rule after another; the head row's tint follows
    const e = easeOut(clamp01(p / 0.3));
    const tint = clamp01((p - 0.15) / 0.15);
    if (tint > 0 && g.ys.length > 2) out.push(`<rect data-head x="${f2(left)}" y="${f2(top)}" width="${f2(right - left)}" height="${f2(g.ys[1]! - top)}" fill="${HEAD_FILL}" fill-opacity="${f2(0.9 * tint)}"/>`);
    out.push(sketchSvg(frame, e, RULE, { extra: ' data-rule' }));
    from = 0.25;
  } else {
    // pair: the divider [0, 0.4]; a short rule under the headings
    out.push(sketchSvg(frame, easeOut(clamp01(p / 0.4)), RULE, { extra: ' data-rule' }));
    from = 0.2;
  }
  const win = cellWindows(g, from);
  g.cells.forEach((row, r) =>
    row.forEach((cell, c) => {
      const [a, b] = win.get(`${r},${c}`)!;
      const q = b > a ? clamp01((p - a) / (b - a)) : p >= b ? 1 : 0;
      if (q <= 0 || !cell.lines.length) return;
      const col = g.cols[c]!;
      const rowH = g.ys[r + 1]! - g.ys[r]!;
      const align = g.style === 'pair' ? 'left' : 'centre';
      const body = cellMarkup(cell, col.x, g.ys[r]!, col.w, rowH, align, r === 0);
      const x0 = align === 'centre' ? col.x + (col.w - cell.w) / 2 : col.x + TAB_PAD;
      out.push(written(body, clamp(q, 0, 1), clipId(`${tab.id}-c${r}-${c}`), x0, x0 + cell.w, g.ys[r]! + (rowH - cell.h) / 2, cell.h, ` data-cell="${r},${c}"`));
    }),
  );
  return out.join('');
}

// ---------- v0.6 choice card ----------

/** Choice card geometry (RENDER §20.3, in the 520-wide column inside a `w`-wide block). */
export const POLL_CARD = { w: 520, stem: 20, opt: 19, optMinH: 40, optPad: 8, optGap: 8, badgeX: 20, badgeR: 11, textX: 42, stemGap: 10, radius: 10 } as const;

export interface PollCardGeom {
  stem: CellGeom;
  x0: number;
  opts: { letter: string; y: number; h: number; cell: CellGeom }[];
  h: number;
}

/** Layout of a choice card. */
export function pollCardGeom(op: Pick<OpPoll, 'stem' | 'opts'>, w = 560): PollCardGeom {
  const x0 = (w - POLL_CARD.w) / 2;
  const stem = layoutCell(op.stem, POLL_CARD.w - 24, POLL_CARD.stem);
  let y = TOP + stem.h + POLL_CARD.stemGap;
  const opts = op.opts.map((o) => {
    const cell = layoutCell([{ t: 'math', s: o.tex }], POLL_CARD.w - POLL_CARD.textX - 16, POLL_CARD.opt);
    const h = Math.max(POLL_CARD.optMinH, cell.h + 2 * POLL_CARD.optPad);
    const out = { letter: o.letter, y, h, cell };
    y += h + POLL_CARD.optGap;
    return out;
  });
  return { stem, x0, opts, h: y - POLL_CARD.optGap + TOP };
}

/** Block height of a choice card. */
export const pollCardHeight = (op: Pick<OpPoll, 'stem' | 'opts'>): number => pollCardGeom(op).h;

/** Inner SVG markup of a choice card at reveal progress `p`: question [0, 0.5], then the options one by one. */
export function pollCardSvg(op: Pick<OpPoll, 'id' | 'stem' | 'opts'>, p: number, w = 560): string {
  if (p <= 0) return '';
  const g = pollCardGeom(op, w);
  const out: string[] = [];
  const stemBody = cellMarkup(g.stem, g.x0 + 4 - TAB_PAD, TOP, POLL_CARD.w, g.stem.h, 'left', false);
  out.push(written(stemBody, clamp01(p / 0.5), clipId(`${op.id}-stem`), g.x0 + 4, g.x0 + 4 + g.stem.w, TOP, g.stem.h, ' data-stem'));
  const n = Math.max(1, g.opts.length);
  g.opts.forEach((o, i) => {
    const q = clamp01((p - 0.5 - (0.5 * i) / n) / (0.5 / n));
    if (q <= 0) return;
    const [bx, bw] = [g.x0, POLL_CARD.w];
    const r = POLL_CARD.radius;
    const box: Pt2[] = [[bx + r, o.y], [bx + bw - r, o.y], [bx + bw, o.y + r], [bx + bw, o.y + o.h - r], [bx + bw - r, o.y + o.h], [bx + r, o.y + o.h], [bx, o.y + o.h - r], [bx, o.y + r], [bx + r, o.y]];
    let body = sketchSvg(sketchLine(box, `${op.id}-opt${o.letter}`, { roughness: ROUGH.grid, bowing: 0.3, width: 1.5, single: true }), easeOut(clamp01(q / 0.5)), RULE);
    const t = clamp01((q - 0.5) / 0.5);
    if (t > 0) {
      const cy = o.y + o.h / 2;
      body += `<g opacity="${f2(t)}"><circle cx="${f2(bx + POLL_CARD.badgeX)}" cy="${f2(cy)}" r="${POLL_CARD.badgeR}" fill="${HEAD_FILL}"/>` +
        `<text x="${f2(bx + POLL_CARD.badgeX)}" y="${f2(cy + 5)}" text-anchor="middle" font-size="14" fill="${INK}" style="font-family:${esc(BOARD_FONT)}">${esc(o.letter)}</text></g>`;
      const tx = bx + POLL_CARD.textX;
      const ty = o.y + (o.h - o.cell.h) / 2;
      body += written(cellMarkup(o.cell, tx - TAB_PAD, ty, o.cell.w + 2 * TAB_PAD, o.cell.h, 'left', false), t, clipId(`${op.id}-o${o.letter}`), tx, tx + o.cell.w, ty, o.cell.h);
    }
    out.push(`<g data-opt="${esc(o.letter)}">${body}</g>`);
  });
  return out.join('');
}

type Pt2 = [number, number];
