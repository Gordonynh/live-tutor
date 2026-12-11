// Column layout: a pure function of (items, measurer). The board is one 560-px logical column;
// blocks stack top to bottom in the order their ops first appear (MVP-ARCH decision 10).
import type { BoardVet, MarkStyle, OpLineMark, Quad, Run, TabStyle, TextRole, Utt, VetWhy } from '@lt/contracts';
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

/** v0.5 general tier: the vet mark a block carries (absent on exact-tier lessons). */
export interface VetMark {
  vet?: BoardVet;
  vet_why?: VetWhy;
}

/** v0.5: what a `#tag` block needs for `line.mark` ops pointing at it. */
export interface Tagged {
  /** the `#tag` without # */
  tag?: string;
  /** main-track `line.mark` ops on this block, in timeline order */
  marks?: OpLineMark[];
}

export type BoardItem =
  | ({ id: string; kind: 'fig'; fig: string; /** block height; default `figH` */ h?: number } & VetMark)
  | { id: string; kind: 'table'; fig: string; table: string; /** block height; default `tableH` */ h?: number }
  | ({ id: string; kind: 'text'; role: TextRole; runs: Run[]; /** role term: the explanation under the term */ gloss?: Run[] } & VetMark & Tagged)
  | ({ id: string; kind: 'math'; tex: string } & VetMark & Tagged)
  /** v0.5 `tab`: a table the script writes; `h` from `tabHeight` (default `tableH`) */
  | ({ id: string; kind: 'tab'; rows: Run[][][]; style: TabStyle; tag?: string; h?: number } & VetMark)
  /** v0.5 `pic`: a picture card cropped from a material page; `h` from `picBox` (default `tableH`) */
  | ({ id: string; kind: 'pic'; material: string; page: number; quad: Quad; src: string; h?: number } & VetMark);

export interface Frag {
  kind: 'text' | 'math';
  /** the characters, or the TeX source */
  s: string;
  x: number;
  w: number;
  /** reveal window inside the block's progress, 0..1 */
  u0: number;
  u1: number;
  /**
   * v0.5: code-point range of the block's source text this fragment comes from (the runs' `s`
   * concatenated, a math run contributing its LaTeX; a formula block: its `tex`). -1 for text that is
   * not part of the source (the explanation of a term).
   */
  c0: number;
  c1: number;
  /** source offset of every code point of `s`, only when they are not `c0, c0+1, …` (white space was folded) */
  offs?: number[];
  /** v0.5 inline emphasis of the run the fragment comes from */
  mark?: MarkStyle;
}

export interface Line {
  /** baseline, relative to the block top */
  y: number;
  frags: Frag[];
  /** font size of this line when it differs from the block's (the explanation of a term) */
  size?: number;
  /** 'dim': written in the muted colour (the explanation of a term) */
  tone?: 'dim';
}

/** v0.5: where the comment of a `line.mark` is written (baseline left end, block coordinates). */
export interface GlossSpot {
  /** id of the `line.mark` op */
  op: string;
  x: number;
  y: number;
  size: number;
}

export interface Block {
  id: string;
  kind: 'fig' | 'table' | 'text' | 'math' | 'tab' | 'pic';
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
  /** v0.5 general tier: vet mark of the block */
  vet?: BoardVet;
  vet_why?: VetWhy;
  /** v0.5: `#tag` of a text / formula block and the `line.mark` ops on it, with their comments' spots */
  tag?: string;
  marks?: OpLineMark[];
  glosses?: GlossSpot[];
  /** v0.5 role term: the card's left edge and width (block coordinates) */
  card?: { x: number; w: number };
  /** v0.5: id of the first block of the row this block shares with others (term cards side by side) */
  row?: string;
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
export const ROLE_SIZE: Record<TextRole, number> = { headline: 28, derive: 23, remark: 19, conclusion: 24, term: 18, quote: 19 };
export const MATH_SIZE = 22;
/** v0.5 term card (V05 §2.3, OPS §12.2): explanation size, paddings, corner radius, gap between cards in a row, widest card */
export const TERM = { gloss: 16, padX: 10, padY: 6, radius: 8, gap: 8, maxW: 520, left: 20 } as const;
/** v0.5: room kept at the end of a line for its vet mark (✓ / 未核验), px */
export const VET_MARK_W: Record<BoardVet, number> = { ok: 18, open: 46 };
/** v0.5: size of a `line.mark` comment and the height of the row kept for one under the block */
export const GLOSS_SIZE = 15;
export const GLOSS_ROW = 22;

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
  /** `#tag` -> the text / formula item that defines it (v0.5) */
  const tagged = new Map<string, Extract<BoardItem, { kind: 'text' | 'math' }>>();
  /** figure name -> its item, until one of its ops brings the figure's vet mark */
  const figs = new Map<string, Extract<BoardItem, { kind: 'fig' }>>();
  const vetOf = (op: { vet?: BoardVet | null; vet_why?: VetWhy | null }): VetMark =>
    op.vet ? (op.vet === 'open' && op.vet_why ? { vet: op.vet, vet_why: op.vet_why } : { vet: op.vet }) : {};
  for (const utt of utts) {
    for (const op of utt.ops) {
      if (op.k === 'text') {
        const it: Extract<BoardItem, { kind: 'text' }> = { id: op.id, kind: 'text', role: op.role, runs: op.runs, ...vetOf(op) };
        if (op.gloss?.length) it.gloss = op.gloss;
        if (op.tag) tagged.set((it.tag = op.tag), it);
        items.push(it);
      } else if (op.k === 'math') {
        const it: Extract<BoardItem, { kind: 'math' }> = { id: op.id, kind: 'math', tex: op.tex, ...vetOf(op) };
        if (op.tag) tagged.set((it.tag = op.tag), it);
        items.push(it);
      } else if (op.k === 'tab') {
        items.push({ id: op.id, kind: 'tab', rows: op.rows, style: op.style, ...(op.tag ? { tag: op.tag } : {}), ...vetOf(op) });
      } else if (op.k === 'pic') {
        items.push({ id: op.id, kind: 'pic', material: op.material, page: op.page, quad: op.quad, src: op.src, ...vetOf(op) });
      } else if (op.k === 'line.mark') {
        // a mark on a block that is not (yet) on the board is dropped; the compiler checks tags
        const it = tagged.get(op.tag);
        if (it) (it.marks ??= []).push(op);
      } else if (op.k === 'fig.grid') {
        const id = tableItemId(op.fig, op.table);
        if (!seen.has(id)) items.push({ id, kind: 'table', fig: op.fig, table: op.table });
        seen.add(id);
      } else if ('fig' in op) {
        if (!seen.has(`fig:${op.fig}`)) {
          seen.add(`fig:${op.fig}`);
          const it: Extract<BoardItem, { kind: 'fig' }> = { id: `fig:${op.fig}`, kind: 'fig', fig: op.fig };
          items.push(it);
          figs.set(op.fig, it);
        }
        // the figure's vet mark rides on the first op that places it (V05-A §2.1)
        const it = figs.get(op.fig);
        if (it && op.vet) {
          Object.assign(it, vetOf(op));
          figs.delete(op.fig);
        }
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
  /** source code-point range (-1 when the text is not part of the block's source) */
  c0: number;
  c1: number;
  mark?: MarkStyle;
}

/** `base`: source offset of the first run, or -1 for text that is not part of the block's source. */
function tokenize(runs: Run[], size: number, m: Measurer, base = 0): Token[] {
  const out: Token[] = [];
  let at = base;
  for (const run of runs) {
    const n = [...run.s].length;
    const src = (k: number): number => (base < 0 ? -1 : k);
    const mark = run.mark ?? undefined;
    if (run.t === 'math') {
      const b = m.math(run.s, size, false);
      out.push({ kind: 'math', s: run.s, w: b.w, h: b.h, d: b.d, space: false, c0: src(at), c1: src(at + n), ...(mark ? { mark } : {}) });
      at += n;
      continue;
    }
    // Latin words and numbers stay together; every other character may start a new line.
    for (const s of run.s.match(/[A-Za-z0-9]+|\s+|[^]/g) ?? []) {
      const space = /^\s+$/.test(s);
      const k = [...s].length;
      out.push({ kind: 'text', s: space ? ' ' : s, w: m.text(space ? ' ' : s, size), h: size * 0.88, d: size * 0.24, space, c0: src(at), c1: src(at + k), ...(mark ? { mark } : {}) });
      at += k;
    }
  }
  return out;
}

/** Greedy line filling: Latin words and formulas unbroken, no line starts with closing punctuation. */
function breakRows(tokens: Token[], inner: number): Token[][] {
  const rows: Token[][] = [[]];
  let x = 0;
  for (const tok of tokens) {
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
  return rows;
}

interface Flow {
  lines: Line[];
  /** reveal weight of every fragment, in order */
  weights: number[];
  /** y after the last line, leading included (as the v0.1 layout counts it) */
  y: number;
  right: number;
}

/** Lines of `runs` at `size`, left end `x0`, first line top at `y0`. */
function flowRuns(runs: Run[], size: number, inner: number, m: Measurer, x0: number, y0: number, base = 0): Flow {
  const lines: Line[] = [];
  const weights: number[] = [];
  let y = y0;
  let right = 0;
  for (const row of breakRows(tokenize(runs, size, m, base), inner)) {
    const asc = Math.max(size * 0.88, ...row.map((t) => t.h));
    const desc = Math.max(size * 0.24, ...row.map((t) => t.d));
    const frags: Frag[] = [];
    const offs: number[][] = [];
    for (const tok of row) {
      const last = frags[frags.length - 1];
      const chars = [...tok.s];
      // one fragment per run of text with the same emphasis; a formula is a fragment of its own
      if (tok.kind === 'text' && last?.kind === 'text' && last.mark === tok.mark) {
        last.s += tok.s;
        last.c1 = tok.c1;
        offs[offs.length - 1]!.push(...chars.map((_, k) => (tok.c0 < 0 ? -1 : tok.c0 + k)));
      } else {
        frags.push({ kind: tok.kind, s: tok.s, x: x0, w: 0, u0: 0, u1: 0, c0: tok.c0, c1: tok.c1, ...(tok.mark ? { mark: tok.mark } : {}) });
        offs.push(tok.kind === 'text' ? chars.map((_, k) => (tok.c0 < 0 ? -1 : tok.c0 + k)) : []);
      }
    }
    // Measure merged text once so kerning matches what the browser draws.
    let fx = x0;
    frags.forEach((f, k) => {
      f.x = fx;
      f.w = f.kind === 'text' ? m.text(f.s, size) : row.find((t) => t.kind === 'math' && t.s === f.s)!.w;
      fx += f.w;
      weights.push(f.kind === 'text' ? [...f.s].length : Math.max(2, Math.round(f.w / (size * 0.55))));
      // folded white space: keep where every character came from
      const o = offs[k]!;
      if (f.kind === 'text' && f.c0 >= 0 && (f.c1 - f.c0 !== o.length || o.some((v, j) => v !== f.c0 + j))) f.offs = o;
    });
    right = Math.max(right, fx);
    lines.push({ y: y + asc, frags });
    y += asc + desc + size * 0.34;
  }
  return { lines, weights, y, right };
}

/** Consecutive reveal windows over [0, 1], one per fragment, by weight. */
function revealWindows(lines: Line[], weights: number[]): void {
  const total = weights.reduce((a, b) => a + b, 0) || 1;
  let acc = 0;
  let i = 0;
  for (const line of lines)
    for (const f of line.frags) {
      f.u0 = acc / total;
      acc += weights[i++]!;
      f.u1 = acc / total;
    }
}

function vetOf(item: VetMark): Pick<Block, 'vet' | 'vet_why'> {
  return item.vet ? (item.vet_why ? { vet: item.vet, vet_why: item.vet_why } : { vet: item.vet }) : {};
}

function layoutText(item: Extract<BoardItem, { kind: 'text' }>, m: Measurer, o: LayoutOptions): Omit<Block, 'y'> {
  if (item.role === 'term') return layoutTerm(item, m);
  const size = ROLE_SIZE[item.role];
  // a vet mark goes at the end of the last line; a conclusion's frame stands 8 px off the text
  const vetW = item.vet ? VET_MARK_W[item.vet] + (item.role === 'conclusion' ? 8 : 0) : 0;
  const inner = o.w - 2 * o.padX - vetW;
  const pad = item.role === 'conclusion' ? 9 : 2;
  const flow = flowRuns(item.runs, size, inner, m, o.padX, pad);
  revealWindows(flow.lines, flow.weights);
  return { id: item.id, kind: 'text', role: item.role, size, h: flow.y - size * 0.34 + pad + 4, lines: flow.lines, scale: 1, right: flow.right, ...vetOf(item) };
}

/** A term card (OPS §12.2): the term on top, its explanation under it in the muted colour, a rounded frame round both. */
function layoutTerm(item: Extract<BoardItem, { kind: 'text' }>, m: Measurer): Omit<Block, 'y'> {
  const size = ROLE_SIZE.term;
  const vetW = item.vet ? VET_MARK_W[item.vet] : 0;
  const inner = TERM.maxW - 2 * TERM.padX - vetW;
  const x0 = TERM.left + TERM.padX;
  const head = flowRuns(item.runs, size, inner, m, x0, TERM.padY);
  let bottom = head.y - size * 0.34;
  const lines = [...head.lines];
  const weights = [...head.weights];
  let right = head.right;
  if (item.gloss?.length) {
    const g = flowRuns(item.gloss, TERM.gloss, inner, m, x0, bottom + 2, -1);
    for (const ln of g.lines) lines.push({ ...ln, size: TERM.gloss, tone: 'dim' });
    weights.push(...g.weights);
    right = Math.max(right, g.right);
    bottom = g.y - TERM.gloss * 0.34;
  }
  revealWindows(lines, weights);
  const w = Math.min(TERM.maxW, right - x0 + 2 * TERM.padX + vetW);
  return { id: item.id, kind: 'text', role: 'term', size, h: bottom + TERM.padY + 2, lines, scale: 1, right: TERM.left + w, card: { x: TERM.left, w }, ...vetOf(item) };
}

function layoutMath(item: Extract<BoardItem, { kind: 'math' }>, m: Measurer, o: LayoutOptions): Omit<Block, 'y'> {
  // a vet mark goes right of the formula; keep the formula centred and the mark inside the column
  const vetW = item.vet ? VET_MARK_W[item.vet] : 0;
  const inner = o.w - 2 * o.padX - 2 * vetW;
  const box = m.math(item.tex, MATH_SIZE, true);
  const scale = box.w > inner ? inner / box.w : 1;
  const w = box.w * scale;
  const x = Math.max(o.padX, (o.w - w) / 2);
  const frag: Frag = { kind: 'math', s: item.tex, x, w, u0: 0, u1: 1, c0: 0, c1: [...item.tex].length };
  return { id: item.id, kind: 'math', size: MATH_SIZE * scale, h: (box.h + box.d) * scale + 12, lines: [{ y: 6 + box.h * scale, frags: [frag] }], scale, right: x + w, ...vetOf(item) };
}

/** Room under a figure, table or picture block for its vet mark, px. */
export const VET_ROW = 18;

export function layoutColumn(items: BoardItem[], measurer: Measurer, opts: Partial<LayoutOptions> = {}): ColumnLayout {
  const o = { ...DEFAULT_LAYOUT, ...opts };
  const blocks: Block[] = [];
  let y = o.padTop;
  for (const item of items) {
    const fixed = (h: number, extra: Partial<Block>): Omit<Block, 'y'> => {
      const v = 'vet' in item ? vetOf(item) : {};
      return { id: item.id, kind: item.kind, size: 0, h: h + (v.vet ? VET_ROW : 0), lines: [], scale: 1, right: o.w, ...extra, ...v };
    };
    let b: Omit<Block, 'y'> =
      item.kind === 'fig'
        ? fixed(item.h ?? o.figH, { fig: item.fig })
        : item.kind === 'table'
          ? { id: item.id, kind: 'table', fig: item.fig, table: item.table, size: 0, h: item.h ?? o.tableH, lines: [], scale: 1, right: o.w }
          : item.kind === 'tab' || item.kind === 'pic'
            ? fixed(item.h ?? o.tableH, {})
            : item.kind === 'text'
              ? layoutText(item, measurer, o)
              : layoutMath(item, measurer, o);
    if ((item.kind === 'text' || item.kind === 'math') && item.tag) {
      b = { ...b, tag: item.tag };
      if (item.marks?.length) b = withGlosses({ ...b, marks: item.marks }, measurer, o);
    }
    // a term card goes beside the card before it when the row has room (OPS §12.2)
    const prev = blocks[blocks.length - 1];
    if (b.card && prev?.card && prev.y + prev.h + o.gap === y && prev.card.x + prev.card.w + TERM.gap + b.card.w <= TERM.left + TERM.maxW) {
      const dx = prev.card.x + prev.card.w + TERM.gap - b.card.x;
      const moved: Block = {
        ...b,
        y: prev.y,
        card: { x: b.card.x + dx, w: b.card.w },
        right: b.right + dx,
        lines: b.lines.map((ln) => ({ ...ln, frags: ln.frags.map((f) => ({ ...f, x: f.x + dx })) })),
        glosses: b.glosses?.map((n) => ({ ...n, x: n.x + dx })),
      };
      if (!moved.glosses) delete moved.glosses;
      const row = prev.row ?? prev.id;
      const members = blocks.filter((k) => (k.row ?? k.id) === row && k.y === prev.y);
      const h = Math.max(moved.h, ...members.map((k) => k.h));
      for (const k of members) {
        k.row = row;
        k.h = h;
      }
      blocks.push({ ...moved, row, h });
      y = prev.y + h + o.gap;
      continue;
    }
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

// ---------- v0.5: character ranges of a `#tag` block ----------

/** The ink box of part of one line of a block (block coordinates; `top` is the top edge). */
export interface SpanBox {
  /** index into `block.lines` */
  line: number;
  x: number;
  w: number;
  top: number;
  h: number;
  /** the fragments the range touches on this line */
  frags: Frag[];
}

const isMathBlock = (b: Pick<Block, 'kind'>): boolean => b.kind === 'math';

/** Font size of a fragment's line. */
const lineSize = (b: Pick<Block, 'size'>, ln: Line): number => ln.size ?? b.size;

/** Ascent and descent of a line (px), as the layout counted them. */
export function lineMetrics(b: Pick<Block, 'kind' | 'size'>, ln: Line): { asc: number; desc: number } {
  const size = lineSize(b, ln);
  let [asc, desc] = isMathBlock(b) ? [0, 0] : [size * 0.88, size * 0.24];
  for (const f of ln.frags) {
    if (f.kind !== 'math') continue;
    const mm = typesetMath(f.s, isMathBlock(b));
    asc = Math.max(asc, mm.h * size);
    desc = Math.max(desc, mm.d * size);
  }
  return { asc, desc };
}

/**
 * Whether a TeX source can be cut at code unit `i` and both halves still typeset: not inside a group,
 * a control word or `\left … \right` / `\begin … \end`, and not right after `\`, `^` or `_`.
 */
export function texCutOk(tex: string, i: number): boolean {
  if (i <= 0 || i >= tex.length) return true;
  const head = tex.slice(0, i);
  let depth = 0;
  for (let k = 0; k < head.length; k++) {
    const c = head[k]!;
    if (c === '\\') {
      k++; // an escaped character (\{ \} \\) or the first letter of a control word
      continue;
    }
    if (c === '{') depth++;
    else if (c === '}') depth--;
  }
  if (depth !== 0) return false;
  const prev = head[head.length - 1]!;
  if (prev === '\\' || prev === '^' || prev === '_') return false;
  // inside a control word: \fr|ac
  if (/[A-Za-z]/.test(tex[i]!) && /\\[A-Za-z]+$/.test(head)) return false;
  const count = (re: RegExp): number => (head.match(re) ?? []).length;
  return count(/\\left(?![A-Za-z])/g) === count(/\\right(?![A-Za-z])/g) && count(/\\begin\{/g) === count(/\\end\{/g);
}

/** Code-point index into a fragment's text of source offset `s` (clamped to the fragment). */
function localIndex(f: Frag, s: number): number {
  const n = [...f.s].length;
  if (f.offs) {
    const k = f.offs.findIndex((v) => v >= s);
    return k < 0 ? n : k;
  }
  return Math.max(0, Math.min(n, s - f.c0));
}

/** Left and right x of the source range [s0, s1) inside one fragment. */
function fragRange(b: Pick<Block, 'kind' | 'size'>, ln: Line, f: Frag, s0: number, s1: number, m: Measurer): [number, number] {
  const size = lineSize(b, ln);
  if (f.kind === 'text') {
    const chars = [...f.s];
    const [a, z] = [localIndex(f, s0), localIndex(f, s1)];
    const x0 = a <= 0 ? f.x : f.x + m.text(chars.slice(0, a).join(''), size);
    const x1 = z >= chars.length ? f.x + f.w : f.x + m.text(chars.slice(0, z).join(''), size);
    return [x0, Math.max(x0, x1)];
  }
  // a formula: typeset what comes before each end, when the source can be cut there; else the whole formula
  const cps = [...f.s];
  const [a, z] = [Math.max(0, s0 - f.c0), Math.min(cps.length, s1 - f.c0)];
  const ua = cps.slice(0, a).join('').length;
  const uz = cps.slice(0, z).join('').length;
  if ((a <= 0 && z >= cps.length) || !texCutOk(f.s, ua) || !texCutOk(f.s, uz)) return [f.x, f.x + f.w];
  const k = f.w / (typesetMath(f.s, isMathBlock(b)).w * size || 1); // a shrunk display formula
  // `{}` after the head keeps the space a relation or operator has on its right
  const wOf = (t: string): number => (t ? typesetMath(t, isMathBlock(b)).w * size * k : 0);
  const x0 = a <= 0 ? f.x : f.x + wOf(f.s.slice(0, ua) + '{}');
  const x1 = z >= cps.length ? f.x + f.w : f.x + wOf(f.s.slice(0, uz));
  return [Math.min(x0, f.x + f.w), Math.min(f.x + f.w, Math.max(x0, x1))];
}

/**
 * Geometry of the source range [c0, c1) of a text or formula block (`OpLineMark.c0/c1`): one box per
 * line it covers, as tall as the line's ink. Empty for an empty range or one outside the block.
 */
export function spanBoxes(b: Pick<Block, 'kind' | 'size' | 'lines'>, c0: number, c1: number, m: Measurer): SpanBox[] {
  const out: SpanBox[] = [];
  if (c1 <= c0) return out;
  b.lines.forEach((ln, i) => {
    let box: SpanBox | null = null;
    for (const f of ln.frags) {
      if (f.c0 < 0 || f.c1 <= c0 || f.c0 >= c1) continue;
      const [x0, x1] = fragRange(b, ln, f, Math.max(c0, f.c0), Math.min(c1, f.c1), m);
      if (!box) {
        const { asc, desc } = lineMetrics(b, ln);
        box = { line: i, x: x0, w: x1 - x0, top: ln.y - asc, h: asc + desc, frags: [f] };
      } else {
        box.w = x1 - box.x;
        box.frags.push(f);
      }
    }
    if (box) out.push(box);
  });
  return out;
}

/** Where a block's vet mark goes: left end and baseline (block coordinates). */
export function vetSpot(b: Block, o: Partial<LayoutOptions> = {}): { x: number; y: number } | null {
  if (!b.vet) return null;
  const { w, padX } = { ...DEFAULT_LAYOUT, ...o };
  if (b.kind === 'text' || b.kind === 'math') {
    const ln = b.lines[b.lines.length - 1];
    if (!ln) return null;
    const end = Math.max(...ln.frags.map((f) => f.x + f.w), b.kind === 'math' ? 0 : ln.frags[0]?.x ?? padX);
    return { x: b.role === 'conclusion' ? b.right + 16 : end + (b.kind === 'math' ? 8 : 6), y: ln.y };
  }
  return { x: w - padX - VET_MARK_W[b.vet], y: b.h - 5 };
}

/** Width of a line of runs at `size`. */
function runsWidth(runs: Run[], size: number, m: Measurer): number {
  return runs.reduce((w, r) => w + (r.t === 'math' ? m.math(r.s, size, false).w : m.text(r.s, size)), 0);
}

/**
 * Spots of the comments of a block's `line.mark` ops: right of the line the marked range ends on when
 * there is room, else in a row of its own under the block (the block grows by `GLOSS_ROW`).
 */
function withGlosses(b: Omit<Block, 'y'>, m: Measurer, o: LayoutOptions): Omit<Block, 'y'> {
  const glosses: GlossSpot[] = [];
  const used = new Set<number>();
  let h = b.h;
  for (const op of b.marks ?? []) {
    if (!op.gloss?.length) continue;
    const spot = glossSpot(b, op, m, o, used, h);
    if (spot.below) h += GLOSS_ROW;
    glosses.push({ op: op.id, x: spot.x, y: spot.y, size: GLOSS_SIZE });
  }
  return glosses.length ? { ...b, h, glosses } : b;
}

/**
 * Where one comment goes. `used`: lines that already carry a comment; `bottom`: the block's height
 * so far (a comment under the block goes there). Shared with marks a live answer adds.
 */
export function glossSpot(b: Pick<Block, 'kind' | 'size' | 'lines' | 'vet' | 'right'>, op: OpLineMark, m: Measurer, o: Partial<LayoutOptions>, used: Set<number>, bottom: number): { x: number; y: number; below: boolean } {
  const { w, padX } = { ...DEFAULT_LAYOUT, ...o };
  const gw = runsWidth(op.gloss ?? [], GLOSS_SIZE, m);
  const boxes = spanBoxes(b, op.c0, op.c1, m);
  const last = boxes[boxes.length - 1];
  const li = last?.line ?? b.lines.length - 1;
  const ln = b.lines[li];
  if (ln && !used.has(li)) {
    const lineEnd = Math.max(...ln.frags.map((f) => f.x + f.w)) + (li === b.lines.length - 1 && b.vet ? VET_MARK_W[b.vet] : 0);
    const x = Math.max(lineEnd, last ? last.x + last.w : 0) + 12;
    if (x + gw <= w - 4) {
      used.add(li);
      return { x, y: ln.y, below: false };
    }
  }
  const x = Math.max(padX, Math.min(last?.x ?? padX, w - padX - gw));
  return { x, y: bottom + GLOSS_ROW - 6, below: true };
}

// ---------- v0.5: picture cards ----------

/** Widest and tallest a picture card shows its crop (OPS §13.3, card form), and the most it enlarges one. */
export const PIC = { maxW: 480, maxH: 360, maxZoom: 1.5, padY: 12 } as const;

export interface PicBox {
  /** the region of the page image, in page pixels */
  crop: { x: number; y: number; w: number; h: number };
  /** where the crop is drawn (block coordinates) */
  x: number;
  y: number;
  w: number;
  h: number;
  /** block height (without the room of a vet mark) */
  blockH: number;
}

/** Geometry of a picture card: the bounding box of `quad` on a `pageW × pageH` page, fitted into the column. */
export function picBox(pageW: number, pageH: number, quad: Quad, colW = COLUMN_W): PicBox {
  const xs = [quad[0], quad[2], quad[4], quad[6]].map((v) => Math.max(0, Math.min(1, v)) * pageW);
  const ys = [quad[1], quad[3], quad[5], quad[7]].map((v) => Math.max(0, Math.min(1, v)) * pageH);
  const [x0, y0] = [Math.min(...xs), Math.min(...ys)];
  const [cw, ch] = [Math.max(1, Math.max(...xs) - x0), Math.max(1, Math.max(...ys) - y0)];
  const s = Math.min(PIC.maxW / cw, PIC.maxH / ch, PIC.maxZoom);
  const [w, h] = [Math.round(cw * s), Math.round(ch * s)];
  return { crop: { x: x0, y: y0, w: cw, h: ch }, x: Math.round((colW - w) / 2), y: PIC.padY, w, h, blockH: h + 2 * PIC.padY };
}
