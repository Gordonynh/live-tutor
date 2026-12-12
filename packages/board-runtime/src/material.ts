// Marks on the uploaded page: rough.js strokes in page-pixel coordinates, revealed with
// stroke-dashoffset as a pure function of progress (MVP-ARCH §4.5).
import rough from 'roughjs';
import type { MatStyle, Quad } from '@lt/contracts';
import { clamp, clamp01, easeInOut, easeOut, f2 } from './util';

export interface MarkPath {
  d: string;
  stroke: string;
  width: number;
  opacity: number;
  cap: 'round' | 'butt';
}

export const MARK_COLORS: Record<MatStyle, string> = { rule: '#e03131', ring: '#e03131', frame: '#1c6fd1', shade: '#ffd43b', bar: '#1c6fd1' };

const gen = rough.generator();

/** Strokes for one quad of a material mark. `seed` keeps the hand-drawn wobble identical on every frame. */
export function markPaths(style: MatStyle, quad: Quad, pageW: number, pageH: number, seed: number): MarkPath[] {
  const [x0, y0, x1, y1, x2, y2, x3, y3] = quad.map((v, i) => v * (i % 2 ? pageH : pageW)) as Quad;
  const h = (Math.hypot(x3 - x0, y3 - y0) + Math.hypot(x2 - x1, y2 - y1)) / 2;
  const w = (Math.hypot(x1 - x0, y1 - y0) + Math.hypot(x2 - x3, y2 - y3)) / 2;
  const sw = clamp(h * 0.07, 2, 6);
  const stroke = MARK_COLORS[style];
  const path = (d: ReturnType<typeof gen.line>, width = sw, opacity = 0.92, cap: MarkPath['cap'] = 'round'): MarkPath[] =>
    d.sets.filter((s) => s.type === 'path').map((s) => ({ d: gen.opsToPath(s, 1), stroke, width, opacity, cap }));
  const o = { seed, roughness: 1, bowing: 0.8 };
  switch (style) {
    case 'rule': {
      const dy = h * 0.1;
      return path(gen.line(x3, y3 + dy, x2, y2 + dy, { ...o, roughness: clamp(h / 45, 0.6, 1.4) }));
    }
    case 'ring':
      return path(gen.ellipse((x0 + x2) / 2, (y0 + y2) / 2, w + h * 0.5, h * 1.36, { ...o, roughness: 0.7, curveFitting: 0.96, disableMultiStroke: false }));
    case 'frame': {
      // a little air round a line of text; a frame round a whole figure block must not grow with its height
      const pad = Math.min(h * 0.14, 12);
      return path(gen.polygon([[x0 - pad, y0 - pad], [x1 + pad, y1 - pad], [x2 + pad, y2 + pad], [x3 - pad, y3 + pad]], { ...o, roughness: 0.9 }));
    }
    case 'shade':
      // a highlighter: one wide translucent stroke through the middle of the text line
      return path(gen.line(x0, (y0 + y3) / 2, x1, (y1 + y2) / 2, { ...o, roughness: 0.4, bowing: 0.3, disableMultiStroke: true }), h * 0.82, 0.42, 'butt');
    case 'bar': {
      const dx = Math.max(10, h * 0.25);
      return path(gen.line(x0 - dx, y0, x3 - dx, y3, { ...o, roughness: 0.8 }), sw * 1.3);
    }
  }
}

export function markSvg(paths: MarkPath[], p: number): string {
  if (p <= 0) return '';
  const off = f2(1 - easeOut(clamp01(p)));
  return paths
    .map((m) => `<path d="${m.d}" fill="none" stroke="${m.stroke}" stroke-width="${f2(m.width)}" stroke-opacity="${m.opacity}" stroke-linecap="${m.cap}" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${off}"/>`)
    .join('');
}

export interface PageTransform {
  /** CSS px per page px */
  s: number;
  x: number;
  y: number;
}

/** Whole page fitted into a `cw × ch` box, centred horizontally and pinned to the top. */
export function fitPage(pageW: number, pageH: number, cw: number, ch: number): PageTransform {
  const s = Math.min(cw / pageW, ch / pageH) || 1;
  return { s, x: (cw - pageW * s) / 2, y: 0 };
}

/**
 * Transform that brings `quad` into view: zoom until it fills the box (at most `maxZoom` × the fit), never showing
 * blank edges. The zoom never goes past the page's full width: problem text runs across the page, and a view that
 * crops it left and right leaves the student with half-lines (a portrait page still zooms in up to its width).
 */
export function focusPage(quad: Quad, pageW: number, pageH: number, cw: number, ch: number, maxZoom = 1.8): PageTransform {
  const fit = fitPage(pageW, pageH, cw, ch);
  const xs = [quad[0], quad[2], quad[4], quad[6]].map((v) => v * pageW);
  const ys = [quad[1], quad[3], quad[5], quad[7]].map((v) => v * pageH);
  const [qx0, qx1, qy0, qy1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const top = Math.max(fit.s, Math.min(fit.s * maxZoom, cw / pageW));
  const s = clamp(Math.min(cw / ((qx1 - qx0) * 1.06 || 1), ch / ((qy1 - qy0) * 1.06 || 1)), fit.s, top);
  const place = (c: number, page: number, box: number): number => {
    const size = page * s;
    return size <= box ? (box - size) / 2 : clamp(box / 2 - c * s, box - size, 0);
  };
  return { s, x: place((qx0 + qx1) / 2, pageW, cw), y: pageH * s <= ch ? 0 : place((qy0 + qy1) / 2, pageH, ch) };
}

export function lerpTransform(a: PageTransform, b: PageTransform, p: number): PageTransform {
  const e = easeInOut(clamp01(p));
  return { s: a.s + (b.s - a.s) * e, x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e };
}

/** Closing punctuation never starts a row; it stays on the row before (that row may run one cell over). */
const NO_ROW_START = new Set([...'，。、；：？！）》」』”’,.;:?!)]}%']);
/** Letters, digits and operators that read as one token (II-1, aa, 2√3): a row does not break inside a short run. */
const TOKEN = /[A-Za-z0-9\-+=^_.′'√]/;

/** Fewest cells a row gets before a line wraps: shorter lines keep their own row, as written. */
const MIN_COLS = 20;

/** Wrap width for `n` characters: about 2.4 : 1 on the board (cells are cellW × rowH), at least MIN_COLS. */
export function wrapCols(n: number, cellW: number, rowH: number): number {
  return Math.max(MIN_COLS, Math.round(Math.sqrt((2.4 * rowH * n) / cellW)));
}

/** Where each character of each source line sits once long lines are wrapped: [row, col]. */
function flow(rows: string[][], cols: number): { at: [number, number][][]; nRows: number; width: number } {
  let r = 0;
  let width = 0;
  const at = rows.map((chars) => {
    const pos: [number, number][] = [];
    let start = 0; // index of the first character on the current row
    while (start < chars.length) {
      let end = Math.min(chars.length, start + cols);
      if (end < chars.length && NO_ROW_START.has(chars[end])) end += 1;
      else if (end < chars.length && TOKEN.test(chars[end]) && TOKEN.test(chars[end - 1])) {
        let k = end - 1;
        while (k > start && TOKEN.test(chars[k - 1])) k -= 1;
        if (k > start && end - k <= 6) end = k; // move the whole short token to the next row
      }
      for (let j = start; j < end; j++) pos.push([r, j - start]);
      width = Math.max(width, end - start);
      start = end;
      r += 1;
    }
    return pos;
  });
  return { at, nRows: r, width };
}

const bounds = (q: Quad): [number, number, number, number] => {
  const xs = [q[0], q[2], q[4], q[6]];
  const ys = [q[1], q[3], q[5], q[7]];
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
};
const rectQuad = (x0: number, y0: number, x1: number, y1: number): Quad => [x0, y0, x1, y0, x1, y1, x0, y1];

/** One quad round all of `quads` (a focus view, or a frame round a whole block), or null for none. */
export function quadsBox(quads: readonly Quad[]): Quad | null {
  if (!quads.length) return null;
  const b = quads.map(bounds);
  return rectQuad(Math.min(...b.map((v) => v[0])), Math.min(...b.map((v) => v[1])), Math.max(...b.map((v) => v[2])), Math.max(...b.map((v) => v[3])));
}

export interface TextPage {
  w: number;
  h: number;
  svg: string;
  /**
   * The tutor service places a typed problem unwrapped (line i of n in the i-th band, character j of the longest
   * line's W at x = j / W). Maps one of its quads to quads on this page: one per wrapped row the quoted characters
   * run over.
   */
  remap(q: Quad): Quad[];
}

/**
 * A typed problem as a virtual page. A line longer than the wrap width (`cols`, by default from the text's length)
 * wraps onto further rows, so a one-line problem is not drawn as a long strip; characters sit in even cells.
 */
export function textPage(text: string, cellW = 36, rowH = 66, cols?: number): TextPage {
  let lines = text.split('\n').map((ln) => ln.replace(/\s+/g, '')).filter(Boolean);
  if (!lines.length) lines = ['（空）'];
  const rows = lines.map((ln) => [...ln]);
  const longest = Math.max(...rows.map((r) => r.length));
  const total = rows.reduce((n, r) => n + r.length, 0);
  const { at, nRows, width } = flow(rows, cols ?? wrapCols(total, cellW, rowH));
  const [w, h] = [width * cellW, nRows * rowH];
  const esc = (c: string): string => (c === '<' ? '&lt;' : c === '&' ? '&amp;' : c);
  const glyphs = rows
    .flatMap((chars, i) => chars.map((c, j) => `<text x="${f2((at[i][j][1] + 0.5) * cellW)}" y="${f2((at[i][j][0] + 0.5) * rowH)}">${esc(c)}</text>`))
    .join('');
  const remap = (q: Quad): Quad[] => {
    const [x0, y0, x1, y1] = bounds(q);
    const out: Quad[] = [];
    const i0 = Math.max(0, Math.floor(y0 * rows.length + 1e-6));
    const i1 = Math.min(rows.length - 1, Math.ceil(y1 * rows.length - 1e-6) - 1);
    for (let i = i0; i <= i1; i++) {
      const j0 = Math.max(0, Math.round(x0 * longest));
      const j1 = Math.min(rows[i].length, Math.round(x1 * longest)) - 1;
      let seg: [number, number, number] | null = null; // row, first col, last col
      const flush = (): void => {
        if (seg) out.push(rectQuad((seg[1] * cellW) / w, (seg[0] * rowH) / h, ((seg[2] + 1) * cellW) / w, ((seg[0] + 1) * rowH) / h));
      };
      for (let j = j0; j <= j1; j++) {
        const [r, c] = at[i][j];
        if (seg && seg[0] === r) seg[2] = c;
        else {
          flush();
          seg = [r, c, c];
        }
      }
      flush();
    }
    return out;
  };
  return { w, h, svg: `<g font-size="${f2(cellW * 0.86)}" text-anchor="middle" dominant-baseline="central" fill="#1f2a44">${glyphs}</g>`, remap };
}
