// boardLint (v0.6, docs/V05-ARCH.md §4.2, §9.2 WP6-M; OPS §6.7, §16; TEACH §19.4): lay a compiled lesson out
// once, the way the board will, and report what the student would see badly. Runs at prep time in Node
// (`scripts/board-lint.mjs`), after the script compiled and before it is voiced; `prep/toolchain.py` maps every
// problem back to the script line of its op and sends it into the repair loop. There is no runtime report.
//
//   math_failed  MathJax cannot typeset a formula (the board would show its source in monospace)
//   math_scale   a display formula (or a swap's new formula, or a choice option) must shrink below 0.6 to fit
//   tab_shrink   a `tab` cell's text must shrink below 0.8 of its size because one piece is wider than its column
//   unit_wide    one piece that cannot be broken (a reveal unit: a Latin word or number; or an inline formula,
//                which line breaking keeps whole) is wider than the column, so it runs past the right edge
//
// Pure and deterministic: the widths come from `estimateMeasurer` (no DOM, no fonts), formulas from the same
// MathJax build as the board. Only the stanzas, the polls and the qa branches of `lesson` are read; nothing
// is written anywhere.
import type { Lesson, Op, Run, Utt } from '@lt/contracts';
import { DEFAULT_LAYOUT, POLL, collectItems, estimateMeasurer, layoutColumn, type Block, type BoardItem, type ColumnLayout, type LayoutOptions, type Line, type Measurer } from './layout';
import { typesetMath } from './typeset';
import { TAB_CELL, tabGeom } from './figs/tab';

export type LintCode = 'math_failed' | 'math_scale' | 'tab_shrink' | 'unit_wide';

/** Limits of the checks (V05-ARCH §9.2 WP6-M). */
export const LINT_LIMITS = { mathScale: 0.6, tabShrink: 0.8 } as const;

/** Longest `what` in a problem, code points. */
export const LINT_WHAT = 60;

export interface LintProblem {
  /** id of the op at fault: the formula / text / tab / swap op, or the choice card */
  op: string;
  code: LintCode;
  /** math_scale: the scale; tab_shrink: cell size ÷ normal size; unit_wide: width in px; math_failed: 0 */
  value: number;
  /** the limit the value broke: 0.6, 0.8, or the column's inner width in px (math_failed: 0) */
  limit: number;
  /** the formula, word, cell or option at fault (clipped to `LINT_WHAT` code points) */
  what: string;
  /** tab_shrink: [row, column] of the cell, 0-based (row 0 is the head row) */
  cell?: [number, number];
  /** math_scale of a choice option: its letter */
  letter?: string;
}

export interface LintReport {
  lesson: string;
  problems: LintProblem[];
  /** board blocks laid out (main column and qa answers together) */
  blocks: number;
  /** pages of the main column at `pageH` */
  pages: number;
}

export interface LintOptions {
  measurer: Measurer;
  /** page height of the main column (V06-H: lint lays out with 1600) */
  pageH: number;
}

const clip = (s: string): string => {
  const cps = [...s];
  return cps.length > LINT_WHAT ? cps.slice(0, LINT_WHAT - 1).join('') + '…' : s;
};
const r3 = (v: number): number => Math.round(v * 1000) / 1000;
const runsText = (runs: readonly Run[]): string => runs.map((r) => (r.t === 'math' ? `$${r.s}$` : r.s)).join('');

/**
 * The sentences in the order the board writes them: each stanza, then the polls that follow it (ask, hint,
 * right, reveal: only one of right / reveal is ever played, but both are checked). Polls whose stanza is
 * missing go last. qa branches are returned apart: each is written into its own answer box.
 */
export function lintTracks(lesson: Pick<Lesson, 'stanzas' | 'qas' | 'polls'>): { main: Utt[]; qas: Utt[][] } {
  const main: Utt[] = [];
  const polls = lesson.polls ?? [];
  const done = new Set<string>();
  const pollUtts = (p: (typeof polls)[number]): Utt[] => [...p.ask, ...p.hint, ...(p.right ?? []), ...(p.reveal ?? [])];
  for (const st of lesson.stanzas) {
    main.push(...st.utts);
    for (const p of polls)
      if (p.after === st.id && !done.has(p.id)) {
        done.add(p.id);
        main.push(...pollUtts(p));
      }
  }
  for (const p of polls) if (!done.has(p.id)) main.push(...pollUtts(p));
  return { main, qas: lesson.qas.map((q) => q.utts) };
}

/** Every TeX string an op carries, with whether the board typesets it as a display formula. */
export function opTex(op: Op): { tex: string; display: boolean }[] {
  const out: { tex: string; display: boolean }[] = [];
  const walk = (v: unknown, key: string | null): void => {
    if (typeof v === 'string') {
      if (key !== null && /^(tex|xtex|ytex|lo_tex|hi_tex)$/.test(key) && v.trim()) out.push({ tex: v, display: key === 'tex' && (op.k === 'math' || op.k === 'swap') });
      return;
    }
    if (Array.isArray(v)) {
      for (const x of v) walk(x, null);
      return;
    }
    if (v && typeof v === 'object') {
      const o = v as Record<string, unknown>;
      if (o.t === 'math' && typeof o.s === 'string') {
        if (o.s.trim()) out.push({ tex: o.s, display: false });
        return;
      }
      for (const [k, x] of Object.entries(o)) walk(x, k);
    }
  };
  walk(op, null);
  return out;
}

/** The widest unbreakable pieces of laid-out lines that do not fit `inner`: text units and whole inline formulas. */
function wideUnits(lines: readonly Line[], units: Block['units'], inner: number): { w: number; what: string }[] {
  const out: { w: number; what: string }[] = [];
  for (const u of units ?? []) {
    if (u.kind === 'math') continue; // a glyph run is part of a formula: the formula is checked whole below
    const w = u.x1 - u.x0;
    if (w > inner + 0.5) out.push({ w, what: [...lines[u.line]!.frags[u.frag]!.s].slice(u.i0, u.i1).join('') });
  }
  for (const ln of lines) for (const f of ln.frags) if (f.kind === 'math' && f.w > inner + 0.5) out.push({ w: f.w, what: `$${f.s}$` });
  return out;
}

function checkBlocks(layout: ColumnLayout, items: Map<string, BoardItem>, o: LayoutOptions, add: (p: LintProblem) => void): void {
  const inner = o.w - 2 * o.padX;
  for (const b of layout.blocks) {
    if (b.pin) continue;
    const item = items.get(b.id);
    if (b.kind === 'math' && b.scale < LINT_LIMITS.mathScale) add({ op: b.id, code: 'math_scale', value: r3(b.scale), limit: LINT_LIMITS.mathScale, what: item?.kind === 'math' ? item.tex : '' });
    if (b.kind === 'text' || b.kind === 'poll') for (const u of wideUnits(b.lines, b.units, inner)) add({ op: b.id, code: 'unit_wide', value: r3(u.w), limit: inner, what: u.what });
    for (const s of b.swaps ?? []) {
      const op = item && 'swaps' in item ? item.swaps?.find((x) => x.id === s.op) : undefined;
      if (b.kind === 'math' && s.scale < LINT_LIMITS.mathScale) add({ op: s.op, code: 'math_scale', value: r3(s.scale), limit: LINT_LIMITS.mathScale, what: op?.tex ?? '' });
      if (s.lines.some((ln) => ln.frags.some((f) => f.kind === 'text')) || b.kind === 'text')
        for (const u of wideUnits(s.lines, s.units, inner)) add({ op: s.op, code: 'unit_wide', value: r3(u.w), limit: inner, what: u.what });
    }
    if (b.kind === 'poll' && b.poll)
      for (const box of b.poll.opts) {
        const m = typesetMath(box.tex, false);
        const scale = Math.min(1, (box.w - POLL.letter - 12) / Math.max(1, m.w * POLL.opt));
        if (scale < LINT_LIMITS.mathScale) add({ op: b.id, code: 'math_scale', value: r3(scale), limit: LINT_LIMITS.mathScale, what: box.tex, letter: box.letter });
      }
  }
}

function checkTabs(items: readonly BoardItem[], add: (p: LintProblem) => void): void {
  for (const it of items) {
    if (it.kind !== 'tab') continue;
    // When the columns' minimums overflow the table, every column is scaled down and narrow cells shrink as
    // much as the wide one: report the table once, at its worst size, naming the cell that is widest at
    // full size (the one to shorten).
    const g = tabGeom(it);
    let worst = 1;
    let culprit: { r: number; c: number; w: number } | null = null;
    g.cells.forEach((row, r) =>
      row.forEach((cell, c) => {
        const k = cell.size / (it.style === 'pair' && r === 0 ? TAB_CELL + 2 : TAB_CELL);
        if (k >= LINT_LIMITS.tabShrink) return;
        worst = Math.min(worst, k);
        const full = cell.w / k;
        if (!culprit || full > culprit.w) culprit = { r, c, w: full };
      }),
    );
    const at = culprit as { r: number; c: number } | null;
    if (at) add({ op: it.id, code: 'tab_shrink', value: r3(worst), limit: LINT_LIMITS.tabShrink, what: runsText(it.rows[at.r]?.[at.c] ?? []), cell: [at.r, at.c] });
  }
}

/**
 * Lays `lesson` out with `estimateMeasurer` (main column at page height 1600, every qa branch in an answer box
 * like the board's) and returns its problems, one per (op, code, cell / letter), the worst value kept, in
 * board order.
 */
export function boardLint(lesson: Pick<Lesson, 'id' | 'stanzas' | 'qas' | 'polls'>, opts: Partial<LintOptions> = {}): LintReport {
  const m = opts.measurer ?? estimateMeasurer;
  const found = new Map<string, LintProblem>();
  const add = (p: LintProblem): void => {
    const key = `${p.op}|${p.code}|${p.cell?.join(',') ?? ''}|${p.letter ?? ''}|${p.code === 'unit_wide' || p.code === 'math_failed' ? p.what : ''}`;
    const was = found.get(key);
    const worse = (a: LintProblem, b: LintProblem): boolean => (a.code === 'unit_wide' ? a.value > b.value : a.value < b.value);
    if (!was || worse(p, was)) found.set(key, { ...p, what: clip(p.what) });
  };
  const { main, qas } = lintTracks(lesson);
  // formulas MathJax cannot typeset (the same TeX is reported once per op)
  for (const utt of [...main, ...qas.flat()])
    for (const op of utt.ops) for (const { tex, display } of opTex(op)) if (typesetMath(tex, display).failed) add({ op: op.id, code: 'math_failed', value: 0, limit: 0, what: tex });
  let blocks = 0;
  let pages = 0;
  const run = (utts: Utt[], lo: Partial<LayoutOptions>): void => {
    const items = collectItems(utts);
    const o: LayoutOptions = { ...DEFAULT_LAYOUT, ...lo };
    const layout = layoutColumn(items, m, lo);
    blocks += layout.blocks.filter((b) => !b.pin).length;
    pages = Math.max(pages, layout.pages?.length ?? 1);
    checkBlocks(layout, new Map(items.map((it) => [it.id, it])), o, add);
    checkTabs(items, add);
  };
  run(main, { pageH: opts.pageH ?? 1600 });
  const mainPages = pages;
  for (const q of qas) run(q, { padTop: 6, gap: 4 });
  // board order: by sentence order of the op, then code
  const order = new Map<string, number>();
  [...main, ...qas.flat()].forEach((u) => u.ops.forEach((op) => order.has(op.id) || order.set(op.id, order.size)));
  const problems = [...found.values()].sort((a, b) => (order.get(a.op) ?? 1e9) - (order.get(b.op) ?? 1e9) || a.code.localeCompare(b.code));
  return { lesson: lesson.id, problems, blocks, pages: mainPages };
}
