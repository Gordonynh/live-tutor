// Column layout: a pure function of (items, measurer). The board is one 560-px logical column;
// blocks stack top to bottom in the order their ops first appear (MVP-ARCH decision 10).
import type { Run, TextRole, Utt } from '@lt/contracts';
import { typesetMath } from './typeset';

export const COLUMN_W = 560;

export interface MathBox {
  w: number;
  /** above the baseline */
  h: number;
  /** below the baseline */
  d: number;
}

export interface Measurer {
  /** Advance width of `s` in px at `size`. */
  text(s: string, size: number): number;
  math(tex: string, size: number, display: boolean): MathBox;
}

export type BoardItem =
  | { id: string; kind: 'fig'; fig: string; /** block height; default `figH` */ h?: number }
  | { id: string; kind: 'table'; fig: string; table: string; /** block height; default `tableH` */ h?: number }
  | { id: string; kind: 'text'; role: TextRole; runs: Run[] }
  | { id: string; kind: 'math'; tex: string };

export interface Frag {
  kind: 'text' | 'math';
  /** the characters, or the TeX source */
  s: string;
  x: number;
  w: number;
  /** reveal window inside the block's progress, 0..1 */
  u0: number;
  u1: number;
}

export interface Line {
  /** baseline, relative to the block top */
  y: number;
  frags: Frag[];
}

export interface Block {
  id: string;
  kind: 'fig' | 'table' | 'text' | 'math';
  y: number;
  h: number;
  /** font size in px */
  size: number;
  role?: TextRole;
  fig?: string;
  /** kind=table: name of the table inside `fig` */
  table?: string;
  lines: Line[];
  /** kind=math: shrink factor when the formula is wider than the column */
  scale: number;
  /** right end of the widest line */
  right: number;
}

export interface ColumnLayout {
  w: number;
  h: number;
  blocks: Block[];
}

export interface LayoutOptions {
  w: number;
  padX: number;
  padTop: number;
  gap: number;
  figH: number;
  tableH: number;
}

export const DEFAULT_LAYOUT: LayoutOptions = { w: COLUMN_W, padX: 26, padTop: 14, gap: 12, figH: 316, tableH: 144 };
export const ROLE_SIZE: Record<TextRole, number> = { headline: 28, derive: 23, remark: 19, conclusion: 24 };
export const MATH_SIZE = 22;

const isCjk = (c: string): boolean => /[⺀-鿿豈-﫿＀-￯　-〿]/.test(c);
const NO_LINE_START = '，。、；：！？）》」』”’,.;:!?)]}';

/** Deterministic width estimate (no DOM): CJK is 1 em, everything else 0.52 em. Used by tests and as a fallback. */
export const estimateMeasurer: Measurer = {
  text: (s, size) => {
    let w = 0;
    for (const c of s) w += isCjk(c) ? size : c === ' ' ? size * 0.3 : size * 0.52;
    return w;
  },
  math: (tex, size, display) => {
    const m = typesetMath(tex, display);
    return { w: m.w * size, h: m.h * size, d: m.d * size };
  },
};

/** Id of the board block of a figure's table (`fig.grid`). */
export const tableItemId = (fig: string, table: string): string => `tab:${fig}.${table}`;

/**
 * Board items in the order their ops first appear. A figure is placed by the first op that
 * references it; a table (`fig.grid`) is a block of its own, placed by the first op that names it,
 * and does not place its figure.
 */
export function collectItems(utts: Iterable<Utt>): BoardItem[] {
  const items: BoardItem[] = [];
  const seen = new Set<string>();
  for (const utt of utts) {
    for (const op of utt.ops) {
      if (op.k === 'text') items.push({ id: op.id, kind: 'text', role: op.role, runs: op.runs });
      else if (op.k === 'math') items.push({ id: op.id, kind: 'math', tex: op.tex });
      else if (op.k === 'fig.grid') {
        const id = tableItemId(op.fig, op.table);
        if (!seen.has(id)) items.push({ id, kind: 'table', fig: op.fig, table: op.table });
        seen.add(id);
      } else if ('fig' in op && !seen.has(`fig:${op.fig}`)) {
        seen.add(`fig:${op.fig}`);
        items.push({ id: `fig:${op.fig}`, kind: 'fig', fig: op.fig });
      }
    }
  }
  return items;
}

interface Token {
  kind: 'text' | 'math';
  s: string;
  w: number;
  h: number;
  d: number;
  space: boolean;
}

function tokenize(runs: Run[], size: number, m: Measurer): Token[] {
  const out: Token[] = [];
  for (const run of runs) {
    if (run.t === 'math') {
      const b = m.math(run.s, size, false);
      out.push({ kind: 'math', s: run.s, w: b.w, h: b.h, d: b.d, space: false });
      continue;
    }
    // Latin words and numbers stay together; every other character may start a new line.
    for (const s of run.s.match(/[A-Za-z0-9]+|\s+|[^]/g) ?? []) {
      const space = /^\s+$/.test(s);
      out.push({ kind: 'text', s: space ? ' ' : s, w: m.text(space ? ' ' : s, size), h: size * 0.88, d: size * 0.24, space });
    }
  }
  return out;
}

function layoutText(item: Extract<BoardItem, { kind: 'text' }>, m: Measurer, o: LayoutOptions): Omit<Block, 'y'> {
  const size = ROLE_SIZE[item.role];
  const inner = o.w - 2 * o.padX;
  const pad = item.role === 'conclusion' ? 9 : 2;
  const rows: Token[][] = [[]];
  let x = 0;
  for (const tok of tokenize(item.runs, size, m)) {
    const row = rows[rows.length - 1]!;
    const hang = tok.kind === 'text' && NO_LINE_START.includes(tok.s);
    if (row.length && x + tok.w > inner && !hang && !tok.space) {
      while (row.length && row[row.length - 1]!.space) row.pop();
      rows.push([tok]);
      x = tok.w;
    } else if (!(tok.space && row.length === 0)) {
      row.push(tok);
      x += tok.w;
    }
  }

  const lines: Line[] = [];
  const weights: number[] = [];
  let y = pad;
  let right = 0;
  for (const row of rows) {
    const asc = Math.max(size * 0.88, ...row.map((t) => t.h));
    const desc = Math.max(size * 0.24, ...row.map((t) => t.d));
    const frags: Frag[] = [];
    let cx = o.padX;
    for (const tok of row) {
      const last = frags[frags.length - 1];
      if (tok.kind === 'text' && last?.kind === 'text') last.s += tok.s;
      else frags.push({ kind: tok.kind, s: tok.s, x: cx, w: 0, u0: 0, u1: 0 });
      cx += tok.w;
    }
    // Measure merged text once so kerning matches what the browser draws.
    let fx = o.padX;
    for (const f of frags) {
      f.x = fx;
      f.w = f.kind === 'text' ? m.text(f.s, size) : row.find((t) => t.kind === 'math' && t.s === f.s)!.w;
      fx += f.w;
      weights.push(f.kind === 'text' ? [...f.s].length : Math.max(2, Math.round(f.w / (size * 0.55))));
    }
    right = Math.max(right, fx);
    lines.push({ y: y + asc, frags });
    y += asc + desc + size * 0.34;
  }
  const total = weights.reduce((a, b) => a + b, 0) || 1;
  let acc = 0;
  let i = 0;
  for (const line of lines)
    for (const f of line.frags) {
      f.u0 = acc / total;
      acc += weights[i++]!;
      f.u1 = acc / total;
    }
  return { id: item.id, kind: 'text', role: item.role, size, h: y - size * 0.34 + pad + 4, lines, scale: 1, right };
}

function layoutMath(item: Extract<BoardItem, { kind: 'math' }>, m: Measurer, o: LayoutOptions): Omit<Block, 'y'> {
  const inner = o.w - 2 * o.padX;
  const box = m.math(item.tex, MATH_SIZE, true);
  const scale = box.w > inner ? inner / box.w : 1;
  const w = box.w * scale;
  const x = Math.max(o.padX, (o.w - w) / 2);
  const frag: Frag = { kind: 'math', s: item.tex, x, w, u0: 0, u1: 1 };
  return { id: item.id, kind: 'math', size: MATH_SIZE * scale, h: (box.h + box.d) * scale + 12, lines: [{ y: 6 + box.h * scale, frags: [frag] }], scale, right: x + w };
}

export function layoutColumn(items: BoardItem[], measurer: Measurer, opts: Partial<LayoutOptions> = {}): ColumnLayout {
  const o = { ...DEFAULT_LAYOUT, ...opts };
  const blocks: Block[] = [];
  let y = o.padTop;
  for (const item of items) {
    const b: Omit<Block, 'y'> =
      item.kind === 'fig'
        ? { id: item.id, kind: 'fig', fig: item.fig, size: 0, h: item.h ?? o.figH, lines: [], scale: 1, right: o.w }
        : item.kind === 'table'
          ? { id: item.id, kind: 'table', fig: item.fig, table: item.table, size: 0, h: item.h ?? o.tableH, lines: [], scale: 1, right: o.w }
          : item.kind === 'text'
          ? layoutText(item, measurer, o)
          : layoutMath(item, measurer, o);
    blocks.push({ ...b, y });
    y += b.h + o.gap;
  }
  return { w: o.w, h: blocks.length ? y - o.gap + o.padTop : 0, blocks };
}

/** Progress of one fragment given the block's progress. */
export function fragProgress(f: Frag, p: number): number {
  if (p >= f.u1) return 1;
  if (p <= f.u0) return 0;
  return (p - f.u0) / (f.u1 - f.u0);
}
