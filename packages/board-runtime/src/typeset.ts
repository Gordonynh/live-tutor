/// <reference path="./mathjax-font.d.ts" />
// Synchronous TeX → SVG with MathJax 4 source modules and the lite adaptor (no DOM needed, so the
// same code runs in the browser, in Node and under vitest). The dynamic font ranges the lessons
// need are imported statically; a character from a range that is not listed renders as a gap
// instead of throwing a retry error.
import { mathjax } from '@mathjax/src/js/mathjax.js';
import { TeX } from '@mathjax/src/js/input/tex.js';
import { SVG } from '@mathjax/src/js/output/svg.js';
import { liteAdaptor } from '@mathjax/src/js/adaptors/liteAdaptor.js';
import { RegisterHTMLHandler } from '@mathjax/src/js/handlers/html.js';
import '@mathjax/src/js/input/tex/base/BaseConfiguration.js';
import '@mathjax/src/js/input/tex/ams/AmsConfiguration.js';
// mhchem (\ce{…}) ships with MathJax; its parser `mhchemparser` (Apache-2.0) is MathJax's own dependency.
// Reaction arrows inside \ce use glyphs of a font extension that is not installed: lessons write ` = `.
import '@mathjax/src/js/input/tex/mhchem/MhchemConfiguration.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/math.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/symbols.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/arrows.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/marrows.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/shapes.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/mshapes.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/greek.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/accents.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/variants.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/latin.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/calligraphic.js';
import '@mathjax/mathjax-newcm-font/js/svg/dynamic/double-struck.js';
import { esc, f2 } from './util';

/**
 * v0.6 (V05 §4.2, OPS §6.5 step 6) one glyph run of a formula: glyphs whose ink boxes lie within
 * `GLYPH_GAP` em of each other along x, merged. In em, in the formula's box: x from its left end, y down
 * from its top (the baseline is at y = `h`).
 */
export interface GlyphRun {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

/** v0.6: a gap wider than this (em) between two glyphs starts a new glyph run. */
export const GLYPH_GAP = 0.15;

/** One typeset formula; lengths are in em (multiply by the font size in px). */
export interface MathSvg {
  w: number;
  /** height above the baseline */
  h: number;
  /** depth below the baseline */
  d: number;
  viewBox: string;
  /** inner SVG markup (paths), drawn with currentColor */
  body: string;
  /** v0.6: the glyph runs left to right (the reveal units of the formula); one run over the whole box for a fallback */
  glyphRuns: GlyphRun[];
  /** v0.6: set when MathJax could not typeset the TeX and the source is shown in monospace (for board lint) */
  failed?: true;
}

type Convert = (tex: string, display: boolean) => string;
let convert: Convert | null = null;
const cache = new Map<string, MathSvg>();

function init(): Convert {
  // Dynamic font files are already imported above; "loading" one is a no-op.
  const mj = mathjax as unknown as { asyncLoad: (name: string) => unknown; asyncIsSynchronous: boolean };
  mj.asyncLoad = () => undefined;
  mj.asyncIsSynchronous = true;
  const adaptor = liteAdaptor();
  RegisterHTMLHandler(adaptor);
  const svg = new SVG({ fontCache: 'none', linebreaks: { inline: false } }); // one <svg> per formula
  // Define the imported ranges up front: a range first met in the middle of a formula is defined
  // too late for that formula's measuring pass.
  (svg.font as unknown as { loadDynamicFilesSync(): void }).loadDynamicFilesSync();
  const doc = mathjax.document('', {
    InputJax: new TeX({ packages: ['base', 'ams', 'mhchem'], formatError: (_jax: unknown, err: Error) => { throw err; } }),
    OutputJax: svg,
  });
  return (tex, display) => adaptor.outerHTML(doc.convert(tex, { display, em: 16, ex: 8, containerWidth: 1280 }));
}

const FALLBACK = (tex: string): MathSvg => {
  const w = Math.max(1, tex.length * 0.5);
  return {
    w, h: 0.8, d: 0.2, viewBox: `0 -800 ${f2(w * 1000)} 1000`,
    body: `<text y="0" font-size="800" font-family="monospace" fill="currentColor">${esc(tex)}</text>`,
    glyphRuns: [{ x0: 0, x1: w, y0: 0, y1: 1 }],
    failed: true,
  };
};

// ---------- v0.6: glyph runs ----------

/** 2D affine transform [a, b, c, d, e, f] (SVG matrix order). */
type Affine = [number, number, number, number, number, number];
const IDENTITY: Affine = [1, 0, 0, 1, 0, 0];
const mul = (m: Affine, n: Affine): Affine => [
  m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
  m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
  m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
];

/** The transform attribute (translate / scale / matrix, applied left to right). */
function parseTransform(attr: string): Affine {
  let m = IDENTITY;
  for (const [, fn, args] of attr.matchAll(/(translate|scale|matrix)\(([^)]*)\)/g)) {
    const v = (args!.match(/-?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?/gi) ?? []).map(Number);
    if (fn === 'translate') m = mul(m, [1, 0, 0, 1, v[0] ?? 0, v[1] ?? 0]);
    else if (fn === 'scale') m = mul(m, [v[0] ?? 1, 0, 0, v[1] ?? v[0] ?? 1, 0, 0]);
    else if (v.length === 6) m = mul(m, v as Affine);
  }
  return m;
}

/** Every point and control point of a path (absolute coordinates). */
function pathPoints(d: string): [number, number][] {
  const pts: [number, number][] = [];
  const toks = d.match(/[MmLlHhVvCcSsQqTtAaZz]|-?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?/gi) ?? [];
  let [x, y, sx, sy] = [0, 0, 0, 0];
  let cmd = '';
  let i = 0;
  const num = (): number => Number(toks[i++]);
  const isNum = (): boolean => i < toks.length && !/^[A-Za-z]$/.test(toks[i]!);
  while (i < toks.length) {
    if (!isNum()) cmd = toks[i++]!;
    const rel = cmd === cmd.toLowerCase();
    const C = cmd.toUpperCase();
    if (C === 'Z') {
      [x, y] = [sx, sy];
      if (!isNum()) continue;
      cmd = rel ? 'l' : 'L';
      continue;
    }
    if (!isNum()) continue; // a command without numbers
    const pair = (): [number, number] => {
      const a = num();
      const b = num();
      return rel ? [x + a, y + b] : [a, b];
    };
    if (C === 'M' || C === 'L' || C === 'T') {
      [x, y] = pair();
      if (C === 'M') {
        [sx, sy] = [x, y];
        cmd = rel ? 'l' : 'L';
      }
      pts.push([x, y]);
    } else if (C === 'H') {
      x = rel ? x + num() : num();
      pts.push([x, y]);
    } else if (C === 'V') {
      y = rel ? y + num() : num();
      pts.push([x, y]);
    } else if (C === 'C' || C === 'S' || C === 'Q') {
      const k = C === 'C' ? 3 : 2;
      const ps: [number, number][] = [];
      for (let j = 0; j < k; j++) ps.push(pair());
      pts.push(...ps);
      [x, y] = ps[ps.length - 1]!;
    } else if (C === 'A') {
      for (let j = 0; j < 5; j++) num();
      [x, y] = pair();
      pts.push([x, y]);
    } else i++; // unknown: skip a number
  }
  return pts;
}

/**
 * v0.6 glyph runs of MathJax SVG markup: walk the tree accumulating `transform`, take the bounding box
 * of each glyph path's control points, sort by x, start a new run where the gap exceeds `GLYPH_GAP` em.
 * Rules (`<rect>`: fraction bars, radical overlines) only count when the formula has no glyph path.
 * `minX` / `minY`: the viewBox origin (font units, 1000 per em).
 */
export function glyphRuns(body: string, minX: number, minY: number): GlyphRun[] {
  const glyphs: GlyphRun[] = [];
  const rules: GlyphRun[] = [];
  const stack: Affine[] = [IDENTITY];
  const attr = (a: string, name: string): string | null => new RegExp(`(?:^|\\s)${name}="([^"]*)"`).exec(a)?.[1] ?? null;
  const add = (to: GlyphRun[], pts: [number, number][], m: Affine): void => {
    if (!pts.length) return;
    let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
    for (const [px, py] of pts) {
      const X = m[0] * px + m[2] * py + m[4];
      const Y = m[1] * px + m[3] * py + m[5];
      [x0, x1, y0, y1] = [Math.min(x0, X), Math.max(x1, X), Math.min(y0, Y), Math.max(y1, Y)];
    }
    to.push({ x0: (x0 - minX) / 1000, x1: (x1 - minX) / 1000, y0: (y0 - minY) / 1000, y1: (y1 - minY) / 1000 });
  };
  for (const [, close, name, rest, self] of body.matchAll(/<(\/?)([A-Za-z]+)([^>]*?)(\/?)>/g)) {
    const top = stack[stack.length - 1]!;
    if (close) {
      if ((name === 'g' || name === 'svg') && stack.length > 1) stack.pop();
      continue;
    }
    const t = attr(rest!, 'transform');
    let m = t ? mul(top, parseTransform(t)) : top;
    if (name === 'svg') m = mul(m, [1, 0, 0, 1, Number(attr(rest!, 'x') ?? 0), Number(attr(rest!, 'y') ?? 0)]);
    if ((name === 'g' || name === 'svg') && !self) stack.push(m);
    else if (name === 'path') add(glyphs, pathPoints(attr(rest!, 'd') ?? ''), m);
    else if (name === 'rect') {
      const [x, y, w, h] = ['x', 'y', 'width', 'height'].map((k) => Number(attr(rest!, k) ?? 0)) as [number, number, number, number];
      add(rules, [[x, y], [x + w, y + h]], m);
    }
  }
  const boxes = (glyphs.length ? glyphs : rules).sort((a, b) => a.x0 - b.x0 || a.x1 - b.x1);
  const out: GlyphRun[] = [];
  for (const b of boxes) {
    const last = out[out.length - 1];
    if (last && b.x0 - last.x1 <= GLYPH_GAP) {
      last.x1 = Math.max(last.x1, b.x1);
      last.y0 = Math.min(last.y0, b.y0);
      last.y1 = Math.max(last.y1, b.y1);
    } else out.push({ ...b });
  }
  const r4 = (v: number): number => Math.round(v * 10000) / 10000;
  return out.map((g) => ({ x0: r4(g.x0), x1: r4(g.x1), y0: r4(g.y0), y1: r4(g.y1) }));
}

/** Typesets `tex`. Never throws: a TeX error falls back to the source text in monospace. */
export function typesetMath(tex: string, display = false): MathSvg {
  const key = (display ? 'D' : 'I') + tex;
  const hit = cache.get(key);
  if (hit) return hit;
  let out: MathSvg;
  try {
    convert ??= init();
    const html = convert(tex, display);
    const vb = /viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"/.exec(html);
    const open = html.indexOf('>', html.indexOf('<svg'));
    const close = html.lastIndexOf('</svg>');
    if (!vb || open < 0 || close < 0) throw new Error('unexpected MathJax output');
    const [minX, minY, w, h] = [Number(vb[1]), Number(vb[2]), Number(vb[3]), Number(vb[4])];
    const body = html.slice(open + 1, close);
    out = { w: w / 1000, h: -minY / 1000, d: (minY + h) / 1000, viewBox: vb.slice(1, 5).join(' '), body, glyphRuns: glyphRuns(body, minX, minY) };
  } catch {
    out = FALLBACK(tex);
  }
  cache.set(key, out);
  return out;
}

/** Nested <svg> placing the formula with its left end at `x` and its baseline at `y`. */
export function mathMarkup(m: MathSvg, x: number, y: number, size: number, color: string, extra = ''): string {
  return `<svg x="${f2(x)}" y="${f2(y - m.h * size)}" width="${f2(m.w * size)}" height="${f2((m.h + m.d) * size)}" viewBox="${m.viewBox}" overflow="visible" color="${color}"${extra}>${m.body}</svg>`;
}
