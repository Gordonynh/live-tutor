import { BOARD_FONT } from './font';
import { estimateMeasurer, type Measurer } from './layout';

/**
 * Text metrics from a 2D canvas with the board font. Call after the font has loaded
 * (`loadBoardFont`); without a canvas (jsdom, Node) it falls back to the estimate.
 */
export function canvasMeasurer(): Measurer {
  let ctx: CanvasRenderingContext2D | null = null;
  try {
    ctx = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null;
  } catch {
    ctx = null;
  }
  if (!ctx) return estimateMeasurer;
  const c = ctx;
  return {
    text: (s, size) => {
      c.font = `${size}px ${BOARD_FONT}`;
      return c.measureText(s).width;
    },
    math: estimateMeasurer.math,
  };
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
  vet?: string | null;
}
interface LessonLike {
  stanzas: { utts: { ops: OpLike[] }[] }[];
  qas: { utts: { ops: OpLike[] }[] }[];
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
  for (const group of [...lesson.stanzas, ...lesson.qas])
    for (const utt of group.utts)
      for (const op of utt.ops) {
        add(op.runs);
        add(op.gloss);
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
