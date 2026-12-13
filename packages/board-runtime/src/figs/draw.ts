// Shared drawing helpers of the figure renderers (v0.2, v0.3): colours, plain paths, text / math runs and
// halos. v0.6: every hand-drawn stroke goes through sketch.ts (two passes, width bands, one-stroke arrows,
// reveal by arc length with the pen tip on its front); the v0.2 single-path rough.js helpers that lived
// here (`roughLine`, `roughEllipse`, `strokeReveal`) are gone.
import type { Run } from '@lt/contracts';
import { BOARD_FONT } from '../font';
import { estimateMeasurer } from '../layout';
import { LIGHT_THEME } from '../theme';
import { mathMarkup, typesetMath, type MathSvg } from '../typeset';
import { esc, f2 } from '../util';

export const INK = LIGHT_THEME.ink;
export const HALO = LIGHT_THEME.paper;
export const PULSE = '#f76707';

export type Pt = readonly [number, number];

/** Plain (not wobbly) path data through `pts`. */
export const polyD = (pts: readonly Pt[]): string => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${f2(x)} ${f2(y)}`).join('');

/** A small open arrow head at `tip`, pointing along the unit vector (ux, uy). */
export function arrowHead(tip: Pt, ux: number, uy: number, size = 7): string {
  const [bx, by] = [tip[0] - ux * size, tip[1] - uy * size];
  const [nx, ny] = [-uy * size * 0.45, ux * size * 0.45];
  return `M${f2(bx + nx)} ${f2(by + ny)}L${f2(tip[0])} ${f2(tip[1])}L${f2(bx - nx)} ${f2(by - ny)}`;
}

export interface RunsBox {
  w: number;
  /** above / below the baseline */
  h: number;
  d: number;
}

/** Size of a line of runs at `size` px: text in the board font (estimated: CJK is 1 em), math by MathJax. */
export function measureRuns(runs: readonly Run[], size: number): RunsBox {
  let [w, h, d] = [0, 0, 0];
  for (const run of runs) {
    if (run.t === 'math') {
      const m = typesetMath(run.s);
      w += m.w * size;
      h = Math.max(h, m.h * size);
      d = Math.max(d, m.d * size);
    } else {
      w += estimateMeasurer.text(run.s, size);
      h = Math.max(h, size * 0.88);
      d = Math.max(d, size * 0.24);
    }
  }
  return { w, h, d };
}

/** Markup of a line of runs starting at `x` on the baseline `y`. */
export function runsMarkup(runs: readonly Run[], x: number, y: number, size: number, color: string): string {
  let out = '';
  let cx = x;
  for (const run of runs) {
    if (run.t === 'math') {
      const m = typesetMath(run.s);
      out += mathMarkup(m, cx, y, size, color);
      cx += m.w * size;
    } else {
      out += boardText(run.s, cx, y, size, color);
      cx += estimateMeasurer.text(run.s, size);
    }
  }
  return out;
}

/** One piece of text in the board font, left end at `x`, baseline at `y`. */
export function boardText(s: string, x: number, y: number, size: number, color: string, extra = ''): string {
  return `<text x="${f2(x)}" y="${f2(y)}" font-size="${f2(size)}" fill="${color}" style="font-family:${esc(BOARD_FONT)};white-space:pre"${extra}>${esc(s)}</text>`;
}

/** An italic serif name (point names, O, x, y) centred on (x, y) with a halo, as on v0.1 solids. */
export function nameLabel(name: string, x: number, y: number, opacity: number, size = 17, color = INK): string {
  const m = /^([A-Za-z])(\d*)('*)$/.exec(name);
  const sub = m?.[2] ? `<tspan dy="5" font-size="11" font-style="normal">${m[2]}</tspan>` : '';
  // primes (a moved vertex of an unfolded net, D'): an upright ′ after the letter, raised back over a subscript
  const primes = m?.[3] ? `<tspan${m[2] ? ' dy="-5"' : ''} font-style="normal">${'′'.repeat(m[3].length)}</tspan>` : '';
  return `<text x="${f2(x)}" y="${f2(y)}" text-anchor="middle" dominant-baseline="central" font-family="'Times New Roman',Times,serif" font-size="${size}" font-style="italic" fill="${color}" stroke="${HALO}" stroke-width="3.5" stroke-linejoin="round" paint-order="stroke" opacity="${f2(opacity)}">${esc(m?.[1] ?? name)}${sub}${primes}</text>`;
}

/**
 * A formula with a glyph-shaped halo behind it (the same paths stroked in the board colour), so a
 * small label stays readable on top of a curve or a tinted band without a visible box.
 */
export function haloMath(m: MathSvg, x: number, y: number, size: number, color: string, extra = ''): string {
  const ink = 'stroke="currentColor" fill="currentColor" stroke-width="0"';
  const under = m.body.includes(ink) ? mathMarkup({ ...m, body: m.body.replace(ink, `stroke="${HALO}" fill="${HALO}" stroke-width="${Math.round(3200 / size)}" stroke-linejoin="round"`) }, x, y, size, HALO) : '';
  return under + mathMarkup(m, x, y, size, color, extra);
}
