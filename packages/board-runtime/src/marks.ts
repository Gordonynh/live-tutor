// v0.5 marks on written blocks (docs/V05-ARCH.md §2.3, §2.4.5, §4.2 "行内标注"):
//
//   inline emphasis   `Run.mark` of a jot: stress = the accent colour (drawn by the board),
//                     shade / ring / rule = a hand-drawn stroke over the characters (OPS §5.8)
//   line marks        `OpLineMark`: the same strokes over a code-point range of a `#tag` block,
//                     drawn in the op's own time, with an optional comment beside it
//   vet marks         `Op.vet`: a small green tick (已核验) or a grey 未核验 at the end of the block
//
// Geometry is pure (block layout + measurer → `MarkPath[]`); the strokes reuse `MarkPath` and the
// dash reveal of the material marks (material.ts), seeded so the wobble never changes between frames.
import rough from 'roughjs';
import type { BoardVet, MarkStyle, OpLineMark, VetWhy } from '@lt/contracts';
import { BOARD_FONT } from './font';
import { estimateMeasurer, lineMetrics, spanBoxes, type Block, type Frag, type Measurer, type SpanBox } from './layout';
import type { MarkPath } from './material';
import { clamp, clamp01, esc, f2, hashSeed } from './util';

/** Stroke colour of each emphasis style (stress: the colour of the characters themselves). */
export const EMPHASIS_COLORS: Record<MarkStyle, string> = { stress: '#1c6fd1', shade: '#ffd43b', ring: '#e03131', rule: '#1c6fd1' };
/** Emphasis on a line that is itself blue (a live answer) turns amber, so it still stands out. */
export const EMPHASIS_ALT = '#f08c00';

/** The colour of an emphasis style on a line written in `lineColor`. */
export function emphasisColor(style: MarkStyle, lineColor: string): string {
  const c = EMPHASIS_COLORS[style];
  return c.toLowerCase() === lineColor.toLowerCase() ? EMPHASIS_ALT : c;
}

export const VET_COLORS: Record<BoardVet, string> = { ok: '#2b8a3e', open: '#868e96' };
export const VET_TEXT: Record<BoardVet, string> = { ok: '已核验', open: '未核验' };
/** Hover / screen-reader text of each reason a block is open (V05 §2.4.5). */
export const VET_WHY_ZH: Record<VetWhy, string> = {
  parse: '式子没能解析',
  unbound: '有没定义的量',
  timeout: '核验超时',
  text: '文字推理，无法机检',
  needs_check: '可能有增根，需要检验',
  premise: '前一步没能核对，这一步只保证由它推出',
  unit: '含单位，暂不核对',
  plot: '图里的函数没能和演算对上',
  model: '两次独立理解题目得到的答案不一致',
};

/** What hovering a vet mark (or a screen reader) says. */
export function vetLabel(vet: BoardVet, why?: VetWhy | null): string {
  return vet === 'open' && why ? `${VET_TEXT.open}：${VET_WHY_ZH[why]}` : VET_TEXT[vet];
}

/** Size of the vet mark glyphs, px. */
export const VET_SIZE = 12;

/** Markup of a vet mark with its left end at `x` and its baseline at `y`. */
export function vetMarkSvg(vet: BoardVet, why: VetWhy | null | undefined, x: number, y: number, opacity = 1): string {
  if (opacity <= 0) return '';
  const label = esc(vetLabel(vet, why));
  const s = VET_SIZE;
  const body =
    vet === 'ok'
      ? `<path d="M${f2(x)} ${f2(y - s * 0.42)}L${f2(x + s * 0.36)} ${f2(y - s * 0.08)}L${f2(x + s)} ${f2(y - s * 0.86)}" fill="none" stroke="${VET_COLORS.ok}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`
      : `<text x="${f2(x)}" y="${f2(y)}" font-size="${s}" fill="${VET_COLORS.open}" style="font-family:${esc(BOARD_FONT)};white-space:pre">${VET_TEXT.open}</text>`;
  return `<g data-vet="${vet}" role="img" aria-label="${label}" opacity="${f2(opacity)}"><title>${label}</title>${body}</g>`;
}

// ---------- strokes ----------

const gen = rough.generator();

/** The box a stroke goes round / under / over, with the ring's side room. */
export interface MarkBox {
  x: number;
  w: number;
  top: number;
  h: number;
  /** room left / right of the characters inside a ring (default 9) */
  padL?: number;
  padR?: number;
}

/**
 * Hand-drawn strokes of one emphasis over a box (OPS §5.8): shade = a translucent highlighter band
 * under the characters (x − 3 … x + w + 3, h + 2 tall); ring = an ellipse as wide as the box plus
 * its side room and 8 px taller than the line, drawn twice; rule = a line under the box whose end
 * is 1 px lower. Stress has no stroke (the characters change colour): [].
 */
export function markBoxPaths(style: MarkStyle, box: MarkBox, seed: number, color = EMPHASIS_COLORS[style]): MarkPath[] {
  const paths = (d: ReturnType<typeof gen.line>, width: number, opacity: number, cap: MarkPath['cap']): MarkPath[] =>
    d.sets.filter((s) => s.type === 'path').map((s) => ({ d: gen.opsToPath(s, 2), stroke: color, width, opacity, cap }));
  const { x, w, top, h } = box;
  switch (style) {
    case 'shade':
      return paths(gen.line(x - 3, top + h / 2, x + w + 3, top + h / 2, { seed, roughness: 0.4, bowing: 0.3, disableMultiStroke: true }), h + 2, 0.55, 'butt');
    case 'ring': {
      const [l, r] = [box.padL ?? 9, box.padR ?? 9];
      const W = w + l + r;
      return paths(gen.ellipse(x - l + W / 2, top + h / 2, W, h + 8, { seed, roughness: 1.3, bowing: 1.5, curveFitting: 0.95 }), 2, 0.9, 'round');
    }
    case 'rule':
      return paths(gen.line(x, top + h - 2, x + w, top + h - 1, { seed, roughness: 1.6, bowing: 2, disableMultiStroke: true }), 2, 0.9, 'round');
    case 'stress':
      return [];
  }
}

/** Markup of mark strokes, drawn from their start: `p` = 0 nothing, 1 complete (same reveal as `markSvg`). */
export function markPathsSvg(paths: readonly MarkPath[], p: number, extra = ''): string {
  if (p <= 0) return '';
  const off = f2(1 - (1 - (1 - clamp01(p)) ** 3));
  return paths
    .map((m) => `<path d="${m.d}" fill="none" stroke="${m.stroke}" stroke-width="${f2(m.width)}" stroke-opacity="${m.opacity}" stroke-linecap="${m.cap}" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${off}"${extra}/>`)
    .join('');
}

// ---------- inline emphasis ----------

/** One inline annotation of a text block: frags of the same style next to each other on one line. */
export interface Annot extends MarkBox {
  style: Exclude<MarkStyle, 'stress'>;
  /** index into `block.lines` */
  line: number;
  /** block progress at which its stroke starts and is complete (RENDER §17.6) */
  u0: number;
  u1: number;
  paths: MarkPath[];
}

/** Reveal units of a fragment: a character of text, a formula as one. */
const units = (f: Frag): number => (f.kind === 'text' ? Math.max(1, [...f.s].length) : 1);

/**
 * The shade / ring / rule annotations of a block's emphasised runs, merged per line (OPS §5.8). A
 * ring takes up to 9 px of side room, less when a space is next to it (it may eat into the space,
 * not into the next word). An annotation is drawn in the time of one reveal unit after the unit it
 * ends on is written; with the block's last unit, together with it. Seed: `block.id + "#" + r`.
 */
export function inlineAnnots(block: Pick<Block, 'id' | 'kind' | 'size' | 'lines'>, lineColor = '#1f2a44', m: Measurer = estimateMeasurer): Annot[] {
  const out: Annot[] = [];
  const all = block.lines.flatMap((ln) => ln.frags);
  const lastFrag = all[all.length - 1];
  block.lines.forEach((ln, li) => {
    const size = ln.size ?? block.size;
    let chain: { style: Annot['style']; from: number; to: number } | null = null;
    const flush = (): void => {
      if (!chain) return;
      const [first, last] = [ln.frags[chain.from]!, ln.frags[chain.to]!];
      const [prev, next] = [ln.frags[chain.from - 1], ln.frags[chain.to + 1]];
      const space = m.text(' ', size);
      const room = (c: string | undefined): number => (c !== undefined && /\s/.test(c) ? clamp(space - 2, 2, 9) : 9);
      const box = lineBox(block, li, first.x, last.x + last.w);
      const unit = (last.u1 - last.u0) / units(last);
      const [u0, u1] = last === lastFrag ? [last.u1 - unit, last.u1] : [last.u1, last.u1 + unit];
      const r = out.length;
      const style = chain.style;
      const mb: MarkBox = { ...box, padL: room(prev ? [...prev.s].pop() : undefined), padR: room(next ? next.s[0] : undefined) };
      out.push({ style, line: li, ...mb, u0, u1, paths: markBoxPaths(style, mb, hashSeed(`${block.id}#${r}`), emphasisColor(style, lineColor)) });
      chain = null;
    };
    ln.frags.forEach((f, k) => {
      const style = f.mark && f.mark !== 'stress' ? f.mark : null;
      if (chain && style === chain.style && k === chain.to + 1) chain.to = k;
      else {
        flush();
        if (style) chain = { style, from: k, to: k };
      }
    });
    flush();
  });
  return out;
}

/** Ink box of the part [x0, x1] of line `li`: the line's ascent and descent as the layout counted them. */
function lineBox(block: Pick<Block, 'kind' | 'size' | 'lines'>, li: number, x0: number, x1: number): MarkBox {
  const ln = block.lines[li]!;
  const { asc, desc } = lineMetrics(block, ln);
  return { x: x0, w: x1 - x0, top: ln.y - asc, h: asc + desc };
}

/** Progress of an annotation's stroke at block progress `p`. */
export const annotProgress = (a: Pick<Annot, 'u0' | 'u1'>, p: number): number => (a.u1 > a.u0 ? clamp01((p - a.u0) / (a.u1 - a.u0)) : p >= a.u1 ? 1 : 0);

// ---------- line marks ----------

export interface LineMarkGeom {
  /** the boxes of the marked range, one per line (the whole block when the range is empty or outside it) */
  boxes: SpanBox[];
  paths: MarkPath[];
}

/** Geometry of an `OpLineMark` on the block of its tag. Seed: `op.id + "/" + box`. */
export function lineMarkGeom(block: Pick<Block, 'kind' | 'size' | 'lines'>, op: Pick<OpLineMark, 'id' | 'c0' | 'c1' | 'style'>, m: Measurer = estimateMeasurer, lineColor = '#1f2a44'): LineMarkGeom {
  let boxes = spanBoxes(block, op.c0, op.c1, m);
  if (!boxes.length) boxes = spanBoxes(block, 0, Number.MAX_SAFE_INTEGER, m);
  const color = emphasisColor(op.style, lineColor);
  const paths = boxes.flatMap((b, i) => markBoxPaths(op.style, { x: b.x, w: b.w, top: b.top, h: b.h, padL: 6, padR: 6 }, hashSeed(`${op.id}/${i}`), color));
  return { boxes, paths };
}
