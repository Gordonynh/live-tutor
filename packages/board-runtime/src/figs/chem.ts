// chem: one reaction equation with oxidation states, coefficients and electron-transfer bridges
// (docs/V02-ARCH.md §5.3). Entities: eqn, <species id>, coef(id), coefs, eqsign, ox(El), ox(El,id),
// bridge(El), wire. Every formula piece is typeset on its own with MathJax's mhchem (\ce{…}), so
// its x range is known and labels and bridges attach to it. All chemistry (states, coefficients,
// bridge ends, labels) comes from the kernel; this file only lays out and draws.
import type { ChemBridge, ChemFig } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { estimateMeasurer } from '../layout';
import { mathMarkup, typesetMath, type MathSvg } from '../typeset';
import { clamp, clamp01, easeOut, f2 } from '../util';
import { INK, PULSE, arrowHead, boardText, measureRuns, roughLine, runsMarkup, strokeReveal, type Pt } from './draw';
import type { FigBox, FigOps, FigRenderer } from './registry';

export const CHEM_COLORS = {
  ink: INK,
  tag: '#5c677d',
  coef: '#c92a2a',
  ox: '#1c6fd1',
  gain: '#0b7285',
  loss: '#d9480f',
  wire: '#7048e8',
};
const COLUMN = 560;
const PAD_X = 14;
const MAX_SIZE = 22;
/** sizes relative to the formula size */
const OX_K = 0.62;
const TAG_K = 0.8;
const LABEL_SIZE = 13;
/** em: space around a plus, width of the arrow / equals slot, gap after a coefficient */
const PLUS_GAP = 0.3;
const ARROW_W = 2.5;
const COEF_GAP = 0.08;
/** px: one bridge level = a leg, the line and its label */
const LEG = 15;
const LEVEL_H = LEG + LABEL_SIZE + 9;

interface PartBox {
  m: MathSvg;
  x: number;
  w: number;
  /** centre of the element symbol itself (without its subscript) */
  cx: number;
  /** position in the left-to-right writing order of the skeleton */
  unit: number;
}

interface TermBox {
  /** left end and width of the formula with its tag and state mark (no coefficient) */
  x: number;
  w: number;
  coef: { m: MathSvg; x: number; w: number } | null;
  parts: PartBox[];
  tag: { s: string; x: number; unit: number } | null;
  state: { m: MathSvg; x: number; unit: number } | null;
  /** the `+` written before this term */
  plus: { x: number; unit: number } | null;
}

interface BridgeBox {
  b: ChemBridge;
  /** leg x at the source and at the destination */
  xs: number;
  xd: number;
  /** y where the legs leave the formula and y of the horizontal line */
  y0: number;
  y1: number;
  /** label: left end, baseline */
  lx: number;
  ly: number;
  color: string;
}

export interface ChemLayout {
  size: number;
  h: number;
  /** baseline of the formula line */
  base: number;
  terms: TermBox[];
  /** the arrow / equals slot between the two sides */
  arrow: { x: number; w: number; unit: number } | null;
  units: number;
  bridges: BridgeBox[];
  /** top of the oxidation-state labels' baseline */
  oxBase: number;
}

/**
 * One formula piece. A lone charge (`^2+`, `^-`) is typeset as the superscript mhchem itself emits
 * inside a formula: on its own, `\ce{^3+}` is read as a superscript 3 followed by a binary plus.
 */
export const partMath = (s: string): MathSvg => typesetMath(/^\^[0-9]*[+-]$/.test(s) ? `{\\vphantom{A}}^{${s.slice(1)}}` : `\\ce{${s}}`);
const ce = partMath;
const tagText = (tag: string): string => `(${tag})`;
const layouts = new WeakMap<ChemFig, Map<number, ChemLayout>>();

/**
 * Lays the equation out on one line as if every coefficient were there, scaled to fit the column,
 * so nothing moves when a coefficient appears. Pure (cached per figure and width).
 */
export function chemLayout(fig: ChemFig, w: number = COLUMN): ChemLayout {
  const hit = layouts.get(fig)?.get(w);
  if (hit) return hit;

  // pass 1: widths in em
  const plusW = typesetMath('+').w;
  let em = 0;
  const widths = fig.terms.map((t, i) => {
    const sep = i === 0 ? 0 : t.side !== fig.terms[i - 1]!.side ? ARROW_W : plusW + 2 * PLUS_GAP;
    const coef = t.coef !== 1 ? typesetMath(String(t.coef)).w + COEF_GAP : 0;
    const parts = t.parts.reduce((s, p) => s + ce(p.s).w, 0);
    const tag = t.tag ? estimateMeasurer.text(tagText(t.tag), TAG_K) + 0.06 : 0;
    const state = t.state ? typesetMath('\\uparrow').w + 0.1 : 0;
    em += sep + coef + parts + tag + state;
    return { sep, coef, parts, tag, state };
  });
  const size = Math.min(MAX_SIZE, (w - 2 * PAD_X) / (em || 1));

  // pass 2: positions in px
  let x = (w - em * size) / 2;
  let unit = 0;
  let arrow: ChemLayout['arrow'] = null;
  const terms: TermBox[] = fig.terms.map((t, i) => {
    const wd = widths[i]!;
    let plus: TermBox['plus'] = null;
    if (i > 0 && t.side !== fig.terms[i - 1]!.side) arrow = { x, w: ARROW_W * size, unit: unit++ };
    else if (i > 0) plus = { x: x + PLUS_GAP * size, unit: unit++ };
    x += wd.sep * size;
    let coef: TermBox['coef'] = null;
    if (t.coef !== 1) {
      const m = typesetMath(String(t.coef));
      coef = { m, x, w: m.w * size };
    }
    x += wd.coef * size;
    const x0 = x;
    const parts = t.parts.map((p) => {
      const m = ce(p.s);
      const box: PartBox = { m, x, w: m.w * size, cx: x + ((p.el ? ce(p.el).w : m.w) * size) / 2, unit: unit++ };
      x += box.w;
      return box;
    });
    const tag = t.tag ? { s: tagText(t.tag), x: x + 0.03 * size, unit: unit++ } : null;
    x += wd.tag * size;
    const state = t.state ? { m: typesetMath(t.state === 'gas' ? '\\uparrow' : '\\downarrow'), x: x + 0.1 * size, unit: unit++ } : null;
    x += wd.state * size;
    return { x: x0, w: x - x0, coef, parts, tag, state, plus };
  });

  // vertical bands, top to bottom: bridge levels above, oxidation states, the formula, bridge levels below
  const level = (b: ChemBridge): number => (b.style === 'single' ? 2 : 1);
  const up = Math.max(0, ...fig.bridges.filter((b) => b.above).map(level));
  const down = Math.max(0, ...fig.bridges.filter((b) => !b.above).map(level));
  const oxSize = size * OX_K;
  const oxH = Math.max(0, ...fig.terms.flatMap((t) => t.parts.map((p) => (p.ox ? (typesetMath(p.ox).h + typesetMath(p.ox).d) * oxSize : 0))));
  const oxD = Math.max(0, ...fig.terms.flatMap((t) => t.parts.map((p) => (p.ox ? typesetMath(p.ox).d * oxSize : 0))));
  const legTop = 8 + up * LEVEL_H; // where the upper legs leave the formula
  const oxBase = legTop + 4 + oxH - oxD;
  const base = legTop + 4 + oxH + 3 + 0.75 * size;
  const legBottom = base + 0.3 * size + 4;
  const h = Math.ceil(legBottom + down * LEVEL_H + (down ? 4 : 0) + 6);

  // bridges: legs that share an atom on the same side are spread apart; a label keeps clear of
  // the legs of the bridges of a higher level that cross its line
  const anchor = (at: readonly [number, number]): number => terms[at[0]]?.parts[at[1]]?.cx ?? 0;
  // Legs sharing an atom on the same side stand 9 px apart, ordered so that no line has to cross
  // another bridge's leg there: bridges running off to the left stand left of those running off
  // to the right, and of two running the same way the higher one stands on the outside.
  const spread = (b: ChemBridge, at: readonly [number, number]): number => {
    const here = (e: readonly [number, number]): boolean => e[0] === at[0] && e[1] === at[1];
    const place = (o: ChemBridge): number => (anchor(here(o.src) ? o.dst : o.src) < anchor(at) ? -10 + level(o) : 10 - level(o));
    const group = fig.bridges.filter((o) => o.above === b.above && (here(o.src) || here(o.dst))).sort((p, q) => place(p) - place(q));
    return (group.indexOf(b) - (group.length - 1) / 2) * 9;
  };
  const boxes: BridgeBox[] = fig.bridges.map((b) => {
    const lv = level(b);
    const [xs, xd] = [anchor(b.src) + spread(b, b.src), anchor(b.dst) + spread(b, b.dst)];
    const y0 = b.above ? legTop : legBottom;
    const y1 = b.above ? legTop - (lv - 1) * LEVEL_H - LEG : legBottom + (lv - 1) * LEVEL_H + LEG;
    const color = b.style === 'single' ? CHEM_COLORS.wire : b.above ? CHEM_COLORS.gain : CHEM_COLORS.loss;
    return { b, xs, xd, y0, y1, lx: 0, ly: 0, color };
  });
  for (const bx of boxes) {
    const lb = measureRuns(bx.b.label, LABEL_SIZE);
    const [lo, hi] = [Math.min(bx.xs, bx.xd), Math.max(bx.xs, bx.xd)];
    const crossing = boxes.filter((o) => o !== bx && o.b.above === bx.b.above && level(o.b) > level(bx.b)).flatMap((o) => [o.xs, o.xd]).filter((v) => v > lo && v < hi);
    const mid = (lo + hi) / 2;
    const free = (c: number): boolean => crossing.every((v) => v < c - lb.w / 2 - 5 || v > c + lb.w / 2 + 5);
    let cx = mid;
    for (let d = 0; d <= (hi - lo) / 2; d += 4) {
      if (free(mid + d)) { cx = mid + d; break; }
      if (free(mid - d)) { cx = mid - d; break; }
    }
    bx.lx = clamp(cx - lb.w / 2, 4, w - lb.w - 4);
    bx.ly = bx.b.above ? bx.y1 - 5 - lb.d : bx.y1 + 5 + lb.h;
  }

  const out: ChemLayout = { size, h, base, terms, arrow, units: unit, bridges: boxes, oxBase };
  if (!layouts.has(fig)) layouts.set(fig, new Map());
  layouts.get(fig)!.set(w, out);
  return out;
}

interface ChemState {
  /** sweep of the whole skeleton, left to right */
  eqn: number;
  /** terms shown on their own */
  term: Map<number, number>;
  coef: Map<number, number>;
  /** "term,part" → progress */
  ox: Map<string, number>;
  bridge: Map<string, number>;
  eqsign: number;
  pulses: { s: string; v: number }[];
}

/** Which `[term, part]` an `ox(El)` / `ox(El,id)` entity names. */
function oxTargets(fig: ChemFig, el: string, id?: string): [number, number][] {
  const out: [number, number][] = [];
  fig.terms.forEach((t, ti) => {
    if (id !== undefined && t.id !== id) return;
    t.parts.forEach((p, pi) => {
      if (p.el === el && p.ox != null) out.push([ti, pi]);
    });
  });
  return out;
}

const OX_RE = /^ox\(([A-Z][a-z]?)(?:,([^)]+))?\)$/;
const COEF_RE = /^coef\(([^)]+)\)$/;

function chemState(fig: ChemFig, ops: FigOps): ChemState {
  const st: ChemState = { eqn: 0, term: new Map(), coef: new Map(), ox: new Map(), bridge: new Map(), eqsign: 0, pulses: [] };
  const up = <K>(m: Map<K, number>, k: K, p: number): void => void m.set(k, Math.max(m.get(k) ?? 0, p));
  const termIx = (id: string): number => fig.terms.findIndex((t) => t.id === id);
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0) for (const s of op.ents) st.pulses.push({ s, v });
      continue;
    }
    if (op.k !== 'fig.show') continue;
    for (const s of op.ents) {
      let m: RegExpExecArray | null;
      if (s === 'eqn') st.eqn = Math.max(st.eqn, p);
      else if (s === 'eqsign') st.eqsign = Math.max(st.eqsign, p);
      else if (s === 'coefs') fig.terms.forEach((_, i) => up(st.coef, i, p));
      else if ((m = COEF_RE.exec(s))) {
        if (termIx(m[1]!) >= 0) up(st.coef, termIx(m[1]!), p);
      } else if ((m = OX_RE.exec(s))) for (const [ti, pi] of oxTargets(fig, m[1]!, m[2])) up(st.ox, `${ti},${pi}`, p);
      else if (fig.bridges.some((b) => b.id === s)) up(st.bridge, s, p);
      else if (termIx(s) >= 0) up(st.term, termIx(s), p);
    }
  }
  return st;
}

/** SVG markup of the equation in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function chemSvg(fig: ChemFig, ops: FigOps, box: FigBox): string {
  const C = CHEM_COLORS;
  const L = chemLayout(fig, box.w);
  const st = chemState(fig, ops);
  const { size, base } = L;
  const out: string[] = [];
  const under: string[] = []; // flashes behind the writing
  // the skeleton is written unit by unit, like the characters of a text line
  const swept = (unit: number): number => clamp01(st.eqn * L.units - unit);
  const fade = (o: number, body: string): string => (o >= 1 ? body : `<g opacity="${f2(o)}">${body}</g>`);
  const axis = base - 0.25 * size;
  const flash = (x: number, y: number, w: number, h: number, v: number): void => {
    under.push(`<rect x="${f2(x - 3)}" y="${f2(y - 3)}" width="${f2(w + 6)}" height="${f2(h + 6)}" rx="5" fill="${PULSE}" fill-opacity="${f2(0.24 * v)}" stroke="${PULSE}" stroke-opacity="${f2(0.9 * v)}" stroke-width="1.4"/>`);
  };

  fig.terms.forEach((t, ti) => {
    const tb = L.terms[ti]!;
    const own = st.term.get(ti) ?? 0;
    const at = (unit: number): number => Math.max(swept(unit), own);
    if (tb.plus) {
      // with the skeleton, or between two terms that were each written on their own
      const o = Math.max(swept(tb.plus.unit), Math.min(own, st.term.get(ti - 1) ?? 0));
      if (o > 0) out.push(fade(o, mathMarkup(typesetMath('+'), tb.plus.x, base, size, C.ink)));
    }
    let body = '';
    tb.parts.forEach((pb) => {
      const o = at(pb.unit);
      if (o > 0) body += fade(o, mathMarkup(pb.m, pb.x, base, size, C.ink));
    });
    if (tb.tag && at(tb.tag.unit) > 0) body += boardText(tb.tag.s, tb.tag.x, base, size * TAG_K, C.tag, ` opacity="${f2(at(tb.tag.unit))}"`);
    if (tb.state && at(tb.state.unit) > 0) body += fade(at(tb.state.unit), mathMarkup(tb.state.m, tb.state.x, base, size, C.ink));
    if (body) out.push(`<g data-term="${t.id}" data-x="${f2(tb.x)}" data-w="${f2(tb.w)}">${body}</g>`);
    const cp = st.coef.get(ti) ?? 0;
    if (tb.coef && cp > 0) {
      const e = easeOut(cp);
      out.push(`<g opacity="${f2(clamp01(cp * 1.6))}">${mathMarkup(tb.coef.m, tb.coef.x, base - (1 - e) * 5, size, C.coef, ` data-coef="${t.id}"`)}</g>`);
    }
    // oxidation states over the element symbols
    tb.parts.forEach((pb, pi) => {
      const p = st.ox.get(`${ti},${pi}`) ?? 0;
      const tex = t.parts[pi]!.ox;
      if (p <= 0 || tex == null) return;
      const m = typesetMath(tex);
      const s = size * OX_K;
      out.push(`<g opacity="${f2(clamp01(p * 1.6))}">${mathMarkup(m, pb.cx - (m.w * s) / 2, L.oxBase - (1 - easeOut(p)) * 4, s, C.ox, ` data-ox="${t.id}:${pi}"`)}</g>`);
    });
  });

  // the arrow of the skeleton, replaced by the long equals of the balanced equation
  if (L.arrow) {
    const [x0, x1] = [L.arrow.x + 0.35 * size, L.arrow.x + L.arrow.w - 0.35 * size];
    const o = swept(L.arrow.unit) * (1 - clamp01(st.eqsign * 2.5));
    if (o > 0 && fig.arrow !== '=') {
      out.push(fade(o,
        `<path d="${roughLine([[x0, axis], [x1, axis]], 'chem-arrow', { roughness: 0.4, bowing: 0.2 })}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round"/>` +
          `<path d="${arrowHead([x1 + 1, axis], 1, 0, 7)}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` +
          (fig.arrow === '<=>' ? `<path d="${arrowHead([x0 - 1, axis], -1, 0, 7)}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` : '')));
    }
    const eq = fig.arrow === '=' ? swept(L.arrow.unit) : clamp01((st.eqsign - 0.25) / 0.75);
    if (eq > 0) {
      const gap = 0.13 * size;
      out.push(`<g data-ent="eqsign">` + [-gap, gap].map((dy, i) => strokeReveal(roughLine([[x0, axis + dy], [x1 + 1, axis + dy]], `chem-eq${i}`, { roughness: 0.4, bowing: 0.2 }), easeOut(eq), C.ink, 1.6)).join('') + '</g>');
    }
  }

  // electron-transfer bridges: up (or down) from the source atom, across, and an arrow into the destination
  const bridgePath = (bx: BridgeBox): Pt[] => [[bx.xs, bx.y0], [bx.xs, bx.y1], [bx.xd, bx.y1], [bx.xd, bx.y0]];
  for (const bx of L.bridges) {
    const p = st.bridge.get(bx.b.id) ?? 0;
    if (p <= 0) continue;
    const line = clamp01(p / 0.7);
    const dir = bx.b.above ? 1 : -1; // the head points back at the formula
    out.push(
      `<g data-bridge="${bx.b.id}">` +
        strokeReveal(roughLine(bridgePath(bx), `chem-${bx.b.id}`, { roughness: 0.55, bowing: 0.3 }), line, bx.color, 1.6) +
        (line >= 1 ? `<path d="${arrowHead([bx.xd, bx.y0 + dir], 0, dir, 7)}" fill="none" stroke="${bx.color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>` : '') +
        (p > 0.7 ? `<g opacity="${f2(clamp01((p - 0.7) / 0.3))}">${runsMarkup(bx.b.label, bx.lx, bx.ly, LABEL_SIZE, bx.color)}</g>` : '') +
        '</g>',
    );
  }

  // pulses
  for (const { s, v } of st.pulses) {
    let m: RegExpExecArray | null;
    const termFlash = (ti: number): void => flash(L.terms[ti]!.x, base - 0.78 * size, L.terms[ti]!.w, 1.05 * size, v);
    const coefFlash = (ti: number): void => {
      const c = L.terms[ti]!.coef;
      if (c) flash(c.x, base - 0.74 * size, c.w, 0.82 * size, v);
    };
    const bx = L.bridges.find((b) => b.b.id === s);
    if (bx) {
      const d = roughLine(bridgePath(bx), `chem-${bx.b.id}`, { roughness: 0.55, bowing: 0.3 });
      out.push(`<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(6 + 5 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"/>`,
        `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(1.6 + 1.4 * v)}" stroke-opacity="${f2(v)}" stroke-linecap="round" stroke-linejoin="round"/>`);
    } else if (s === 'eqn') fig.terms.forEach((_, ti) => termFlash(ti));
    else if (s === 'coefs') fig.terms.forEach((_, ti) => coefFlash(ti));
    else if (s === 'eqsign') {
      if (L.arrow) flash(L.arrow.x + 0.3 * size, axis - 0.3 * size, L.arrow.w - 0.6 * size, 0.6 * size, v);
    } else if ((m = COEF_RE.exec(s))) {
      const ti = fig.terms.findIndex((t) => t.id === m![1]);
      if (ti >= 0) coefFlash(ti);
    } else if ((m = OX_RE.exec(s))) {
      const s2 = size * OX_K;
      for (const [ti, pi] of oxTargets(fig, m[1]!, m[2])) {
        const ox = typesetMath(fig.terms[ti]!.parts[pi]!.ox!);
        flash(L.terms[ti]!.parts[pi]!.cx - (ox.w * s2) / 2, L.oxBase - ox.h * s2, ox.w * s2, (ox.h + ox.d) * s2, v);
      }
    } else {
      const ti = fig.terms.findIndex((t) => t.id === s);
      if (ti >= 0) termFlash(ti);
    }
  }
  return under.join('') + out.join('');
}

export const chemRenderer: FigRenderer<'chem'> = {
  kind: 'chem',
  drag: null,
  height: (fig) => chemLayout(fig).h,
  svg: chemSvg,
};
