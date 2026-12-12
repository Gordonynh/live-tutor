// Column layout: a pure function of (items, measurer). The board is one 560-px logical column;
// blocks stack top to bottom in the order their ops first appear (MVP-ARCH decision 10).
// v0.6 (V05-ARCH §4.2, §4.4): text is broken by `breakLines` (UAX #14 through `linebreak`, grapheme
// clusters, unbroken words, Chinese line-start / line-end rules) over prefix widths, every line carries
// its `inkUnits` with their x, line height comes from the board font's metrics, the gap between two
// blocks from `SPACING`, a `page` op (or a full page) starts a new page with the figures it refers to
// pinned on top, and a block rewritten by `swap` keeps room for its tallest content.
// v0.8 (V05-ARCH §4.2 「列流、翻页、两列并排」, §9.4 WP8-F): `pageGeom` says how a board of a given size shows its
// pages (two side by side from 2 × 560 + 48 px on, else one, turned sideways) and how tall a page is;
// `pageWindow` which pages are on screen while the lesson is on page n (and while it turns to it); a generated
// picture (`pic gen`, `OpPic.gen`) is a `pic` item that carries its op (its card is drawn by `picRenderer()`).
// @ts-expect-error -- linebreak@1.1.0 (MIT) ships no type declarations; its surface is typed below
import LineBreakerJs from 'linebreak';
import type { BoardVet, MarkStyle, OpLineMark, OpSwap, PollOpt, Quad, Run, TabStyle, TextRole, Utt, VetWhy } from '@lt/contracts';
import { isPicGen, type PicGenOp } from './figs/registry';
import { typesetMath } from './typeset';

interface LineBreak {
  position: number;
  required: boolean;
}
const LineBreaker = LineBreakerJs as new (s: string) => { nextBreak(): LineBreak | null };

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
  /**
   * v0.6 (OPS §5.5): width of every prefix of `s` at `size`, one entry per code point boundary
   * (length = code points + 1); a boundary inside a grapheme cluster repeats the width before the
   * cluster. Optional: without it `prefixWidths` measures each prefix with `text`.
   */
  prefix?(s: string, size: number): number[];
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
  /** v0.6: main-track `swap` ops on this block, in timeline order (the block keeps room for the tallest content) */
  swaps?: OpSwap[];
}

/** v0.6: figures the ops written while this item is the newest block refer to (re-pinned on a new page). */
export interface Refs {
  refs?: string[];
}

export type BoardItem =
  | ({ id: string; kind: 'fig'; fig: string; /** block height; default `figH` */ h?: number } & VetMark & Refs)
  | ({ id: string; kind: 'table'; fig: string; table: string; /** block height; default `tableH` */ h?: number } & Refs)
  | ({ id: string; kind: 'text'; role: TextRole; runs: Run[]; /** role term: the explanation under the term */ gloss?: Run[] } & VetMark & Tagged & Refs)
  | ({ id: string; kind: 'math'; tex: string } & VetMark & Tagged & Refs)
  /** v0.5 `tab`: a table the script writes; `h` from `tabHeight` (default `tableH`) */
  | ({ id: string; kind: 'tab'; rows: Run[][][]; style: TabStyle; tag?: string; h?: number } & VetMark & Refs)
  /**
   * v0.5 `pic`: a picture card cropped from a material page; `h` from `picBox` (default `tableH`). v0.8: a generated
   * picture carries its op (`genOp`; the crop fields then hold the contract's fixed values) and `h` comes from
   * `picRenderer().height`.
   */
  | ({ id: string; kind: 'pic'; material: string; page: number; quad: Quad; src: string; h?: number; genOp?: PicGenOp } & VetMark & Refs)
  /** v0.6 the choice card of a poll (`OpPoll`): the stem, then 2–4 option boxes */
  | ({ id: string; kind: 'poll'; poll: string; stem: Run[]; opts: PollOpt[] } & VetMark & Refs)
  /** v0.6 `page`: the next block starts a new page (no block of its own) */
  | { id: string; kind: 'page' };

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
  /** v0.6: the line box above and below the baseline (font metrics × 1.15, grown by a tall inline formula) */
  asc?: number;
  desc?: number;
}

/**
 * v0.6 one reveal unit of a block (glossary `inkUnits`): a Latin word or number (`word`), one CJK
 * character (`glyph`), or one glyph run of a formula (`math`). Punctuation and white space belong to no
 * unit; they are uncovered by the sweep passing over them. Units are in writing order.
 */
export interface InkUnit {
  kind: 'glyph' | 'word' | 'math';
  /** index into `block.lines` and into that line's `frags` */
  line: number;
  frag: number;
  /** text: code-point range inside `frag.s`; math: index of the glyph run (`i1 = i0 + 1`) */
  i0: number;
  i1: number;
  /** left and right x, block coordinates */
  x0: number;
  x1: number;
  /** reveal window inside the block's progress, 0..1 */
  u0: number;
  u1: number;
}

/** v0.5: where the comment of a `line.mark` is written (baseline left end, block coordinates). */
export interface GlossSpot {
  /** id of the `line.mark` op */
  op: string;
  x: number;
  y: number;
  size: number;
}

/** v0.6: the content a `swap` op writes into its block (same coordinates as the block's own lines). */
export interface SwapLayout {
  /** id of the `swap` op */
  op: string;
  lines: Line[];
  units: InkUnit[];
  size: number;
  scale: number;
  right: number;
  /** height the new content needs (the block is as tall as the tallest content) */
  h: number;
  vet?: BoardVet;
  vet_why?: VetWhy;
  card?: { x: number; w: number };
}

/** v0.6: one option box of a choice card (block coordinates). */
export interface PollBox {
  letter: string;
  tex: string;
  x: number;
  y: number;
  w: number;
  h: number;
  /** where the option's formula starts and its baseline */
  mathX: number;
  base: number;
  /** reveal window inside the block's progress (the options share the second half) */
  u0: number;
  u1: number;
}

export interface Block {
  id: string;
  kind: 'fig' | 'table' | 'text' | 'math' | 'tab' | 'pic' | 'poll';
  /** top, relative to the top of the block's page */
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
  /** v0.6: index of the page the block is on (0 = the first page) */
  page?: number;
  /** v0.6: space between this block and the block above it on its page (the page's top margin for the first) */
  above?: number;
  /** v0.6: the reveal units of the block's lines, in writing order */
  units?: InkUnit[];
  /** v0.6: what each `swap` on the block writes in its place */
  swaps?: SwapLayout[];
  /** v0.6 kind=poll: the card and its option boxes (the stem is in `lines`) */
  poll?: { card: { x: number; w: number }; opts: PollBox[] };
  /** v0.6: a figure placed again at the top of a later page (the first block of the figure is on an earlier page) */
  pin?: boolean;
}

/** v0.6: one page of the column. */
export interface Page {
  n: number;
  /** id of the `page` op that opened it; null for the first page and a page opened because the last one was full */
  op: string | null;
  /** id of the first block written on it (pins aside); null for an empty page */
  first: string | null;
  /** figures pinned at its top */
  pins: string[];
  h: number;
}

export interface ColumnLayout {
  w: number;
  /** height of the tallest page (the whole column when there is one page) */
  h: number;
  blocks: Block[];
  /** v0.6: the pages, in order (one page when nothing breaks the column) */
  pages?: Page[];
}

export interface LayoutOptions {
  w: number;
  padX: number;
  padTop: number;
  /** gap between blocks when `spacing` is null */
  gap: number;
  figH: number;
  tableH: number;
  /** v0.6: gap table by spacing key; null = the flat `gap` (an explicit `gap` without `spacing` means null) */
  spacing: Record<SpacingKey, readonly [number, number]> | null;
  /** v0.6: page height (`pageHeight(viewport)`); 0 = the column only breaks at `page` ops */
  pageH: number;
}

/** v0.6 (OPS §4.2): space above and below a block by its kind or text role; the gap is max(below of the upper, above of the lower). */
export const SPACING = {
  headline: [24, 12],
  derive: [10, 6],
  remark: [6, 4],
  conclusion: [14, 10],
  term: [8, 8],
  math: [12, 8],
  fig: [16, 12],
  tab: [16, 12],
  poll: [14, 10],
} as const satisfies Record<string, readonly [number, number]>;
export type SpacingKey = keyof typeof SPACING;

export const DEFAULT_LAYOUT: LayoutOptions = { w: COLUMN_W, padX: 26, padTop: 14, gap: 12, figH: 316, tableH: 144, spacing: SPACING, pageH: 0 };
export const ROLE_SIZE: Record<TextRole, number> = { headline: 28, derive: 23, remark: 19, conclusion: 24, term: 18, quote: 19 };
export const MATH_SIZE = 22;
/** v0.5 term card (V05 §2.3, OPS §12.2): explanation size, paddings, corner radius, gap between cards in a row, widest card */
export const TERM = { gloss: 16, padX: 10, padY: 6, radius: 8, gap: 8, maxW: 520, left: 20 } as const;
/** v0.5: room kept at the end of a line for its vet mark (✓ / 未核验), px */
export const VET_MARK_W: Record<BoardVet, number> = { ok: 18, open: 46 };
/** v0.5: size of a `line.mark` comment and the height of the row kept for one under the block */
export const GLOSS_SIZE = 15;
export const GLOSS_ROW = 22;
/** v0.6 choice card: stem and option sizes, paddings, option box height and gap, letter column, corner radius */
export const POLL = { stem: 22, opt: 21, padX: 14, padY: 10, gap: 10, optH: 40, optGap: 10, letter: 30, radius: 10 } as const;
/** v0.6 (V05 §5.2, shared with bake): ideal reveal time of one text unit and its floor, and of one glyph run of a formula, ms */
export const REVEAL_COST = { text: 120, textMin: 60, math: 90 } as const;

/**
 * v0.6 (OPS §5.3, RENDER §11.3): metrics of LXGW WenKai Screen (hhea, font units); line height =
 * q4(natural × 1.15), baseline = q4((line height − natural) / 2 + ascender).
 */
export const FONT_METRICS = { upm: 2048, asc: 1900, desc: -500, gap: 0, factor: 1.15 } as const;
/** v0.6: page height for a viewport height (OPS §4.1): clamp(h − 48, 560, 1600); 1600 without a usable height. */
export const pageHeight = (viewH?: number): number => (typeof viewH === 'number' && Number.isFinite(viewH) && viewH > 0 ? Math.min(1600, Math.max(560, viewH - 48)) : 1600);
/** room kept free at the bottom of a page before a block moves to the next one (OPS §4.7) */
export const PAGE_FOOT = 16;

// ---------- v0.8: pages side by side or one at a time (V05-ARCH §4.2, RENDER §7, §8.4) ----------

/** v0.8: CSS px between two pages shown side by side */
export const PAGE_GAP = 48;
/** v0.8: a board at least this wide (CSS px) shows two pages side by side: 2 × 560 + 48 */
export const TWO_PAGES_W = 2 * COLUMN_W + PAGE_GAP;
/** v0.8: widest a page is drawn, CSS px (the web page caps its column at the same width) */
export const PAGE_MAX_W = 800;
/** v0.8: page heights are rounded down to a multiple of this (column px), so a small resize lays nothing out again */
export const PAGE_H_STEP = 8;

/** v0.8: how a board of a given size shows its pages. */
export interface PageGeom {
  /** pages side by side: 2 on a wide board, else 1 (one page at a time, turned sideways) */
  cols: 1 | 2;
  /** CSS width of one page (0 while the board is not measured) */
  w: number;
  /** CSS px between two pages side by side (0 with one) */
  gap: number;
  /** CSS px per column px */
  k: number;
  /** page height in column px for `layoutColumn`; 0 while the board is not measured (pages break only at `page` ops) */
  pageH: number;
}

/**
 * v0.8: the page arrangement of a board `viewW × viewH` CSS px: two pages side by side when the board is at
 * least `TWO_PAGES_W` wide, else one; a page is at most `PAGE_MAX_W` wide; its height is `pageHeight` of the
 * board height in column px (rounded down to `PAGE_H_STEP`). An unmeasured board (0 × 0, a hidden element, a
 * test without layout) gets one page and no automatic page breaks.
 */
export function pageGeom(viewW: number, viewH: number): PageGeom {
  if (!(viewW > 0) || !Number.isFinite(viewW)) return { cols: 1, w: 0, gap: 0, k: 1, pageH: 0 };
  const cols: 1 | 2 = viewW >= TWO_PAGES_W ? 2 : 1;
  const gap = cols === 2 ? PAGE_GAP : 0;
  const w = Math.min(PAGE_MAX_W, (viewW - gap) / cols);
  const k = w / COLUMN_W;
  const pageH = viewH > 0 && Number.isFinite(viewH) ? Math.floor(pageHeight(viewH / k) / PAGE_H_STEP) * PAGE_H_STEP : 0;
  return { cols, w: q100(w), gap, k, pageH };
}

/** v0.8: the pages on screen. */
export interface PageWindow {
  /** first and last page shown (inclusive) */
  from: number;
  to: number;
  /**
   * while the board turns to a new page: 1 when the first page of the window is sliding out (the others move
   * one place towards it, the new page comes in from the right); 0 at rest and when the new page only fills an
   * empty place beside the others
   */
  shift: 0 | 1;
  /** progress of the turn, 0..1 (1 at rest) */
  turn: number;
}

/**
 * v0.8 (RENDER §8.4 「两列视图」, as pages): the lesson is on page `n`, `turn` into turning to it (1 = done). One
 * page at a time shows page n; two side by side show n − 1 and n (page 0 alone at first). While a turn runs, the
 * page that leaves is still in the window (`shift` 1). `browse`: a page the student turned back to (≤ n; shown at
 * rest, as the last page of its window). Pure.
 */
export function pageWindow(n: number, turn: number, cols: 1 | 2, browse: number | null = null): PageWindow {
  const cur = Math.max(0, Math.floor(n));
  const last = browse === null ? cur : Math.max(0, Math.min(cur, Math.floor(browse)));
  const from = Math.max(0, last - cols + 1);
  const t = Number.isFinite(turn) ? Math.max(0, Math.min(1, turn)) : 1;
  if (browse !== null || t >= 1 || cur === 0) return { from, to: last, shift: 0, turn: 1 };
  const before = Math.max(0, cur - 1 - cols + 1);
  return before < from ? { from: before, to: cur, shift: 1, turn: t } : { from, to: cur, shift: 0, turn: t };
}
/** v0.6: entries of a measuring cache (OPS §5.5) */
export const MEASURE_CACHE = 2000;

export const q4 = (v: number): number => Math.round(v * 4) / 4;
export const q100 = (v: number): number => Math.round(v * 100) / 100;

/** Line height and baseline offset (from the line top) of board text at `size`. */
export function lineBox(size: number): { lineH: number; base: number } {
  const { upm, asc, desc, gap, factor } = FONT_METRICS;
  const nat = ((asc - desc + gap) / upm) * size;
  const lineH = q4(nat * factor);
  return { lineH, base: q4((lineH - nat) / 2 + (asc / upm) * size) };
}

const isCjk = (c: string): boolean => /[⺀-鿿豈-﫿＀-￯　-〿]/.test(c);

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
  prefix: (s, size) => {
    const chars = [...s];
    const each = chars.map((c) => (isCjk(c) ? size : c === ' ' ? size * 0.3 : size * 0.52));
    const sum = [0];
    for (const w of each) sum.push(sum[sum.length - 1]! + w);
    return prefixFrom(chars, (e) => sum[e]!);
  },
};

// ---------- v0.6: text shaping (OPS §5.5–5.7, RENDER §12.4–12.5) ----------

/** White space for line ends: space, tab, newline, ideographic space, no-break space. */
const WS = new Set([' ', '\t', '\n', '　', ' ']);
/** Stands for an inline formula in the character sequence that is broken into lines. */
export const OBJ = '￼';
const CJK_RANGES: readonly (readonly [number, number])[] = [
  [0x2e80, 0x2fdf], [0x3005, 0x3007], [0x3041, 0x30ff], [0x3100, 0x312f], [0x3131, 0x318e], [0x31a0, 0x31bf], [0x31f0, 0x31ff],
  [0x3400, 0x4dbf], [0x4e00, 0x9fff], [0xa960, 0xa97f], [0xac00, 0xd7af], [0xd7b0, 0xd7ff], [0xf900, 0xfaff], [0xff66, 0xff9f],
  [0x20000, 0x2ffff], [0x30000, 0x3134f],
];
const cjkUnit = (c: string): boolean => {
  const cp = c.codePointAt(0) ?? 0;
  return CJK_RANGES.some(([a, b]) => cp >= a && cp <= b);
};
const ALNUM = /^[\p{L}\p{N}]$/u;
const COMBINING = /^\p{M}$/u;
const ENCLOSING = /^[\p{Mn}\p{Me}]$/u;
const ZWJ = '‍';
/** Joiners that stay inside a word when a non-CJK letter or digit stands on both sides: don't, e-mail, 3.14, 1,000, snake_case. */
const JOINERS = new Set(["'", '’', '-', '.', ',', '_']);
/** Chinese / Japanese: may not start a line (OPS §5.7). */
const NO_LINE_START = new Set([
  ...'、。,.:;!?，．：；！？)]}〕〉》」』】〙〗〟’”｠»）］｝〞・゠ー～〜々〻ゝゞヽヾ‥…ぁぃぅぇぉっゃゅょゎゕゖァィゥェォッャュョヮヵヶ゛゜°′″℃',
  ...Array.from({ length: 16 }, (_, i) => String.fromCodePoint(0x31f0 + i)),
]);
/** Chinese / Japanese: may not end a line. */
const NO_LINE_END = new Set([...'([{〔〈《「『【〘〖〝‘“｟«（［｛']);
/** FIX6 #12: an arrow joining two steps (「配系数 → 查守恒」) may not start a line; it ends the line instead. */
const ARROWS = new Set([...'→←↔⇒⇐⇔⟶⟵⟹⟸⟺↦']);
/** v0.8: a display formula that continues the one above it: it starts with a relation (`= …`, `\\approx …`, `\\le …`). */
export function continues(tex: string): boolean {
  return /^\s*(=|<|>|\\(approx|le|leq|ge|geq|ne|neq|equiv)(?![a-zA-Z]))/.test(tex);
}

/**
 * FIX6 #12: a relation written in text stays with both its sides: 「BD ⊥」 never ends a line and 「⊥ 平面 PAC」
 * never starts one (white space around it does not count).
 */
const BINDS = new Set([...'=＝⊥∥≅∽∼≌≠≈≡≤≥≦≧<>＜＞∈∉∋⊂⊃⊆⊇⊄⊊⫽∦']);
/** A formula ending in a relation or an arrow (`BD\perp`, `x=`, `\Rightarrow`) keeps what follows on its line. */
const MATH_BINDS_RIGHT = /(?:\\(?:perp|parallel|cong|sim|simeq|approx|ne|neq|le|leq|ge|geq|leqslant|geqslant|in|subset|subseteq|supset|Rightarrow|Leftarrow|Leftrightarrow|rightarrow|leftarrow|to|implies|iff|mid)|[=<>+\-])\s*$/;
/** A formula starting with a relation (`\perp`, `=`, `\parallel`) stays on the line of what comes before it. */
const MATH_BINDS_LEFT = /^\s*(?:\\(?:perp|parallel|cong|sim|simeq|approx|ne|neq|le|leq|ge|geq|leqslant|geqslant|in|notin|subset|subseteq|supset|supseteq|equiv)(?![a-zA-Z])|[=<>])/;
/** Words that name what follows them (「平面 PAC」「直线 AB」): never parted from the name. */
const NAMES_NEXT = ['平面', '直线', '线段', '射线'];

let segmenter: { segment(s: string): Iterable<{ index: number }> } | null | undefined;

/** Code-point indices where the grapheme clusters of `chars` end (the last one is `chars.length`). */
export function graphemeEnds(chars: readonly string[]): number[] {
  const n = chars.length;
  if (n === 0) return [];
  if (segmenter === undefined) {
    const S = (Intl as unknown as { Segmenter?: new (l?: string, o?: { granularity: string }) => { segment(s: string): Iterable<{ index: number }> } }).Segmenter;
    segmenter = S ? new S(undefined, { granularity: 'grapheme' }) : null;
  }
  const ends: number[] = [];
  if (segmenter) {
    // UTF-16 offset -> code-point index
    const at = new Map<number, number>();
    let u = 0;
    chars.forEach((c, i) => {
      at.set(u, i);
      u += c.length;
    });
    for (const seg of segmenter.segment(chars.join(''))) if (seg.index > 0) ends.push(at.get(seg.index) ?? n);
  } else {
    // no Intl.Segmenter: break unless the next character is a combining mark, ZWJ or a variation selector
    for (let i = 1; i < n; i++) {
      const c = chars[i]!;
      const cp = c.codePointAt(0)!;
      const prevZwj = chars[i - 1] === ZWJ;
      if (!COMBINING.test(c) && c !== ZWJ && !(cp >= 0xfe00 && cp <= 0xfe0f) && !(cp >= 0xe0100 && cp <= 0xe01ef) && !prevZwj) ends.push(i);
    }
  }
  ends.push(n);
  return ends;
}

/** Prefix widths at every code-point boundary from the widths of the prefixes ending at cluster ends. */
function prefixFrom(chars: readonly string[], widthTo: (end: number) => number): number[] {
  const out = new Array<number>(chars.length + 1).fill(0);
  let k = 0;
  let prev = 0;
  for (const e of graphemeEnds(chars)) {
    const w = q100(widthTo(e));
    for (let j = k + 1; j < e; j++) out[j] = prev;
    out[e] = w;
    prev = w;
    k = e;
  }
  return out;
}

/** v0.6 (OPS §5.5): prefix widths of `s` at every code-point boundary; `m.prefix` when the measurer has it. */
export function prefixWidths(m: Measurer, s: string, size: number): number[] {
  if (m.prefix) return m.prefix(s, size);
  const chars = [...s];
  return prefixFrom(chars, (e) => m.text(chars.slice(0, e).join(''), size));
}

/** A reveal unit before layout: code-point range `[from, to)` of the text. */
export interface UnitSpan {
  kind: 'glyph' | 'word';
  from: number;
  to: number;
}

/**
 * v0.6 (OPS §5.6) the reveal units of a text: a CJK character with the combining marks and ZWJ after
 * it is a `glyph`; a run of non-CJK letters and digits (with combining marks, and the joiners
 * `' ’ - . , _` between two of them) is a `word`; everything else (spaces, punctuation, symbols,
 * the stand-in of a formula) belongs to no unit.
 */
export function inkUnits(chars: readonly string[]): UnitSpan[] {
  const out: UnitSpan[] = [];
  const n = chars.length;
  const latin = (c: string | undefined): boolean => c !== undefined && ALNUM.test(c) && !cjkUnit(c);
  for (let i = 0; i < n; ) {
    const c = chars[i]!;
    if (cjkUnit(c)) {
      let j = i + 1;
      while (j < n && (ENCLOSING.test(chars[j]!) || chars[j] === ZWJ)) j++;
      out.push({ kind: 'glyph', from: i, to: j });
      i = j;
    } else if (latin(c)) {
      let j = i + 1;
      for (;;) {
        const d = chars[j];
        if (latin(d) || (d !== undefined && COMBINING.test(d))) j++;
        else if (d !== undefined && JOINERS.has(d) && latin(chars[j - 1]) && latin(chars[j + 1])) j++;
        else break;
      }
      out.push({ kind: 'word', from: i, to: j });
      i = j;
    } else i++;
  }
  return out;
}

/**
 * v0.6 (OPS §5.7) break opportunities of `chars`: entry k (0..N) says whether a line may break before
 * character k: 0 no, 1 may, 2 must. UAX #14 (`linebreak`), then no break inside a grapheme cluster
 * or a word, then (locale zh / ja) the Chinese line-start and line-end rules. An inline formula is
 * the stand-in `OBJ`.
 */
export function breakPoints(chars: readonly string[], opts: { locale?: string; units?: readonly UnitSpan[] } = {}): Uint8Array {
  const n = chars.length;
  const brk = new Uint8Array(n + 1);
  if (n === 0) {
    brk[0] = 2;
    return brk;
  }
  const at: number[] = [];
  chars.forEach((c, i) => {
    for (let k = 0; k < c.length; k++) at.push(i);
  });
  at.push(n);
  const lb = new LineBreaker(chars.join(''));
  for (let b = lb.nextBreak(); b; b = lb.nextBreak()) {
    const f = at[b.position] ?? n;
    if (f > 0 && f <= n) brk[f] = b.required ? 2 : 1;
  }
  brk[n] = 2;
  const ends = new Set(graphemeEnds(chars));
  for (let f = 1; f < n; f++) if (!ends.has(f)) brk[f] = 0;
  for (const u of opts.units ?? inkUnits(chars)) if (u.kind === 'word') for (let f = u.from + 1; f < u.to; f++) brk[f] = 0;
  const locale = opts.locale ?? 'zh';
  if (locale.startsWith('zh') || locale.startsWith('ja'))
    for (let f = 1; f < n; f++) if (brk[f] === 1 && (NO_LINE_START.has(chars[f]!) || NO_LINE_END.has(chars[f - 1]!))) brk[f] = 0;
  // FIX6 #12: arrows never start a line, text relations neither end nor start one, 「平面」「直线」… stay with the name
  // after them (white space between them and their neighbour does not count)
  const named = new Uint8Array(n + 1);
  for (const w of NAMES_NEXT) {
    const k = w.length;
    for (let i = chars.indexOf(w[0]!); i >= 0 && i + k <= n; i = chars.indexOf(w[0]!, i + 1)) {
      if (chars.slice(i, i + k).join('') !== w) continue;
      let j = i + k;
      while (j < n && WS.has(chars[j]!)) j++;
      const c = chars[j];
      if (c !== undefined && (c === OBJ || (ALNUM.test(c) && !cjkUnit(c)))) for (let f = i + 1; f <= j; f++) named[f] = 1;
    }
  }
  for (let f = 1; f < n; f++) {
    if (brk[f] !== 1) continue;
    let a = f - 1;
    while (a > 0 && WS.has(chars[a]!)) a--;
    let b = f;
    while (b < n - 1 && WS.has(chars[b]!)) b++;
    if (ARROWS.has(chars[b]!) || BINDS.has(chars[a]!) || BINDS.has(chars[b]!) || named[f]) brk[f] = 0;
  }
  // a chain of steps joined by spaced arrows (「标价态 → 列变化 → … → 查守恒」) breaks only between its steps, never
  // inside a step's word: the line then ends with an arrow and the next step starts the next line
  const chained = chars.some((c, i) => ARROWS.has(c) && WS.has(chars[i - 1] ?? '') && WS.has(chars[i + 1] ?? ''));
  if (chained) for (let f = 1; f < n; f++) if (brk[f] === 1 && !WS.has(chars[f - 1]!)) brk[f] = 0;
  return brk;
}

/**
 * FIX6 #12: no break between a formula that ends in a relation or an arrow and what follows it, nor between a
 * formula that starts with a relation and what comes before it.
 */
function bindFormulas(brk: Uint8Array, chars: readonly string[], segs: readonly { kind: string; from: number; to: number; s?: string }[]): Uint8Array {
  const n = chars.length;
  for (const seg of segs) {
    if (seg.kind !== 'math') continue;
    if (MATH_BINDS_RIGHT.test(seg.s ?? ''))
      for (let f = seg.to; f < n; f++) {
        if (brk[f] === 1) brk[f] = 0;
        if (!WS.has(chars[f]!)) break;
      }
    if (MATH_BINDS_LEFT.test(seg.s ?? ''))
      for (let f = seg.from; f > 0; f--) {
        if (brk[f] === 1) brk[f] = 0;
        if (!WS.has(chars[f - 1]!)) break;
      }
  }
  return brk;
}

/** One line of a broken text: characters `[from, to)`, ink up to `inkTo` (trailing white space takes no width). */
export interface LineSpan {
  from: number;
  to: number;
  inkTo: number;
}

/**
 * v0.6 (OPS §5.7) greedy line filling: each line takes the last break opportunity whose ink fits
 * `maxW` (a required break ends it at once); a word longer than the line stands alone and overflows,
 * it is never cut. `prefix` has N + 1 entries (`prefixWidths` laid end to end). White space at the start
 * of a line is skipped, at the end it takes no width.
 */
export function breakLines(chars: readonly string[], prefix: ArrayLike<number>, maxW: number, opts: { locale?: string; units?: readonly UnitSpan[]; brk?: Uint8Array } = {}): LineSpan[] {
  const n = chars.length;
  const lead = (i: number): number => {
    while (i < n && WS.has(chars[i]!)) i++;
    return i;
  };
  const trim = (i: number, from: number): number => {
    while (i > from && WS.has(chars[i - 1]!)) i--;
    return i;
  };
  let start = lead(0);
  if (start >= n) return [{ from: start, to: n, inkTo: start }];
  const brk = opts.brk ?? breakPoints(chars, opts);
  const out: LineSpan[] = [];
  while (start < n) {
    let fit = -1;
    let over = -1;
    for (let h = start + 1; h <= n; h++) {
      if (brk[h] === 0) continue;
      if (prefix[trim(h, start)]! - prefix[start]! <= maxW + 1e-6) {
        fit = h;
        if (brk[h] === 2) break;
      } else {
        over = h;
        break;
      }
    }
    const stop = fit >= 0 ? fit : over >= 0 ? over : n;
    out.push({ from: start, to: stop, inkTo: trim(stop, start) });
    start = lead(stop);
  }
  return out;
}

// ---------- items ----------

/** Id of the board block of a figure's table (`fig.grid`). */
export const tableItemId = (fig: string, table: string): string => `tab:${fig}.${table}`;

/**
 * Board items in the order their ops first appear. A figure is placed by the first op that
 * references it; a table (`fig.grid`) is a block of its own, placed by the first op that names it,
 * and does not place its figure. v0.6: a choice card (`poll`) is a block, `page` an item without a
 * block, a `swap` hangs on the block of its tag, and every item lists the figures referred to while
 * it is the newest block (`refs`).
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
  const refer = (fig: string): void => {
    const last = items[items.length - 1];
    if (!last || last.kind === 'page') return;
    if (!last.refs) last.refs = [fig];
    else if (!last.refs.includes(fig)) last.refs.push(fig);
  };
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
        items.push({ id: op.id, kind: 'pic', material: op.material, page: op.page, quad: op.quad, src: op.src, ...(isPicGen(op) ? { genOp: op } : {}), ...vetOf(op) });
      } else if (op.k === 'poll') {
        items.push({ id: op.id, kind: 'poll', poll: op.poll, stem: op.stem, opts: op.opts, ...vetOf(op) });
      } else if (op.k === 'page') {
        items.push({ id: op.id, kind: 'page' });
      } else if (op.k === 'swap') {
        // a swap of a tag that is not (yet) on the board is dropped; the compiler checks tags
        const it = tagged.get(op.tag);
        if (it) (it.swaps ??= []).push(op);
      } else if (op.k === 'line.mark') {
        // a mark on a block that is not (yet) on the board is dropped; the compiler checks tags
        const it = tagged.get(op.tag);
        if (it) (it.marks ??= []).push(op);
      } else if (op.k === 'fig.grid') {
        const id = tableItemId(op.fig, op.table);
        if (!seen.has(id)) items.push({ id, kind: 'table', fig: op.fig, table: op.table });
        seen.add(id);
        refer(op.fig);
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
        refer(op.fig);
      }
    }
  }
  return items;
}

// ---------- text flow ----------

interface Seg {
  kind: 'text' | 'math';
  /** character range in the shaped sequence */
  from: number;
  to: number;
  /** the folded text, or the TeX source */
  s: string;
  mark?: MarkStyle;
  box?: MathBox;
  c0: number;
  c1: number;
}

interface Shaped {
  chars: string[];
  /** source offset of each character, and the source offset after it (folded white space spans several) */
  src: number[];
  srcEnd: number[];
  segs: Seg[];
  /** prefix widths, N + 1 entries */
  prefix: number[];
}

/**
 * Runs as one character sequence: white space folded to one space, a formula as the stand-in `OBJ`,
 * neighbouring text runs with the same emphasis as one segment (measured on its own: no kerning across
 * segments). `base`: source offset of the first run, or -1 for text that is not part of the source.
 */
function shape(runs: Run[], size: number, m: Measurer, base: number): Shaped {
  const chars: string[] = [];
  const src: number[] = [];
  const srcEnd: number[] = [];
  const segs: Seg[] = [];
  let at = base;
  const off = (k: number): number => (base < 0 ? -1 : k);
  for (const run of runs) {
    const cps = [...run.s];
    const mark = run.mark ?? undefined;
    if (run.t === 'math') {
      const c0 = off(at);
      const c1 = off(at + cps.length);
      segs.push({ kind: 'math', from: chars.length, to: chars.length + 1, s: run.s, box: m.math(run.s, size, false), c0, c1, ...(mark ? { mark } : {}) });
      chars.push(OBJ);
      src.push(c0);
      srcEnd.push(c1);
      at += cps.length;
      continue;
    }
    let seg = segs[segs.length - 1];
    if (!seg || seg.kind !== 'text' || seg.mark !== mark) {
      seg = { kind: 'text', from: chars.length, to: chars.length, s: '', c0: -1, c1: -1, ...(mark ? { mark } : {}) };
      segs.push(seg);
    }
    for (let i = 0; i < cps.length; ) {
      let j = i + 1;
      if (/^\s$/u.test(cps[i]!)) while (j < cps.length && /^\s$/u.test(cps[j]!)) j++;
      chars.push(j > i + 1 || /^\s$/u.test(cps[i]!) ? ' ' : cps[i]!);
      src.push(off(at + i));
      srcEnd.push(off(at + j));
      i = j;
    }
    at += cps.length;
    seg.to = chars.length;
  }
  const kept = segs.filter((s) => s.to > s.from);
  const prefix = new Array<number>(chars.length + 1).fill(0);
  let acc = 0;
  for (const seg of kept) {
    if (seg.kind === 'math') {
      acc += seg.box!.w;
      prefix[seg.to] = q100(acc);
      continue;
    }
    seg.s = chars.slice(seg.from, seg.to).join('');
    seg.c0 = src[seg.from]!;
    seg.c1 = srcEnd[seg.to - 1]!;
    const pw = prefixWidths(m, seg.s, size);
    for (let i = 1; i <= seg.to - seg.from; i++) prefix[seg.from + i] = q100(acc + pw[i]!);
    acc += pw[seg.to - seg.from]!;
  }
  return { chars, src, srcEnd, segs: kept, prefix };
}

interface Flow {
  lines: Line[];
  /** reveal units (windows not assigned yet: `u0 = u1 = weight`) */
  units: InkUnit[];
  /** y under the last line */
  y: number;
  right: number;
}

/** Glyph runs of a formula as px intervals inside a fragment of width `w` starting at `x`. */
function mathUnits(tex: string, display: boolean, x: number, w: number): { x0: number; x1: number }[] {
  const m = typesetMath(tex, display);
  const k = m.w > 0 ? w / m.w : 0;
  const runs = m.glyphRuns.length ? m.glyphRuns : [{ x0: 0, x1: m.w, y0: 0, y1: m.h + m.d }];
  return runs.map((r) => ({ x0: q100(x + r.x0 * k), x1: q100(x + r.x1 * k) }));
}

/**
 * Lines of `runs` at `size`, left end `x0`, first line top at `y0`; `lineAt`: index of the first line in
 * the block (units point at block lines).
 */
function flowRuns(runs: Run[], size: number, inner: number, m: Measurer, x0: number, y0: number, base = 0, lineAt = 0): Flow {
  const sh = shape(runs, size, m, base);
  const { chars, prefix, segs } = sh;
  const spans = inkUnits(chars);
  const { lineH, base: baseOff } = lineBox(size);
  const lines: Line[] = [];
  const units: InkUnit[] = [];
  let y = y0;
  let right = 0;
  const brk = bindFormulas(breakPoints(chars, { units: spans }), chars, segs);
  for (const ln of breakLines(chars, prefix, inner, { units: spans, brk })) {
    const frags: Frag[] = [];
    const starts: number[] = [];
    let asc = baseOff;
    let desc = lineH - baseOff;
    const xOf = (i: number): number => x0 + prefix[i]! - prefix[ln.from]!;
    for (const seg of segs) {
      const a = Math.max(seg.from, ln.from);
      const b = Math.min(seg.to, ln.inkTo);
      if (a >= b) continue;
      if (seg.kind === 'math') {
        asc = Math.max(asc, seg.box!.h);
        desc = Math.max(desc, seg.box!.d);
        frags.push({ kind: 'math', s: seg.s, x: q100(xOf(a)), w: q100(seg.box!.w), u0: 0, u1: 0, c0: seg.c0, c1: seg.c1, ...(seg.mark ? { mark: seg.mark } : {}) });
      } else {
        const c0 = sh.src[a]!;
        const c1 = sh.srcEnd[b - 1]!;
        const f: Frag = { kind: 'text', s: chars.slice(a, b).join(''), x: q100(xOf(a)), w: q100(prefix[b]! - prefix[a]!), u0: 0, u1: 0, c0, c1, ...(seg.mark ? { mark: seg.mark } : {}) };
        const offs = sh.src.slice(a, b);
        if (c0 >= 0 && (c1 - c0 !== offs.length || offs.some((v, j) => v !== c0 + j))) f.offs = offs;
        frags.push(f);
      }
      starts.push(a);
    }
    // units, frag by frag in writing order: text units split at fragment ends, a formula by glyph runs
    frags.forEach((f, fi) => {
      const fa = starts[fi]!;
      if (f.kind === 'math') {
        mathUnits(f.s, false, f.x, f.w).forEach((r, k) => units.push({ kind: 'math', line: lineAt + lines.length, frag: fi, i0: k, i1: k + 1, x0: r.x0, x1: r.x1, u0: 0, u1: 0 }));
        return;
      }
      const fb = fa + [...f.s].length;
      for (const u of spans) {
        const a = Math.max(u.from, fa);
        const b = Math.min(u.to, fb);
        if (a < b) units.push({ kind: u.kind, line: lineAt + lines.length, frag: fi, i0: a - fa, i1: b - fa, x0: q100(xOf(a)), x1: q100(xOf(b)), u0: 0, u1: 0 });
      }
    });
    asc = q4(asc);
    desc = q4(desc);
    const end = frags.length ? frags[frags.length - 1]!.x + frags[frags.length - 1]!.w : x0;
    right = Math.max(right, end);
    lines.push({ y: q4(y + asc), frags, asc, desc });
    y = q4(y + asc + desc);
  }
  return { lines, units, y, right };
}

/** Weight of a unit in the block's reveal (REVEAL_COST: a glyph run of a formula is quicker than a word). */
const unitWeight = (u: InkUnit): number => (u.kind === 'math' ? REVEAL_COST.math : REVEAL_COST.text);

/**
 * Consecutive reveal windows inside [lo, hi]: one per unit by `REVEAL_COST`; a fragment spans its units
 * (a fragment without units, e.g. a lone punctuation mark, gets an empty window where it stands). A
 * block without any unit falls back to one window per fragment by its length.
 */
function revealWindows(lines: Line[], units: InkUnit[], lo = 0, hi = 1): void {
  const frags = lines.flatMap((ln) => ln.frags);
  if (!units.length) {
    const weights = frags.map((f) => (f.kind === 'text' ? [...f.s].length : 2));
    const total = weights.reduce((a, b) => a + b, 0) || 1;
    let acc = 0;
    frags.forEach((f, i) => {
      f.u0 = lo + ((hi - lo) * acc) / total;
      acc += weights[i]!;
      f.u1 = lo + ((hi - lo) * acc) / total;
    });
    return;
  }
  const total = units.reduce((a, u) => a + unitWeight(u), 0);
  let acc = 0;
  let k = 0;
  lines.forEach((ln, li) => {
    ln.frags.forEach((f, fi) => {
      f.u0 = lo + ((hi - lo) * acc) / total;
      while (k < units.length && units[k]!.line === li && units[k]!.frag === fi) {
        const u = units[k++]!;
        u.u0 = lo + ((hi - lo) * acc) / total;
        acc += unitWeight(u);
        u.u1 = lo + ((hi - lo) * acc) / total;
      }
      f.u1 = lo + ((hi - lo) * acc) / total;
    });
  });
}

function vetOf(item: VetMark): Pick<Block, 'vet' | 'vet_why'> {
  return item.vet ? (item.vet_why ? { vet: item.vet, vet_why: item.vet_why } : { vet: item.vet }) : {};
}

type Laid = Omit<Block, 'y'>;

function layoutText(item: Extract<BoardItem, { kind: 'text' }>, m: Measurer, o: LayoutOptions): Laid {
  if (item.role === 'term') return layoutTerm(item, m);
  const size = ROLE_SIZE[item.role];
  // a vet mark goes at the end of the last line; a conclusion's frame stands 8 px off the text
  const vetW = item.vet ? VET_MARK_W[item.vet] + (item.role === 'conclusion' ? 8 : 0) : 0;
  const inner = o.w - 2 * o.padX - vetW;
  const pad = item.role === 'conclusion' ? 9 : 2;
  const flow = flowRuns(item.runs, size, inner, m, o.padX, pad);
  revealWindows(flow.lines, flow.units);
  return { id: item.id, kind: 'text', role: item.role, size, h: q4(flow.y + pad + 2), lines: flow.lines, units: flow.units, scale: 1, right: flow.right, ...vetOf(item) };
}

/** A term card (OPS §12.2): the term on top, its explanation under it in the muted colour, a rounded frame round both. */
function layoutTerm(item: Extract<BoardItem, { kind: 'text' }>, m: Measurer): Laid {
  const size = ROLE_SIZE.term;
  const vetW = item.vet ? VET_MARK_W[item.vet] : 0;
  const inner = TERM.maxW - 2 * TERM.padX - vetW;
  const x0 = TERM.left + TERM.padX;
  const head = flowRuns(item.runs, size, inner, m, x0, TERM.padY);
  let bottom = head.y;
  const lines = [...head.lines];
  const units = [...head.units];
  let right = head.right;
  if (item.gloss?.length) {
    const g = flowRuns(item.gloss, TERM.gloss, inner, m, x0, bottom + 2, -1, lines.length);
    for (const ln of g.lines) lines.push({ ...ln, size: TERM.gloss, tone: 'dim' });
    units.push(...g.units);
    right = Math.max(right, g.right);
    bottom = g.y;
  }
  revealWindows(lines, units);
  const w = Math.min(TERM.maxW, right - x0 + 2 * TERM.padX + vetW);
  return { id: item.id, kind: 'text', role: 'term', size, h: q4(bottom + TERM.padY + 2), lines, units, scale: 1, right: TERM.left + w, card: { x: TERM.left, w }, ...vetOf(item) };
}

function layoutMath(item: Extract<BoardItem, { kind: 'math' }>, m: Measurer, o: LayoutOptions): Laid {
  // a vet mark goes right of the formula; keep the formula centred and the mark inside the column
  const vetW = item.vet ? VET_MARK_W[item.vet] : 0;
  const inner = o.w - 2 * o.padX - 2 * vetW;
  const box = m.math(item.tex, MATH_SIZE, true);
  const scale = box.w > inner ? inner / box.w : 1;
  const w = box.w * scale;
  const x = Math.max(o.padX, (o.w - w) / 2);
  const frag: Frag = { kind: 'math', s: item.tex, x, w, u0: 0, u1: 1, c0: 0, c1: [...item.tex].length };
  const units: InkUnit[] = mathUnits(item.tex, true, x, w).map((r, k) => ({ kind: 'math', line: 0, frag: 0, i0: k, i1: k + 1, x0: r.x0, x1: r.x1, u0: 0, u1: 0 }));
  const lines: Line[] = [{ y: 6 + box.h * scale, frags: [frag], asc: box.h * scale, desc: box.d * scale }];
  revealWindows(lines, units);
  return { id: item.id, kind: 'math', size: MATH_SIZE * scale, h: (box.h + box.d) * scale + 12, lines, units, scale, right: x + w, ...vetOf(item) };
}

/**
 * v0.6 choice card (OPS §13.1): the stem on top, then the option boxes, two to a row when every option
 * fits half the card, else one per row. The stem is written in the first half of the block's progress,
 * the options one after another in the second half.
 */
function layoutPoll(item: Extract<BoardItem, { kind: 'poll' }>, m: Measurer, o: LayoutOptions): Laid {
  const card = { x: o.padX, w: o.w - 2 * o.padX };
  const vetW = item.vet ? VET_MARK_W[item.vet] : 0;
  const inner = card.w - 2 * POLL.padX;
  const x0 = card.x + POLL.padX;
  const stem = flowRuns(item.stem, POLL.stem, inner - vetW, m, x0, POLL.padY);
  revealWindows(stem.lines, stem.units, 0, 0.5);
  const boxes = item.opts.map((op) => ({ op, box: m.math(op.tex, POLL.opt, false) }));
  const half = (inner - POLL.optGap) / 2;
  const cols = boxes.every(({ box }) => POLL.letter + box.w + 2 * POLL.padX <= half) ? 2 : 1;
  const ow = cols === 2 ? half : inner;
  const opts: PollBox[] = [];
  let y = stem.y + POLL.gap;
  for (let r = 0; r * cols < boxes.length; r++) {
    const row = boxes.slice(r * cols, r * cols + cols);
    const oh = Math.max(POLL.optH, ...row.map(({ box }) => box.h + box.d + 14));
    row.forEach(({ op, box }, c) => {
      const i = r * cols + c;
      const x = x0 + c * (ow + POLL.optGap);
      const scale = Math.min(1, (ow - POLL.letter - 12) / Math.max(1, box.w));
      opts.push({ letter: op.letter, tex: op.tex, x, y, w: ow, h: oh, mathX: x + POLL.letter, base: q4(y + oh / 2 + ((box.h - box.d) * scale) / 2), u0: 0.5 + (0.5 * i) / boxes.length, u1: 0.5 + (0.5 * (i + 1)) / boxes.length });
    });
    y += oh + POLL.optGap;
  }
  const h = q4((opts.length ? y - POLL.optGap : stem.y) + POLL.padY);
  return { id: item.id, kind: 'poll', size: POLL.stem, h, lines: stem.lines, units: stem.units, scale: 1, right: card.x + card.w, poll: { card, opts }, ...vetOf(item) };
}

/** v0.6: the content of each `swap` on a text / formula block, laid out like the block itself. */
function layoutSwaps(item: Extract<BoardItem, { kind: 'text' | 'math' }>, m: Measurer, o: LayoutOptions): SwapLayout[] {
  return (item.swaps ?? []).map((op): SwapLayout => {
    const vet = vetOf({ ...(op.vet ? { vet: op.vet } : {}), ...(op.vet === 'open' && op.vet_why ? { vet_why: op.vet_why } : {}) });
    // a swap writes what its block holds: words into a line of text, a formula into a formula block
    const b =
      item.kind === 'text'
        ? layoutText({ id: op.id, kind: 'text', role: item.role, runs: op.runs ?? (op.tex ? [{ t: 'math', s: op.tex }] : []), ...vet }, m, o)
        : op.tex != null
          ? layoutMath({ id: op.id, kind: 'math', tex: op.tex, ...vet }, m, o)
          : layoutText({ id: op.id, kind: 'text', role: 'derive', runs: op.runs ?? [], ...vet }, m, o);
    return { op: op.id, lines: b.lines, units: b.units ?? [], size: b.size, scale: b.scale, right: b.right, h: b.h, ...vet, ...(b.card ? { card: b.card } : {}) };
  });
}

/** Room under a figure, table or picture block for its vet mark, px. */
export const VET_ROW = 18;

/** v0.6: the spacing key of an item. */
export function spacingKey(item: Exclude<BoardItem, { kind: 'page' }>): SpacingKey {
  switch (item.kind) {
    case 'text':
      return item.role === 'quote' ? 'derive' : item.role;
    case 'math':
      return 'math';
    case 'fig':
    case 'pic':
      return 'fig';
    case 'table':
    case 'tab':
      return 'tab';
    case 'poll':
      return 'poll';
  }
}

function layoutItem(item: Exclude<BoardItem, { kind: 'page' }>, measurer: Measurer, o: LayoutOptions): Laid {
  const fixed = (h: number, extra: Partial<Block>): Laid => {
    const v = 'vet' in item ? vetOf(item) : {};
    return { id: item.id, kind: item.kind, size: 0, h: h + (v.vet ? VET_ROW : 0), lines: [], scale: 1, right: o.w, ...extra, ...v };
  };
  let b: Laid =
    item.kind === 'fig'
      ? fixed(item.h ?? o.figH, { fig: item.fig })
      : item.kind === 'table'
        ? { id: item.id, kind: 'table', fig: item.fig, table: item.table, size: 0, h: item.h ?? o.tableH, lines: [], scale: 1, right: o.w }
        : item.kind === 'tab' || item.kind === 'pic'
          ? fixed(item.h ?? o.tableH, {})
          : item.kind === 'poll'
            ? layoutPoll(item, measurer, o)
            : item.kind === 'text'
              ? layoutText(item, measurer, o)
              : layoutMath(item, measurer, o);
  if (item.kind === 'text' || item.kind === 'math') {
    if (item.swaps?.length) {
      const swaps = layoutSwaps(item, measurer, o);
      b = { ...b, h: Math.max(b.h, ...swaps.map((s) => s.h)), swaps };
    }
    if (item.tag) {
      b = { ...b, tag: item.tag };
      if (item.marks?.length) b = withGlosses({ ...b, marks: item.marks }, measurer, o);
    }
  }
  return b;
}

export function layoutColumn(items: BoardItem[], measurer: Measurer, opts: Partial<LayoutOptions> = {}): ColumnLayout {
  const o: LayoutOptions = { ...DEFAULT_LAYOUT, ...opts, spacing: opts.spacing !== undefined ? opts.spacing : opts.gap !== undefined ? null : DEFAULT_LAYOUT.spacing };
  const sp = (key: SpacingKey): readonly [number, number] => o.spacing?.[key] ?? [o.gap, 0];
  const gapBetween = (upper: SpacingKey, lower: SpacingKey): number => (o.spacing ? Math.max(sp(upper)[1], sp(lower)[0]) : o.gap);
  // every block laid out on its own first (its position does not change its shape)
  const laid = new Map<string, { b: Laid; key: SpacingKey }>();
  for (const it of items) if (it.kind !== 'page') laid.set(it.id, { b: layoutItem(it, measurer, o), key: spacingKey(it) });

  const blocks: Block[] = [];
  const pages: Page[] = [];
  /** figure name -> page of its first block */
  const figPage = new Map<string, number>();
  let page: Page = { n: 0, op: null, first: null, pins: [], h: 0 };
  let pageBlocks: Block[] = [];
  let bottom = 0;
  let lastKey: SpacingKey = 'derive';
  const close = (): void => {
    page.h = pageBlocks.length ? bottom + o.padTop : 0;
    pages.push(page);
  };
  const put = (b: Laid, key: SpacingKey): Block => {
    const above = pageBlocks.length ? gapBetween(lastKey, key) : o.padTop;
    const placed: Block = { ...b, y: (pageBlocks.length ? bottom : 0) + above, page: page.n, above };
    blocks.push(placed);
    pageBlocks.push(placed);
    bottom = placed.y + placed.h;
    lastKey = key;
    return placed;
  };
  /** the items from `i` that fit an empty page (a `page` item ends the run), for the figures to pin */
  const lookahead = (i: number): string[] => {
    const refs: string[] = [];
    let y = 0;
    let n = 0;
    let prev: SpacingKey | null = null;
    for (let j = i; j < items.length; j++) {
      const it = items[j]!;
      if (it.kind === 'page') break;
      const { b, key } = laid.get(it.id)!;
      const top = prev ? y + gapBetween(prev, key) : o.padTop;
      if (n && top + b.h + PAGE_FOOT > o.pageH && o.pageH > 0) break;
      for (const f of it.refs ?? []) if (!refs.includes(f) && !(it.kind === 'fig' && it.fig === f)) refs.push(f);
      y = top + b.h;
      prev = key;
      n++;
    }
    return refs;
  };
  const open = (i: number, op: string | null): void => {
    close();
    page = { n: page.n + 1, op, first: null, pins: [], h: 0 };
    pageBlocks = [];
    bottom = 0;
    for (const f of lookahead(i)) {
      const at = figPage.get(f);
      const fb = blocks.find((k) => k.kind === 'fig' && k.fig === f && !k.pin);
      if (at === undefined || at >= page.n || !fb) continue;
      page.pins.push(f);
      const { y: _y, page: _p, above: _a, row: _r, ...rest } = fb;
      put({ ...rest, id: `pin:${f}:${page.n}`, pin: true }, 'fig');
    }
  };
  const written = (): boolean => pageBlocks.some((k) => !k.pin);
  const indexOf = new Map(items.map((it, j) => [it.id, j] as const));
  /** v0.8: the formulas at the bottom of this page that `b` continues (its chain from the line that starts it), when
   *  they and `b` fit an empty page and something else stays on this one; else none */
  const chainAbove = (b: Laid, key: SpacingKey): Block[] => {
    const real = pageBlocks.filter((k) => !k.pin);
    const run: Block[] = [];
    for (let j = real.length - 1; j >= 0; j--) {
      const k = real[j]!;
      const it = items[indexOf.get(k.id) ?? -1];
      if (!it || it.kind !== 'math' || k.row) return [];
      run.unshift(k);
      if (!continues(it.tex)) break;
    }
    const head = items[indexOf.get(run[0]?.id ?? '') ?? -1];
    if (!run.length || run.length === real.length || head?.kind !== 'math' || continues(head.tex)) return [];
    let y = o.padTop;
    let prev: SpacingKey | null = null;
    for (const k of [...run.map((r) => laid.get(r.id)!), { b, key }]) {
      y += (prev ? gapBetween(prev, k.key) : 0) + k.b.h;
      prev = k.key;
    }
    return y + PAGE_FOOT <= o.pageH ? run : [];
  };

  items.forEach((item, i) => {
    if (item.kind === 'page') {
      if (written()) open(i + 1, item.id);
      else if (page.n > 0 || blocks.length) page.op ??= item.id;
      return;
    }
    const { b, key } = laid.get(item.id)!;
    // a term card goes beside the card before it when the row has room (OPS §12.2)
    const prev = pageBlocks[pageBlocks.length - 1];
    if (b.card && prev?.card && !prev.pin && prev.card.x + prev.card.w + TERM.gap + b.card.w <= TERM.left + TERM.maxW) {
      const dx = prev.card.x + prev.card.w + TERM.gap - b.card.x;
      const shift = (lines: Line[]): Line[] => lines.map((ln) => ({ ...ln, frags: ln.frags.map((f) => ({ ...f, x: f.x + dx })) }));
      const moved: Block = {
        ...b,
        y: prev.y,
        page: page.n,
        above: prev.above ?? o.padTop,
        card: { x: b.card.x + dx, w: b.card.w },
        right: b.right + dx,
        lines: shift(b.lines),
        units: b.units?.map((u) => ({ ...u, x0: u.x0 + dx, x1: u.x1 + dx })),
        glosses: b.glosses?.map((n) => ({ ...n, x: n.x + dx })),
      };
      if (!moved.glosses) delete moved.glosses;
      const row = prev.row ?? prev.id;
      const members = pageBlocks.filter((k) => (k.row ?? k.id) === row && k.y === prev.y);
      const h = Math.max(moved.h, ...members.map((k) => k.h));
      for (const k of members) {
        k.row = row;
        k.h = h;
      }
      const placed = { ...moved, row, h };
      blocks.push(placed);
      pageBlocks.push(placed);
      bottom = prev.y + h;
      lastKey = key;
      return;
    }
    // a full page: the block starts the next one, unless it would not fit an empty page either (OPS §4.7).
    // v0.8 (integration): a formula that continues the one above it (`= …`, `\approx …`) takes that chain along to
    // the new page, so a page never starts with a bare `= −1/2` whose left side is on the page before
    if (o.pageH > 0 && written()) {
      const top = bottom + gapBetween(lastKey, key);
      if (top + b.h + PAGE_FOOT > o.pageH && o.padTop + b.h + PAGE_FOOT <= o.pageH) {
        const chain = item.kind === 'math' && continues(item.tex) ? chainAbove(b, key) : [];
        if (chain.length) {
          for (const k of chain) {
            blocks.splice(blocks.indexOf(k), 1);
            pageBlocks.splice(pageBlocks.indexOf(k), 1);
          }
          const last = pageBlocks[pageBlocks.length - 1];
          bottom = last ? last.y + last.h : 0;
          lastKey = last ? (laid.get(last.id)?.key ?? 'fig') : lastKey;
          open(indexOf.get(chain[0]!.id)!, null);
          for (const k of chain) {
            const again = laid.get(k.id)!;
            const moved = put(again.b, again.key);
            page.first ??= moved.id;
          }
        } else open(i, null);
      }
    }
    const placed = put(b, key);
    page.first ??= placed.id;
    if (placed.kind === 'fig' && placed.fig && !figPage.has(placed.fig)) figPage.set(placed.fig, page.n);
  });
  close();
  return { w: o.w, h: Math.max(0, ...pages.map((p) => p.h)), blocks, pages };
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
