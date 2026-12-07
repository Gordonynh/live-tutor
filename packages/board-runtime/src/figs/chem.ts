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
/** an equation that would have to be written smaller than this to fit on one line is broken into lines */
const MIN_SIZE = 17;
/** sizes relative to the formula size */
const OX_K = 0.62;
const TAG_K = 0.8;
const LABEL_SIZE = 13;
/** em: space around a plus; the arrow / equals stroke and the clear space on each side of it; gap after a coefficient */
const PLUS_GAP = 0.3;
const ARROW_LEN = 1.7;
const ARROW_PAD = 0.5;
const ARROW_W = ARROW_LEN + 2 * ARROW_PAD;
const COEF_GAP = 0.08;
/** em: how far a continuation line is set in */
const INDENT = 1.2;
/** px: one bridge level = a leg, the line and its label */
const LEG = 15;
const LEVEL_H = LEG + LABEL_SIZE + 9;
/** px: between two legs on the same side of one atom; clear space between a leg end and the label above the atom; between two state labels */
const LEG_GAP = 12;
const OX_CLEAR = 7;
const OX_GAP = 3;
/** px: between two lines of a broken equation */
const LINE_GAP = 8;

interface PartBox {
  m: MathSvg;
  x: number;
  w: number;
  /** centre of the element symbol itself (without its subscript) */
  cx: number;
  /** position in the left-to-right writing order of the skeleton */
  unit: number;
}

/** `(浓)`, `(aq)`: brackets and Latin letters as formula glyphs (exact widths), Chinese in the board font (1 em each) */
interface TagBox {
  x: number;
  unit: number;
  pieces: ({ m: MathSvg; dx: number } | { s: string; dx: number })[];
}

interface TermBox {
  /** which line of the equation it is on */
  line: number;
  /** left end and width of the formula with its tag and state mark (no coefficient) */
  x: number;
  w: number;
  coef: { m: MathSvg; x: number; w: number } | null;
  parts: PartBox[];
  tag: TagBox | null;
  state: { m: MathSvg; x: number; unit: number } | null;
  /** the `+` written before this term */
  plus: { x: number; unit: number } | null;
}

/** One line of the equation, top to bottom: bridge levels, state labels, the formula, bridge levels. */
interface LineBox {
  /** where legs above / below leave the formula */
  legTop: number;
  legBottom: number;
  /** baseline of the state labels and of the formula */
  oxBase: number;
  base: number;
  /** bridge levels the block keeps room for above and below this line */
  up: number;
  down: number;
}

interface BridgeBox {
  b: ChemBridge;
  /** it runs above (`up`) or below (`down`) the formula of `line`, on this level (1 = nearest) */
  line: number;
  side: 'up' | 'down';
  level: number;
  /** leg x at the source and at the destination */
  xs: number;
  xd: number;
  /** y where the legs leave the formula at the source (`y0`) and at the destination (`yd`), and y of the horizontal line */
  y0: number;
  yd: number;
  y1: number;
  /** +1: the head points down into the destination atom, -1: up */
  head: 1 | -1;
  /** label: left end, baseline */
  lx: number;
  ly: number;
  color: string;
  /** px it reaches beyond the room the block keeps (a level above the first line or below the last that the lesson never uses) */
  over: number;
}

export interface ChemLayout {
  size: number;
  h: number;
  lines: LineBox[];
  /** baseline of the formula and of the state labels on the first line */
  base: number;
  oxBase: number;
  terms: TermBox[];
  /** the arrow / equals slot between the two sides: `x`..`x + w` is the stroke itself */
  arrow: { x: number; w: number; unit: number; line: number } | null;
  units: number;
  bridges: BridgeBox[];
}

/**
 * One formula piece. A lone charge (`^2+`, `^-`) is typeset as the superscript mhchem itself emits
 * inside a formula: on its own, `\ce{^3+}` is read as a superscript 3 followed by a binary plus.
 */
export const partMath = (s: string): MathSvg => typesetMath(/^\^[0-9]*[+-]$/.test(s) ? `{\\vphantom{A}}^{${s.slice(1)}}` : `\\ce{${s}}`);
const ce = partMath;

/** Pieces of a tag with their offsets in em of the formula size, and the total width. */
function tagPieces(tag: string): { w: number; pieces: TagBox['pieces'] } {
  const pieces: TagBox['pieces'] = [];
  let w = 0.04;
  const math = (tex: string): void => {
    const m = typesetMath(tex);
    pieces.push({ m, dx: w });
    w += m.w * TAG_K;
  };
  if (/^[\x20-\x7e]+$/.test(tag)) math(`(\\mathrm{${tag}})`);
  else {
    math('(');
    pieces.push({ s: tag, dx: w });
    w += estimateMeasurer.text(tag, TAG_K);
    math(')');
  }
  return { w: w + 0.04, pieces };
}

const layouts = new WeakMap<ChemFig, Map<string, ChemLayout>>();

/**
 * Where the equation is broken: `out[i]` is the line of term i. One line when it fits at
 * `MIN_SIZE` or larger; otherwise as few lines as bring it back to that size, broken in front of
 * a `+` or the arrow so that the longest line is as short as possible, at the arrow when that
 * does as well as anything else.
 */
function breakLines(widths: { sep: number; body: number }[], arrowAt: number, avail: number): { line: number[]; em: number } {
  const n = widths.length;
  const measure = (breaks: number[]): number => {
    let [best, cur] = [0, 0];
    widths.forEach((wd, i) => {
      if (i === 0) cur = wd.body;
      else if (breaks.includes(i)) {
        best = Math.max(best, cur);
        cur = INDENT + wd.sep + wd.body;
      } else cur += wd.sep + wd.body;
    });
    return Math.max(best, cur);
  };
  const lineOf = (breaks: number[]): number[] => widths.map((_, i) => breaks.filter((b) => b <= i).length);
  let pick = { breaks: [] as number[], em: measure([]) };
  for (let k = 1; k < n && avail / pick.em < MIN_SIZE; k++) {
    let [best, bestAtArrow]: ({ breaks: number[]; em: number } | null)[] = [null, null];
    const walk = (from: number, breaks: number[]): void => {
      if (breaks.length === k) {
        const em = measure(breaks);
        if (!best || em < best.em - 1e-9) best = { breaks, em };
        if (breaks.includes(arrowAt) && (!bestAtArrow || em < bestAtArrow.em - 1e-9)) bestAtArrow = { breaks, em };
        return;
      }
      for (let i = from; i < n; i++) walk(i + 1, [...breaks, i]);
    };
    walk(1, []);
    const [b, a] = [best as { breaks: number[]; em: number } | null, bestAtArrow as { breaks: number[]; em: number } | null];
    if (!b) break;
    // the arrow is the natural place to break: take it when the equation is as large there, or large enough
    pick = a && (a.em <= b.em + 1e-9 || avail / a.em >= MIN_SIZE) ? a : b;
  }
  return { line: lineOf(pick.breaks), em: pick.em };
}

/**
 * Lays the equation out as if every coefficient were there, so nothing moves when one appears:
 * on one line scaled to fit the column, or broken into lines when that would make it too small.
 * `used`: the entities the lesson itself shows (`FigBox.used`); the block keeps room above the
 * first line and below the last only for the bridges among them. Pure (cached per figure, width
 * and set of bridges kept room for).
 */
export function chemLayout(fig: ChemFig, w: number = COLUMN, used?: ReadonlySet<string>): ChemLayout {
  const kept = (b: ChemBridge): boolean => !used || used.has(b.id);
  const key = `${w}|${fig.bridges.filter(kept).map((b) => b.id).join(' ')}`;
  const hit = layouts.get(fig)?.get(key);
  if (hit) return hit;

  // pass 1: widths in em
  const plusW = typesetMath('+').w;
  const widths = fig.terms.map((t, i) => {
    const sep = i === 0 ? 0 : t.side !== fig.terms[i - 1]!.side ? ARROW_W : plusW + 2 * PLUS_GAP;
    const coef = t.coef !== 1 ? typesetMath(String(t.coef)).w + COEF_GAP : 0;
    const parts = t.parts.reduce((s, p) => s + ce(p.s).w, 0);
    const tag = t.tag ? tagPieces(t.tag).w : 0;
    const state = t.state ? typesetMath('\\uparrow').w + 0.1 : 0;
    return { sep, coef, parts, tag, state, body: coef + parts + tag + state };
  });
  const arrowAt = fig.terms.findIndex((t, i) => i > 0 && t.side !== fig.terms[i - 1]!.side);
  const { line: lineOf, em } = breakLines(widths, arrowAt, w - 2 * PAD_X);
  const size = Math.min(MAX_SIZE, (w - 2 * PAD_X) / (em || 1));
  const nLines = (lineOf[lineOf.length - 1] ?? 0) + 1;

  // pass 2: x positions in px. A broken equation is set flush left (as wide as its longest line,
  // centred as a whole), continuation lines set in and starting with their `+` or arrow
  const left = (w - em * size) / 2;
  let x = left;
  let unit = 0;
  let arrow: ChemLayout['arrow'] = null;
  const terms: TermBox[] = fig.terms.map((t, i) => {
    const wd = widths[i]!;
    const line = lineOf[i]!;
    if (i > 0 && line !== lineOf[i - 1]) x = left + INDENT * size;
    let plus: TermBox['plus'] = null;
    if (i === arrowAt) arrow = { x: x + ARROW_PAD * size, w: ARROW_LEN * size, unit: unit++, line };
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
    const tag: TagBox | null = t.tag ? { x, unit: unit++, pieces: tagPieces(t.tag).pieces } : null;
    x += wd.tag * size;
    const state = t.state ? { m: typesetMath(t.state === 'gas' ? '\\uparrow' : '\\downarrow'), x: x + 0.1 * size, unit: unit++ } : null;
    x += wd.state * size;
    return { line, x: x0, w: x - x0, coef, parts, tag, state, plus };
  });

  // bridges: which band each runs in. Both ends on one line: above or below that line, the
  // single-line bridge one level beyond a double one that runs there too. Ends on two lines:
  // between the lines, just above the lower one, each such bridge on a level of its own beyond
  // those, in the order that makes the fewest legs cross a line.
  const lineAt = (at: readonly [number, number]): number => terms[at[0]]?.line ?? 0;
  const anchor = (at: readonly [number, number]): number => terms[at[0]]?.parts[at[1]]?.cx ?? 0;
  const routes = fig.bridges.map((b) => {
    const [ls, ld] = [lineAt(b.src), lineAt(b.dst)];
    if (ls === ld) return { line: ls, side: b.above ? ('up' as const) : ('down' as const), level: 1, cross: false };
    return { line: Math.max(ls, ld), side: 'up' as const, level: 0, cross: true };
  });
  routes.forEach((r, i) => {
    const doubles = routes.some((o, k) => !o.cross && o.line === r.line && o.side === r.side && fig.bridges[k]!.style !== 'single');
    if (!r.cross && fig.bridges[i]!.style === 'single' && doubles) r.level = 2;
  });
  for (let line = 1; line < nLines; line++) {
    const cross = routes.map((r, i) => i).filter((i) => routes[i]!.cross && routes[i]!.line === line);
    if (!cross.length) continue;
    const first = Math.max(0, ...routes.filter((o) => !o.cross && o.line === line && o.side === 'up').map((o) => o.level)) + 1;
    // the leg of the end on this line runs down through the levels below its bridge, the leg of
    // the end on the line above through the levels over it
    const ends = (i: number): { lower: number; upper: number; lo: number; hi: number } => {
      const b = fig.bridges[i]!;
      const [xs, xd] = [anchor(b.src), anchor(b.dst)];
      const srcLower = lineAt(b.src) === line;
      return { lower: srcLower ? xs : xd, upper: srcLower ? xd : xs, lo: Math.min(xs, xd), hi: Math.max(xs, xd) };
    };
    const crossings = (order: number[]): number => {
      let n = 0;
      order.forEach((i, li) =>
        order.forEach((j, lj) => {
          if (i === j) return;
          const [a, b] = [ends(i), ends(j)];
          const x = lj < li ? a.lower : a.upper;
          if (x > b.lo && x < b.hi) n++;
        }),
      );
      return n;
    };
    let best = cross;
    const permute = (rest: number[], done: number[]): void => {
      if (!rest.length) {
        if (crossings(done) < crossings(best)) best = done;
        return;
      }
      rest.forEach((i, k) => permute([...rest.slice(0, k), ...rest.slice(k + 1)], [...done, i]));
    };
    if (cross.length <= 5) permute(cross, []);
    best.forEach((i, k) => (routes[i]!.level = first + k));
  }
  // room is always kept between two lines; above the first and below the last only for what the lesson shows
  const levels = (line: number, side: 'up' | 'down'): number => {
    const outer = side === 'up' ? line === 0 : line === nLines - 1;
    return Math.max(0, ...routes.map((r, i) => (r.line === line && r.side === side && (!outer || kept(fig.bridges[i]!)) ? r.level : 0)));
  };

  // vertical bands of each line, top to bottom: bridge levels above, oxidation states, the formula, bridge levels below
  const oxSize = size * OX_K;
  const oxH = Math.max(0, ...fig.terms.flatMap((t) => t.parts.map((p) => (p.ox ? (typesetMath(p.ox).h + typesetMath(p.ox).d) * oxSize : 0))));
  const oxD = Math.max(0, ...fig.terms.flatMap((t) => t.parts.map((p) => (p.ox ? typesetMath(p.ox).d * oxSize : 0))));
  const lines: LineBox[] = [];
  let y = 8;
  for (let i = 0; i < nLines; i++) {
    const [up, down] = [levels(i, 'up'), levels(i, 'down')];
    const legTop = y + up * LEVEL_H; // where the upper legs leave the formula
    const oxBase = legTop + OX_CLEAR + oxH - oxD;
    const base = legTop + OX_CLEAR + oxH + 3 + 0.75 * size;
    const legBottom = base + 0.3 * size + 4;
    lines.push({ legTop, legBottom, oxBase, base, up, down });
    y = legBottom + down * LEVEL_H + (down ? 4 : 0) + LINE_GAP;
  }
  const h = Math.ceil(y - LINE_GAP + 6);

  // legs. Each end of a bridge leaves its atom upwards or downwards; legs that share an atom on
  // the same side stand LEG_GAP apart, ordered so that no line has to cross another bridge's leg
  // there: bridges running off to the left stand left of those running off to the right, and of
  // two running the same way the higher one stands on the outside.
  const here = (e: readonly [number, number], at: readonly [number, number]): boolean => e[0] === at[0] && e[1] === at[1];
  /** the side of its atom an end of bridge i is on: above it unless the bridge runs below the line, or comes down from this line to a lower one */
  const sideAt = (i: number, at: readonly [number, number]): 'up' | 'down' => {
    const r = routes[i]!;
    return r.cross ? (lineAt(at) === r.line ? 'up' : 'down') : r.side;
  };
  const ends = (i: number): (readonly [number, number])[] => [fig.bridges[i]!.src, fig.bridges[i]!.dst];
  const spread = (i: number, at: readonly [number, number]): number => {
    const side = sideAt(i, at);
    const place = (o: number): number => {
      const b = fig.bridges[o]!;
      return anchor(here(b.src, at) ? b.dst : b.src) < anchor(at) ? -10 + routes[o]!.level : 10 - routes[o]!.level;
    };
    const group = fig.bridges.map((_, o) => o).filter((o) => ends(o).some((e) => here(e, at) && sideAt(o, e) === side)).sort((p, q) => place(p) - place(q));
    return (group.indexOf(i) - (group.length - 1) / 2) * LEG_GAP;
  };
  const boxes: BridgeBox[] = fig.bridges.map((b, i) => {
    const r = routes[i]!;
    const ln = lines[r.line]!;
    const [xs, xd] = [anchor(b.src) + spread(i, b.src), anchor(b.dst) + spread(i, b.dst)];
    const leave = (at: readonly [number, number]): number => (sideAt(i, at) === 'up' ? lines[lineAt(at)]!.legTop : lines[lineAt(at)]!.legBottom);
    const y1 = r.side === 'up' ? ln.legTop - (r.level - 1) * LEVEL_H - LEG : ln.legBottom + (r.level - 1) * LEVEL_H + LEG;
    const color = b.style === 'single' ? CHEM_COLORS.wire : b.above ? CHEM_COLORS.gain : CHEM_COLORS.loss;
    const room = r.side === 'up' ? ln.up : ln.down;
    return { b, line: r.line, side: r.side, level: r.level, xs, xd, y0: leave(b.src), yd: leave(b.dst), y1, head: sideAt(i, b.dst) === 'up' ? 1 : -1, lx: 0, ly: 0, color, over: Math.max(0, r.level - room) * LEVEL_H };
  });
  // labels: on the far side of the line, clear of every leg that passes there (another bridge's,
  // or its own leg coming down from the line above). Over the middle of the line when that is
  // free, else as near to it as possible, beyond an end of the line when it is too short.
  for (const bx of boxes) {
    const lb = measureRuns(bx.b.label, LABEL_SIZE);
    bx.ly = bx.side === 'up' ? bx.y1 - 5 - lb.d : bx.y1 + 5 + lb.h;
    const [top, bottom] = [bx.ly - lb.h - 2, bx.ly + lb.d + 2];
    const [lo, hi] = [Math.min(bx.xs, bx.xd), Math.max(bx.xs, bx.xd)];
    const legs = boxes.flatMap((o) => [[o.xs, o.y0], [o.xd, o.yd]].filter(([, ye]) => Math.min(ye!, o.y1) < bottom && Math.max(ye!, o.y1) > top).map(([xe]) => xe!));
    const mid = (lo + hi) / 2;
    const free = (c: number): boolean => c - lb.w / 2 >= 4 && c + lb.w / 2 <= w - 4 && legs.every((v) => v < c - lb.w / 2 - 5 || v > c + lb.w / 2 + 5);
    let cx = mid;
    for (let d = 0; d <= (hi - lo) / 2 + lb.w; d += 4) {
      if (free(mid + d)) { cx = mid + d; break; }
      if (free(mid - d)) { cx = mid - d; break; }
    }
    bx.lx = clamp(cx - lb.w / 2, 4, w - lb.w - 4);
  }

  const out: ChemLayout = { size, h, lines, base: lines[0]!.base, oxBase: lines[0]!.oxBase, terms, arrow, units: unit, bridges: boxes };
  if (!layouts.has(fig)) layouts.set(fig, new Map());
  layouts.get(fig)!.set(key, out);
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

/**
 * Centre x of every state label that is shown, by "term,part". A label sits over its element
 * symbol; labels that would run into each other there (narrow neighbours: K, Mn and O of KMnO4)
 * are moved apart just enough, keeping their order and their common centre. A label that is still
 * fading in pushes with a part of its width, so the others slide aside instead of jumping.
 */
function oxSpots(fig: ChemFig, L: ChemLayout, shown: ReadonlyMap<string, number>): Map<string, number> {
  const out = new Map<string, number>();
  const s = L.size * OX_K;
  const byLine = new Map<number, { key: string; c: number; hw: number }[]>();
  fig.terms.forEach((t, ti) =>
    t.parts.forEach((part, pi) => {
      const p = shown.get(`${ti},${pi}`) ?? 0;
      if (p <= 0 || part.ox == null) return;
      const tb = L.terms[ti]!;
      if (!byLine.has(tb.line)) byLine.set(tb.line, []);
      byLine.get(tb.line)!.push({ key: `${ti},${pi}`, c: tb.parts[pi]!.cx, hw: ((typesetMath(part.ox).w * s + OX_GAP) / 2) * easeOut(clamp01(p * 2)) });
    }),
  );
  for (const items of byLine.values()) {
    items.sort((a, b) => a.c - b.c);
    // groups of labels standing side by side; `sum / n` is the left end that moves them least
    const groups: { n: number; sum: number; w: number; items: typeof items }[] = [];
    for (const it of items) {
      let g = { n: 1, sum: it.c - it.hw, w: 2 * it.hw, items: [it] };
      for (let prev = groups[groups.length - 1]; prev && prev.sum / prev.n + prev.w > g.sum / g.n; prev = groups[groups.length - 1]) {
        groups.pop();
        g = { n: prev.n + g.n, sum: prev.sum + g.sum - g.n * prev.w, w: prev.w + g.w, items: [...prev.items, ...g.items] };
      }
      groups.push(g);
    }
    for (const g of groups) {
      let x = g.sum / g.n;
      for (const it of g.items) {
        out.set(it.key, x + it.hw);
        x += 2 * it.hw;
      }
    }
  }
  return out;
}

/** How far a bridge that the block keeps no room for has pushed the block open (0..1). */
const opened = (p: number): number => easeOut(clamp01(p * 4));

/** SVG markup of the equation in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function chemSvg(fig: ChemFig, ops: FigOps, box: FigBox): string {
  const C = CHEM_COLORS;
  const L = chemLayout(fig, box.w, box.used);
  const st = chemState(fig, ops);
  const { size } = L;
  const out: string[] = [];
  const under: string[] = []; // flashes behind the writing
  // the skeleton is written unit by unit, like the characters of a text line
  const swept = (unit: number): number => clamp01(st.eqn * L.units - unit);
  const fade = (o: number, body: string): string => (o >= 1 ? body : `<g opacity="${f2(o)}">${body}</g>`);
  const baseOf = (ti: number): number => L.lines[L.terms[ti]!.line]!.base;
  const flash = (x: number, y: number, w: number, h: number, v: number): void => {
    under.push(`<rect x="${f2(x - 3)}" y="${f2(y - 3)}" width="${f2(w + 6)}" height="${f2(h + 6)}" rx="5" fill="${PULSE}" fill-opacity="${f2(0.24 * v)}" stroke="${PULSE}" stroke-opacity="${f2(0.9 * v)}" stroke-width="1.4"/>`);
  };
  // a pulse may name a state label that is not shown: it flashes where the label would be
  const oxAt = oxSpots(fig, L, st.ox);
  const oxBox = (ti: number, pi: number): { x: number; w: number; m: MathSvg } => {
    const m = typesetMath(fig.terms[ti]!.parts[pi]!.ox!);
    const w = m.w * size * OX_K;
    return { x: (oxAt.get(`${ti},${pi}`) ?? L.terms[ti]!.parts[pi]!.cx) - w / 2, w, m };
  };

  fig.terms.forEach((t, ti) => {
    const tb = L.terms[ti]!;
    const ln = L.lines[tb.line]!;
    const base = ln.base;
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
    if (tb.tag && at(tb.tag.unit) > 0) {
      const tag = tb.tag;
      body += fade(at(tag.unit), tag.pieces.map((pc) => ('m' in pc ? mathMarkup(pc.m, tag.x + pc.dx * size, base, size * TAG_K, C.tag) : boardText(pc.s, tag.x + pc.dx * size, base, size * TAG_K, C.tag))).join(''));
    }
    if (tb.state && at(tb.state.unit) > 0) body += fade(at(tb.state.unit), mathMarkup(tb.state.m, tb.state.x, base, size, C.ink));
    if (body) out.push(`<g data-term="${t.id}" data-x="${f2(tb.x)}" data-w="${f2(tb.w)}">${body}</g>`);
    const cp = st.coef.get(ti) ?? 0;
    if (tb.coef && cp > 0) {
      const e = easeOut(cp);
      out.push(`<g opacity="${f2(clamp01(cp * 1.6))}">${mathMarkup(tb.coef.m, tb.coef.x, base - (1 - e) * 5, size, C.coef, ` data-coef="${t.id}"`)}</g>`);
    }
    // oxidation states over the element symbols
    tb.parts.forEach((_, pi) => {
      const p = st.ox.get(`${ti},${pi}`) ?? 0;
      if (p <= 0 || t.parts[pi]!.ox == null) return;
      const ob = oxBox(ti, pi);
      out.push(`<g opacity="${f2(clamp01(p * 1.6))}">${mathMarkup(ob.m, ob.x, ln.oxBase - (1 - easeOut(p)) * 4, size * OX_K, C.ox, ` data-ox="${t.id}:${pi}"`)}</g>`);
    });
  });

  // the arrow of the skeleton, replaced by the long equals of the balanced equation
  if (L.arrow) {
    const axis = L.lines[L.arrow.line]!.base - 0.25 * size;
    const [x0, x1] = [L.arrow.x, L.arrow.x + L.arrow.w];
    const o = swept(L.arrow.unit) * (1 - clamp01(st.eqsign * 2.5));
    if (o > 0 && fig.arrow !== '=') {
      out.push(fade(o,
        `<path d="${roughLine([[x0, axis], [x1 - 1, axis]], 'chem-arrow', { roughness: 0.4, bowing: 0.2 })}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round"/>` +
          `<path d="${arrowHead([x1, axis], 1, 0, 7)}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` +
          (fig.arrow === '<=>' ? `<path d="${arrowHead([x0, axis], -1, 0, 7)}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` : '')));
    }
    const eq = fig.arrow === '=' ? swept(L.arrow.unit) : clamp01((st.eqsign - 0.25) / 0.75);
    if (eq > 0) {
      const gap = 0.13 * size;
      out.push(`<g data-ent="eqsign">` + [-gap, gap].map((dy, i) => strokeReveal(roughLine([[x0, axis + dy], [x1, axis + dy]], `chem-eq${i}`, { roughness: 0.4, bowing: 0.2 }), easeOut(eq), C.ink, 1.6)).join('') + '</g>');
    }
  }

  // electron-transfer bridges: out of the source atom, across, and an arrow into the destination.
  // One that the block keeps no room for is drawn outside it; the board has grown the block (`chemExtra`).
  const bridgePath = (bx: BridgeBox): Pt[] => [[bx.xs, bx.y0], [bx.xs, bx.y1], [bx.xd, bx.y1], [bx.xd, bx.yd]];
  for (const bx of L.bridges) {
    const p = st.bridge.get(bx.b.id) ?? 0;
    if (p <= 0) continue;
    const line = clamp01(p / 0.7);
    out.push(
      `<g data-bridge="${bx.b.id}">` +
        strokeReveal(roughLine(bridgePath(bx), `chem-${bx.b.id}`, { roughness: 0.55, bowing: 0.3 }), line, bx.color, 1.6) +
        (line >= 1 ? `<path d="${arrowHead([bx.xd, bx.yd + bx.head], 0, bx.head, 7)}" fill="none" stroke="${bx.color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>` : '') +
        (p > 0.7 ? `<g opacity="${f2(clamp01((p - 0.7) / 0.3))}">${runsMarkup(bx.b.label, bx.lx, bx.ly, LABEL_SIZE, bx.color)}</g>` : '') +
        '</g>',
    );
  }

  // pulses
  for (const { s, v } of st.pulses) {
    let m: RegExpExecArray | null;
    const termFlash = (ti: number): void => flash(L.terms[ti]!.x, baseOf(ti) - 0.78 * size, L.terms[ti]!.w, 1.05 * size, v);
    const coefFlash = (ti: number): void => {
      const c = L.terms[ti]!.coef;
      if (c) flash(c.x, baseOf(ti) - 0.74 * size, c.w, 0.82 * size, v);
    };
    const bx = L.bridges.find((b) => b.b.id === s);
    if (bx) {
      // one the block keeps no room for can only flash once it is drawn and the block has opened
      // (in a live answer the player shows it first: `flashBasis`)
      if (bx.over > 0 && (st.bridge.get(s) ?? 0) <= 0) continue;
      // a bridge that is still being drawn flashes as far as it has got
      const drawn = st.bridge.has(s) ? ` pathLength="1" stroke-dasharray="1" stroke-dashoffset="${f2(1 - clamp01(st.bridge.get(s)! / 0.7))}"` : '';
      const d = roughLine(bridgePath(bx), `chem-${bx.b.id}`, { roughness: 0.55, bowing: 0.3 });
      out.push(`<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(6 + 5 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"${drawn}/>`,
        `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(1.6 + 1.4 * v)}" stroke-opacity="${f2(v)}" stroke-linecap="round" stroke-linejoin="round"${drawn}/>`);
    } else if (s === 'eqn') fig.terms.forEach((_, ti) => termFlash(ti));
    else if (s === 'coefs') fig.terms.forEach((_, ti) => coefFlash(ti));
    else if (s === 'eqsign') {
      if (L.arrow) flash(L.arrow.x, L.lines[L.arrow.line]!.base - 0.55 * size, L.arrow.w, 0.6 * size, v);
    } else if ((m = COEF_RE.exec(s))) {
      const ti = fig.terms.findIndex((t) => t.id === m![1]);
      if (ti >= 0) coefFlash(ti);
    } else if ((m = OX_RE.exec(s))) {
      for (const [ti, pi] of oxTargets(fig, m[1]!, m[2])) {
        const ob = oxBox(ti, pi);
        flash(ob.x, L.lines[L.terms[ti]!.line]!.oxBase - ob.m.h * size * OX_K, ob.w, (ob.m.h + ob.m.d) * size * OX_K, v);
      }
    } else {
      const ti = fig.terms.findIndex((t) => t.id === s);
      if (ti >= 0) termFlash(ti);
    }
  }
  return under.join('') + out.join('');
}

/** Room for the bridges on show that the block keeps none for: the block opens as they start to be drawn. */
function chemExtra(fig: ChemFig, ops: FigOps, box: FigBox): { top: number; bottom: number } {
  const L = chemLayout(fig, box.w, box.used);
  const st = chemState(fig, ops);
  const need = (side: 'up' | 'down'): number => Math.max(0, ...L.bridges.map((bx) => (bx.side === side && bx.over > 0 ? bx.over * opened(st.bridge.get(bx.b.id) ?? 0) : 0)));
  return { top: need('up'), bottom: need('down') };
}

export const chemRenderer: FigRenderer<'chem'> = {
  kind: 'chem',
  drag: null,
  height: (fig, used) => chemLayout(fig, COLUMN, used).h,
  svg: chemSvg,
  extra: chemExtra,
  // nothing of a reaction can be pointed at without the equation it belongs to
  basis: (fig, ents) => ['eqn', ...ents.filter((s) => s !== 'eqn')],
};
