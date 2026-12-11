import { BOARD_FONT } from './font';
import { MEASURE_CACHE, estimateMeasurer, prefixWidths, q100, type Measurer } from './layout';

/** What `contextMeasurer` needs of a 2D canvas context. */
export interface TextContext {
  font: string;
  measureText(s: string): { width: number };
}

/**
 * v0.6 (OPS §5.5) text metrics from a 2D context: widths and prefix widths (per grapheme cluster, so
 * kerning and ligatures count), rounded to 0.01 px, in an LRU cache of `MEASURE_CACHE` entries keyed by
 * size and text. `ready(font, text)` says whether the font is loaded (`document.fonts.check`); a result
 * measured while it was not is measured again once it is, so the layout corrects itself when the
 * web font arrives. Formulas are measured by MathJax (`estimateMeasurer.math`).
 */
export function contextMeasurer(ctx: TextContext, ready: (font: string, text: string) => boolean = () => true, limit = MEASURE_CACHE): Measurer & { cache: Map<string, { v: number | number[]; ready: boolean }> } {
  const cache = new Map<string, { v: number | number[]; ready: boolean }>();
  const fontOf = (size: number): string => `${size}px ${BOARD_FONT}`;
  function get<T extends number | number[]>(key: string, font: string, text: string, measure: () => T): T {
    let now = true;
    try {
      now = ready(font, text);
    } catch {
      now = true;
    }
    const hit = cache.get(key);
    cache.delete(key);
    if (hit && (hit.ready || !now)) {
      cache.set(key, hit); // most recently used goes last
      return hit.v as T;
    }
    ctx.font = font;
    const v = measure();
    cache.set(key, { v, ready: now });
    if (cache.size > limit) cache.delete(cache.keys().next().value!);
    return v;
  }
  const m: Measurer & { cache: typeof cache } = {
    cache,
    text: (s, size) => get(`w|${size}|${s}`, fontOf(size), s, () => q100(ctx.measureText(s).width)),
    prefix: (s, size) => get(`p|${size}|${s}`, fontOf(size), s, () => prefixWidths({ text: (t) => ctx.measureText(t).width, math: estimateMeasurer.math }, s, size)),
    math: estimateMeasurer.math,
  };
  return m;
}

/**
 * Text metrics from a 2D canvas with the board font (`contextMeasurer` with `document.fonts.check`).
 * Without a canvas (jsdom, Node) it falls back to the estimate.
 */
export function canvasMeasurer(): Measurer {
  let ctx: CanvasRenderingContext2D | null = null;
  try {
    ctx = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null;
  } catch {
    ctx = null;
  }
  if (!ctx) return estimateMeasurer;
  const fonts = typeof document !== 'undefined' ? document.fonts : undefined;
  return contextMeasurer(ctx, (font, text) => (fonts ? fonts.check(font, text) : true));
}

/** v0.6: resolves once the fonts that are loading have arrived (after `loadBoardFont`); immediately without `document.fonts`. */
export async function fontsReady(): Promise<void> {
  if (typeof document === 'undefined' || !document.fonts) return;
  try {
    await document.fonts.ready;
  } catch {
    /* nothing to wait for */
  }
}

/** Loads the board font subsets needed for `text` (the web font is split by unicode-range). */
export async function loadBoardFont(text: string): Promise<void> {
  if (typeof document === 'undefined' || !document.fonts) return;
  try {
    await Promise.all([document.fonts.load(`24px ${BOARD_FONT}`, text), document.fonts.load(`700 24px ${BOARD_FONT}`, text)]);
  } catch {
    /* fall back to the system kai / serif font */
  }
}

type RunsLike = { t: string; s: string }[] | null | undefined;
interface OpLike {
  k: string;
  runs?: RunsLike;
  /** v0.5: a term's explanation, a line mark's comment */
  gloss?: RunsLike;
  /** v0.5: the cells of a tab */
  rows?: RunsLike[][];
  /** v0.6: the stem of a choice card */
  stem?: RunsLike;
  vet?: string | null;
}
interface LessonLike {
  stanzas: { utts: { ops: OpLike[] }[] }[];
  qas: { utts: { ops: OpLike[] }[] }[];
  /** v0.6: the poll sentences the page has (ask, hint) */
  polls?: { ask?: { ops: OpLike[] }[]; hint?: { ops: OpLike[] }[] }[];
  /** v0.5: diagram labels are written in the board font too */
  figs?: Record<string, { kind: string; items?: Record<string, { label?: RunsLike }> }>;
}

/** Every character a lesson can write on the board (for `loadBoardFont`). */
export function boardText(lesson: LessonLike): string {
  const chars = new Set<string>();
  const add = (runs: RunsLike): void => {
    for (const run of runs ?? []) if (run.t === 'text') for (const ch of run.s) chars.add(ch);
  };
  let extra = '';
  const polls = (lesson.polls ?? []).map((p) => ({ utts: [...(p.ask ?? []), ...(p.hint ?? [])] }));
  for (const group of [...lesson.stanzas, ...lesson.qas, ...polls])
    for (const utt of group.utts)
      for (const op of utt.ops) {
        add(op.runs);
        add(op.gloss);
        add(op.stem);
        for (const row of op.rows ?? []) for (const cell of row) add(cell);
        if (op.vet) extra = '已核验未核验';
      }
  for (const fig of Object.values(lesson.figs ?? {}))
    if (fig.kind === 'diagram') {
      extra += '示意';
      for (const item of Object.values(fig.items ?? {})) add(item.label);
    }
  for (const ch of extra) chars.add(ch);
  return [...chars].join('') || '字';
}
