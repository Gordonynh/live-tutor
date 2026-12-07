import { BOARD_FONT } from './board';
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

/** Every character a lesson can write on the board (for `loadBoardFont`). */
export function boardText(lesson: { stanzas: { utts: { ops: { k: string; runs?: { t: string; s: string }[] }[] }[] }[]; qas: { utts: { ops: { k: string; runs?: { t: string; s: string }[] }[] }[] }[] }): string {
  const chars = new Set<string>();
  for (const group of [...lesson.stanzas, ...lesson.qas])
    for (const utt of group.utts)
      for (const op of utt.ops) for (const run of op.runs ?? []) if (run.t === 'text') for (const ch of run.s) chars.add(ch);
  return [...chars].join('') || '字';
}
