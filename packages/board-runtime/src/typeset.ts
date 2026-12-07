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
  };
};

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
    const [minY, w, h] = [Number(vb[2]), Number(vb[3]), Number(vb[4])];
    out = { w: w / 1000, h: -minY / 1000, d: (minY + h) / 1000, viewBox: vb.slice(1, 5).join(' '), body: html.slice(open + 1, close) };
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
