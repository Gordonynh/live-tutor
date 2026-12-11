// pedigree: a pedigree chart (v0.3, docs/V03-ARCH.md §5.2). Entities: chart, gen(n), <individual>,
// pair(a,b), kids(a,b), ring(id), legend; `fig.meas` writes a tag (a genotype, a probability) under
// a symbol.
//
// Everything comes from `PedFig`: the kernel has laid the chart out (generation = row, `x` in chart
// units) and says who is whose child; nothing is inferred here. This file maps chart units to
// pixels with ONE scale, draws the standard symbols with a seeded hand-drawn stroke (square = male,
// circle = female, diamond = sex not known; filled = affected; `?` = phenotype not known), routes
// marriage and descent lines, and keeps tags clear of the lines and of each other.
import type { PedFig, PedInd } from '@lt/contracts';
import { pulseLevel } from '../fig3d';
import { BOARD_FONT } from '../font';
import { estimateMeasurer } from '../layout';
import { mathMarkup, typesetMath, type MathSvg } from '../typeset';
import { clamp, clamp01, easeOut, esc, f2 } from '../util';
import { HALO, INK, PULSE, haloMath, polyD, type Pt } from './draw';
import { ROUGH, sketchD, sketchEllipse, sketchLine, sketchSvg, type SketchPen, type Stroke } from './sketch';
import type { FigBox, FigOps, FigRenderer } from './registry';

/** Row pitch and margins of the chart in logical px; the block height follows from the generations. */
export const PED_ROW = 104;
export const PED_PAD = 28;

export const PED_COLORS = {
  ink: INK,
  line: '#3b455c',
  numeral: '#5c677d',
  ring: '#d9480f',
  tag: '#0b7285',
  legend: '#5c677d',
};

/** px: one chart unit is drawn between these; a chart too wide for the smaller one is scaled down, symbols included */
export const PED_UNIT_MIN = 50;
export const PED_UNIT_MAX = 120;
/** half size of a symbol at full scale; a diamond reaches this much further than a square */
const SYM = 15;
const DIAMOND = 1.2;
/** right edge of the column of generation numerals; margin on the right; y of the first row of symbols */
const NUM_COL = 44;
const PAD_R = 14;
const ROW0 = 44;
/** the sibship bar sits this far above the top of the children; a second bar in the same gap steps down by LANE */
const BAR_UP = 22;
const LANE = 7;
const TAG_SIZE = 14;
const TAG_MIN = 9;
/** em: the least height above the baseline a tag is given, so that tags without capitals line up with the others */
const TAG_ASCENT = 0.72;
const NUM_SIZE = 12;
const LEGEND_SIZE = 12.5;
const LEGEND_ROW = 20;

export const pedigreeHeight = (fig: PedFig): number => PED_PAD + PED_ROW * fig.gens.length;

export type PedEnt =
  | { t: 'chart' }
  | { t: 'legend' }
  | { t: 'gen'; n: number }
  | { t: 'ind' | 'ring'; id: string }
  /** index into `fig.unions` */
  | { t: 'pair' | 'kids'; u: number };

interface Index {
  byId: Map<string, PedInd>;
  /** individuals of each generation, left to right */
  rows: PedInd[][];
  /** "a,b" and "b,a" → index into fig.unions */
  union: Map<string, number>;
  /** generations of the two partners: the upper and the lower row */
  span: { lo: number; hi: number }[];
}

const indexes = new WeakMap<PedFig, Index>();

function indexOf(fig: PedFig): Index {
  let ix = indexes.get(fig);
  if (ix) return ix;
  const byId = new Map(fig.inds.map((i) => [i.id, i] as const));
  const rows: PedInd[][] = fig.gens.map(() => []);
  for (const i of fig.inds) rows[i.gen - 1]?.push(i);
  for (const row of rows) row.sort((a, b) => a.x - b.x || a.num - b.num);
  const union = new Map<string, number>();
  const span = fig.unions.map((u, k) => {
    union.set(`${u.a},${u.b}`, k).set(`${u.b},${u.a}`, k);
    const [ga, gb] = [byId.get(u.a)?.gen ?? 1, byId.get(u.b)?.gen ?? 1];
    return { lo: Math.min(ga, gb), hi: Math.max(ga, gb) };
  });
  ix = { byId, rows, union, span };
  indexes.set(fig, ix);
  return ix;
}

/** Parses an entity string against the chart; null for anything the chart does not have. */
export function parsePedEnt(fig: PedFig, s: string): PedEnt | null {
  const ix = indexOf(fig);
  if (s === 'chart' || s === 'legend') return { t: s };
  if (ix.byId.has(s)) return { t: 'ind', id: s };
  let m = /^gen\((\d+)\)$/.exec(s);
  if (m) return Number(m[1]) >= 1 && Number(m[1]) <= fig.gens.length ? { t: 'gen', n: Number(m[1]) } : null;
  m = /^ring\((\w+)\)$/.exec(s);
  if (m) return ix.byId.has(m[1]!) ? { t: 'ring', id: m[1]! } : null;
  m = /^(pair|kids)\((\w+),(\w+)\)$/.exec(s);
  if (!m) return null;
  const u = ix.union.get(`${m[2]},${m[3]}`);
  if (u == null || (m[1] === 'kids' && !fig.unions[u]!.kids.some((k) => ix.byId.has(k)))) return null;
  return { t: m[1] as 'pair' | 'kids', u };
}

// ---------- layout: fixed per chart and block width ----------

interface UnionGeom {
  /** "a,b" as in fig.unions */
  key: string;
  /** the marriage line, from the edge of one symbol to the edge of the other */
  pair: [Pt, Pt];
  /** where the descent line leaves the marriage line */
  mid: Pt;
  /** y of the sibship bar; x of each child and the top of its symbol */
  barY: number;
  kids: { x: number; top: number }[];
}

interface LegendRow {
  syms: Pick<PedInd, 'sex' | 'pheno'>[];
  label: string;
}

export interface PedLayout {
  /** px per chart unit and half size of a symbol */
  unit: number;
  s: number;
  /** centre of every symbol */
  at: Map<string, Pt>;
  rowY(gen: number): number;
  unions: UnionGeom[];
  legend: { x: number; y: number; w: number; h: number; rows: LegendRow[] };
}

const reach = (ind: PedInd, s: number): number => (ind.sex === 'unknown' ? DIAMOND * s : s);

function legendRows(fig: PedFig): LegendRow[] {
  const rows: LegendRow[] = [];
  for (const pheno of ['normal', 'affected', 'unknown'] as const) {
    const sexes = (['male', 'female', 'unknown'] as const).filter((sex) => fig.inds.some((i) => i.pheno === pheno && i.sex === sex));
    if (!sexes.length) continue;
    const known = sexes.filter((x) => x !== 'unknown').map((x) => (x === 'male' ? '男性' : '女性')).join('、');
    const who = sexes.includes('unknown') ? (known ? `${known}、性别不明` : '（性别不明）') : known;
    rows.push({ syms: sexes.map((sex) => ({ sex, pheno })), label: pheno === 'unknown' ? '待求个体' : `${pheno === 'normal' ? '正常' : '患病'}${who}` });
  }
  return rows;
}

const layouts = new WeakMap<PedFig, Map<number, PedLayout>>();

/**
 * Where everything of the chart goes in a block `w` wide. One scale for the whole chart: a unit is
 * `PED_UNIT_MAX` px when there is room, less when the chart is wide, and the chart is centred in
 * the space right of the numerals. The legend has the top right corner; a chart that would run
 * into it keeps clear of that column.
 */
export function pedLayout(fig: PedFig, w: number): PedLayout {
  const hit = layouts.get(fig)?.get(w);
  if (hit) return hit;
  const ix = indexOf(fig);
  const rowY = (gen: number): number => ROW0 + PED_ROW * (gen - 1);
  const xs = fig.inds.map((i) => i.x);
  const [xmin, span] = [Math.min(0, ...xs), Math.max(0, ...xs) - Math.min(0, ...xs)];

  // the chart between the numerals and `right`: symbols, then the lines of every couple
  const build = (right: number): Pick<PedLayout, 'unit' | 's' | 'at' | 'unions'> => {
    const room = right - NUM_COL;
    // beside the outermost symbols: half a symbol and the number written at its lower right
    const unit = span > 0 ? Math.min(PED_UNIT_MAX, (room - 2 * (SYM + 16)) / span) : PED_UNIT_MAX;
    const s = unit >= PED_UNIT_MIN ? SYM : Math.max(5, (SYM * unit) / PED_UNIT_MIN);
    const x0 = NUM_COL + (room - span * unit) / 2;
    const at = new Map<string, Pt>(fig.inds.map((i) => [i.id, [x0 + (i.x - xmin) * unit, rowY(i.gen)] as const]));
    const unions: UnionGeom[] = fig.unions.map((u) => {
      const [ia, ib] = [ix.byId.get(u.a), ix.byId.get(u.b)];
      const [A, B] = [at.get(u.a) ?? ([0, 0] as const), at.get(u.b) ?? ([0, 0] as const)];
      const len = Math.hypot(B[0] - A[0], B[1] - A[1]) || 1;
      const [dx, dy] = [(B[0] - A[0]) / len, (B[1] - A[1]) / len];
      const [ra, rb] = [ia ? reach(ia, s) : s, ib ? reach(ib, s) : s];
      const mid: Pt = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2];
      const kids = u.kids.filter((k) => ix.byId.has(k)).map((k) => ({ x: at.get(k)![0], top: at.get(k)![1] - reach(ix.byId.get(k)!, s) }));
      const barY = kids.length ? Math.max(mid[1] + 8, Math.min(...kids.map((k) => k.top)) - BAR_UP) : mid[1];
      return { key: `${u.a},${u.b}`, pair: [[A[0] + dx * ra, A[1] + dy * ra], [B[0] - dx * rb, B[1] - dy * rb]], mid, barY, kids };
    });
    // two sibship bars in the same gap that would run into each other: the later one steps down
    const taken: { y: number; x0: number; x1: number }[] = [];
    for (const g of [...unions].filter((u) => u.kids.length).sort((a, b) => a.mid[0] - b.mid[0])) {
      const [bx0, bx1] = [Math.min(g.mid[0], ...g.kids.map((k) => k.x)), Math.max(g.mid[0], ...g.kids.map((k) => k.x))];
      for (let lane = 0; lane < 2 && taken.some((o) => Math.abs(o.y - g.barY) < 1 && bx0 < o.x1 + 6 && o.x0 < bx1 + 6); lane++) g.barY += LANE;
      taken.push({ y: g.barY, x0: bx0, x1: bx1 });
    }
    return { unit, s, at, unions };
  };
  /** whether a box runs into a symbol (with its number and the tag under it) or a line of this chart */
  const blocked = (c: Pick<PedLayout, 's' | 'at' | 'unions'>, x: number, y: number, bw: number, bh: number): boolean => {
    const hit = (x0: number, y0: number, x1: number, y1: number): boolean => x0 < x + bw + 6 && x1 > x - 6 && y0 < y + bh + 6 && y1 > y - 6;
    for (const [px, py] of c.at.values()) if (hit(px - c.s * DIAMOND, py - c.s * DIAMOND, px + c.s + 16, py + c.s + 46)) return true;
    for (const g of c.unions) {
      if (hit(Math.min(g.pair[0][0], g.pair[1][0]), Math.min(g.pair[0][1], g.pair[1][1]), Math.max(g.pair[0][0], g.pair[1][0]), Math.max(g.pair[0][1], g.pair[1][1]))) return true;
      if (!g.kids.length) continue;
      const k = kidsSegs(g);
      for (const [a, b] of [k.stem, ...k.bar, ...k.drops]) if (hit(Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1]))) return true;
    }
    return false;
  };

  // the legend: top right; when the chart reaches into that corner, another free corner; when
  // there is none, the chart keeps clear of a column on the right
  const rows = legendRows(fig);
  const lw = Math.max(0, ...rows.map((r) => r.syms.length * 17 + 5 + estimateMeasurer.text(r.label, LEGEND_SIZE)));
  const lh = rows.length * LEGEND_ROW;
  const h = pedigreeHeight(fig);
  let chart = build(w - PAD_R);
  const corners: Pt[] = [[w - 10 - lw, 8], [w - 10 - lw, h - 8 - lh], [NUM_COL + 4, h - 8 - lh]];
  let corner = corners.find(([x, y]) => !blocked(chart, x, y, lw, lh));
  if (!corner && rows.length) {
    corner = corners[0]!;
    chart = build(corner[0] - 10);
  }
  const legend = { x: (corner ?? corners[0]!)[0], y: (corner ?? corners[0]!)[1], w: lw, h: lh, rows };
  const { unit, s, at, unions } = chart;

  const out: PedLayout = { unit, s, at, rowY, unions, legend };
  if (!layouts.has(fig)) layouts.set(fig, new Map());
  layouts.get(fig)!.set(w, out);
  return out;
}

/** The descent lines of a couple as plain segments: the stem, the two halves of the bar, one drop per child. */
function kidsSegs(g: UnionGeom): { stem: [Pt, Pt]; bar: [Pt, Pt][]; drops: [Pt, Pt][] } {
  const [mx, my] = g.mid;
  const [bx0, bx1] = [Math.min(mx, ...g.kids.map((k) => k.x)), Math.max(mx, ...g.kids.map((k) => k.x))];
  if (bx1 - bx0 < 0.5) return { stem: [[mx, my], [mx, Math.max(...g.kids.map((k) => k.top))]], bar: [], drops: [] }; // an only child right below
  const bar: [Pt, Pt][] = [];
  if (mx - bx0 >= 0.5) bar.push([[mx, g.barY], [bx0, g.barY]]);
  if (bx1 - mx >= 0.5) bar.push([[mx, g.barY], [bx1, g.barY]]);
  return { stem: [[mx, my], [mx, g.barY]], bar, drops: g.kids.map((k) => [[k.x, g.barY], [k.x, k.top]] as [Pt, Pt]) };
}

// ---------- state: a pure function of (ops, progress) ----------

interface Tag {
  tex: string;
  p: number;
  /** the tag this one replaces, fading out while this one fades in */
  old?: string;
}

interface PedState {
  ind: Map<string, number>;
  gen: Map<number, number>;
  pair: Map<number, number>;
  kids: Map<number, number>;
  ring: Map<string, number>;
  legend: number;
  tags: Map<string, Tag>;
  pulses: { ent: PedEnt; v: number }[];
}

function pedState(fig: PedFig, ops: FigOps): PedState {
  const ix = indexOf(fig);
  const st: PedState = { ind: new Map(), gen: new Map(), pair: new Map(), kids: new Map(), ring: new Map(), legend: 0, tags: new Map(), pulses: [] };
  const put = <K>(m: Map<K, number>, k: K, p: number): void => {
    if (p > 0) m.set(k, Math.max(m.get(k) ?? 0, p));
  };
  // one generation: its numeral, then its symbols from left to right, then the marriage lines inside it
  const showGen = (g: number, p: number): void => {
    put(st.gen, g, clamp01(p / 0.3));
    const row = ix.rows[g - 1] ?? [];
    row.forEach((ind, k) => put(st.ind, ind.id, clamp01((p - 0.1 - (0.5 * k) / row.length) / 0.4)));
    ix.span.forEach((sp, u) => sp.lo === g && sp.hi === g && put(st.pair, u, clamp01((p - 0.6) / 0.4)));
  };
  const show = (e: PedEnt, p: number): void => {
    if (e.t === 'ind') put(st.ind, e.id, p);
    else if (e.t === 'gen') showGen(e.n, p);
    else if (e.t === 'pair') put(st.pair, e.u, p);
    else if (e.t === 'kids') put(st.kids, e.u, p);
    else if (e.t === 'ring') put(st.ring, e.id, p);
    else if (e.t === 'legend') st.legend = Math.max(st.legend, p);
    else {
      // the whole chart, generation by generation: generation g has the g-th share of the progress,
      // first its symbols and marriage lines, then the descent lines down to the next generation
      const n = fig.gens.length;
      for (let g = 1; g <= n; g++) {
        const q = clamp01(p * n - (g - 1));
        const down = fig.unions.some((u, k) => ix.span[k]!.hi === g && u.kids.length > 0);
        const qa = down ? clamp01(q / 0.6) : q;
        showGen(g, qa);
        fig.unions.forEach((u, k) => {
          if (ix.span[k]!.hi !== g) return;
          if (ix.span[k]!.lo !== g) put(st.pair, k, clamp01((qa - 0.6) / 0.4)); // partners from two generations
          if (u.kids.some((c) => ix.byId.has(c))) put(st.kids, k, clamp01((q - 0.6) / 0.4));
        });
      }
    }
  };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents) {
        const e = parsePedEnt(fig, s);
        if (e) show(e, p);
      }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0)
        for (const s of op.ents) {
          const e = parsePedEnt(fig, s);
          if (e) st.pulses.push({ ent: e, v });
        }
    } else if (op.k === 'fig.meas') {
      for (const s of op.ents) {
        if (!ix.byId.has(s)) continue;
        const prev = st.tags.get(s);
        st.tags.set(s, { tex: op.tex, p, old: prev && prev.tex !== op.tex ? prev.tex : prev?.old });
      }
    }
  }
  // a row with somebody in it has its numeral, however that person got onto the board
  for (const [id, p] of st.ind) put(st.gen, ix.byId.get(id)!.gen, clamp01(p * 2));
  return st;
}

// ---------- tags under the symbols ----------

interface TagSpot {
  /** centre and top of the tag, its font size */
  cx: number;
  top: number;
  size: number;
  /** one line, or the parts of a distribution stacked (FIX3 §10); `w` is the widest line, in em */
  lines: MathSvg[];
  w: number;
}

/** px between two stacked lines of a tag, and the largest size a stacked tag is written in */
const STACK_GAP = 1;
const STACK_SIZE = 12.5;

/** The parts of a genotype distribution (`⅓AA,\ ⅔Aa`, as the kernel writes it), or null when the tag is one thing. */
function tagParts(tex: string): string[] | null {
  const parts = tex.split(',\\ ').map((t) => t.trim());
  const balanced = (t: string): boolean => t.length > 0 && t.split('{').length === t.split('}').length;
  return parts.length > 1 && parts.every(balanced) ? parts : null;
}

/** em heights of the lines of a tag above their baselines, and the baselines measured from its top (in em, gaps in px apart). */
const lineAscent = (m: MathSvg): number => Math.max(m.h, TAG_ASCENT);

/**
 * Where the tags that are on the board go: centred under their symbol, below its number. A tag
 * never crosses a descent line that comes down beside its symbol (it moves aside, or is written
 * smaller when the line leaves no room), and two tags that would touch move apart, each by no
 * more than a third of a unit from its own symbol; what is still missing they give up in size.
 * A distribution that is wider than the room one person has (one chart unit) is written on two
 * lines, one genotype under the other, so that it stays under its own symbol (FIX3 §10).
 */
function tagSpots(fig: PedFig, lay: PedLayout, tags: Map<string, Tag>, w: number): Map<string, TagSpot> {
  const ix = indexOf(fig);
  const out = new Map<string, TagSpot>();
  const GAP = 6;
  const drift = lay.unit * 0.35;
  ix.rows.forEach((row, r) => {
    const top = lay.rowY(r + 1) + lay.s + 14;
    // descent lines that pass through the band the tags of this row are written in
    const stems = lay.unions.filter((g) => g.kids.length && g.mid[1] < top + 30 && g.barY > top).map((g) => g.mid[0]);
    const line: (TagSpot & { x: number; lo: number; hi: number })[] = [];
    for (const ind of row) {
      const tag = tags.get(ind.id);
      if (!tag) continue;
      const x = lay.at.get(ind.id)![0];
      const whole = typesetMath(tag.tex);
      const parts = whole.w * TAG_SIZE > lay.unit - GAP ? tagParts(tag.tex) : null;
      const lines = parts ? parts.map((t) => typesetMath(t)) : [whole];
      const mw = Math.max(...lines.map((m) => m.w));
      const lo = Math.max(4, ...stems.filter((sx) => sx <= x).map((sx) => sx + 5));
      const hi = Math.min(w - 4, ...stems.filter((sx) => sx > x).map((sx) => sx - 5));
      const size = clamp((hi - lo) / (mw || 1), TAG_MIN, parts ? STACK_SIZE : TAG_SIZE);
      const half = (mw * size) / 2;
      line.push({ x, cx: hi - lo >= 2 * half ? clamp(x, lo + half, hi - half) : (lo + hi) / 2, top, size, lines, w: mw, lo, hi });
      out.set(ind.id, line[line.length - 1]!);
    }
    const halfOf = (t: TagSpot): number => (t.w * t.size) / 2;
    for (let round = 0; round < 8; round++) {
      let moved = false;
      for (let i = 1; i < line.length; i++) {
        const [a, b] = [line[i - 1]!, line[i]!];
        const short = halfOf(a) + halfOf(b) + GAP - (b.cx - a.cx);
        if (short <= 0.01) continue;
        const roomA = Math.max(0, a.cx - Math.max(a.lo + halfOf(a), a.x - drift));
        const roomB = Math.max(0, Math.min(b.hi - halfOf(b), b.x + drift) - b.cx);
        const mb = Math.min(roomB, Math.max(short / 2, short - roomA));
        const ma = Math.min(roomA, short - mb);
        a.cx -= ma;
        b.cx += mb;
        const rest = short - ma - mb;
        if (rest > 0.01) {
          const k = Math.max(0, b.cx - a.cx - GAP) / (halfOf(a) + halfOf(b));
          if (a.size <= TAG_MIN && b.size <= TAG_MIN && ma + mb <= 0.01) continue; // nothing more to give
          a.size = Math.max(TAG_MIN, a.size * k);
          b.size = Math.max(TAG_MIN, b.size * k);
        }
        moved = true;
      }
      if (!moved) break;
    }
  });
  return out;
}

// ---------- drawing ----------

/** The outline of a symbol, hand-drawn in one stroke per pass (the seed is the individual, so it never changes). */
function outline(ind: Pick<PedInd, 'sex'>, x: number, y: number, s: number, seed: string): Stroke[] {
  if (ind.sex === 'female') return sketchEllipse(x, y, 2 * s, 2 * s, seed, { roughness: 0.5, width: 2 });
  const k = DIAMOND * s;
  const pts: Pt[] = ind.sex === 'male' ? [[x - s, y - s], [x + s, y - s], [x + s, y + s], [x - s, y + s], [x - s, y - s]] : [[x, y - k], [x + k, y], [x, y + k], [x - k, y], [x, y - k]];
  return sketchLine(pts, seed, { roughness: 0.5, bowing: 0.6, width: 2 });
}

/** A symbol of the legend: small and plain. */
function miniSymbol(sym: Pick<PedInd, 'sex' | 'pheno'>, x: number, y: number): string {
  const r = 5.5;
  const paint = `fill="${sym.pheno === 'affected' ? INK : HALO}" stroke="${INK}" stroke-width="1.2" stroke-linejoin="round"`;
  const shape =
    sym.sex === 'female'
      ? `<circle cx="${f2(x)}" cy="${f2(y)}" r="${r}" ${paint}/>`
      : sym.sex === 'male'
        ? `<rect x="${f2(x - r)}" y="${f2(y - r)}" width="${2 * r}" height="${2 * r}" ${paint}/>`
        : `<path d="${polyD([[x, y - r * DIAMOND], [x + r * DIAMOND, y], [x, y + r * DIAMOND], [x - r * DIAMOND, y]])}Z" ${paint}/>`;
  return shape + (sym.pheno === 'unknown' ? question(x, y, 9, 1) : '');
}

const question = (x: number, y: number, size: number, opacity: number): string =>
  `<text x="${f2(x)}" y="${f2(y)}" text-anchor="middle" dominant-baseline="central" font-family="'Times New Roman',Times,serif" font-size="${f2(size)}" fill="${INK}" opacity="${f2(opacity)}">?</text>`;

const glow = (d: string, v: number, base: number): string =>
  `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 5 + 6 * v)}" stroke-opacity="${f2(0.26 * v)}" stroke-linecap="round" stroke-linejoin="round"/>` +
  `<path d="${d}" fill="none" stroke="${PULSE}" stroke-width="${f2(base + 1.4 * v)}" stroke-opacity="${f2(v)}" stroke-linecap="round" stroke-linejoin="round"/>`;

/** SVG markup of the chart in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function pedigreeSvg(fig: PedFig, ops: FigOps, box: FigBox): string {
  const C = PED_COLORS;
  const ix = indexOf(fig);
  const lay = pedLayout(fig, box.w);
  const st = pedState(fig, ops);
  const { s } = lay;
  const lines: string[] = [];
  const flashes: string[] = [];
  const symbols: string[] = [];
  const over: string[] = [];
  const stroke: SketchPen = { roughness: 0.45, bowing: 0.4, width: 1.8 };

  // marriage lines
  for (const [u, p] of st.pair) {
    const g = lay.unions[u]!;
    lines.push(`<g data-ent="pair(${g.key})">${sketchSvg(sketchLine(g.pair, `ped-pair-${g.key}`, stroke), easeOut(p), C.line)}</g>`);
  }
  // descent lines: the stem, then the bar outwards from it, then down to every child
  for (const [u, p] of st.kids) {
    const g = lay.unions[u]!;
    const k = kidsSegs(g);
    let body = '';
    if (!k.bar.length) body = sketchSvg(sketchLine(k.stem, `ped-stem-${g.key}`, stroke), easeOut(p), C.line);
    else {
      body += sketchSvg(sketchLine(k.stem, `ped-stem-${g.key}`, stroke), easeOut(clamp01(p / 0.35)), C.line);
      k.bar.forEach((b, i) => (body += sketchSvg(sketchLine(b, `ped-bar-${g.key}-${i}`, stroke), easeOut(clamp01((p - 0.3) / 0.35)), C.line)));
      k.drops.forEach((d, i) => (body += sketchSvg(sketchLine(d, `ped-drop-${g.key}-${i}`, stroke), easeOut(clamp01((p - 0.6) / 0.4)), C.line)));
    }
    lines.push(`<g data-ent="kids(${g.key})">${body}</g>`);
  }

  // symbols with their numbers, left to right, generation by generation
  for (const ind of fig.inds) {
    const p = st.ind.get(ind.id) ?? 0;
    if (p <= 0) continue;
    const [x, y] = lay.at.get(ind.id)!;
    const stems = lay.unions.filter((g) => g.kids.length && g.mid[1] < y + s + 10 && g.barY > y + s).map((g) => g.mid[0]);
    const ol = outline(ind, x, y, s, `ped-${ind.id}`);
    const d = sketchD(ol);
    const inner = clamp01((p - 0.45) / 0.55);
    let body = `<path d="${d}Z" fill="${HALO}" stroke="none"/>`;
    if (ind.pheno === 'affected') body += `<path d="${d}Z" fill="${C.ink}" fill-opacity="${f2(0.92 * inner)}" stroke="none"/>`;
    body += sketchSvg(ol, easeOut(clamp01(p / 0.7)), C.ink);
    if (ind.pheno === 'unknown') body += question(x, y, s * 1.25, inner);
    // the number at the lower right; at the lower left when a descent line comes down there
    const numSize = (NUM_SIZE * s) / SYM;
    const numW = String(ind.num).length * numSize * 0.5;
    // a ringed symbol pushes its number out, clear of the ring
    const dx = reach(ind, s) * 0.7 + s * 0.3 + 2 + s * 0.45 * easeOut(st.ring.get(ind.id) ?? 0);
    const near = (from: number, to: number): boolean => stems.some((sx) => sx > from - 2 && sx < to + 2);
    const left = near(x + dx, x + dx + numW) && !near(x - dx - numW, x - dx);
    body += `<text data-num="${ind.id}" x="${f2(left ? x - dx : x + dx)}" y="${f2(y + s + 10)}"${left ? ' text-anchor="end"' : ''} font-family="'Times New Roman',Times,serif" font-size="${f2(numSize)}" fill="${C.numeral}" opacity="${f2(clamp01(p * 2 - 0.6))}">${ind.num}</text>`;
    symbols.push(`<g data-ent="${ind.id}" data-sex="${ind.sex}" data-pheno="${ind.pheno}" data-x="${f2(x)}" data-y="${f2(y)}">${body}</g>`);
  }
  // rings: they stay
  for (const [id, p] of st.ring) {
    const [x, y] = lay.at.get(id)!;
    const r = s * 1.58;
    symbols.push(`<g data-ent="ring(${id})">${sketchSvg(sketchEllipse(x, y, 2 * r, 2 * r, `ped-ring-${id}`, { roughness: ROUGH.arc, width: 2.2 }), easeOut(p), C.ring)}</g>`);
  }

  // generation numerals, in the column on the left
  for (const [g, p] of [...st.gen].sort((a, b) => a[0] - b[0])) {
    const m = typesetMath(fig.gens[g - 1] ?? '');
    const size = 16;
    over.push(`<g opacity="${f2(p)}">${mathMarkup(m, NUM_COL - 12 - m.w * size, lay.rowY(g) + ((m.h - m.d) * size) / 2, size, C.numeral, ` data-gen="${g}"`)}</g>`);
  }

  // tags
  const spots = tagSpots(fig, lay, st.tags, box.w);
  for (const [id, tag] of st.tags) {
    const spot = spots.get(id)!;
    const o = clamp01(tag.p * 1.5);
    // one baseline for the tags of a row: `aa` sits level with `Aa`; the lines of a stacked tag follow below it
    const bases: number[] = [];
    let y = spot.top;
    for (const m of spot.lines) {
      bases.push(y + lineAscent(m) * spot.size);
      y += (lineAscent(m) + m.d) * spot.size + STACK_GAP;
    }
    const base = bases[0]!;
    const write = (m: MathSvg, at: number, opacity: number, rise: number): string =>
      opacity <= 0 ? '' : `<g opacity="${f2(opacity)}">${haloMath(m, spot.cx - (m.w * spot.size) / 2, at + rise, spot.size, C.tag)}</g>`;
    const body = (tag.old != null ? write(typesetMath(tag.old), base, 1 - o, 0) : '') + spot.lines.map((m, i) => write(m, bases[i]!, o, (1 - easeOut(tag.p)) * 4)).join('');
    const [first, last] = [spot.lines[0]!, spot.lines[spot.lines.length - 1]!];
    const midY = spot.lines.length > 1 ? (base - first.h * spot.size + bases[bases.length - 1]! + last.d * spot.size) / 2 : base + ((first.d - first.h) * spot.size) / 2;
    over.push(`<g data-meas="${id}" data-x="${f2(spot.cx)}" data-y="${f2(midY)}" data-lines="${spot.lines.length}">${body}</g>`);
  }

  // legend: one row per phenotype on this chart
  if (st.legend > 0) {
    const L = lay.legend;
    let body = '';
    L.rows.forEach((row, i) => {
      const o = clamp01(st.legend * (L.rows.length + 1) * 0.8 - i * 0.8);
      const y = L.y + LEGEND_ROW * (i + 0.5);
      let inner = '';
      row.syms.forEach((sym, k) => (inner += miniSymbol(sym, L.x + 7 + k * 17, y)));
      inner += `<text x="${f2(L.x + row.syms.length * 17 + 5)}" y="${f2(y)}" dominant-baseline="central" font-size="${LEGEND_SIZE}" fill="${C.legend}" style="font-family:${esc(BOARD_FONT)};white-space:pre">${esc(row.label)}</text>`;
      if (o > 0) body += `<g opacity="${f2(o)}">${inner}</g>`;
    });
    over.push(`<g data-ent="legend">${body}</g>`);
  }

  // flashes: a halo around a symbol, a line again thicker and in the flash colour
  const halo = (id: string, v: number): void => {
    const [x, y] = lay.at.get(id)!;
    over.push(`<circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(s * 1.5 + 4 * v)}" fill="${PULSE}" fill-opacity="${f2(0.12 * v)}" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="${f2(1.6 + 1.2 * v)}"/>`);
  };
  for (const { ent: e, v } of st.pulses) {
    if (e.t === 'ind') halo(e.id, v);
    else if (e.t === 'gen') for (const ind of ix.rows[e.n - 1] ?? []) halo(ind.id, v);
    else if (e.t === 'chart') for (const ind of fig.inds) halo(ind.id, v);
    else if (e.t === 'pair') flashes.push(glow(polyD(lay.unions[e.u]!.pair), v, 1.8));
    else if (e.t === 'kids') {
      const k = kidsSegs(lay.unions[e.u]!);
      for (const seg of [k.stem, ...k.bar, ...k.drops]) flashes.push(glow(polyD(seg), v, 1.8));
    } else if (e.t === 'ring') {
      const [x, y] = lay.at.get(e.id)!;
      over.push(`<circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(s * 1.58)}" fill="none" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="${f2(2.2 + 2.4 * v)}"/>`);
    } else {
      const L = lay.legend;
      over.push(`<rect x="${f2(L.x - 5)}" y="${f2(L.y - 3)}" width="${f2(L.w + 10)}" height="${f2(L.h + 6)}" rx="6" fill="${PULSE}" fill-opacity="${f2(0.1 * v)}" stroke="${PULSE}" stroke-opacity="${f2(v)}" stroke-width="1.5"/>`);
    }
  }

  return [...lines, ...flashes, ...symbols, ...over].join('');
}

export const pedigreeRenderer: FigRenderer<'pedigree'> = {
  kind: 'pedigree',
  drag: null,
  height: (fig) => pedigreeHeight(fig),
  svg: pedigreeSvg,
  // a symbol or a line on its own says nothing: a flash brings the whole chart; a ring and the
  // legend are not part of the chart, so they come along when they are the ones being flashed
  basis: (fig, ents) => {
    const out = new Set<string>();
    for (const s of ents) {
      const e = parsePedEnt(fig, s);
      if (!e) continue;
      out.add('chart');
      if (e.t === 'ring' || e.t === 'legend') out.add(s);
    }
    return [...out];
  },
};
