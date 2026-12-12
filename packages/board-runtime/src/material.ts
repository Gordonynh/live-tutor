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

/**
 * A typed problem as a virtual page: line i of n in the i-th horizontal band, characters evenly
 * spaced across the longest line. This is the layout the tutor service assumes when it resolves
 * quotes for `kind: "text"` materials, so marks land on the right characters.
 */
export function textPage(text: string, cellW = 36, rowH = 66): { w: number; h: number; svg: string } {
  let rows = text.split('\n').map((ln) => ln.replace(/\s+/g, '')).filter(Boolean);
  if (!rows.length) rows = ['（空）'];
  const width = Math.max(...rows.map((r) => [...r].length));
  const [w, h] = [width * cellW, rows.length * rowH];
  const esc = (c: string): string => (c === '<' ? '&lt;' : c === '&' ? '&amp;' : c);
  const glyphs = rows
    .flatMap((row, i) => [...row].map((c, j) => `<text x="${f2((j + 0.5) * cellW)}" y="${f2((i + 0.5) * rowH)}">${esc(c)}</text>`))
    .join('');
  return { w, h, svg: `<g font-size="${f2(cellW * 0.86)}" text-anchor="middle" dominant-baseline="central" fill="#1f2a44">${glyphs}</g>` };
}
