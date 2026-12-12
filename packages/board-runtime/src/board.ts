// DOM side of the board: one <svg> per layout block, updated in place from op progress.
// Every setter is idempotent, so rendering the same time twice changes nothing.
//
// v0.6 (docs/V05-ARCH.md §4.2, §4.4; RENDER §8, §14, §15, §17, §20, §23, §25, §26):
//   written lines   the words are typeset whole and uncovered by the fake-pen mask (`sweep.ts`): one SVG
//                   <mask> per block, one zigzag stroke per row (stroke-dashoffset), clipped to the row and
//                   to the front (x < pen); the mask goes as soon as the block is written. Characters also
//                   switch on unit by unit (fill-opacity), so a renderer without masks still writes.
//   pen tip         `pen.ts`: one pen for the board, a pure function of op progress — on the sweep of the
//                   line being written, on the stroke a figure / table / card is drawing (`data-tip`),
//                   flying in from where the previous op ended; 24 px on screen; none under reduced motion
//   inline marks    a ring / rule / shade is drawn in the time of one unit after the unit it ends on
//   swap / wipe /   rewrite a block (old content fades in 120 ms, the new one is written by its own op),
//   page            fade a block out (its room stays), turn the page (the old one slides out; seeking back
//                   brings it back) — all pure functions of the clock, like every other op
//   screen reader   a visually hidden <ol aria-live="polite"> lists every block once it is fully written
//   theme           `BoardTheme` colours, also set as CSS custom properties on the root
//   reduced motion  a block with progress > 0 is shown whole; no mask, no pen
//   follow          the active block is kept between 15 % and 85 % of the view (minus what `[data-lt-cover]`
//                   elements hide); the user's own scrolling stops that until new content appears and they
//                   have let go for 300 ms; a 「回到当前」 button brings it back at once
//
// v0.8 (V05-ARCH §4.2 「列流、翻页、两列并排」, §9.4 WP8-F; RENDER §7, §8.4, §8.6; UI §18):
//   pages           the column is laid out in pages as tall as the board (`pageGeom`: clamp(view − 48, 560, 1600)
//                   column px); each page is its own element (`.lt-page`) and starts with the figures it refers to
//                   pinned on top (the layout's `pin` blocks, sticky like every figure)
//   two pages       a board at least 2 × 560 + 48 px wide shows pages n − 1 and n side by side; when the lesson turns
//                   to page n + 1 the left page slides out, the right one moves left and the new one comes in
//   one page        a narrower board shows page n alone and turns it sideways (the old page slides out to the left,
//                   the new one comes in from the right); a page break without a `page` op turns in 400 ms of the
//                   writing of its first block, so it stays a pure function of op progress
//   turning back    ← / → (and a sideways swipe or wheel) show earlier pages; like scrolling, that stops following
//                   until new content appears and the student has let go for 300 ms, or 「回到当前」
//   resize          a change of the arrangement or of the page height lays the lesson out again and redraws the
//                   last frame
//   pic gen         a generated picture's card is drawn by `picRenderer()` (`figs/registry.ts`) at its reserved height
import type { AnyFig, FigTable, Lesson, Material, Op, OpLineMark, Page, Run, TabStyle, TextRole } from '@lt/contracts';
import { cellProgress, figPlaced, figRenderer, picRenderer, tabHeight, tabSvg, tableHeight, tableSvg, type FigOp, type FigRenderer, type GridOp, type PicGenOp, type PicRenderer } from './figs';
import { ROUGH, readTip, sketchLine, sketchRect, sketchSvg, type Stroke } from './figs/sketch';
import { pollCardHeight, pollCardSvg } from './figs/tab';
import { BOARD_FONT } from './font';
import { COLUMN_W, DEFAULT_LAYOUT, PAGE_GAP, PAGE_MAX_W, TERM, VET_ROW, estimateMeasurer, layoutColumn, lineMetrics, glossSpot, pageGeom, pageWindow, picBox, tableItemId, vetSpot, type Block, type BoardItem, type Line, type Measurer, type PageGeom } from './layout';
import { emphasisColor, inlineAnnots, lineMarkGeom, markPathsSvg, vetMarkSvg, type Annot, type LineMarkGeom } from './marks';
import { PEN, penAt, penPath, penSprite, type PenPath, type PenSeg, type PenTip } from './pen';
import { sweepD, sweepFront, sweepRow, textUnits, type Sweep, type SweepRow, type SweepUnit } from './sweep';
import { LIGHT_THEME, makeTheme, roleColors, themeVars, type BoardTheme } from './theme';
import { mathMarkup, typesetMath } from './typeset';
import { clamp, clamp01, easeOut, esc, f2 } from './util';

const SVG_NS = 'http://www.w3.org/2000/svg';
export { BOARD_FONT };
export const ROLE_COLOR: Record<TextRole, string> = roleColors(LIGHT_THEME);
const QUOTE_BAR = '#adb5bd';
const CARD_FILL = '#f1f3f7';
/** ms the old content of a rewritten block takes to fade (§4.4) */
const SWAP_FADE = 120;
let uid = 0;

function blockSvg(h: number): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${COLUMN_W} ${f2(h)}`);
  svg.setAttribute('width', '100%');
  svg.style.display = 'block';
  svg.style.overflow = 'visible';
  return svg;
}

/** px: a block cut by the pinned figure is scrolled out whole when that takes no more than this */
const SNAP_MAX = 140;
/** follow band (share of the view) and the user's grace period (RENDER §8.4, §8.6) */
export const FOLLOW = { top: 0.15, bottom: 0.85, idleMs: 300, coverPollMs: 250 } as const;
/**
 * v0.8 page turns: ms a turn takes when no `page` op times it (a page that starts because the last one is full turns
 * in this much of the writing of its first block); px of sideways swipe / wheel that turns one page; ms before the
 * next sideways gesture turns another
 */
export const PAGE_TURN = { ms: 400, swipePx: 48, wheelPx: 60, gestureMs: 400 } as const;

/** What a written block needs to draw itself: a layout block, or a swap's content over it. */
type LineSpec = Pick<Block, 'id' | 'kind' | 'role' | 'size' | 'lines' | 'scale' | 'right' | 'h' | 'vet' | 'vet_why' | 'card' | 'tag' | 'marks' | 'glosses' | 'units'>;

interface BoardOpts {
  theme: BoardTheme;
  reduced: boolean;
}

/** A mark drawn on a text or formula block: a main-track or live `line.mark`. */
interface MarkView {
  op: OpLineMark;
  geom: LineMarkGeom;
  /** where its comment goes; null without one */
  spot: { x: number; y: number; size: number } | null;
  p: number;
  /** a live answer's mark: drawn only while the answer lists it */
  live: boolean;
}

/** One reveal unit of a line block, with its window in the block's text progress. */
interface Unit extends SweepUnit {
  row: number;
  u0: number;
  u1: number;
}

/** Splits a block's lines into reveal units: the layout's `units` when it has them, else by `textUnits` and the measurer. */
function unitsOf(b: LineSpec, m: Measurer): Unit[] {
  const out: Unit[] = [];
  if (b.units?.length) {
    for (const u of b.units) {
      const f = b.lines[u.line]?.frags[u.frag];
      const s = f?.kind === 'text' ? [...f.s].slice(u.i0, u.i1).join('') : '';
      out.push({ kind: u.kind === 'math' ? 'glyph' : u.kind === 'word' ? 'word' : 'char', s, x0: u.x0, x1: u.x1, row: u.line, u0: u.u0, u1: u.u1 });
    }
    return out;
  }
  // without layout units: Latin words whole, other characters one by one, formulas by glyph runs (or ~0.6 em chunks)
  const ms: number[] = [];
  b.lines.forEach((ln, li) => {
    const size = ln.size ?? b.size;
    for (const f of ln.frags) {
      if (f.kind === 'text') {
        for (const u of textUnits(f.s)) {
          const x0 = f.x + m.text(f.s.slice(0, u.i), size);
          const x1 = f.x + m.text(f.s.slice(0, u.i + u.s.length), size);
          out.push({ kind: /^[A-Za-z0-9]/.test(u.s) ? 'word' : 'char', s: u.s, x0, x1: Math.max(x0, x1), row: li, u0: 0, u1: 0 });
          ms.push(120);
        }
      } else {
        const mm = typesetMath(f.s, b.kind === 'math');
        const k = mm.w > 0 ? f.w / (mm.w * size) : 1;
        const runs = mm.glyphRuns?.length ? mm.glyphRuns.map((r) => [r.x0 * size * k, r.x1 * size * k] as const) : chunks(f.w, size);
        for (const [a, z] of runs) {
          out.push({ kind: 'glyph', s: '', x0: f.x + a, x1: f.x + z, row: li, u0: 0, u1: 0 });
          ms.push(90);
        }
      }
    }
  });
  const all = ms.reduce((a, v) => a + v, 0) || 1;
  let acc = 0;
  out.forEach((u, i) => {
    u.u0 = acc / all;
    acc += ms[i]!;
    u.u1 = acc / all;
  });
  return out;
}

const chunks = (w: number, size: number): (readonly [number, number])[] => {
  const n = Math.max(1, Math.round(w / (0.6 * size)));
  return Array.from({ length: n }, (_, i) => [(w * i) / n, (w * (i + 1)) / n] as const);
};

/** Where the pen is in a line block, in its text progress. */
interface LineState {
  /** row being written; rows.length when all are written; -1 before anything */
  row: number;
  arc: number;
  front: number;
  /** reveal units written, fractional */
  done: number;
}

/**
 * A text or formula block (also a choice card's question, a swap's new content). `set(p)` reveals it under
 * the sweep mask. v0.5: emphasised runs, `line.mark` ops on its `#tag`, a term card, a quoted question's bar
 * and the vet mark, drawn in layers under and over the ink.
 */
class LineBlock {
  readonly el: HTMLDivElement;
  private last = -1;
  private readonly svg: SVGSVGElement;
  private readonly units: Unit[];
  /** index of every unit among the units of its row */
  private readonly rowIdx: number[];
  private readonly sweeps: Sweep[];
  private readonly rowClip: { top: number; h: number }[];
  /** per character tspan: its element and unit index */
  private readonly chars: { el: SVGElement; unit: number; shown: number }[] = [];
  private readonly clips: { rect: SVGRectElement; x: number; w: number; row: number; shown: string }[] = [];
  private readonly sweepEls: { path: SVGPathElement; rect: SVGRectElement; off: string; width: string }[] = [];
  private readonly inkEl: SVGGElement;
  private readonly maskId: string;
  private masked = true;
  private readonly frameEl: SVGGElement | null = null;
  private readonly frame: Stroke[] = [];
  private card: { frame: SVGGElement; fill: SVGRectElement; strokes: Stroke[] } | null = null;
  private readonly annots: Annot[];
  /** unit index each annotation ends on */
  private readonly annotEnd: number[];
  private readonly marks = new Map<string, MarkView>();
  private readonly glossLines = new Set<number>();
  private under: SVGGElement | null = null;
  private over: SVGGElement | null = null;
  private layers = '';
  private decor = '';
  private readonly ink: (color: string) => string;
  private pathCache: PenPath | null = null;
  private stateNow: LineState = { row: -1, arc: 0, front: -Infinity, done: 0 };

  constructor(readonly block: LineSpec, private readonly color: string, private readonly measurer: Measurer, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-${block.kind}${block.role ? ` lt-role-${block.role}` : ''}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    const svg = (this.svg = blockSvg(block.h));
    const id = `ltc${++uid}`;
    this.maskId = `${id}-m`;
    const theme = opts.theme;
    this.units = unitsOf(block, measurer);
    const seen = new Map<number, number>();
    this.rowIdx = this.units.map((u) => {
      const j = seen.get(u.row) ?? 0;
      seen.set(u.row, j + 1);
      return j;
    });
    // rows: one sweep per laid-out line
    const metrics = block.lines.map((ln) => {
      const { asc, desc } = lineMetrics(block, ln);
      return { top: ln.y - (ln.asc ?? asc), h: (ln.asc ?? asc) + (ln.desc ?? desc), size: ln.size ?? block.size };
    });
    this.sweeps = block.lines.map((ln, li) => {
      const mt = metrics[li]!;
      const xs = ln.frags.map((f) => [f.x, f.x + f.w]);
      const row: SweepRow = { base: ln.y, size: mt.size, top: mt.top, h: mt.h, units: this.units.filter((u) => u.row === li), ...(xs.length ? { x0: Math.min(...xs.map((v) => v[0]!)), x1: Math.max(...xs.map((v) => v[1]!)) } : {}) };
      return sweepRow(row);
    });
    this.rowClip = metrics.map((mt, r) => {
      const c = mt.size / 2;
      const top = r === 0 ? mt.top - c : (metrics[r - 1]!.top + metrics[r - 1]!.h + mt.top) / 2;
      const bottom = r === metrics.length - 1 ? mt.top + mt.h + c : (mt.top + mt.h + metrics[r + 1]!.top) / 2;
      return { top, h: bottom - top };
    });

    const parts: string[] = [];
    const defs: string[] = [];
    let nClip = 0;
    const maskRows = this.sweeps
      .map((s, r) => {
        const c = this.rowClip[r]!;
        defs.push(`<clipPath id="${id}-f${r}"><rect data-front="${r}" x="-40" y="${f2(c.top)}" width="0" height="${f2(c.h)}"/></clipPath>`);
        return `<path data-sweep="${r}" d="${sweepD(s)}" clip-path="url(#${id}-f${r})" fill="none" stroke="#fff" stroke-width="${f2(s.girth)}" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="${f2(s.total + 0.01)} ${f2(s.total + 2 * s.girth)}" stroke-dashoffset="${f2(s.total)}"/>`;
      })
      .join('');
    defs.push(`<mask id="${this.maskId}" maskUnits="userSpaceOnUse" x="-40" y="-40" width="${COLUMN_W + 80}" height="${f2(block.h + 80)}">${maskRows}</mask>`);
    const ink: string[] = [];
    block.lines.forEach((line, li) => {
      const size = line.size ?? block.size;
      for (const frag of line.frags) {
        const fc = frag.mark === 'stress' ? emphasisColor('stress', color) : line.tone === 'dim' ? theme.dim : color;
        if (frag.kind === 'text') {
          const weight = block.role === 'headline' ? ' font-weight="700"' : '';
          ink.push(`<text x="${f2(frag.x)}" y="${f2(line.y)}" font-size="${size}" fill="${fc}"${weight} style="font-family:${esc(BOARD_FONT)};white-space:pre" data-frag>` +
            [...frag.s].map((c) => `<tspan fill-opacity="0">${esc(c)}</tspan>`).join('') + '</text>');
        } else {
          const m = typesetMath(frag.s, block.kind === 'math');
          const cid = `${id}-${nClip++}`;
          const [top, hh] = [line.y - m.h * size - 3, (m.h + m.d) * size + 6];
          defs.push(`<clipPath id="${cid}"><rect data-clip="${nClip - 1}" x="${f2(frag.x - 2)}" y="${f2(top)}" width="0" height="${f2(hh)}"/></clipPath>`);
          ink.push(`<g clip-path="url(#${cid})" data-frag>${mathMarkup(m, frag.x, line.y, size, fc)}</g>`);
        }
      }
    });
    parts.push(`<defs>${defs.join('')}</defs>`);
    if (block.card) parts.push(`<rect data-card-fill x="${f2(block.card.x)}" y="1" width="${f2(block.card.w)}" height="${f2(block.h - 3)}" rx="${TERM.radius}" fill="${CARD_FILL}" fill-opacity="0"/>`);
    if (block.role === 'quote') parts.push(`<path data-quote d="M${f2(DEFAULT_LAYOUT.padX - 12)} 4V${f2(block.h - 4)}" stroke="${QUOTE_BAR}" stroke-width="3" stroke-linecap="round"/>`);
    parts.push(`<g data-ink mask="url(#${this.maskId})">${ink.join('')}</g>`);
    if (block.role === 'conclusion') {
      // the teacher boxes the final answer: a hand-drawn frame in the last fifth of the reveal
      this.frame = sketchRect(DEFAULT_LAYOUT.padX - 8, 3, block.right - DEFAULT_LAYOUT.padX + 16, block.h - 8, `${block.id}-frame`, { roughness: 0.9, bowing: 0.6, width: 1.6, opacity: 0.85 });
      parts.push('<g data-frame></g>');
    }
    if (block.card) parts.push('<g data-card></g>');
    svg.innerHTML = parts.join('');
    this.el.append(svg);
    this.inkEl = svg.querySelector('[data-ink]')!;
    const fragEls = [...svg.querySelectorAll<SVGElement>('[data-frag]')];
    // which unit every character belongs to
    let i = 0;
    let ci = 0;
    block.lines.forEach((line, li) => {
      line.frags.forEach((frag, fi) => {
        const el = fragEls[i++]!;
        if (frag.kind === 'text') {
          const n = [...frag.s].length;
          const own = this.charUnits(li, fi, frag.s, n);
          [...el.children].forEach((c, j) => this.chars.push({ el: c as SVGElement, unit: own[j] ?? -1, shown: -1 }));
        } else {
          const rect = svg.querySelector<SVGRectElement>(`[data-clip="${ci++}"]`)!;
          this.clips.push({ rect, x: frag.x - 2, w: frag.w + 4, row: li, shown: '0' });
        }
      });
    });
    for (const r of this.sweeps.keys())
      this.sweepEls.push({ path: svg.querySelector(`[data-sweep="${r}"]`)!, rect: svg.querySelector(`[data-front="${r}"]`)!, off: '', width: '' });
    this.frameEl = svg.querySelector('[data-frame]');
    if (block.card) {
      // a term card: frame [0, 0.35], tint [0.3, 0.5], words [0.4, 1] (RENDER §20)
      const { x, w } = block.card;
      const h = block.h - 2;
      const r = TERM.radius;
      const corner = (cx: number, cy: number, a0: number): [number, number][] =>
        [1, 2, 3].map((k) => [cx + r * Math.cos(a0 + (k * Math.PI) / 8), cy + r * Math.sin(a0 + (k * Math.PI) / 8)] as [number, number]);
      const pts: [number, number][] = [
        [x + r, 1], [x + w - r, 1], ...corner(x + w - r, 1 + r, -Math.PI / 2), [x + w, 1 + r], [x + w, h - r], ...corner(x + w - r, h - r, 0), [x + w - r, h],
        [x + r, h], ...corner(x + r, h - r, Math.PI / 2), [x, h - r], [x, 1 + r], ...corner(x + r, 1 + r, Math.PI), [x + r, 1],
      ];
      this.card = { frame: svg.querySelector('[data-card]')!, fill: svg.querySelector('[data-card-fill]')!, strokes: sketchLine(pts, `${block.id}-card`, { roughness: 0.4, bowing: 0.2, width: 1.5, single: true }) };
    }
    this.annots = block.kind === 'text' ? inlineAnnots(block, color, measurer) : [];
    this.annotEnd = this.annots.map((a) => {
      let k = -1;
      this.units.forEach((u, j) => {
        if (u.row === a.line && u.x0 < a.x + a.w - 0.5) k = j;
      });
      return k < 0 ? this.units.length - 1 : k;
    });
    for (const op of block.marks ?? []) this.addMark(op, block.glosses?.find((n) => n.op === op.id) ?? null);
    this.ink = (c) => block.lines.map((line) => line.frags.map((f) => {
      const size = line.size ?? block.size;
      return f.kind === 'text'
        ? `<text x="${f2(f.x)}" y="${f2(line.y)}" font-size="${size}" fill="${c}" style="font-family:${esc(BOARD_FONT)};white-space:pre">${esc(f.s)}</text>`
        : mathMarkup(typesetMath(f.s, block.kind === 'math'), f.x, line.y, size, c);
    }).join('')).join('');
    if (this.annots.length || this.marks.size || block.vet) this.ensureLayers();
  }

  /** Unit index of every code point of a text fragment. */
  private charUnits(li: number, fi: number, s: string, n: number): number[] {
    const own = new Array<number>(n).fill(-1);
    const layoutUnits = this.block.units;
    if (layoutUnits?.length) {
      let k = 0;
      for (const u of layoutUnits) {
        if (u.line === li && u.frag === fi && u.kind !== 'math') for (let j = u.i0; j < Math.min(n, u.i1); j++) own[j] = k;
        k++;
      }
    } else {
      // fallback units are in line order: find this fragment's by position
      const cps = [...s];
      const offs: number[] = [];
      let at = 0;
      for (const c of cps) {
        offs.push(at);
        at += c.length;
      }
      const frag = this.block.lines[li]!.frags[fi]!;
      const size = this.block.lines[li]!.size ?? this.block.size;
      for (const u of textUnits(s)) {
        const x0 = frag.x + this.measurer.text(s.slice(0, u.i), size);
        const k = this.units.findIndex((v) => v.row === li && v.kind !== 'glyph' && Math.abs(v.x0 - x0) < 0.01 && v.s === u.s);
        const j0 = offs.indexOf(u.i);
        for (let j = j0; j >= 0 && j < n && offs[j]! < u.i + u.s.length; j++) own[j] = k;
      }
    }
    // a character outside every unit (punctuation, a space) shows with the next unit: the sweep has passed
    // over it by then; after the last unit, with the whole block
    const frag = this.block.lines[li]!.frags[fi]!;
    const size = this.block.lines[li]!.size ?? this.block.size;
    const cps = [...s];
    for (let j = 0; j < n; j++) {
      if (own[j] !== -1) continue;
      const cx = frag.x + this.measurer.text(cps.slice(0, j).join(''), size);
      const next = this.units.findIndex((u) => u.row > li || (u.row === li && u.x0 >= cx - 0.01));
      own[j] = next >= 0 ? next : this.units.length;
    }
    return own;
  }

  private ensureLayers(): void {
    if (this.under) return;
    this.under = document.createElementNS(SVG_NS, 'g');
    this.over = document.createElementNS(SVG_NS, 'g');
    this.under.setAttribute('data-under', '');
    this.over.setAttribute('data-over', '');
    this.svg.insertBefore(this.under, this.svg.querySelector('[data-ink]'));
    this.svg.append(this.over);
  }

  private addMark(op: OpLineMark, laid: MarkView['spot']): MarkView {
    const geom = lineMarkGeom(this.block, op, this.measurer, this.color);
    let spot = laid;
    if (!spot && op.gloss?.length) {
      const at = glossSpot(this.block, op, this.measurer, {}, this.glossLines, this.block.h);
      spot = { x: at.x, y: at.y, size: 15 };
    }
    const view: MarkView = { op, geom, spot, p: 0, live: !(this.block.marks ?? []).includes(op) };
    this.marks.set(op.id, view);
    return view;
  }

  /** The `#tag` of this block, if any. */
  get tag(): string | undefined {
    return this.block.tag;
  }

  /** Text progress → where the pen is: the last unit started, how far along its arc. */
  private stateAt(tp: number): LineState {
    const n = this.units.length;
    if (tp >= 1) return { row: this.sweeps.length, arc: 0, front: Infinity, done: n };
    let k = -1;
    for (let j = 0; j < n; j++) if (tp > this.units[j]!.u0 || (tp > 0 && tp >= this.units[j]!.u1)) k = j;
    if (k < 0) return { row: tp > 0 && !n ? 0 : -1, arc: 0, front: -Infinity, done: 0 };
    const u = this.units[k]!;
    const q = u.u1 > u.u0 ? clamp01((tp - u.u0) / (u.u1 - u.u0)) : 1;
    const row = u.row;
    const sw = this.sweeps[row]!;
    const span = sw.spans[this.rowIdx[k]!] ?? [0, sw.total];
    const arc = span[0] + (span[1] - span[0]) * q;
    return { row, arc, front: sweepFront(sw, arc), done: k + q };
  }

  /**
   * @param p     progress of the block
   * @param marks progress of `line.mark` ops on it (main track by op id, plus live ones)
   * @returns whether anything of it shows
   */
  set(p: number, marks?: { main?: (opId: string) => number; live?: readonly (readonly [OpLineMark, number])[] }): boolean {
    if (this.opts.reduced && p > 0) p = 1;
    if (marks && (this.marks.size || marks.live?.length)) {
      for (const v of this.marks.values()) v.p = !v.live && marks.main ? marks.main(v.op.id) : 0;
      for (const [op, mp] of marks.live ?? []) {
        const v = this.marks.get(op.id) ?? (this.ensureLayers(), this.addMark(op, null));
        v.p = this.opts.reduced && mp > 0 ? 1 : mp;
      }
    }
    if (p !== this.last) {
      this.last = p;
      const tp = this.textProgress(p);
      const st = (this.stateNow = this.stateAt(tp));
      const full = tp >= 1;
      if (full === this.masked) {
        this.masked = !full;
        if (full) this.inkEl.removeAttribute('mask');
        else this.inkEl.setAttribute('mask', `url(#${this.maskId})`);
      }
      this.sweeps.forEach((s, r) => {
        const e = this.sweepEls[r]!;
        const [off, width] = r < st.row ? ['0', String(COLUMN_W + 80)] : r === st.row ? [f2(s.total - st.arc), f2(Math.max(0, st.front + 40))] : [f2(s.total), '0'];
        if (off !== e.off) e.path.setAttribute('stroke-dashoffset', (e.off = off));
        if (width !== e.width) e.rect.setAttribute('width', (e.width = width));
      });
      for (const c of this.chars) {
        const o = full || (c.unit >= 0 && st.done > c.unit) ? 1 : 0;
        if (o !== c.shown) c.el.setAttribute('fill-opacity', String((c.shown = o)));
      }
      for (const c of this.clips) {
        const w = full || c.row < st.row ? c.w : c.row === st.row ? clamp(st.front - c.x, 0, c.w) : 0;
        const s = f2(w);
        if (s !== c.shown) c.rect.setAttribute('width', (c.shown = s));
      }
      this.drawDecor(p);
    }
    if (this.under) this.drawLayers(p);
    return p > 0;
  }

  /** The conclusion frame and the term card's frame and tint. */
  private drawDecor(p: number): void {
    let key = '';
    let frame = '';
    let card = '';
    if (this.frameEl) {
      frame = sketchSvg(this.frame, clamp01((p - 0.8) / 0.2), this.color);
      key += frame;
    }
    if (this.card) {
      card = sketchSvg(this.card.strokes, easeOut(clamp01(p / 0.35)), this.opts.theme.dim);
      key += '\u0000' + card;
      this.card.fill.setAttribute('fill-opacity', f2(clamp01((p - 0.3) / 0.2)));
    }
    if (key === this.decor) return;
    this.decor = key;
    if (this.frameEl) this.frameEl.innerHTML = frame;
    if (this.card) this.card.frame.innerHTML = card;
  }

  private textProgress(p: number): number {
    return this.frameEl ? clamp01(p / 0.8) : this.card ? clamp01((p - 0.4) / 0.6) : p;
  }

  /** Block progress at text progress `tp` (the inverse of `textProgress`). */
  private blockProgress(tp: number): number {
    return this.frameEl ? tp * 0.8 : this.card ? 0.4 + 0.6 * tp : tp;
  }

  /**
   * The path the pen follows while the block is written (block coordinates): the card frame, every row's
   * sweep (unit by unit, as the mask), the conclusion frame — with the block progress → arc table.
   */
  penPath(): PenPath {
    if (this.pathCache) return this.pathCache;
    const pieces: { xy: number[]; f: number[]; a: number[] }[] = [];
    const strokePiece = (ss: readonly Stroke[], f0: number, f1: number, ease: boolean): void => {
      const xy = ss.flatMap((s) => s.xy);
      if (xy.length < 4) return;
      const local = penPath(pairs(xy)).arc;
      const total = local[local.length - 1]!;
      const f: number[] = [];
      const a: number[] = [];
      for (let k = 0; k <= 8; k++) {
        f.push(f0 + ((f1 - f0) * k) / 8);
        a.push(total * (ease ? easeOut(k / 8) : k / 8));
      }
      pieces.push({ xy, f, a });
    };
    if (this.card) strokePiece(this.card.strokes, 0, 0.35, true);
    this.sweeps.forEach((s, r) => {
      const us = this.units.filter((u) => u.row === r);
      if (!us.length) return;
      const f: number[] = [];
      const a: number[] = [];
      us.forEach((u, j) => {
        const span = s.spans[j] ?? [0, s.total];
        f.push(this.blockProgress(u.u0), this.blockProgress(u.u1));
        a.push(span[0], span[1]);
      });
      pieces.push({ xy: s.xy, f, a });
    });
    if (this.frameEl) strokePiece(this.frame, 0.8, 1, false);
    return (this.pathCache = joinPieces(pieces));
  }

  /** Ink front of the block as last drawn (block coordinates), for tests and the pen. */
  get state(): LineState {
    return this.stateNow;
  }

  /** The pen path of a `line.mark` on this block: along each marked box. */
  markPath(opId: string): PenPath | null {
    const v = this.marks.get(opId);
    if (!v || !v.geom.boxes.length) return null;
    const pts: [number, number][] = [];
    for (const b of v.geom.boxes) pts.push([b.x, b.top + b.h * 0.7], [b.x + b.w, b.top + b.h * 0.7]);
    return penPath(pts);
  }

  /** An extra layer drawn over the block (a choice card's option boxes). */
  addLayer(name: string): SVGGElement {
    const g = document.createElementNS(SVG_NS, 'g');
    g.setAttribute(name, '');
    this.svg.append(g);
    return g;
  }

  /** Fade of the whole block (a swap's old content, a wipe). */
  setOpacity(o: number): void {
    const s = o >= 1 ? '' : f2(o);
    if (this.svg.style.opacity !== s) this.svg.style.opacity = s;
  }

  /** The under / over layers: inline strokes, line marks, comments and the vet mark. */
  private drawLayers(p: number): void {
    const done = this.stateNow.done;
    const n = this.units.length;
    const under: string[] = [];
    const over: string[] = [];
    this.annots.forEach((a, i) => {
      // with the block's last unit, together with it; else in the time of one unit after the unit it ends on
      const end = this.annotEnd[i]!;
      const d = p <= 0 ? 0 : p >= 1 ? 1 : end >= n - 1 ? done - end : done - (end + 1);
      (a.style === 'shade' ? under : over).push(markPathsSvg(a.paths, clamp01(d)));
    });
    for (const v of this.marks.values()) {
      if (v.p <= 0 || p <= 0) continue;
      if (v.op.style === 'shade') under.push(markPathsSvg(v.geom.paths, v.p));
      else if (v.op.style === 'stress') {
        const cid = `${this.block.id}-${v.op.id}`.replace(/[^\w-]/g, '_');
        const rects = v.geom.boxes.map((b) => `<rect x="${f2(b.x - 1)}" y="${f2(b.top - 2)}" width="${f2(b.w + 2)}" height="${f2(b.h + 4)}"/>`).join('');
        over.push(`<clipPath id="lm-${cid}">${rects}</clipPath><g data-stress clip-path="url(#lm-${cid})" opacity="${f2(easeOut(v.p))}">${this.ink(emphasisColor('stress', this.color))}</g>`);
      } else over.push(markPathsSvg(v.geom.paths, v.p));
      if (v.spot && v.op.gloss?.length) {
        const o = clamp01((v.p - 0.5) / 0.5);
        if (o > 0) over.push(`<g data-gloss opacity="${f2(o)}">${runsLine(v.op.gloss, v.spot.x, v.spot.y, v.spot.size, emphasisColor(v.op.style === 'shade' ? 'rule' : v.op.style, this.color))}</g>`);
      }
    }
    const spot = vetSpot(this.block as Block);
    if (spot && this.block.vet) over.push(vetMarkSvg(this.block.vet, this.block.vet_why, spot.x, spot.y, clamp01((p - 0.95) / 0.05)));
    const key = under.join('') + '\u0000' + over.join('');
    if (key === this.layers) return;
    this.layers = key;
    this.under!.innerHTML = under.join('');
    this.over!.innerHTML = over.join('');
  }
}

const pairs = (xy: readonly number[]): [number, number][] => {
  const out: [number, number][] = [];
  for (let i = 0; i + 1 < xy.length; i += 2) out.push([xy[i]!, xy[i + 1]!]);
  return out;
};

/** One pen path out of pieces drawn one after another; a piece's table (f → local arc) shifts by where it starts. */
function joinPieces(pieces: readonly { xy: number[]; f: number[]; a: number[] }[]): PenPath {
  const xy = pieces.flatMap((p) => p.xy);
  const base = penPath(pairs(xy));
  const f: number[] = [];
  const a: number[] = [];
  let at = 0;
  for (const p of pieces) {
    const start = base.arc[at / 2] ?? 0;
    p.f.forEach((v, i) => {
      // never step back in progress: overlapping windows (a zero-length unit) keep the table monotone
      f.push(Math.max(v, f[f.length - 1] ?? 0));
      a.push(Math.max(start + p.a[i]!, a[a.length - 1] ?? 0));
    });
    at += p.xy.length;
  }
  return { ...base, ...(f.length >= 2 ? { knots: { f, a } } : {}) };
}

/** A line of runs in the board font, left end `x`, baseline `y`. */
function runsLine(runs: readonly Run[], x: number, y: number, size: number, color: string): string {
  let out = '';
  let cx = x;
  for (const r of runs) {
    if (r.t === 'math') {
      const m = typesetMath(r.s);
      out += mathMarkup(m, cx, y, size, color);
      cx += m.w * size;
    } else {
      out += `<text x="${f2(cx)}" y="${f2(y)}" font-size="${size}" fill="${color}" style="font-family:${esc(BOARD_FONT)};white-space:pre">${esc(r.s)}</text>`;
      cx += estimateMeasurer.text(r.s, size);
    }
  }
  return out;
}

/** Pen path sampled from the `data-tip` a renderer's markup carries at a few progress values. */
function sampledPath(at: (s: number) => string): PenPath | null {
  const pts: [number, number][] = [];
  const fs: number[] = [];
  for (const s of [0.01, 0.06, 0.12, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.88, 0.94, 0.99]) {
    const tip = readTip(at(s));
    if (!tip) continue;
    pts.push([tip.x, tip.y]);
    fs.push(s);
  }
  if (pts.length < 2) return null;
  const path = penPath(pts);
  return { ...path, knots: { f: fs, a: path.arc } };
}

class FigBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';
  dyaw = 0;
  dpitch = 0;
  private grown = '0,0';
  private readonly paths = new Map<string, PenPath | null>();

  constructor(readonly block: Block, readonly fig: AnyFig, private readonly renderer: FigRenderer, onChange: () => void, private readonly used: ReadonlySet<string> | undefined, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    // v0.8: a figure pinned again at the top of a later page is a copy: `lt-pin`, so `.lt-fig` / `.lt-fig-<kind>` still
    // name the one figure of the lesson
    this.el.className = block.pin ? `lt-block lt-pin lt-pin-${fig.kind}` : `lt-block lt-fig lt-fig-${fig.kind}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none;position:sticky;top:0;z-index:2;background:var(--lt-board-bg,${opts.theme.paper});user-select:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
    if (renderer.drag !== 'rotate') return;
    this.el.title = '拖动旋转，双击复位';
    this.el.style.cursor = 'grab';
    this.el.style.touchAction = 'none';
    let drag: { x: number; y: number; yaw: number; pitch: number } | null = null;
    this.el.addEventListener('pointerdown', (e) => {
      drag = { x: e.clientX, y: e.clientY, yaw: this.dyaw, pitch: this.dpitch };
      this.el.setPointerCapture?.(e.pointerId);
      this.el.style.cursor = 'grabbing';
    });
    this.el.addEventListener('pointermove', (e) => {
      if (!drag) return;
      this.dyaw = drag.yaw + (e.clientX - drag.x) * 0.45;
      this.dpitch = clamp(drag.pitch + (e.clientY - drag.y) * 0.35, -80, 80);
      this.paths.clear();
      onChange();
    });
    const end = (): void => {
      drag = null;
      this.el.style.cursor = 'grab';
    };
    this.el.addEventListener('pointerup', end);
    this.el.addEventListener('pointercancel', end);
    this.el.addEventListener('dblclick', () => {
      this.dyaw = this.dpitch = 0;
      this.paths.clear();
      onChange();
    });
  }

  private box(): Parameters<FigRenderer['svg']>[2] {
    return { w: COLUMN_W, h: this.block.h - (this.block.vet ? VET_ROW : 0), dyaw: this.dyaw, dpitch: this.dpitch, used: this.used };
  }

  /** @returns whether the figure is on the board */
  set(ops: (readonly [FigOp, number])[]): boolean {
    if (this.opts.reduced) ops = ops.map(([op, p]) => [op, p > 0 ? 1 : p] as const);
    // a figure enters the board with its first `fig.show`; flashes and marks alone do not place it
    const shown = figPlaced(this.renderer, ops);
    if (!shown) return false;
    const box = this.box();
    const extra = this.renderer.extra?.(this.fig, ops, box) ?? { top: 0, bottom: 0 };
    const grown = `${f2(extra.top)},${f2(extra.bottom)}`;
    if (grown !== this.grown) {
      this.grown = grown;
      const h = this.block.h + extra.top + extra.bottom;
      this.svg.setAttribute('viewBox', `0 ${f2(-extra.top)} ${COLUMN_W} ${f2(h)}`);
      this.el.style.aspectRatio = `${COLUMN_W}/${f2(h)}`;
    }
    let html = this.renderer.svg(this.fig, ops, box);
    const spot = vetSpot(this.block);
    if (spot && this.block.vet) html += vetMarkSvg(this.block.vet, this.block.vet_why, spot.x, spot.y + extra.bottom);
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }

  /** The pen path of a fig op: where the stroke it draws goes, with everything before it drawn. */
  penPath(op: FigOp, before: readonly FigOp[]): PenPath | null {
    const key = op.id;
    if (!this.paths.has(key)) {
      const prior = before.map((o) => [o, 1] as const);
      const box = this.box();
      this.paths.set(key, sampledPath((s) => this.renderer.svg(this.fig, [...prior, [op, s]], box)));
    }
    return this.paths.get(key)!;
  }
}

/** v0.5 `tab`: a table the script writes, revealed frame → head → cells by its op's progress. */
class TabBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';
  private lastP = -1;
  private path: PenPath | null | undefined;

  constructor(readonly block: Block, private readonly tab: { id: string; rows: Run[][][]; style: TabStyle }, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-tab lt-tab-${tab.style}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
  }

  set(p: number): boolean {
    if (this.opts.reduced && p > 0) p = 1;
    if (p === this.lastP) return p > 0;
    this.lastP = p;
    if (p <= 0) return false;
    let html = tabSvg(this.tab, p, COLUMN_W);
    const spot = vetSpot(this.block);
    if (spot && this.block.vet) html += vetMarkSvg(this.block.vet, this.block.vet_why, spot.x, spot.y, clamp01((p - 0.95) / 0.05));
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }

  penPath(): PenPath | null {
    if (this.path === undefined) this.path = sampledPath((s) => tabSvg(this.tab, s, COLUMN_W));
    return this.path;
  }
}

/**
 * v0.6 choice card (`OpPoll`) on the board: the question (under the sweep mask), then the option boxes one by
 * one — each its hand-drawn frame, then its letter and value written behind a front (RENDER §20.3). Display
 * only: taps and the tick / cross are the page's PollCard. Laid out by the layout (`Block.poll`); a card the
 * layout has no geometry for (a live answer's) is drawn whole by `pollCardSvg`.
 */
class PollBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement | null = null;
  private readonly stem: LineBlock | null = null;
  private readonly optsEl: SVGGElement | null = null;
  private last = '';
  private lastP = -1;
  private path: PenPath | null | undefined;

  constructor(readonly id: string, private readonly op: { id: string; stem: Run[]; opts: { letter: string; tex: string; spoken: string }[] }, h: number, private readonly opts: BoardOpts, private readonly laid?: Block, measurer?: Measurer) {
    if (laid?.poll && measurer) {
      this.stem = new LineBlock({ ...laid, kind: 'text', role: 'derive' }, opts.theme.ink, measurer, opts);
      this.el = this.stem.el;
      this.el.className = 'lt-block lt-poll';
      this.optsEl = this.stem.addLayer('data-opts');
      return;
    }
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-poll';
    this.el.dataset.id = id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(h)};display:none`;
    this.svg = blockSvg(h);
    this.el.append(this.svg);
  }

  /** The option boxes of a laid-out card at block progress `p`. */
  private optsSvg(p: number): string {
    const b = this.laid!.poll!;
    const dim = this.opts.theme.dim;
    return b.opts
      .map((o) => {
        const q = o.u1 > o.u0 ? clamp01((p - o.u0) / (o.u1 - o.u0)) : p >= o.u1 ? 1 : 0;
        if (q <= 0) return '';
        const r = 10;
        const box: [number, number][] = [[o.x + r, o.y], [o.x + o.w - r, o.y], [o.x + o.w, o.y + r], [o.x + o.w, o.y + o.h - r], [o.x + o.w - r, o.y + o.h], [o.x + r, o.y + o.h], [o.x, o.y + o.h - r], [o.x, o.y + r], [o.x + r, o.y]];
        let body = sketchSvg(sketchLine(box, `${this.id}-opt${o.letter}`, { roughness: ROUGH.grid, bowing: 0.3, width: 1.5, single: true }), easeOut(clamp01(q / 0.5)), dim);
        const t = clamp01((q - 0.5) / 0.5);
        if (t > 0) {
          const [cx, cy] = [(o.x + o.mathX) / 2, o.y + o.h / 2];
          const m = typesetMath(o.tex);
          const size = 21;
          const w = m.w * size;
          const fx = o.mathX + w * t;
          const cid = `${this.id}-o${o.letter}`.replace(/[^\w-]/g, '_');
          body +=
            `<g opacity="${f2(t)}"><circle cx="${f2(cx)}" cy="${f2(cy)}" r="11" fill="${CARD_FILL}"/>` +
            `<text x="${f2(cx)}" y="${f2(cy + 5)}" text-anchor="middle" font-size="14" fill="${this.opts.theme.ink}" style="font-family:${esc(BOARD_FONT)}">${esc(o.letter)}</text></g>` +
            (t < 1 ? `<clipPath id="${cid}"><rect x="${f2(o.mathX - 4)}" y="${f2(o.y)}" width="${f2(fx - o.mathX + 4)}" height="${f2(o.h)}"/></clipPath>` : '') +
            `<g${t < 1 ? ` clip-path="url(#${cid})"` : ''}>${mathMarkup(m, o.mathX, o.base, size, this.opts.theme.ink)}</g>` +
            (t < 1 ? `<g data-tip="${f2(fx)} ${f2(o.base - 4)} 0"/>` : '');
        }
        return `<g data-opt="${esc(o.letter)}">${body}</g>`;
      })
      .join('');
  }

  set(p: number): boolean {
    if (this.opts.reduced && p > 0) p = 1;
    if (p === this.lastP) return p > 0;
    this.lastP = p;
    if (this.stem) {
      this.stem.set(p);
      const html = this.optsSvg(p);
      if (html !== this.last) this.optsEl!.innerHTML = this.last = html;
      return p > 0;
    }
    if (p <= 0) return false;
    const html = pollCardSvg(this.op, p, COLUMN_W);
    if (html !== this.last) {
      this.last = html;
      this.svg!.innerHTML = html;
    }
    return true;
  }

  penPath(): PenPath | null {
    if (this.path !== undefined) return this.path;
    if (!this.stem) return (this.path = sampledPath((s) => pollCardSvg(this.op, s, COLUMN_W)));
    const stem = this.stem.penPath();
    const opts = sampledPath((s) => this.optsSvg(0.5 + s * 0.5));
    const pieces: { xy: number[]; f: number[]; a: number[] }[] = [];
    if (stem.knots) pieces.push({ xy: stem.xy, f: stem.knots.f, a: stem.knots.a });
    if (opts?.knots) pieces.push({ xy: opts.xy, f: opts.knots.f.map((f) => 0.5 + f * 0.5), a: opts.knots.a });
    return (this.path = pieces.length ? joinPieces(pieces) : null);
  }
}

/**
 * v0.5 `pic`: a card with the figure of a question cropped out of the material page (OPS §13.3, crop
 * only). The frame is drawn first (hand-drawn, v0.6), then the picture fades in.
 */
class PicBlock {
  readonly el: HTMLDivElement;
  private readonly frameEl: SVGGElement;
  private readonly frame: Stroke[];
  private readonly img: SVGGElement;
  private readonly vet: SVGGElement | null = null;
  private last = -1;

  constructor(readonly block: Block, page: Page, quad: Parameters<typeof picBox>[2], url: string, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-pic';
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    const svg = blockSvg(block.h);
    const b = picBox(page.w, page.h, quad, COLUMN_W);
    this.frame = sketchRect(b.x - 6, b.y - 6, b.w + 12, b.h + 12, `${block.id}-pic`, { roughness: ROUGH.axis, bowing: 0.3, width: 1.6, single: true });
    const c = b.crop;
    svg.innerHTML =
      `<g data-pic opacity="0"><svg x="${f2(b.x)}" y="${f2(b.y)}" width="${f2(b.w)}" height="${f2(b.h)}" viewBox="${f2(c.x)} ${f2(c.y)} ${f2(c.w)} ${f2(c.h)}" preserveAspectRatio="xMidYMid meet">` +
      `<image href="${esc(url)}" x="0" y="0" width="${page.w}" height="${page.h}" preserveAspectRatio="none"/></svg></g>` +
      '<g data-pic-frame></g>' +
      (block.vet ? `<g data-vet-slot opacity="0">${vetMarkSvg(block.vet, block.vet_why, vetSpot(block)!.x, vetSpot(block)!.y)}</g>` : '');
    this.el.append(svg);
    this.img = svg.querySelector('[data-pic]')!;
    this.frameEl = svg.querySelector('[data-pic-frame]')!;
    this.vet = svg.querySelector('[data-vet-slot]');
  }

  set(p: number): boolean {
    if (this.opts.reduced && p > 0) p = 1;
    if (p === this.last) return p > 0;
    this.last = p;
    this.frameEl.innerHTML = sketchSvg(this.frame, easeOut(clamp01(p / 0.4)), this.opts.theme.dim);
    this.img.setAttribute('opacity', f2(clamp01((p - 0.3) / 0.7)));
    this.vet?.setAttribute('opacity', f2(clamp01((p - 0.95) / 0.05)));
    return p > 0;
  }

  penPath(): PenPath | null {
    return sampledPath((s) => sketchSvg(this.frame, easeOut(clamp01(s / 0.4)), '#000'));
  }
}

/**
 * v0.8 `pic gen`: the card of a generated picture (`OpPic.gen`), drawn by the registered `PicRenderer` at the height the
 * layout reserved (the same before and after the image arrives, so nothing below moves).
 */
class PicGenBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';
  private lastP = -1;
  private path: PenPath | null | undefined;

  constructor(readonly block: Block, readonly op: PicGenOp, private readonly renderer: PicRenderer, private readonly url: string | null, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-pic lt-pic-gen';
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
  }

  private box(): { w: number; h: number; url: string | null } {
    return { w: COLUMN_W, h: this.block.h, url: this.url };
  }

  set(p: number): boolean {
    if (this.opts.reduced && p > 0) p = 1;
    if (p === this.lastP) return p > 0;
    this.lastP = p;
    if (p <= 0) return false;
    const html = this.renderer.svg(this.op, p, this.box());
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }

  penPath(): PenPath | null {
    if (this.path === undefined) this.path = sampledPath((s) => this.renderer.svg(this.op, s, this.box()));
    return this.path;
  }
}

/** Material page URL of a picture card; default: the page's `img` as it is. */
export type PicUrl = (alias: string, material: Material, page: Page) => string;
/** v0.8: URL of a generated picture from its `gen.img` (relative to the lesson); default: `gen.img` as it is. */
export type PicGenUrl = (img: string) => string;

/**
 * Block heights of the items of a lesson: figures by their renderer (a figure the lesson does not
 * define, of a kind this build cannot draw, or of height 0 — `calc` — is dropped), kernel tables,
 * script tables and picture cards (dropped when the material page is missing). Pure.
 */
export function sizeItems(lesson: Lesson, items: BoardItem[], used: Map<string, Set<string>> = figUse(lesson)): BoardItem[] {
  const out: BoardItem[] = [];
  for (const it of items) {
    if (it.kind === 'fig') {
      const fig = lesson.figs[it.fig];
      const renderer = fig && figRenderer(fig.kind);
      const h = fig && renderer ? renderer.height(fig, used.get(it.fig) ?? new Set()) : 0;
      if (h > 0) out.push({ ...it, h });
    } else if (it.kind === 'table') {
      const f = lesson.figs[it.fig];
      const table = f && 'tables' in f ? f.tables[it.table] : undefined;
      if (table) out.push({ ...it, h: tableHeight(table) });
    } else if (it.kind === 'tab') out.push({ ...it, h: tabHeight(it) });
    else if (it.kind === 'pic' && it.genOp) {
      // v0.8: a generated picture keeps the room its renderer asks for; without a renderer it is not drawn
      const r = picRenderer();
      if (r) out.push({ ...it, h: r.height(it.genOp, COLUMN_W) });
    } else if (it.kind === 'pic') {
      const page = lesson.materials[it.material]?.pages.find((pg) => pg.n === it.page);
      if (page) out.push({ ...it, h: picBox(page.w, page.h, it.quad).blockH });
    } else out.push(it);
  }
  return out;
}

/** What the lesson itself shows on each figure: a block keeps room for that, not for what only an answer draws. */
function figUse(lesson: Lesson): Map<string, Set<string>> {
  const used = new Map<string, Set<string>>();
  for (const stanza of lesson.stanzas)
    for (const utt of stanza.utts)
      for (const op of utt.ops) {
        if (op.k !== 'fig.show') continue;
        if (!used.has(op.fig)) used.set(op.fig, new Set());
        for (const e of op.ents) used.get(op.fig)!.add(e);
      }
  return used;
}

/** A kernel-made table of a figure (`fig.grid`): placed in the column flow, cells revealed by op progress. */
class TableBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';

  constructor(readonly block: Block, readonly table: FigTable, private readonly opts: BoardOpts) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-table';
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
  }

  /** @returns whether anything of the table is visible */
  set(ops: (readonly [GridOp, number])[]): boolean {
    if (!ops.length) return false;
    if (this.opts.reduced) ops = ops.map(([op, p]) => [op, p > 0 ? 1 : p] as const);
    const html = tableSvg(this.table, cellProgress(ops), COLUMN_W);
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }

  penPath(op: GridOp): PenPath | null {
    return sampledPath((s) => tableSvg(this.table, cellProgress([[op, s]]), COLUMN_W));
  }
}

export interface BoardViewOptions {
  measurer: Measurer;
  /** called when the user rotates a figure and the board must be redrawn */
  onChange?: () => void;
  /** v0.5: URL of a material page image for picture cards (default: the page's `img` as it is) */
  picUrl?: PicUrl;
  /** v0.6: colours (default the light theme) */
  theme?: Partial<BoardTheme>;
  /** v0.6: no mask, no pen, a block shows whole as soon as it starts (default: `prefers-reduced-motion`) */
  reducedMotion?: boolean;
  /** v0.8: URL of a generated picture from its `gen.img` (default: `gen.img` as it is); takes effect at the next `setLesson` */
  picGenUrl?: PicGenUrl;
}

/** v0.8: where the board is in its pages (for a page indicator; changes only with `render`). */
export interface BoardPages {
  /** pages side by side */
  cols: 1 | 2;
  /** number of pages of the lesson */
  count: number;
  /** page the lesson is on */
  n: number;
  /** first and last page on screen */
  from: number;
  to: number;
  /** page the student turned back to; null while the board shows the current one */
  browse: number | null;
}

type LiveBlock = LineBlock | TabBlock | PollBlock;
type AnyView = LineBlock | FigBlock | TableBlock | TabBlock | PicBlock | PicGenBlock | PollBlock;
type CardView = TabBlock | PicBlock | PicGenBlock | PollBlock;

/** The pen as last drawn, in column coordinates (560 wide), with the block it is on. */
export interface BoardPen extends PenTip {
  block: string;
}

/** A pen op of a track and how to find its path. */
interface PenOp {
  op: Op;
  /** id of the utterance the op belongs to */
  utt: string;
  /** fig ops of the same figure before it (for its path) */
  before?: FigOp[];
}

const uttOf = (id: string): string => id.slice(0, id.lastIndexOf('.'));
const PEN_KINDS = new Set(['text', 'math', 'tab', 'poll', 'fig.show', 'fig.mark', 'fig.grid', 'line.mark', 'swap', 'pic']);

/** Screen-reader text of a run list: text as it is, a formula by its reading or as 「公式」 and its LaTeX. */
function spokenRuns(runs: readonly Run[], spoken?: string): string {
  if (spoken) return spoken;
  return runs.map((r) => (r.t === 'math' ? ` 公式 ${r.s} ` : r.s)).join('').replace(/\s+/g, ' ').trim();
}

const ceil8 = (v: number): number => (v > 0 ? Math.ceil(v / 8) * 8 : 0);

export class BoardView {
  private readonly col: HTMLDivElement;
  private readonly liveBox: HTMLDivElement;
  private readonly penEl: HTMLDivElement;
  /** clips the pen sprite to the column, so a tip at the right edge never widens the scroll area */
  private readonly penLayer: HTMLDivElement;
  private readonly srList: HTMLOListElement;
  private readonly followBtn: HTMLButtonElement;
  private lines = new Map<string, LineBlock>();
  /** figure name → its blocks (a figure pinned again on a later page has more than one) */
  private figs = new Map<string, FigBlock[]>();
  private tables = new Map<string, TableBlock>();
  /** v0.5 script tables, picture cards and v0.6 choice cards, by block id */
  private cards = new Map<string, CardView>();
  /** v0.5: `#tag` -> its text / formula block (main track) */
  private tagged = new Map<string, LineBlock>();
  /** v0.6: swap op id → the layer with the new content, and the block it rewrites */
  private swaps = new Map<string, { layer: LineBlock; target: LineBlock; tag: string }>();
  /** v0.6: per tag, the swap op ids in lesson order, and the wipe ops */
  private swapsOf = new Map<string, string[]>();
  private wipesOf = new Map<string, Op[]>();
  /** v0.6: page of every block, the pages (op that opens each, first block), the figures referred to on each */
  private pageOf = new Map<string, number>();
  private pages: { op: string | null; first: string | null }[] = [{ op: null, first: null }];
  /** v0.5: block id -> the row wrapper it shares with other term cards */
  private rows = new Map<string, HTMLDivElement>();
  /** block ids in column order (top to bottom), with their views */
  private order: { id: string; view: AnyView }[] = [];
  private live: { key: string; blocks: LiveBlock[]; ops: Op[] } = { key: '', blocks: [], ops: [] };
  private active = '';
  private picUrl: PicUrl | undefined;
  private theme: BoardTheme;
  private reduced: boolean;
  private penOps: PenOp[] = [];
  private lastPen: BoardPen | null = null;
  private srKey = '';
  /** follow: whether the board keeps the active block in view; when the user last scrolled */
  private trackingOn = true;
  private userAt = -Infinity;
  private cover = 0;
  private coverAt = -Infinity;
  private readonly now: () => number;
  /** v0.8: one element per page of the layout, in order; how the board shows them */
  private pageEls: HTMLDivElement[] = [];
  private geom: PageGeom = pageGeom(0, 0);
  /** v0.8: page the lesson is on (as last drawn); page the student turned back to (null: the current one) */
  private curPage = 0;
  private browseAt: number | null = null;
  private pageState: BoardPages = { cols: 1, count: 1, n: 0, from: 0, to: 0, browse: null };
  private picGenUrl: PicGenUrl | undefined;
  /** v0.8: what `setLesson` was given (laid out again on resize) and the arguments of the last `render` (redrawn) */
  private given: { lesson: Lesson; items: BoardItem[] } | null = null;
  private lastFrame: Parameters<BoardView['render']> | null = null;
  /** v0.8 sideways gestures: when the last one turned a page, the wheel's sideways sum, where a touch began */
  private gestureAt = -Infinity;
  private wheelX = 0;
  private touch: { x: number; y: number } | null = null;
  private resizeObs: { disconnect(): void } | null = null;

  constructor(readonly root: HTMLElement, private readonly opts: BoardViewOptions) {
    root.classList.add('lt-board');
    this.picUrl = opts.picUrl;
    this.theme = makeTheme(opts.theme);
    this.reduced = opts.reducedMotion ?? (typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)').matches : false);
    this.now = typeof performance !== 'undefined' ? () => performance.now() : () => Date.now();
    this.col = document.createElement('div');
    this.col.className = 'lt-col';
    // v0.8: the pages are flex items side by side; what slides out sideways is clipped, without making the column a
    // scroll container (a pinned figure stays sticky to the board)
    this.col.style.cssText = 'position:relative;display:flex;align-items:flex-start;overflow-x:clip';
    this.liveBox = document.createElement('div');
    this.liveBox.className = 'lt-live';
    this.liveBox.style.cssText = 'position:sticky;bottom:0;z-index:3;display:none';
    this.penEl = document.createElement('div');
    this.penEl.className = 'lt-pen';
    this.penEl.setAttribute('aria-hidden', 'true');
    this.penEl.style.cssText = `position:absolute;left:0;top:0;width:${PEN.icon}px;height:${PEN.icon}px;pointer-events:none;z-index:5;display:none`;
    this.penLayer = document.createElement('div');
    this.penLayer.className = 'lt-pen-layer';
    this.penLayer.setAttribute('aria-hidden', 'true');
    this.penLayer.style.cssText = 'position:absolute;inset:0;overflow:hidden;pointer-events:none;z-index:5';
    this.penLayer.append(this.penEl);
    this.srList = document.createElement('ol');
    this.srList.className = 'lt-sr';
    this.srList.setAttribute('aria-live', 'polite');
    this.srList.setAttribute('aria-label', '板书内容');
    this.srList.style.cssText = 'position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0';
    this.followBtn = document.createElement('button');
    this.followBtn.type = 'button';
    this.followBtn.className = 'lt-follow';
    this.followBtn.textContent = '回到当前';
    this.followBtn.style.cssText = 'position:sticky;bottom:12px;display:none;margin:0 12px 0 auto;z-index:4';
    this.followBtn.addEventListener('click', () => this.setTracking(true));
    this.applyTheme();
    root.replaceChildren(this.col, this.liveBox, this.followBtn, this.srList);
    // the user's own scrolling stops the board from following (RENDER §8.6)
    const user = (): void => {
      this.userAt = this.now();
      if (this.trackingOn) this.setTracking(false);
    };
    root.addEventListener('wheel', (e) => {
      user();
      // v0.8: a sideways wheel (two-finger swipe on a trackpad) turns pages
      const w = e as WheelEvent;
      if (!(Math.abs(w.deltaX ?? 0) > Math.abs(w.deltaY ?? 0))) return;
      this.wheelX += w.deltaX;
      if (Math.abs(this.wheelX) >= PAGE_TURN.wheelPx) this.gesture(this.wheelX > 0 ? 1 : -1);
    }, { passive: true });
    root.addEventListener('touchmove', user, { passive: true });
    root.addEventListener('touchstart', (e) => {
      const t = (e as TouchEvent).touches?.[0];
      this.touch = t ? { x: t.clientX, y: t.clientY } : null;
    }, { passive: true });
    root.addEventListener('touchend', (e) => {
      const t = (e as TouchEvent).changedTouches?.[0];
      const from = this.touch;
      this.touch = null;
      if (!t || !from) return;
      const [dx, dy] = [t.clientX - from.x, t.clientY - from.y];
      // a sideways swipe: to the left shows the next page, to the right the one before
      if (Math.abs(dx) >= PAGE_TURN.swipePx && Math.abs(dx) > 1.5 * Math.abs(dy)) this.gesture(dx < 0 ? 1 : -1);
    }, { passive: true });
    root.addEventListener('keydown', (e) => {
      const key = (e as KeyboardEvent).key;
      if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(key)) user();
      else if (key === 'ArrowLeft' || key === 'ArrowRight') this.browse(key === 'ArrowLeft' ? -1 : 1);
    });
    this.picGenUrl = opts.picGenUrl;
    // v0.8: a new size may change the arrangement or the page height
    const RO = (globalThis as { ResizeObserver?: new (cb: () => void) => { observe(el: Element): void; disconnect(): void } }).ResizeObserver;
    if (typeof RO === 'function') {
      const obs = new RO(() => this.resize());
      obs.observe(root);
      this.resizeObs = obs;
    }
  }

  /** v0.8: one sideways gesture turns at most one page per `PAGE_TURN.gestureMs`. */
  private gesture(dir: 1 | -1): void {
    this.wheelX = 0;
    const now = this.now();
    if (now - this.gestureAt < PAGE_TURN.gestureMs) return;
    this.gestureAt = now;
    this.browse(dir);
  }

  /**
   * v0.8: show the page before (−1) or after (+1) the ones on screen, never past the page the lesson is on. Turning
   * back stops following like scrolling does; coming back to the current page follows again.
   */
  browse(delta: number): void {
    const n = this.curPage;
    const lo = Math.min(n, this.geom.cols - 1);
    const at = this.browseAt ?? n;
    const to = Math.max(lo, Math.min(n, at + (delta < 0 ? -1 : delta > 0 ? 1 : 0)));
    this.userAt = this.now();
    if (to >= n) {
      if (this.browseAt !== null) this.setTracking(true);
      return;
    }
    if (to === this.browseAt) return;
    this.browseAt = to;
    if (this.trackingOn) this.setTracking(false, false, false);
    this.root.scrollTop = 0;
    this.redraw();
  }

  /** v0.8: draw the last frame again (after a resize, a page turned back, or a figure that changed outside the clock). */
  redraw(): void {
    if (this.lastFrame) this.render(...this.lastFrame);
  }

  /** v0.8: measure the board again; a new arrangement or page height lays the lesson out again and redraws it. */
  resize(): void {
    const g = this.measure();
    if (g.cols === this.geom.cols && g.pageH === this.geom.pageH) {
      this.geom = g;
      return;
    }
    if (!this.given) {
      this.geom = g;
      this.applyGeom();
      return;
    }
    const frame = this.lastFrame;
    this.setLesson(this.given.lesson, this.given.items);
    this.lastFrame = frame;
    this.redraw();
  }

  /** v0.8: stop watching the board's size. */
  dispose(): void {
    this.resizeObs?.disconnect();
    this.resizeObs = null;
  }

  /** v0.8: where the board is in its pages. */
  pageInfo(): BoardPages {
    return this.pageState;
  }

  /** v0.8: generated pictures' URLs; takes effect at the next `setLesson`. */
  setPicGenUrl(url: PicGenUrl | undefined): void {
    this.picGenUrl = url;
  }

  private measure(): PageGeom {
    return pageGeom(this.root.clientWidth, this.root.clientHeight);
  }

  /** v0.8: the column as one page or two side by side. */
  private applyGeom(): void {
    const two = this.geom.cols === 2;
    this.root.dataset.ltCols = String(this.geom.cols);
    this.col.style.maxWidth = two ? `${2 * PAGE_MAX_W + PAGE_GAP}px` : '';
    this.col.style.gap = two ? `${PAGE_GAP}px` : '';
    for (const el of this.pageEls) el.style.width = two ? `calc((100% - ${PAGE_GAP}px) / 2)` : '100%';
  }

  /** v0.5: where picture cards load material pages from; takes effect at the next `setLesson`. */
  setPicUrl(url: PicUrl | undefined): void {
    this.picUrl = url;
  }

  /** v0.6: colours; takes effect at the next `setLesson` (the CSS custom properties at once). */
  setTheme(theme: Partial<BoardTheme>): void {
    this.theme = makeTheme(theme);
    this.applyTheme();
  }

  /** v0.6: reduced motion on / off; takes effect at the next `setLesson`. */
  setReducedMotion(on: boolean): void {
    this.reduced = on;
  }

  private applyTheme(): void {
    for (const [k, v] of themeVars(this.theme)) this.root.style.setProperty(k, v);
    this.penEl.innerHTML = penSprite(this.theme.ink);
  }

  private get bopts(): BoardOpts {
    return { theme: this.theme, reduced: this.reduced };
  }

  /** Whether the board follows the lesson (false after the user scrolled, until it resumes). */
  get tracking(): boolean {
    return this.trackingOn;
  }

  /** The pen as last drawn; null when hidden. */
  pen(): BoardPen | null {
    return this.lastPen;
  }

  setLesson(lesson: Lesson, items: BoardItem[]): void {
    const tableOf = (fig: string, table: string): FigTable | undefined => {
      const f = lesson.figs[fig];
      return f && 'tables' in f ? f.tables[table] : undefined;
    };
    const used = figUse(lesson);
    const sized = sizeItems(lesson, items, used);
    const byId = new Map(sized.map((it) => [it.id, it]));
    this.given = { lesson, items };
    this.geom = this.measure();
    const layout = layoutColumn(sized, this.opts.measurer, { pageH: this.geom.pageH });
    const bo = this.bopts;
    const roles = roleColors(this.theme);
    this.lines.clear();
    this.figs.clear();
    this.tables.clear();
    this.cards.clear();
    this.tagged.clear();
    this.rows.clear();
    this.swaps.clear();
    this.swapsOf.clear();
    this.wipesOf.clear();
    this.pageOf.clear();
    this.active = '';
    this.order = [];
    this.lastPen = null;
    this.srKey = '';
    // v0.8: one element per page; a block goes into its page's
    const pages = layout.pages?.length ? layout.pages : [{ n: 0 }];
    this.pageEls = pages.map((pg) => {
      const el = document.createElement('div');
      el.className = 'lt-page';
      el.dataset.page = String(pg.n);
      el.style.cssText = 'flex:none;min-width:0;display:none';
      return el;
    });
    const els = (b: Block): HTMLDivElement => this.pageEls[Math.min(this.pageEls.length - 1, b.page ?? 0)]!;
    let i = 0;
    for (const b of layout.blocks) {
      const fig = b.kind === 'fig' ? lesson.figs[b.fig!] : null;
      const it = byId.get(b.id);
      let view: AnyView;
      if (fig) view = new FigBlock(b, fig, figRenderer(fig.kind)!, () => this.opts.onChange?.(), used.get(b.fig!) ?? new Set(), bo);
      else if (b.kind === 'table') {
        const t = tableOf(b.fig!, b.table!);
        if (!t) continue;
        view = new TableBlock(b, t, bo);
      } else if (it?.kind === 'tab') view = new TabBlock(b, { id: it.id, rows: it.rows, style: it.style }, bo);
      else if (it?.kind === 'pic' && it.genOp) {
        const r = picRenderer();
        if (!r) continue;
        const g = it.genOp.gen;
        view = new PicGenBlock(b, it.genOp, r, g.state === 'ready' && g.img ? (this.picGenUrl ? this.picGenUrl(g.img) : g.img) : null, bo);
      } else if (it?.kind === 'pic') {
        const [alias, mat] = [it.material, lesson.materials[it.material]!];
        const page = mat.pages.find((pg) => pg.n === it.page)!;
        view = new PicBlock(b, page, it.quad, this.picUrl ? this.picUrl(alias, mat, page) : page.img, bo);
      } else if (it?.kind === 'poll') view = new PollBlock(b.id, { id: b.id, stem: it.stem, opts: it.opts }, b.poll ? b.h : Math.max(b.h, pollCardHeight(it)), bo, b, this.opts.measurer);
      else if (b.kind === 'text' || b.kind === 'math') view = new LineBlock(b, roles[b.role ?? 'derive'], this.opts.measurer, bo);
      else continue;
      if (view instanceof FigBlock) {
        const list = this.figs.get(b.fig!) ?? [];
        list.push(view);
        this.figs.set(b.fig!, list);
      } else if (view instanceof TableBlock) this.tables.set(b.id, view);
      else if (view instanceof TabBlock || view instanceof PicBlock || view instanceof PicGenBlock || view instanceof PollBlock) this.cards.set(b.id, view);
      else {
        this.lines.set(b.id, view);
        if (b.tag) this.tagged.set(b.tag, view);
        // v0.6 swaps: each new content is a layer over the block
        for (const sw of b.swaps ?? []) {
          const spec: LineSpec = { ...b, id: sw.op, lines: sw.lines, units: sw.units, size: sw.size, scale: sw.scale, right: sw.right, h: Math.max(sw.h, 1), vet: sw.vet, vet_why: sw.vet_why, card: sw.card, marks: [], glosses: [] };
          if (!spec.vet) delete spec.vet;
          if (!spec.vet_why) delete spec.vet_why;
          if (!spec.card) delete spec.card;
          const layer = new LineBlock(spec, roles[b.role ?? 'derive'], this.opts.measurer, bo);
          layer.el.style.position = 'absolute';
          layer.el.style.left = '0';
          layer.el.style.top = '0';
          layer.el.style.width = '100%';
          layer.el.classList.add('lt-swap');
          if (!view.el.style.position) view.el.style.position = 'relative';
          view.el.append(layer.el);
          this.swaps.set(sw.op, { layer, target: view, tag: b.tag ?? '' });
        }
      }
      this.pageOf.set(b.id, b.page ?? 0);
      this.order.push({ id: b.id, view });
      const gap = b.above ?? (i === 0 ? DEFAULT_LAYOUT.padTop : DEFAULT_LAYOUT.gap);
      const margin = `${f2((gap / COLUMN_W) * 100)}%`;
      if (b.row) {
        let wrap = [...this.rows.values()].find((w) => w.dataset.row === b.row);
        if (!wrap) {
          wrap = document.createElement('div');
          wrap.className = 'lt-row';
          wrap.dataset.row = b.row;
          wrap.style.cssText = `position:relative;aspect-ratio:${COLUMN_W}/${f2(b.h)};display:none`;
          wrap.style.marginTop = margin;
          els(b).append(wrap);
          i++;
        }
        view.el.style.position = 'absolute';
        view.el.style.inset = '0';
        wrap.append(view.el);
        this.rows.set(b.id, wrap);
        continue;
      }
      view.el.style.marginTop = margin;
      els(b).append(view.el);
      i++;
    }
    this.pages = (layout.pages ?? []).map((pg) => ({ op: pg.op, first: pg.first }));
    if (!this.pages.length) this.pages = [{ op: null, first: null }];
    // the lesson's own ops: swaps / wipes by tag, the pen queue
    this.penOps = [];
    const figBefore = new Map<string, FigOp[]>();
    for (const stanza of lesson.stanzas)
      for (const utt of stanza.utts)
        for (const op of utt.ops) {
          if (op.k === 'swap') (this.swapsOf.get(op.tag) ?? this.swapsOf.set(op.tag, []).get(op.tag)!).push(op.id);
          else if (op.k === 'wipe') (this.wipesOf.get(op.tag) ?? this.wipesOf.set(op.tag, []).get(op.tag)!).push(op);
          if (!PEN_KINDS.has(op.k)) continue;
          if ('fig' in op && op.k !== 'fig.grid') {
            const prior = figBefore.get(op.fig) ?? [];
            this.penOps.push({ op, utt: utt.id, before: [...prior] });
            prior.push(op as FigOp);
            figBefore.set(op.fig, prior);
          } else this.penOps.push({ op, utt: utt.id });
        }
    this.col.replaceChildren(...this.pageEls, this.penLayer);
    this.applyGeom();
    if (this.browseAt !== null) this.browseAt = Math.min(this.browseAt, this.pageEls.length - 1);
    this.lastFrame = null;
    this.root.scrollTop = 0;
    this.live = { key: '', blocks: [], ops: [] };
    this.liveBox.replaceChildren();
    this.liveBox.style.display = 'none';
  }

  /** The current page: the last one whose opening op has started (or whose first block is on the board). */
  private currentPage(progress: (opId: string) => number, shown: (id: string) => boolean): { n: number; slide: number } {
    let n = 0;
    let slide = 1;
    this.pages.forEach((pg, k) => {
      if (k === 0) return;
      const p = pg.op ? progress(pg.op) : pg.first && shown(pg.first) ? 1 : 0;
      if (p > 0) {
        n = k;
        slide = this.reduced ? 1 : pg.op ? p : this.firstTurn(pg.first!, progress);
      }
    });
    return { n, slide };
  }

  /**
   * v0.8: how far a page opened because the last one was full has turned: `PAGE_TURN.ms` of the writing of its first
   * block (whole at once when that block is not written by an op of its own, e.g. a figure).
   */
  private firstTurn(first: string, progress: (opId: string) => number): number {
    const op = this.opById(first);
    if (!op || !(op.dur > 0)) return 1;
    return clamp01((progress(first) * op.dur) / PAGE_TURN.ms);
  }

  /**
   * @param progress progress of a main-track op by id
   * @param figOps   per figure, the fig ops with progress > 0 in timeline order (main track, then live)
   * @param live     text / math ops of the live answer with their progress
   */
  render(progress: (opId: string) => number, figOps: Map<string, (readonly [FigOp, number])[]>, live: (readonly [Op, number])[]): void {
    this.lastFrame = [progress, figOps, live];
    const shown = new Map<string, boolean>();
    const done = new Map<string, boolean>();
    // v0.5: live marks on main-track blocks
    const liveMarks = new Map<string, (readonly [OpLineMark, number])[]>();
    for (const [op, p] of live) if (op.k === 'line.mark') (liveMarks.get(op.tag) ?? liveMarks.set(op.tag, []).get(op.tag)!).push([op, p]);
    for (const [id, view] of this.lines) {
      const p = progress(id);
      shown.set(id, view.set(p, { main: progress, live: view.tag ? liveMarks.get(view.tag) : undefined }));
      done.set(id, p >= 1);
    }
    for (const [name, list] of this.figs)
      for (const view of list) {
        const s = view.set(figOps.get(name) ?? []);
        shown.set(view.block.id, s);
        done.set(view.block.id, s);
      }
    for (const [id, view] of this.tables) {
      const ops = (figOps.get(view.block.fig!) ?? []).filter((e): e is readonly [GridOp, number] => e[0].k === 'fig.grid' && tableItemId(e[0].fig, e[0].table) === id);
      const s = view.set(ops);
      shown.set(id, s);
      done.set(id, s && ops.every(([, p]) => p >= 1));
    }
    for (const [id, view] of this.cards) {
      const p = progress(id);
      shown.set(id, view.set(p));
      done.set(id, p >= 1);
    }
    // v0.6 swaps: the newest started content shows; the one before it fades in its first 120 ms
    for (const [tag, ids] of this.swapsOf) {
      const target = this.tagged.get(tag);
      if (!target) continue;
      let fadeOld = 1;
      ids.forEach((sid, k) => {
        const sw = this.swaps.get(sid);
        if (!sw) return;
        const p = progress(sid);
        const next = ids[k + 1] ? progress(ids[k + 1]!) : 0;
        const nextOp = ids[k + 1] ? this.opById(ids[k + 1]!) : null;
        const own = this.fadeOf(sid, p);
        if (k === 0) fadeOld = own;
        sw.layer.set(p);
        sw.layer.el.style.display = p > 0 ? 'block' : 'none';
        sw.layer.setOpacity(next > 0 && nextOp ? this.fadeOf(ids[k + 1]!, next) : 1);
        if (p > 0) done.set(target.block.id, p >= 1);
      });
      target.setOpacity(fadeOld);
    }
    // v0.6 wipes: fade out, the room stays
    const wiped = new Map<string, number>();
    for (const [tag, ops] of this.wipesOf) {
      const target = this.tagged.get(tag);
      if (!target) continue;
      const p = Math.max(0, ...ops.map((op) => progress(op.id)));
      wiped.set(target.block.id, p);
    }
    // a row of term cards is on the board as soon as one of its cards is
    const visible = (id: string): boolean => shown.get(id) ?? false;
    const page = this.currentPage(progress, visible);
    this.curPage = page.n;
    // the lowest block of the current page that is on the board is the one being worked on (whatever is on screen)
    let active = '';
    for (const { id } of this.order) if (visible(id) && (this.pageOf.get(id) ?? 0) === page.n && (wiped.get(id) ?? 0) < 1) active = id;
    // new content after the student has let go for a while: follow again (this also comes back to the current page)
    if (active !== this.active && !this.trackingOn && this.now() - this.userAt >= FOLLOW.idleMs) this.setTracking(true, false, false);
    if (this.browseAt !== null && this.browseAt >= page.n) this.browseAt = null;
    // v0.8: the pages on screen; while a turn runs, the page that leaves slides out to the left and the others move
    // one place after it (the new one comes in from the right)
    const win = pageWindow(page.n, page.slide, this.geom.cols, this.browseAt);
    const e = easeOut(win.turn);
    const leaving = win.shift ? win.from : -1;
    const gap = this.geom.cols === 2 ? PAGE_GAP : 0;
    this.pageEls.forEach((el, k) => {
      const inWin = k >= win.from && k <= win.to;
      const disp = inWin ? 'block' : 'none';
      const pos = k === leaving ? 'absolute' : '';
      // one place = a page and the gap after it
      const transform = inWin && win.shift && k !== leaving && e < 1 ? `translateX(calc(${f2(100 * (1 - e))}% + ${f2(gap * (1 - e))}px))` : '';
      if (el.style.display !== disp) el.style.display = disp;
      if (el.style.position !== pos) {
        el.style.position = pos;
        el.style.left = pos ? '0' : '';
        el.style.top = pos ? '0' : '';
      }
      if (el.dataset.turn !== transform) {
        el.dataset.turn = transform;
        el.style.transform = transform;
      }
    });
    const on = new Map<string, HTMLElement>();
    for (const { id, view } of this.order) {
      const k = this.pageOf.get(id) ?? 0;
      let show = visible(id);
      let transform = '';
      let opacity = '';
      if (k < win.from || k > win.to) show = false;
      else if (k === leaving && show) {
        // the old page slides out while the turn runs
        transform = `translateX(${f2(-100 * e)}%)`;
        opacity = f2(1 - e);
      }
      const w = wiped.get(id) ?? 0;
      if (w > 0) opacity = f2(Math.min(opacity === '' ? 1 : Number(opacity), 1 - clamp01(w)));
      const el = view.el;
      const disp = show ? 'block' : 'none';
      if (el.style.display !== disp) el.style.display = disp;
      if (el.style.transform !== transform) el.style.transform = transform;
      if (el.style.opacity !== opacity) el.style.opacity = opacity;
      const vis = w >= 1 ? 'hidden' : '';
      if (el.style.visibility !== vis) el.style.visibility = vis;
      if (show && w < 1 && !transform) on.set(id, el);
    }
    for (const [id, wrap] of this.rows) {
      const any = [...wrap.children].some((c) => (c as HTMLElement).style.display !== 'none');
      wrap.style.display = any ? 'block' : 'none';
      if (on.has(id)) on.set(id, wrap);
    }
    this.renderLive(live, liveMarks);
    this.renderPen(progress, live, figOps);
    this.renderSr(done, on);
    this.pageState = { cols: this.geom.cols, count: this.pageEls.length, n: page.n, from: win.from, to: win.to, browse: this.browseAt };
    if (active !== this.active) {
      this.active = active;
      if (this.trackingOn) this.follow(active ? this.elOf(active) : null);
    }
  }

  /** The element that stands for a block in the column: its row of term cards, or its own. */
  private elOf(id: string): HTMLElement | null {
    return this.rows.get(id) ?? this.order.find((o) => o.id === id)?.view.el ?? null;
  }

  private opById(id: string): Op | null {
    for (const p of this.penOps) if (p.op.id === id) return p.op;
    return null;
  }

  /** Opacity of the content a swap replaces, `p` into the swap: gone after 120 ms. */
  private fadeOf(swapId: string, p: number): number {
    if (p <= 0) return 1;
    if (this.reduced) return 0;
    const op = this.opById(swapId);
    const dur = op?.dur ?? 0;
    return dur > 0 ? 1 - clamp01((p * dur) / SWAP_FADE) : 0;
  }

  private renderLive(live: (readonly [Op, number])[], liveMarks: Map<string, (readonly [OpLineMark, number])[]> = new Map()): void {
    const shown = live.filter(([op, p]) => p > 0 && (op.k === 'text' || op.k === 'math' || op.k === 'tab' || op.k === 'poll'));
    const key = shown.map(([op]) => op.id).join('|');
    if (key !== this.live.key) {
      const bo = this.bopts;
      const polls = new Map<string, Extract<Op, { k: 'poll' }>>();
      const items: BoardItem[] = [];
      for (const [op] of shown) {
        if (op.k === 'text') {
          const role: TextRole = op.role === 'quote' || op.role === 'term' ? op.role : 'remark';
          items.push({ id: op.id, kind: 'text', role, runs: op.runs, ...(op.gloss?.length ? { gloss: op.gloss } : {}), ...(op.tag ? { tag: op.tag } : {}), ...(op.vet ? { vet: op.vet, ...(op.vet_why ? { vet_why: op.vet_why } : {}) } : {}) });
        } else if (op.k === 'tab') items.push({ id: op.id, kind: 'tab', rows: op.rows, style: op.style, h: tabHeight(op), ...(op.vet ? { vet: op.vet, ...(op.vet_why ? { vet_why: op.vet_why } : {}) } : {}) });
        else if (op.k === 'poll') polls.set(op.id, op);
        else {
          const m = op as Extract<Op, { k: 'math' }>;
          items.push({ id: m.id, kind: 'math', tex: m.tex, ...(m.tag ? { tag: m.tag } : {}), ...(m.vet ? { vet: m.vet, ...(m.vet_why ? { vet_why: m.vet_why } : {}) } : {}) });
        }
      }
      const byId = new Map(items.map((it) => [it.id, it]));
      const laid = new Map(layoutColumn(items, this.opts.measurer, { padTop: 6, gap: 4 }).blocks.map((b) => [b.id, b]));
      const blocks: LiveBlock[] = [];
      const ops: Op[] = [];
      for (const [op] of shown) {
        const pl = polls.get(op.id);
        const b = laid.get(op.id);
        const it = byId.get(op.id);
        if (pl) blocks.push(new PollBlock(pl.id, pl, pollCardHeight(pl), bo));
        else if (b && it) blocks.push(it.kind === 'tab' ? new TabBlock(b, { id: it.id, rows: it.rows, style: it.style }, bo) : new LineBlock(b, this.theme.blue, this.opts.measurer, bo));
        else continue;
        ops.push(op);
      }
      this.live = { key, blocks, ops };
      this.liveBox.replaceChildren(...blocks.map((b) => b.el));
      this.liveBox.style.display = blocks.length ? 'block' : 'none';
    }
    const prog = new Map(shown.map(([op, p]) => [op.id, p]));
    this.live.blocks.forEach((b, i) => {
      const p = prog.get(this.live.ops[i]!.id) ?? 0;
      const s = b instanceof LineBlock ? b.set(p, b.tag && !this.tagged.has(b.tag) ? { live: liveMarks.get(b.tag) } : undefined) : b.set(p);
      const disp = s ? 'block' : 'none';
      if (b.el.style.display !== disp) b.el.style.display = disp;
    });
  }

  /** v0.8: CSS px per column px: a page's width on screen / 560 (1 before the board is measured). */
  private scale(): number {
    for (const el of this.pageEls) if (el.style.display !== 'none' && !el.style.position && el.clientWidth > 0) return el.clientWidth / COLUMN_W;
    return this.col.clientWidth > 0 ? this.col.clientWidth / COLUMN_W : 1;
  }

  /**
   * Where an element is in the column, in column units at the board's scale `k`: its offset, and `ke`, its own
   * scale (a page and the answer box below the pages may be drawn at different widths).
   */
  private offsetOf(el: HTMLElement): { x: number; y: number; k: number; ke: number } {
    const k = this.scale();
    const a = el.getBoundingClientRect();
    const c = this.col.getBoundingClientRect();
    return { x: (a.left - c.left) / k, y: (a.top - c.top) / k, k, ke: a.width > 0 ? a.width / COLUMN_W / k : 1 };
  }

  /** The path of a pen op in column units, and the element it is drawn in; null when it draws no stroke. */
  private penSource(p: PenOp, liveIdx = -1): { path: PenPath; el: HTMLElement; block: string; size: number } | null {
    const op = p.op;
    let local: PenPath | null = null;
    let el: HTMLElement | null = null;
    let block = op.id;
    let size: number = PEN.refSize;
    if (liveIdx >= 0) {
      const b = this.live.blocks[liveIdx];
      if (!b) return null;
      local = b.penPath();
      el = b.el;
      if (b instanceof LineBlock) size = b.block.size;
    } else if (op.k === 'text' || op.k === 'math') {
      const v = this.lines.get(op.id);
      if (v) [local, el, size] = [v.penPath(), v.el, v.block.size];
    } else if (op.k === 'tab' || op.k === 'pic' || op.k === 'poll') {
      const v = this.cards.get(op.id);
      if (v) [local, el] = [v.penPath(), v.el];
    } else if (op.k === 'swap') {
      const sw = this.swaps.get(op.id);
      if (sw) [local, el, size, block] = [sw.layer.penPath(), sw.target.el, sw.layer.block.size, sw.target.block.id];
    } else if (op.k === 'line.mark') {
      const v = this.tagged.get(op.tag);
      if (v) [local, el, block] = [v.markPath(op.id), v.el, v.block.id];
    } else if (op.k === 'fig.grid') {
      const v = this.tables.get(tableItemId(op.fig, op.table));
      if (v) [local, el, block] = [v.penPath(op), v.el, v.block.id];
    } else if ('fig' in op) {
      // a figure pinned again on a later page: the pen draws on the one of the newest page on screen
      const list = this.figs.get(op.fig) ?? [];
      const on = list.filter((f) => f.el.style.display !== 'none');
      const v = on[on.length - 1] ?? list[0];
      if (v) [local, el, block] = [v.penPath(op as FigOp, p.before ?? []), v.el, v.block.id];
    }
    if (!local || !el || local.xy.length < 4) return null;
    const o = this.offsetOf(el);
    const xy = local.xy.map((v, i) => v * o.ke + (i % 2 ? o.y : o.x));
    return { path: { ...local, xy }, el, block, size };
  }

  /**
   * The pen: the op writing now (live answer first), flying in from where the op before it ended; resting a
   * moment between two ops of one sentence. A pure function of the progress values.
   */
  private renderPen(progress: (opId: string) => number, live: (readonly [Op, number])[], figOps: Map<string, (readonly [FigOp, number])[]>): void {
    void figOps;
    let tip: BoardPen | null = null;
    if (!this.reduced) {
      // live answer: its written blocks in order
      const liveOps = this.live.ops;
      const liveProg = new Map(live.map(([op, p]) => [op.id, p]));
      tip = this.penOf(liveOps.map((op) => ({ op, utt: uttOf(op.id) })), (id) => liveProg.get(id) ?? 0, true);
      if (!tip) tip = this.penOf(this.penOps, progress, false);
    }
    this.lastPen = tip;
    if (!tip) {
      if (this.penEl.style.display !== 'none') this.penEl.style.display = 'none';
      return;
    }
    const k = this.scale();
    this.penEl.style.display = 'block';
    this.penEl.style.opacity = tip.alpha >= 1 ? '' : f2(tip.alpha);
    this.penEl.style.transform = `translate(${f2(tip.x * k - PEN.tipX)}px,${f2(tip.y * k - PEN.tipY)}px)`;
  }

  private penOf(ops: readonly PenOp[], progress: (id: string) => number, live: boolean): BoardPen | null {
    let active = -1;
    let rest = -1;
    for (let i = 0; i < ops.length; i++) {
      const p = progress(ops[i]!.op.id);
      if (p > 0 && p < 1) active = i;
      else if (p >= 1) {
        // rests on the last op done while the next op of the same sentence has not started
        const next = ops[i + 1];
        rest = next && next.utt === ops[i]!.utt && progress(next.op.id) <= 0 ? i : -1;
      }
    }
    const k = active >= 0 ? active : rest;
    if (k < 0) return null;
    const cur = this.penSource(ops[k]!, live ? k : -1);
    if (!cur) return null;
    const segs: PenSeg[] = [];
    if (k > 0) {
      const prev = this.penSource(ops[k - 1]!, live ? k - 1 : -1);
      if (prev) segs.push({ id: ops[k - 1]!.op.id, t0: -2, t1: -1, path: prev.path });
    }
    const dur = Math.max(1, ops[k]!.op.dur);
    segs.push({ id: ops[k]!.op.id, t0: 0, t1: dur, path: cur.path, size: cur.size });
    const t = active >= 0 ? progress(ops[k]!.op.id) * dur : dur + 1;
    const tip = penAt(segs, t);
    return tip ? { ...tip, block: cur.block } : null;
  }

  /** The screen-reader list: every block fully written, in column order. */
  private renderSr(done: Map<string, boolean>, on: Map<string, HTMLElement>): void {
    const items: string[] = [];
    for (const { id, view } of this.order) {
      if (!done.get(id) || !on.has(id)) continue;
      const text = this.srText(view);
      if (text) items.push(text);
    }
    const key = items.join('\u0000');
    if (key === this.srKey) return;
    this.srKey = key;
    this.srList.replaceChildren(
      ...items.map((t) => {
        const li = document.createElement('li');
        li.lang = 'zh-CN';
        li.textContent = t;
        return li;
      }),
    );
  }

  private srText(view: AnyView): string {
    if (view instanceof LineBlock) {
      const b = view.block;
      const spoken = (b as { spoken?: string }).spoken;
      if (b.kind === 'math') return spokenRuns([{ t: 'math', s: b.lines.flatMap((l) => l.frags.map((f) => f.s)).join('') }], spoken);
      return spokenRuns(b.lines.flatMap((l: Line) => l.frags.map((f) => ({ t: f.kind, s: f.s }) as Run)), spoken);
    }
    if (view instanceof FigBlock) return `图：${FIG_ZH[view.fig.kind] ?? '示意图'}`;
    if (view instanceof TableBlock) return '表格';
    if (view instanceof TabBlock) return '表格';
    if (view instanceof PicBlock) return '题图';
    if (view instanceof PicGenBlock) return `示意插图：${view.op.gen.caption}`;
    return '选择题';
  }

  /**
   * Follow on / off; on: back to the current page (v0.8) and bring the active block into view now. `redraw`: draw the
   * last frame again when that changes the pages on screen (false from inside `render`).
   */
  setTracking(on: boolean, follow = true, redraw = true): void {
    this.trackingOn = on;
    this.followBtn.style.display = on ? 'none' : 'block';
    if (on && this.browseAt !== null) {
      this.browseAt = null;
      if (redraw) this.redraw();
    }
    if (on && follow && this.active) {
      const el = this.elOf(this.active);
      if (el) this.follow(el);
    }
  }

  /** px at the bottom of the board hidden by elements marked `data-lt-cover` (the answer box, the dock). */
  private coverBottom(): number {
    const now = this.now();
    if (now - this.coverAt < FOLLOW.coverPollMs) return this.cover;
    this.coverAt = now;
    const r = this.root.getBoundingClientRect();
    let bottom = 0;
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('[data-lt-cover]'))) {
      const c = el.getBoundingClientRect();
      if (c.width <= 0 || c.height <= 0 || c.right <= r.left || c.left >= r.right) continue;
      bottom = Math.max(bottom, r.bottom - c.top);
    }
    return (this.cover = Math.min(ceil8(bottom), Math.floor(this.root.clientHeight * 0.45)));
  }

  /** Keep the line being written between 15 % and 85 % of the view (minus what covers it). */
  private follow(el: HTMLElement | null): void {
    const root = this.root;
    if (!el) {
      root.scrollTop = 0;
      return;
    }
    this.col.style.paddingBottom = '';
    const view = Math.max(1, root.clientHeight - this.coverBottom());
    // v0.8: from the boxes, not offsetTop (a page that moves sideways, two pages side by side)
    const r = el.getBoundingClientRect();
    const top = r.top - root.getBoundingClientRect().top + root.scrollTop;
    const bottom = top + r.height;
    if (bottom > root.scrollTop + view * FOLLOW.bottom) root.scrollTop = Math.max(0, Math.min(top - view * FOLLOW.top, bottom - view * FOLLOW.bottom));
    else if (top < root.scrollTop) root.scrollTop = Math.max(0, top - view * FOLLOW.top);
    this.snap(el);
  }

  /**
   * A figure that is on the board stays pinned to the top and the lines scroll away under it. The
   * scroll position that shows the active line usually leaves one line half under the figure. Scroll
   * that line out whole (FIX3 §12), as long as the active block stays in view; at the end of the lesson
   * the column gets the room for it. Only when the board follows the lesson.
   */
  private snap(active: HTMLElement): void {
    const root = this.root;
    const top = root.getBoundingClientRect().top;
    // v0.8: only the figures and lines of the active block's own page (two pages may stand side by side)
    const scope: HTMLElement = (active.closest('.lt-page') as HTMLElement | null) ?? this.col;
    let cut = 0;
    for (const list of this.figs.values())
      for (const fig of list) {
        if (fig.el === active || fig.el.style.display === 'none' || !scope.contains(fig.el)) continue;
        const r = fig.el.getBoundingClientRect();
        if (r.height > 0 && r.top - top < 1 && r.bottom - top > cut) cut = r.bottom - top;
      }
    if (cut <= 0) return;
    const at = active.getBoundingClientRect().top - top;
    for (const child of Array.from(scope.children) as HTMLElement[]) {
      if (child === active || child.classList.contains('lt-fig') || child.classList.contains('lt-pin') || child === this.penLayer) continue;
      const r = child.getBoundingClientRect();
      const [a, b] = [r.top - top, r.bottom - top];
      if (r.height <= 0 || a >= cut - 1 || b <= cut + 1) continue;
      const more = b - cut + 2;
      if (more > SNAP_MAX || at - more < cut) return;
      const short = root.scrollTop + more - (root.scrollHeight - root.clientHeight);
      if (short > 0) this.col.style.paddingBottom = `${Math.ceil(short + parseFloat(getComputedStyle(this.col).paddingBottom || '0'))}px`;
      root.scrollTop += more;
      return;
    }
  }
}

/** Screen-reader names of the figure kinds. */
const FIG_ZH: Record<string, string> = { solid3d: '立体图', plot2d: '函数图像', chem: '化学方程式', pedigree: '遗传系谱图', mol3d: '分子结构', line1d: '数轴', diagram: '示意图', plane2d: '平面图' };
