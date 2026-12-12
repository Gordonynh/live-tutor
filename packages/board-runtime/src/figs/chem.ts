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
import { INK, PULSE, arrowHead, boardText, measureRuns, runsMarkup, type Pt } from './draw';
import { ROUGH, sketchArrow, sketchD, sketchLine, sketchSvg } from './sketch';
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
/**
 * the same for an equation with electron-transfer bridges: broken, its bridges can no longer all
 * run above and below it as in the textbook, so it is written smaller first (still the size of a
 * gloss under a formula, the board's smallest running text)
 */
const MIN_SIZE_BRIDGED = 15;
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
/** px: from the end of the longest line to the innermost run of a bridge down the side of a broken equation */
const SIDE_GAP = 8;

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

type Side = 'up' | 'down';
/** a band of bridge levels: above or below the formula of one line */
interface Zone {
  line: number;
  side: Side;
  level: number;
}

interface BridgeBox {
  b: ChemBridge;
  /** its label runs above (`up`) or below (`down`) the formula of `line`, on this level (1 = nearest) */
  line: number;
  side: Side;
  level: number;
  /** every band it runs in: one, or for a bridge between two lines of a broken equation the one above the upper line and the one below the lower */
  zones: Zone[];
  /** leg x at the source and at the destination */
  xs: number;
  xd: number;
  /** y where the legs leave the formula at the source (`y0`) and at the destination (`yd`); y of the horizontal line at the source end (`y1`) and at the destination end (`y2`, the same unless it changes lines) */
  y0: number;
  yd: number;
  y1: number;
  y2: number;
  /** x of the run down the side of the equation that joins `y1` and `y2`, for a bridge between two lines; null otherwise */
  xm: number | null;
  /** +1: the head points down into the destination atom, -1: up */
  head: 1 | -1;
  /** label: left end, baseline */
  lx: number;
  ly: number;
  color: string;
  /** px it reaches beyond the room the block keeps (a level above the first line or below the last that the lesson never uses): above, below, the larger */
  overUp: number;
  overDown: number;
  over: number;
}

/** The stroke of a bridge: out of the source atom, along its band(s), and into the destination. */
export const bridgePath = (bx: BridgeBox): Pt[] =>
  bx.xm == null
    ? [[bx.xs, bx.y0], [bx.xs, bx.y1], [bx.xd, bx.y1], [bx.xd, bx.yd]]
    : [[bx.xs, bx.y0], [bx.xs, bx.y1], [bx.xm, bx.y1], [bx.xm, bx.y2], [bx.xd, bx.y2], [bx.xd, bx.yd]];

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

/** Whether two axis-parallel segments cross inside both (a horizontal one through a vertical one). */
function crosses(p: Pt, q: Pt, r: Pt, t: Pt): boolean {
  const flat = (a: Pt, b: Pt): boolean => Math.abs(a[1] - b[1]) < 1e-6;
  if (flat(p, q) === flat(r, t)) return false;
  const [[h0, h1], [v0, v1]] = flat(p, q) ? [[p, q], [r, t]] : [[r, t], [p, q]];
  const [x, y] = [v0[0], h0[1]];
  return x > Math.min(h0[0], h1[0]) + 1e-6 && x < Math.max(h0[0], h1[0]) - 1e-6 && y > Math.min(v0[1], v1[1]) + 1e-6 && y < Math.max(v0[1], v1[1]) - 1e-6;
}

/**
 * Where the equation is broken: `out[i]` is the line of term i. One line when it fits at
 * `min` or larger; otherwise as few lines as bring it back to that size, broken in front of
 * a `+` or the arrow so that the longest line is as short as possible, at the arrow when that
 * does as well as anything else.
 */
function breakLines(widths: { sep: number; body: number }[], arrowAt: number, avail: number, min: number): { line: number[]; em: number } {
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
  for (let k = 1; k < n && avail / pick.em < min; k++) {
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
    pick = a && (a.em <= b.em + 1e-9 || avail / a.em >= min) ? a : b;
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
  const min = fig.bridges.length ? MIN_SIZE_BRIDGED : MIN_SIZE;
  let pad = PAD_X;
  let { line: lineOf, em } = breakLines(widths, arrowAt, w - 2 * pad, min);
  // broken with bridges between its lines: they run down the side of the equation, so it keeps
  // room there for one run beside the other
  const changing = (lo: number[]): number => fig.bridges.filter((b) => lo[b.src[0]] !== lo[b.dst[0]]).length;
  if (changing(lineOf) > 1) {
    pad = Math.max(PAD_X, SIDE_GAP + 3 + (changing(lineOf) - 1) * LEG_GAP);
    ({ line: lineOf, em } = breakLines(widths, arrowAt, w - 2 * pad, min));
  }
  const size = Math.min(MAX_SIZE, (w - 2 * pad) / (em || 1));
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

  // bridges: the bands each runs in. Both ends on one line: above or below that line (as the
  // lesson says), the single-line bridge one level beyond a double one that runs there too. Ends
  // on two lines of a broken equation: as in the textbook, outside the equation rather than
  // through the gap between its lines: up out of the upper line over it, down the side of the
  // equation, under the lower line and up into its atom (or the other way round); its label over
  // the upper line for a bridge drawn above, under the lower one for a bridge drawn below. In each
  // band such bridges run beyond the double bridges of that line and inside the single-line one;
  // which side each takes and how they nest is the way that makes the fewest strokes cross.
  const lineAt = (at: readonly [number, number]): number => terms[at[0]]?.line ?? 0;
  const anchor = (at: readonly [number, number]): number => terms[at[0]]?.parts[at[1]]?.cx ?? 0;
  const right = left + em * size;
  const cross = fig.bridges.map((_, i) => i).filter((i) => lineAt(fig.bridges[i]!.src) !== lineAt(fig.bridges[i]!.dst));
  const zoneOf = (i: number): { line: number; side: Side }[] => {
    const b = fig.bridges[i]!;
    const [ls, ld] = [lineAt(b.src), lineAt(b.dst)];
    if (ls === ld) return [{ line: ls, side: b.above ? 'up' : 'down' }];
    return [{ line: Math.min(ls, ld), side: 'up' }, { line: Math.max(ls, ld), side: 'down' }];
  };
  const same = (a: { line: number; side: Side }, z: { line: number; side: Side }): boolean => a.line === z.line && a.side === z.side;
  const isCross = (i: number): boolean => cross.includes(i);
  const doubleIn = (z: { line: number; side: Side }): number =>
    fig.bridges.some((b, k) => !isCross(k) && b.style !== 'single' && same(zoneOf(k)[0]!, z)) ? 1 : 0;
  const crossIn = (z: { line: number; side: Side }): number[] => cross.filter((k) => zoneOf(k).some((o) => same(o, z)));
  /** run down the left (`l`) or the right side; `k`-th from the equation */
  const sideX = (s: 'l' | 'r', k: number): number => clamp(s === 'l' ? left - SIDE_GAP - k * LEG_GAP : right + SIDE_GAP + k * LEG_GAP, 2, w - 2);
  const marginOf = (i: number, rank: number[], sides: Map<number, 'l' | 'r'>): number => {
    const s = sides.get(i)!;
    return sideX(s, cross.filter((k) => sides.get(k) === s && rank.indexOf(k) < rank.indexOf(i)).length);
  };
  /**
   * Levels of bridge i for a nesting of the bridges between lines (`rank`: inside out) and the
   * sides they run down. One between lines runs beyond those inside it whose line in that band it
   * would overlap (one going off to the left and one to the right can share a level).
   */
  const zonesFor = (i: number, rank: number[], sides: Map<number, 'l' | 'r'>): Zone[] => {
    const span = (k: number, z: { line: number; side: Side }): [number, number] => {
      const b = fig.bridges[k]!;
      const x = anchor(lineAt(b.src) === z.line ? b.src : b.dst);
      const m = marginOf(k, rank, sides);
      return [Math.min(x, m), Math.max(x, m)];
    };
    const crossLevel = (k: number, z: { line: number; side: Side }): number => {
      const [lo, hi] = span(k, z);
      const inner = crossIn(z).filter((o) => rank.indexOf(o) < rank.indexOf(k) && span(o, z)[1] > lo - LEG_GAP && span(o, z)[0] < hi + LEG_GAP);
      return Math.max(doubleIn(z), ...inner.map((o) => crossLevel(o, z))) + 1;
    };
    return zoneOf(i).map((z) => {
      if (isCross(i)) return { ...z, level: crossLevel(i, z) };
      if (fig.bridges[i]!.style !== 'single') return { ...z, level: 1 };
      return { ...z, level: Math.max(doubleIn(z), ...crossIn(z).map((o) => crossLevel(o, z))) + 1 };
    });
  };
  // pick the nesting and sides: count the crossings of the strokes in band order (each line from
  // its upper bands down to its lower ones), then the shortest way round
  let rank = [...cross];
  let sides = new Map(cross.map((i) => [i, (anchor(fig.bridges[i]!.src) + anchor(fig.bridges[i]!.dst)) / 2 < (left + right) / 2 ? 'l' : 'r'] as [number, 'l' | 'r']));
  if (cross.length && cross.length <= 4) {
    const bandY = (z: Zone): number => z.line * 1000 + (z.side === 'up' ? -z.level : 100 + z.level);
    const legY = (at: readonly [number, number], side: Side): number => lineAt(at) * 1000 + (side === 'up' ? 0 : 100);
    const strokes = (rk: number[], sd: Map<number, 'l' | 'r'>): Pt[][] =>
      fig.bridges.map((b, i) => {
        const zs = zonesFor(i, rk, sd);
        const [xs, xd] = [anchor(b.src), anchor(b.dst)];
        if (!isCross(i)) {
          const y = bandY(zs[0]!);
          return [[xs, legY(b.src, zs[0]!.side)], [xs, y], [xd, y], [xd, legY(b.dst, zs[0]!.side)]];
        }
        const srcUp = lineAt(b.src) < lineAt(b.dst);
        const [zs0, zd] = srcUp ? [zs[0]!, zs[1]!] : [zs[1]!, zs[0]!];
        const xm = marginOf(i, rk, sd);
        return [[xs, legY(b.src, zs0.side)], [xs, bandY(zs0)], [xm, bandY(zs0)], [xm, bandY(zd)], [xd, bandY(zd)], [xd, legY(b.dst, zd.side)]];
      });
    const score = (rk: number[], sd: Map<number, 'l' | 'r'>): number => {
      const segs = strokes(rk, sd).map((p) => p.slice(1).map((q, j) => [p[j]!, q] as [Pt, Pt]));
      let n = 0;
      segs.forEach((a, i) => segs.forEach((c, j) => {
        if (j <= i) return;
        for (const [p, q] of a) for (const [r, t] of c) if (crosses(p, q, r, t)) n++;
      }));
      const len = cross.reduce((s, i) => s + Math.abs(anchor(fig.bridges[i]!.src) - marginOf(i, rk, sd)) + Math.abs(anchor(fig.bridges[i]!.dst) - marginOf(i, rk, sd)), 0);
      return n * 1e6 + len;
    };
    let best = score(rank, sides);
    const perms = (rest: number[], done: number[]): number[][] => (rest.length ? rest.flatMap((i, k) => perms([...rest.slice(0, k), ...rest.slice(k + 1)], [...done, i])) : [done]);
    for (const rk of perms(cross, []))
      for (let m = 0; m < 1 << cross.length; m++) {
        const sd = new Map(cross.map((i, k) => [i, m & (1 << k) ? 'r' : 'l'] as [number, 'l' | 'r']));
        const s = score(rk, sd);
        if (s < best - 1e-9) [best, rank, sides] = [s, rk, sd];
      }
  }
  const routes = fig.bridges.map((_, i) => zonesFor(i, rank, sides));
  // room is always kept between two lines; above the first and below the last only for what the lesson shows
  const levels = (line: number, side: Side): number => {
    const outer = side === 'up' ? line === 0 : line === nLines - 1;
    return Math.max(0, ...routes.flatMap((zs, i) => zs.filter((z) => z.line === line && z.side === side && (!outer || kept(fig.bridges[i]!))).map((z) => z.level)));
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
  const bandAt = (z: Zone): number => (z.side === 'up' ? lines[z.line]!.legTop - (z.level - 1) * LEVEL_H - LEG : lines[z.line]!.legBottom + (z.level - 1) * LEVEL_H + LEG);

  // legs. Each end of a bridge leaves its atom upwards or downwards; legs that share an atom on
  // the same side stand LEG_GAP apart, ordered so that no line has to cross another bridge's leg
  // there: bridges running off to the left (to the other end, or to the left side of the
  // equation) stand left of those running off to the right, and of two running the same way the
  // higher one stands on the outside.
  const here = (e: readonly [number, number], at: readonly [number, number]): boolean => e[0] === at[0] && e[1] === at[1];
  /** the band the end of bridge i at `at` runs in */
  const zoneAt = (i: number, at: readonly [number, number]): Zone => {
    const zs = routes[i]!;
    return zs.length === 1 ? zs[0]! : lineAt(at) === zs[0]!.line ? zs[0]! : zs[1]!;
  };
  const ends = (i: number): (readonly [number, number])[] => [fig.bridges[i]!.src, fig.bridges[i]!.dst];
  const spread = (i: number, at: readonly [number, number]): number => {
    const side = zoneAt(i, at).side;
    const place = (o: number): number => {
      const b = fig.bridges[o]!;
      const toward = isCross(o) ? marginOf(o, rank, sides) : anchor(here(b.src, at) ? b.dst : b.src);
      const lv = zoneAt(o, here(b.src, at) ? b.src : b.dst).level;
      return toward < anchor(at) ? -10 + lv : 10 - lv;
    };
    const group = fig.bridges.map((_, o) => o).filter((o) => ends(o).some((e) => here(e, at) && zoneAt(o, e).side === side)).sort((p, q) => place(p) - place(q));
    return (group.indexOf(i) - (group.length - 1) / 2) * LEG_GAP;
  };
  /** whether the label of bridge i runs along its horizontal line at the source end */
  const labelAtSrc: boolean[] = [];
  const boxes: BridgeBox[] = fig.bridges.map((b, i) => {
    const zs = routes[i]!;
    const [zs0, zd] = [zoneAt(i, b.src), zoneAt(i, b.dst)];
    // between two lines the label goes over the upper line for a bridge drawn above, under the
    // lower for one drawn below; on the other one when its own is too short for it and that is longer
    let lab = zs.length === 1 ? zs[0]! : b.above ? zs[0]! : zs[1]!;
    if (isCross(i)) {
      const reach = (z: Zone): number => Math.abs(marginOf(i, rank, sides) - anchor(z === zs0 ? b.src : b.dst));
      const other = lab === zs[0] ? zs[1]! : zs[0]!;
      if (reach(lab) < measureRuns(b.label, LABEL_SIZE).w + 10 && reach(other) > reach(lab)) lab = other;
    }
    labelAtSrc[i] = lab === zs0;
    const [xs, xd] = [anchor(b.src) + spread(i, b.src), anchor(b.dst) + spread(i, b.dst)];
    const leave = (at: readonly [number, number], z: Zone): number => (z.side === 'up' ? lines[lineAt(at)]!.legTop : lines[lineAt(at)]!.legBottom);
    const color = b.style === 'single' ? CHEM_COLORS.wire : b.above ? CHEM_COLORS.gain : CHEM_COLORS.loss;
    const over = (side: Side): number => Math.max(0, ...zs.filter((z) => z.side === side).map((z) => (z.level - (side === 'up' ? lines[z.line]!.up : lines[z.line]!.down)) * LEVEL_H));
    const [overUp, overDown] = [over('up'), over('down')];
    return {
      b, line: lab.line, side: lab.side, level: lab.level, zones: zs,
      xs, xd, y0: leave(b.src, zs0), yd: leave(b.dst, zd), y1: bandAt(zs0), y2: bandAt(zd), xm: isCross(i) ? marginOf(i, rank, sides) : null,
      head: zd.side === 'up' ? 1 : -1, lx: 0, ly: 0, color, overUp, overDown, over: Math.max(overUp, overDown),
    };
  });
  // labels: on the far side of the line that carries them, clear of every leg and side run that
  // passes there. Over the middle of the line when that is free, else as near to it as possible,
  // beyond an end of the line when it is too short.
  const uprights = boxes.flatMap((o) => {
    const p = bridgePath(o);
    return p.slice(1).flatMap((q, j) => (Math.abs(q[0] - p[j]![0]) < 1e-6 ? [{ x: q[0], y0: Math.min(q[1], p[j]![1]), y1: Math.max(q[1], p[j]![1]) }] : []));
  });
  boxes.forEach((bx, i) => {
    const lb = measureRuns(bx.b.label, LABEL_SIZE);
    const onSrc = labelAtSrc[i]!;
    const yl = onSrc ? bx.y1 : bx.y2;
    bx.ly = bx.side === 'up' ? yl - 5 - lb.d : yl + 5 + lb.h;
    const [top, bottom] = [bx.ly - lb.h - 2, bx.ly + lb.d + 2];
    const [a, c] = bx.xm == null ? [bx.xs, bx.xd] : [bx.xm, onSrc ? bx.xs : bx.xd];
    const [lo, hi] = [Math.min(a, c), Math.max(a, c)];
    const legs = uprights.filter((u) => u.y0 < bottom && u.y1 > top).map((u) => u.x);
    const mid = (lo + hi) / 2;
    const free = (cx: number): boolean => cx - lb.w / 2 >= 4 && cx + lb.w / 2 <= w - 4 && legs.every((v) => v < cx - lb.w / 2 - 5 || v > cx + lb.w / 2 + 5);
    let cx = mid;
    for (let d = 0; d <= (hi - lo) / 2 + lb.w; d += 4) {
      if (free(mid + d)) { cx = mid + d; break; }
      if (free(mid - d)) { cx = mid - d; break; }
    }
    bx.lx = clamp(cx - lb.w / 2, 4, w - lb.w - 4);
  });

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
      // v0.6: the reaction arrow in one stroke (shaft and head)
      out.push(fade(o,
        sketchSvg(sketchArrow([[x0, axis], [x1, axis]], 'chem-arrow', { roughness: ROUGH.curve, bowing: 0.2, width: 1.5 }, 7), 1, C.ink) +
          (fig.arrow === '<=>' ? `<path d="${arrowHead([x0, axis], -1, 0, 7)}" fill="none" stroke="${C.ink}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` : '')));
    }
    const eq = fig.arrow === '=' ? swept(L.arrow.unit) : clamp01((st.eqsign - 0.25) / 0.75);
    if (eq > 0) {
      const gap = 0.13 * size;
      // the two bars one after the other, like a pen
      const bars = [-gap, gap].flatMap((dy, i) => sketchLine([[x0, axis + dy], [x1, axis + dy]], `chem-eq${i}`, { roughness: ROUGH.curve, bowing: 0.2, width: 1.6, single: true }));
      out.push(`<g data-ent="eqsign">${sketchSvg(bars, easeOut(eq), C.ink)}</g>`);
    }
  }

  // electron-transfer bridges: out of the source atom, across, and an arrow into the destination.
  // One that the block keeps no room for is drawn outside it; the board has grown the block (`chemExtra`).
  const bridgeStrokes = (bx: BridgeBox) => sketchArrow(bridgePath(bx), `chem-${bx.b.id}`, { roughness: 0.55, bowing: 0.3, width: 1.6, single: true }, 7);
  for (const bx of L.bridges) {
    const p = st.bridge.get(bx.b.id) ?? 0;
    if (p <= 0) continue;
    const line = clamp01(p / 0.7);
    out.push(
      `<g data-bridge="${bx.b.id}">` +
        // v0.6: out of the source, across and down into the destination with the head: one stroke
        sketchSvg(bridgeStrokes(bx), line, bx.color, { extra: ' data-wire' }) +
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
      const d = sketchD(bridgeStrokes(bx));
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
  const need = (side: Side): number => Math.max(0, ...L.bridges.map((bx) => (side === 'up' ? bx.overUp : bx.overDown) * opened(st.bridge.get(bx.b.id) ?? 0)));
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
