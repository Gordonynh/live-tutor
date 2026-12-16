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
//   follow          see v0.8 canvas below
//
// v0.8 canvas (docs/handoff/CANVAS.md; RENDER §7, §8, §9; UI §18): the board is one world surface (`.lt-world`) that a
// camera pans and zooms (a CSS transform; `camera.ts` is the math, `canvas.ts` the input and the frames):
//   columns         the layout's pages (`layoutColumn(…, { pageH })`, pageH = the view's height at the default zoom)
//                   are columns left to right, column n at x = n × (560 + 48); a column is on the board once the
//                   lesson has reached it; nothing turns or slides any more — the camera moves instead
//   material        the problem photo / typed problem is the first card on the canvas, left of column 0, one column
//                   wide (its natural aspect ratio; a portrait page is as tall as a column); `MaterialView` draws it
//                   and its marks; a `mat.view` / `mat.mark` that is the latest op brings the camera onto the card
//   pinned figures  a figure pinned again at the top of a later column shows only when its own column is not beside
//                   it on screen (two columns side by side: the copy waits until the original is two columns back)
//   follow          the item being written is kept in view by column (the current one with the one before it, or
//                   with the material card before column 0); the camera moves only when it leaves the 15 % – 85 %
//                   safe box (less what `[data-lt-cover]` elements hide + 12 px), smoothed (87 ms); the student's own
//                   drag / wheel / pinch / keys stop that (the pill 「回到书写处」 brings it back; a new item does after
//                   300 ms of quiet); 「全图」 shows the whole board
//   live answers    are written on the canvas below the last line of the current column, and followed
//   resize          a change of the column height lays the lesson out again and redraws the last frame
//   pic gen         a generated picture's card is drawn by `picRenderer()` (`figs/registry.ts`) at its reserved height
import type { AnyFig, FigTable, Lesson, Material, Op, OpLineMark, Page, Quad, Run, TabStyle, TextRole } from '@lt/contracts';
import { cellProgress, figPlaced, figRenderer, picRenderer, tabHeight, tabSvg, tableHeight, tableSvg, type FigOp, type FigRenderer, type GridOp, type PicGenOp, type PicRenderer } from './figs';
import { ROUGH, readTip, sketchLine, sketchRect, sketchSvg, type Stroke } from './figs/sketch';
import { pollCardHeight, pollCardSvg } from './figs/tab';
import { BOARD_FONT } from './font';
import { COLUMN_W, DEFAULT_LAYOUT, TERM, VET_ROW, estimateMeasurer, layoutColumn, lineMetrics, glossSpot, picBox, tableItemId, vetSpot, type Block, type BoardItem, type Line, type Measurer } from './layout';
import { CAM, CANVAS, canvasGeom, inView, laneX, overviewGoal, trackingGoal, unionRect, type Rect, type View } from './camera';
import { CanvasCamera } from './canvas';
import type { MatOp } from './materialView';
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

/** follow safe box (share of the view) and the student's quiet period (RENDER §8.4, §8.6); see `CAM` for the rest */
export const FOLLOW = { top: CAM.safeLo, bottom: CAM.safeHi, idleMs: CAM.quietMs, coverPollMs: 250 } as const;
/**
 * v0.8 canvas: world y of the top of the material card; most a card is wide (one column); a `mat.mark` leaves the camera
 * alone while the card is in view at least `readable` of the zoom that fits it to the view, or, once something is
 * written on the board, at least `beside` of it. The card beside a column at the reading zoom is about half of the fit:
 * while the lesson writes, a mark there is drawn where the card is, instead of zooming onto it and back out a few seconds
 * later (which, a mark every twenty seconds, kept the board lurching); before anything is written the card is all
 * there is to read, and a mark brings it up to a size the problem can be read at.
 */
export const MAT_CARD = { top: 16, maxW: CANVAS.colW, readable: 0.6, beside: 0.45 } as const;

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
  /** v1.1: the figure drawn now (the lesson's, or it with a live answer's additions), and the one it is fitted by */
  private cur: AnyFig;
  private fitFrom: AnyFig | undefined;

  /** @param base the figure the block was made for (the lesson's); `setFig` draws another in its place for a while */
  constructor(readonly block: Block, readonly base: AnyFig, private readonly renderer: FigRenderer, onChange: () => void, private readonly used: ReadonlySet<string> | undefined, private readonly opts: BoardOpts) {
    this.cur = base;
    this.el = document.createElement('div');
    const fig = base;
    // v0.8: a figure pinned again at the top of a later page is a copy: `lt-pin`, so `.lt-fig` / `.lt-fig-<kind>` still
    // name the one figure of the lesson
    this.el.className = block.pin ? `lt-block lt-pin lt-pin-${fig.kind}` : `lt-block lt-fig lt-fig-${fig.kind}`;
    this.el.dataset.id = block.id;
    // v0.8 canvas: no longer sticky (nothing scrolls under it); a figure that turns takes the pointer itself
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none;position:relative;z-index:2;background:var(--lt-board-bg,${opts.theme.paper});user-select:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
    if (renderer.drag !== 'rotate') return;
    this.el.title = '拖动旋转，双击复位';
    this.el.dataset.ltDrag = 'rotate';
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

  /** The figure the block draws now. */
  get fig(): AnyFig {
    return this.cur;
  }

  /**
   * v1.1 (V11-ARCH §6.4): draw `fig` (of the same kind) from the next `set` on, scaled and placed as `fitFrom` would be
   * (the lesson's figure, when `fig` is it with a live answer's additions; undefined: as `fig`). The cached markup and
   * pen paths go. `setFig(block.base)` goes back to the block's own figure, drawn exactly as before.
   */
  setFig(fig: AnyFig, fitFrom?: AnyFig): void {
    if (fig === this.cur && fitFrom === this.fitFrom) return;
    this.cur = fig;
    this.fitFrom = fitFrom;
    this.last = '';
    this.paths.clear();
  }

  private box(): Parameters<FigRenderer['svg']>[2] {
    return { w: COLUMN_W, h: this.block.h - (this.block.vet ? VET_ROW : 0), dyaw: this.dyaw, dpitch: this.dpitch, used: this.used, ...(this.fitFrom ? { fitFrom: this.fitFrom } : {}) };
  }

  /** @returns whether the figure is on the board */
  set(ops: (readonly [FigOp, number])[]): boolean {
    if (this.opts.reduced) ops = ops.map(([op, p]) => [op, p > 0 ? 1 : p] as const);
    // a figure enters the board with its first `fig.show`; flashes and marks alone do not place it
    const shown = figPlaced(this.renderer, ops);
    if (!shown) {
      // off the board: nothing of what it showed stays behind (v1.1: an answer that drew it is over), as never drawn
      if (this.last) {
        this.last = '';
        this.svg.innerHTML = '';
      }
      if (this.grown !== '0,0') {
        this.grown = '0,0';
        this.svg.setAttribute('viewBox', `0 0 ${COLUMN_W} ${f2(this.block.h)}`);
        this.el.style.aspectRatio = `${COLUMN_W}/${this.block.h}`;
      }
      return false;
    }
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

/** v0.8 canvas: where the camera is and what it follows (tests, the `__lt` debugging hook). */
export interface BoardCamera {
  /** the view as applied: pan (CSS px of the world origin) and zoom */
  x: number;
  y: number;
  z: number;
  /** where it is going */
  goal: View;
  /** whether it follows the writing */
  tracking: boolean;
  /** the default zoom, whether two columns fit side by side at it, the column height (world units) */
  z0: number;
  cols: 1 | 2;
  pageH: number;
  /** the reading zoom following uses */
  followZ: number;
  /** column the lesson is on, and how many columns the lesson has */
  column: number;
  columns: number;
  /**
   * what the camera follows: `block:<id>`, `live:<op>`, `mat:<op>`, `livefig:<block id>:<op>` (v1.1: a live answer's op
   * on a lesson figure, at the copy of it on the board), or '' (nothing written yet)
   */
  focus: string;
  /** the material card (world), null without one */
  card: Rect | null;
}

type LiveBlock = LineBlock | TabBlock | PollBlock | FigBlock;

/**
 * v1.1 (V11-ARCH §6.3): a figure of the live answer as the board draws it: `fig` with `base` = the lesson's figure it
 * extends (the lesson's blocks of that figure draw `fig`, fitted by `base`), or `base` null for a new figure of the
 * answer (`Y`: a block of its own in the answer box, where its first op is).
 */
export interface AnswerFigView {
  fig: AnyFig;
  base: AnyFig | null;
}
type AnyView = LineBlock | FigBlock | TableBlock | TabBlock | PicBlock | PicGenBlock | PollBlock;
type CardView = TabBlock | PicBlock | PicGenBlock | PollBlock;

/** The pen as last drawn, in world coordinates (columns 560 wide from x = 0), with the block it is on. */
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

/** What the camera follows: a block of the columns, the live answer, or the material card (a `mat.*` op). */
type Focus = { key: string; kind: 'block'; id: string } | { key: string; kind: 'live' } | { key: string; kind: 'mat'; op: MatOp } | null;

const uttOf = (id: string): string => id.slice(0, id.lastIndexOf('.'));
const PEN_KINDS = new Set(['text', 'math', 'tab', 'poll', 'fig.show', 'fig.mark', 'fig.grid', 'line.mark', 'swap', 'pic']);

/** Screen-reader text of a run list: text as it is, a formula by its reading or as 「公式」 and its LaTeX. */
function spokenRuns(runs: readonly Run[], spoken?: string): string {
  if (spoken) return spoken;
  return runs.map((r) => (r.t === 'math' ? ` 公式 ${r.s} ` : r.s)).join('').replace(/\s+/g, ' ').trim();
}

type MatList = readonly (readonly [MatOp, number])[];

export class BoardView {
  /** the canvas: everything the camera moves */
  private readonly world: HTMLDivElement;
  /** the columns (world origin) */
  private readonly col: HTMLDivElement;
  /** v0.8 canvas: the material card, left of column 0 (`MaterialView` draws into it) */
  private readonly matHost: HTMLDivElement;
  private readonly liveBox: HTMLDivElement;
  private readonly penEl: HTMLDivElement;
  /** screen-space layer of the pen: the sprite stays 24 px whatever the zoom */
  private readonly penLayer: HTMLDivElement;
  private readonly srList: HTMLOListElement;
  private readonly cam: CanvasCamera;
  private lines = new Map<string, LineBlock>();
  /** figure name → its blocks (a figure pinned again on a later column has more than one) */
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
  /** v0.6: column of every block, the columns (op that opens each, first block) */
  private pageOf = new Map<string, number>();
  private pages: { op: string | null; first: string | null }[] = [{ op: null, first: null }];
  /** v0.8: column where each figure is placed first (its pinned copies are on later ones) */
  private figHome = new Map<string, number>();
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
  private readonly now: () => number;
  /** v0.8: one element per column of the layout, in order */
  private pageEls: HTMLDivElement[] = [];
  private geom = canvasGeom(0, 0);
  /** v0.8: column the lesson is on (as last drawn) */
  private curPage = 0;
  private picGenUrl: PicGenUrl | undefined;
  /** v0.8: what `setLesson` was given (laid out again on resize) and the arguments of the last `render` (redrawn) */
  private given: { lesson: Lesson; items: BoardItem[]; ops?: readonly Op[] } | null = null;
  private lastFrame: Parameters<BoardView['render']> | null = null;
  private resizeObs: { disconnect(): void } | null = null;
  /** v0.8 canvas: the material page size (null: no card), whether the camera has been placed for the first time */
  private matSize: { w: number; h: number } | null = null;
  /** a `mat.view` quad as it falls on the card (a typed problem wraps its lines; `MaterialView.viewQuad`) */
  private matQuad: (q: Quad) => Quad = (q) => q;
  private homed = false;
  /** the main track's ops in timeline order (what was started last decides what the camera follows) */
  private mainOrder: Op[] = [];
  private focusNow: Focus = null;
  private focusKey = '';
  /** v1.1: the live answer's figures by name (`setAnswerFigs`); empty outside an answer */
  private answerFigs: ReadonlyMap<string, AnswerFigView> = new Map();
  /** v1.1: a number per new-figure object, so a figure sent again lays the answer box out again */
  private figIds = new WeakMap<AnyFig, number>();
  private nextFigId = 0;

  constructor(readonly root: HTMLElement, private readonly opts: BoardViewOptions) {
    root.classList.add('lt-board');
    if (!root.style.position) root.style.position = 'relative';
    root.style.overflow = 'hidden';
    // clip, not a scroll container: nothing (focus, find in page) can scroll the board under the camera
    root.style.overflow = 'clip';
    root.style.touchAction = 'none';
    root.style.userSelect = 'none';
    this.picUrl = opts.picUrl;
    this.theme = makeTheme(opts.theme);
    this.reduced = opts.reducedMotion ?? (typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)').matches : false);
    this.now = typeof performance !== 'undefined' ? () => performance.now() : () => Date.now();
    this.world = document.createElement('div');
    this.world.className = 'lt-world';
    this.world.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;transform-origin:0 0';
    this.col = document.createElement('div');
    this.col.className = 'lt-col';
    this.col.style.cssText = 'position:absolute;left:0;top:0';
    this.matHost = document.createElement('div');
    this.matHost.className = 'lt-matcard';
    this.matHost.style.cssText = 'position:absolute;display:none;overflow:hidden';
    this.world.append(this.matHost, this.col);
    this.liveBox = document.createElement('div');
    this.liveBox.className = 'lt-live';
    this.liveBox.style.cssText = 'position:relative;display:none';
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
    this.cam = new CanvasCamera(root, this.world, {
      now: this.now,
      reduced: () => this.reduced,
      bounds: () => this.bounds(),
      focus: () => this.focusRect(this.focusNow),
      follow: () => this.follow(),
      onApply: (v) => {
        this.placePen();
        // the dot grid under the canvas moves and scales with it (64 world px; none when the dots would crowd)
        const size = 64 * v.z;
        const st = this.root.style;
        st.setProperty('--lt-grid-size', size >= 12 ? `${f2(size)}px` : '0px');
        st.setProperty('--lt-grid-x', `${f2(v.x)}px`);
        st.setProperty('--lt-grid-y', `${f2(v.y)}px`);
      },
    });
    this.applyTheme();
    root.replaceChildren(this.world, this.penLayer, this.cam.followBtn, this.cam.fitBtn, this.srList);
    this.picGenUrl = opts.picGenUrl;
    // v0.8: a new size may change the column height (and the default zoom)
    const RO = (globalThis as { ResizeObserver?: new (cb: () => void) => { observe(el: Element): void; disconnect(): void } }).ResizeObserver;
    if (typeof RO === 'function') {
      const obs = new RO(() => this.resize());
      obs.observe(root);
      this.resizeObs = obs;
    }
  }

  /** v0.8: draw the last frame again (after a resize, or a figure that changed outside the clock). */
  redraw(): void {
    if (this.lastFrame) this.render(...this.lastFrame);
  }

  /** v0.8: measure the board again; a new column height lays the lesson out again and redraws it. */
  resize(): void {
    this.cam.measure();
    const g = canvasGeom(this.root.clientWidth, this.root.clientHeight);
    const own = this.homed && Math.abs(this.cam.followZ - this.geom.z) > 1e-6; // the student chose a reading zoom
    if (!own) this.cam.followZ = g.z;
    if (g.cols === this.geom.cols && g.pageH === this.geom.pageH) {
      this.geom = g;
      this.placeCard();
    } else if (!this.given) {
      this.geom = g;
      this.placeCard();
    } else {
      const frame = this.lastFrame;
      this.setLesson(this.given.lesson, this.given.items, this.given.ops);
      this.lastFrame = frame;
      this.redraw();
    }
    this.home();
    if (this.cam.tracking) this.follow();
  }

  /** v0.8: stop watching the board's size and the student's input. */
  dispose(): void {
    this.resizeObs?.disconnect();
    this.resizeObs = null;
    this.cam.dispose();
  }

  /** v0.8 canvas: the element the material card is drawn in (give it to `MaterialView`). */
  get materialHost(): HTMLElement {
    return this.matHost;
  }

  /**
   * v0.8 canvas: size of the material page (image px, or the typed problem's virtual page); null hides the card.
   * `viewQuad` maps a `mat.view` quad onto the page as drawn (`MaterialView.viewQuad`: a typed problem's wrapped rows).
   */
  setMaterialPage(size: { w: number; h: number } | null, viewQuad?: (q: Quad) => Quad): void {
    this.matSize = size && size.w > 0 && size.h > 0 ? { w: size.w, h: size.h } : null;
    this.matQuad = viewQuad ?? ((q) => q);
    this.placeCard();
    if (this.homed && this.cam.tracking) this.follow();
  }

  /** v0.8 canvas: where the camera is. */
  camera(): BoardCamera {
    const v = this.cam.view;
    return { x: v.x, y: v.y, z: v.z, goal: this.cam.lens.goal, tracking: this.cam.tracking, z0: this.geom.z, cols: this.geom.cols, pageH: this.geom.pageH, followZ: this.cam.followZ, column: this.curPage, columns: this.pageEls.length, focus: this.focusKey, card: this.cardRect() };
  }

  /** v0.8 canvas: the whole board in view (as 「全图」 does; following stops). */
  fitAll(animate = true): void {
    this.cam.setTracking(false);
    this.cam.fitAll(animate);
  }

  /** v0.8 canvas: bring an element of the board into view (fitted, no larger than the reading zoom); following stops. */
  lookAt(el: HTMLElement, animate = true): void {
    if (!this.world.contains(el)) return;
    this.cam.setTracking(false);
    const g = overviewGoal(this.worldRect(el), this.cam.lens.frame, CAM.fitMargin, [CAM.fitMin, this.cam.followZ]);
    if (animate) this.cam.aim(g);
    else this.cam.snap(g);
  }

  /** v0.8 canvas: the camera straight to where it is going (tests, screenshots). */
  settleCamera(): void {
    this.cam.settle();
  }

  /** v0.8: generated pictures' URLs; takes effect at the next `setLesson`. */
  setPicGenUrl(url: PicGenUrl | undefined): void {
    this.picGenUrl = url;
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

  /** v0.6: reduced motion on / off; takes effect at the next `setLesson` (the camera's at once). */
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

  /** Whether the board follows the lesson (false after the student moved the board, until it resumes). */
  get tracking(): boolean {
    return this.cam.tracking;
  }

  /** The pen as last drawn; null when hidden. */
  pen(): BoardPen | null {
    return this.lastPen;
  }

  // ---------- canvas geometry ----------

  /** World rect of column `n`: one column wide, as tall as a column (its content when columns have no height). */
  private colRect(n: number): Rect {
    return { x: laneX(n), y: 0, w: COLUMN_W, h: this.geom.pageH || Math.max(CANVAS.colW, this.contentH(n)) };
  }

  /** Bottom of what is shown in column `n` (world units, layout px; 0 when nothing is). */
  private contentH(n: number): number {
    const el = this.pageEls[n];
    if (!el || el.style.display === 'none') return 0;
    let h = 0;
    for (const c of Array.from(el.children) as HTMLElement[]) if (c.style.display !== 'none') h = Math.max(h, c.offsetTop + c.offsetHeight);
    return h ? h + DEFAULT_LAYOUT.padTop : 0;
  }

  /** The material card (world): one column wide at most, its page's aspect ratio, no taller than a column. */
  private cardRect(): Rect | null {
    const s = this.matSize;
    if (!s) return null;
    const maxH = Math.max(240, (this.geom.pageH || 800) - 2 * MAT_CARD.top);
    let w: number = MAT_CARD.maxW;
    let h = (w * s.h) / s.w;
    if (h > maxH) {
      h = maxH;
      w = (h * s.w) / s.h;
    }
    return { x: -(w + CANVAS.gap), y: MAT_CARD.top, w, h };
  }

  private placeCard(): void {
    const r = this.cardRect();
    const st = this.matHost.style;
    if (!r) {
      st.display = 'none';
      return;
    }
    st.display = 'block';
    st.left = `${f2(r.x)}px`;
    st.top = `${f2(r.y)}px`;
    st.width = `${f2(r.w)}px`;
    st.height = `${f2(r.h)}px`;
  }

  /** Everything on the board (world): the card and the columns the lesson has reached, as far down as they are written. */
  private bounds(): Rect | null {
    const rs: Rect[] = [];
    const card = this.cardRect();
    if (card) rs.push(card);
    for (let k = 0; k <= Math.min(this.curPage, this.pageEls.length - 1); k++) {
      rs.push({ x: laneX(k), y: 0, w: COLUMN_W, h: Math.max(this.contentH(k), k === 0 && !card ? 400 : 1) });
    }
    return unionRect(rs);
  }

  /** World rect of an element of the world, from the boxes on screen and the zoom as applied. */
  private worldRect(el: HTMLElement): Rect {
    const z = this.cam.view.z || 1;
    const a = el.getBoundingClientRect();
    const w = this.world.getBoundingClientRect();
    return { x: (a.left - w.left) / z, y: (a.top - w.top) / z, w: a.width / z, h: a.height / z };
  }

  private focusRect(f: Focus): Rect | null {
    if (!f) return null;
    if (f.kind === 'mat') return this.cardRect();
    const el = f.kind === 'live' ? this.liveBox : this.elOf(f.id);
    return el ? this.worldRect(el) : null;
  }

  /**
   * Where the camera starts: column 0 with the material card before it at the reading zoom, centred, when both fit;
   * else the card alone (fitted, no larger than the reading zoom); else column 0.
   */
  private homeGoal(): View {
    const f = this.cam.lens.frame;
    const z = this.cam.followZ;
    const col0 = this.colRect(0);
    const card = this.cardRect();
    const aw = Math.max(1, f.w - f.left);
    const span = card ? unionRect([card, col0])! : col0;
    if (span.w * z <= aw || !card) return { x: f.left + (aw - span.w * z) / 2 - span.x * z, y: CAM.topPx, z };
    return overviewGoal(card, f, CAM.fitMargin, [CAM.fitMin, z]);
  }

  /** The first time the board has a size: the camera at its starting place. */
  private home(): void {
    if (this.homed || !(this.cam.lens.w > 0) || !this.given) return;
    this.homed = true;
    this.cam.snap(this.homeGoal());
  }

  /** The view that shows what the camera follows (null: leave it). */
  private followGoal(f: Focus): View | null {
    const lens = this.cam.lens;
    const frame = lens.frame;
    if (!(frame.w > 0) || !(frame.h > 0)) return null;
    if (!f) return this.homeGoal();
    if (f.kind === 'mat') {
      const card = this.cardRect();
      if (!card) return null;
      if (f.op.k === 'mat.view') {
        // the quad's band of the card, the card's whole width (a stem is never cut left and right)
        const q = this.matQuad(f.op.quad);
        const ys = [q[1], q[3], q[5], q[7]].map((v) => clamp01(v));
        const [y0, y1] = [Math.min(...ys), Math.max(...ys)];
        return overviewGoal({ x: card.x, y: card.y + y0 * card.h, w: card.w, h: Math.max(1, (y1 - y0) * card.h) }, frame);
      }
      // a mark: the card as the camera reads it — left alone while it is in view and large enough to read (at least
      // `MAT_CARD.readable` of the size that fits the view; `MAT_CARD.beside` once the board has writing), else fitted
      const fit = overviewGoal(card, frame);
      const share = this.active ? MAT_CARD.beside : MAT_CARD.readable;
      return inView(lens.goal, card, frame) && lens.goal.z >= share * fit.z ? null : fit;
    }
    const lane = f.kind === 'live' ? this.curPage : (this.pageOf.get(f.id) ?? 0);
    const el = f.kind === 'live' ? this.liveBox : this.elOf(f.id);
    if (!el) return null;
    const prev = lane > 0 ? this.colRect(lane - 1) : this.cardRect();
    return trackingGoal(lens.goal, { rect: this.worldRect(el), col: this.colRect(lane), ...(prev ? { prev } : {}), zoom: this.cam.followZ }, frame);
  }

  /** Aim the camera at what it follows (while it follows). */
  private follow(): void {
    if (!this.cam.tracking || this.cam.holding) return;
    const g = this.followGoal(this.focusNow);
    if (g) this.cam.aim(g);
  }

  /**
   * What the camera follows now: the live answer's newest op (the card for a `mat.*` op, else the answer's box);
   * else the main track's newest started op — the card for a `mat.*` op, else the block being worked on.
   */
  private focusOf(progress: (opId: string) => number, live: (readonly [Op, number])[], active: string): Focus {
    let lastLive: Op | null = null;
    for (const [op, p] of live) if (p > 0) lastLive = op;
    if (lastLive) {
      if ('mat' in lastLive && this.matSize) return { key: `mat:${lastLive.id}`, kind: 'mat', op: lastLive as MatOp };
      // v1.1 (§6.4): an op on a lesson figure: the copy of it on the board (as the pen picks it), moved to if out of view
      const copy = 'fig' in lastLive && lastLive.k !== 'fig.grid' ? this.shownCopy(lastLive.fig) : null;
      if (copy) return { key: `livefig:${copy.block.id}:${lastLive.id}`, kind: 'block', id: copy.block.id };
      if (this.live.blocks.length && this.liveBox.style.display !== 'none') return { key: `live:${this.live.ops[this.live.ops.length - 1]!.id}`, kind: 'live' };
    }
    let last: Op | null = null;
    for (const op of this.mainOrder) if (progress(op.id) > 0) last = op;
    if (last && 'mat' in last && this.matSize) return { key: `mat:${last.id}`, kind: 'mat', op: last as MatOp };
    return active ? { key: `block:${active}`, kind: 'block', id: active } : null;
  }

  /** v1.1: the newest block of a lesson figure on the board (a column the lesson has reached, not hidden); null: none. */
  private shownCopy(fig: string): FigBlock | null {
    const on = (this.figs.get(fig) ?? []).filter((f) => f.el.style.display !== 'none' && (this.pageOf.get(f.block.id) ?? 0) <= this.curPage);
    return on[on.length - 1] ?? null;
  }

  /** A pinned copy shows only when its figure's own column is not beside it (two columns on screen: two back). */
  private pinShown(view: FigBlock, k: number): boolean {
    const home = this.figHome.get(view.block.fig ?? '');
    return home === undefined || this.geom.cols < 2 || k - home >= 2;
  }

  /**
   * @param lesson the lesson (figures, materials, ops)
   * @param items  the board items of the main track, in order
   * @param ops    v0.8 canvas: the main track's ops in timeline order (default: the lesson's stanzas in order)
   */
  setLesson(lesson: Lesson, items: BoardItem[], ops?: readonly Op[]): void {
    const tableOf = (fig: string, table: string): FigTable | undefined => {
      const f = lesson.figs[fig];
      return f && 'tables' in f ? f.tables[table] : undefined;
    };
    const used = figUse(lesson);
    const sized = sizeItems(lesson, items, used);
    const byId = new Map(sized.map((it) => [it.id, it]));
    this.given = { lesson, items, ...(ops ? { ops } : {}) };
    this.cam.measure();
    const g = canvasGeom(this.root.clientWidth, this.root.clientHeight);
    if (!this.homed || Math.abs(this.cam.followZ - this.geom.z) < 1e-6) this.cam.followZ = g.z;
    this.geom = g;
    const layout = layoutColumn(sized, this.opts.measurer, { pageH: g.pageH });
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
    this.figHome.clear();
    this.active = '';
    this.order = [];
    this.lastPen = null;
    this.srKey = '';
    // v0.8 canvas: one element per column, left to right; a block goes into its column's
    const pages = layout.pages?.length ? layout.pages : [{ n: 0 }];
    this.pageEls = pages.map((pg) => {
      const el = document.createElement('div');
      el.className = 'lt-page';
      el.dataset.page = String(pg.n);
      el.style.cssText = `position:absolute;left:${laneX(pg.n)}px;top:0;width:${COLUMN_W}px;${g.pageH ? `height:${g.pageH}px;` : ''}display:none`;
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
      if (view instanceof FigBlock && !b.pin && b.fig && !this.figHome.has(b.fig)) this.figHome.set(b.fig, b.page ?? 0);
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
    this.mainOrder = ops ? [...ops] : lesson.stanzas.flatMap((st) => st.utts.flatMap((u) => u.ops));
    this.focusNow = null;
    this.focusKey = '';
    this.col.replaceChildren(...this.pageEls);
    this.placeCard();
    this.lastFrame = null;
    this.live = { key: '', blocks: [], ops: [] };
    this.liveBox.replaceChildren();
    this.liveBox.style.display = 'none';
    this.home();
  }

  /**
   * v1.1 (V11-ARCH §6.3, §6.4): the live answer's figures, applied from the next `render` on. A lesson figure in it is
   * drawn by all of its blocks (pinned copies too) as `fig`, keeping the lesson figure's scale and place; a new figure
   * gets a block in the answer box. An empty map (the answer is over) puts every block back to its own figure.
   */
  setAnswerFigs(figs: ReadonlyMap<string, AnswerFigView>): void {
    this.answerFigs = figs;
  }

  /** v0.8 canvas: the main track's ops in timeline order, when they changed without new blocks (poll steps). */
  setOpOrder(ops: readonly Op[]): void {
    this.mainOrder = [...ops];
    if (this.given) this.given.ops = ops;
  }

  /** The current column: the last one whose opening op has started (or whose first block is on the board). */
  private currentPage(progress: (opId: string) => number, shown: (id: string) => boolean): number {
    let n = 0;
    this.pages.forEach((pg, k) => {
      if (k === 0) return;
      const p = pg.op ? progress(pg.op) : pg.first && shown(pg.first) ? 1 : 0;
      if (p > 0) n = k;
    });
    return n;
  }

  /**
   * @param progress progress of a main-track op by id
   * @param figOps   per figure, the fig ops with progress > 0 in timeline order (main track, then live)
   * @param live     text / math ops of the live answer with their progress
   * @param mat      v0.8 canvas: the material ops with progress > 0 (main track, then live); a `mat.*` op that is the
   *                 newest op brings the camera onto the material card
   */
  render(progress: (opId: string) => number, figOps: Map<string, (readonly [FigOp, number])[]>, live: (readonly [Op, number])[], mat: MatList = []): void {
    this.lastFrame = [progress, figOps, live, mat];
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
        // v1.1: what a live answer added to this figure, while the answer lasts
        const a = this.answerFigs.get(name);
        if (a?.base && a.fig.kind === view.base.kind) view.setFig(a.fig, view.base);
        else view.setFig(view.base);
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
    const page = (this.curPage = this.currentPage(progress, visible));
    // the lowest block of the current column that is on the board is the one being worked on (whatever is on screen)
    let active = '';
    for (const { id, view } of this.order)
      if (visible(id) && (this.pageOf.get(id) ?? 0) === page && (wiped.get(id) ?? 0) < 1 && !(view instanceof FigBlock && view.block.pin && !this.pinShown(view, page))) active = id;
    // v0.8 canvas: every column the lesson has reached is on the board
    this.pageEls.forEach((el, k) => {
      const disp = k <= page ? 'block' : 'none';
      if (el.style.display !== disp) el.style.display = disp;
    });
    const on = new Map<string, HTMLElement>();
    for (const { id, view } of this.order) {
      const k = this.pageOf.get(id) ?? 0;
      let show = visible(id) && k <= page;
      if (show && view instanceof FigBlock && view.block.pin && !this.pinShown(view, k)) show = false;
      const w = wiped.get(id) ?? 0;
      const opacity = w > 0 ? f2(1 - clamp01(w)) : '';
      const el = view.el;
      const disp = show ? 'block' : 'none';
      if (el.style.display !== disp) el.style.display = disp;
      if (el.style.opacity !== opacity) el.style.opacity = opacity;
      const vis = w >= 1 ? 'hidden' : '';
      if (el.style.visibility !== vis) el.style.visibility = vis;
      if (show && w < 1) on.set(id, el);
    }
    for (const [id, wrap] of this.rows) {
      const any = [...wrap.children].some((c) => (c as HTMLElement).style.display !== 'none');
      wrap.style.display = any ? 'block' : 'none';
      if (on.has(id)) on.set(id, wrap);
    }
    this.renderLive(live, liveMarks, figOps);
    this.renderPen(progress, live, figOps);
    this.renderSr(done, on);
    // the camera: what it follows, and following again when new content appears after the student let go
    this.active = active;
    const focus = this.focusOf(progress, live, active);
    this.focusNow = focus;
    const key = focus?.key ?? '';
    if (key !== this.focusKey) {
      this.focusKey = key;
      if (key) this.cam.freshItem();
    }
    this.cam.probeSoon();
    this.cam.maybeResume();
    this.home();
    if (this.cam.tracking) this.follow();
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

  /**
   * The live answer's box: its text / formula / table / choice-card ops, and (v1.1, V11-ARCH §6.4) a block for each new
   * figure of the answer (`AnswerFigView.base` null) where the first op on it with progress is, in op order.
   */
  private renderLive(live: (readonly [Op, number])[], liveMarks: Map<string, (readonly [OpLineMark, number])[]> = new Map(), figOps: Map<string, (readonly [FigOp, number])[]> = new Map()): void {
    const newFig = (op: Op): AnswerFigView | null => {
      if (!('fig' in op) || op.k === 'fig.grid' || this.figs.has(op.fig)) return null;
      const a = this.answerFigs.get(op.fig);
      return a && !a.base && figRenderer(a.fig.kind) ? a : null;
    };
    const seenFig = new Set<string>();
    const shown = live.filter(([op, p]) => {
      if (p <= 0) return false;
      if (op.k === 'text' || op.k === 'math' || op.k === 'tab' || op.k === 'poll') return true;
      if (!newFig(op)) return false;
      const name = (op as FigOp).fig;
      if (seenFig.has(name)) return false;
      seenFig.add(name);
      return true;
    });
    const figId = (fig: AnyFig): number => {
      let n = this.figIds.get(fig);
      if (n === undefined) this.figIds.set(fig, (n = ++this.nextFigId));
      return n;
    };
    const key = shown.map(([op]) => (newFig(op) ? `fig:${(op as FigOp).fig}#${figId(newFig(op)!.fig)}` : op.id)).join('|');
    if (key !== this.live.key) {
      const bo = this.bopts;
      const polls = new Map<string, Extract<Op, { k: 'poll' }>>();
      const items: BoardItem[] = [];
      const figAt = new Map<string, { name: string; fig: AnyFig }>();
      for (const [op] of shown) {
        const nf = newFig(op);
        if (nf) {
          const name = (op as FigOp).fig;
          const id = `live-fig:${name}`;
          const h = figRenderer(nf.fig.kind)!.height(nf.fig);
          if (!(h > 0)) continue;
          figAt.set(op.id, { name, fig: nf.fig });
          items.push({ id, kind: 'fig', fig: name, h });
        } else if (op.k === 'text') {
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
        const fa = figAt.get(op.id);
        const b = laid.get(fa ? `live-fig:${fa.name}` : op.id);
        const it = byId.get(fa ? `live-fig:${fa.name}` : op.id);
        if (pl) blocks.push(new PollBlock(pl.id, pl, pollCardHeight(pl), bo));
        else if (fa && b) blocks.push(new FigBlock(b, fa.fig, figRenderer(fa.fig.kind)!, () => this.opts.onChange?.(), undefined, bo));
        else if (b && it) blocks.push(it.kind === 'tab' ? new TabBlock(b, { id: it.id, rows: it.rows, style: it.style }, bo) : new LineBlock(b, this.theme.blue, this.opts.measurer, bo));
        else continue;
        ops.push(op);
      }
      this.live = { key, blocks, ops };
      this.liveBox.replaceChildren(...blocks.map((b) => b.el));
      this.liveBox.style.display = blocks.length ? 'block' : 'none';
    }
    // v0.8 canvas: the answer is written below the last line of the column the lesson is on
    const host = this.pageEls[Math.min(this.curPage, this.pageEls.length - 1)];
    if (host && (this.liveBox.parentElement !== host || host.lastElementChild !== this.liveBox)) host.append(this.liveBox);
    const prog = new Map(shown.map(([op, p]) => [op.id, p]));
    this.live.blocks.forEach((b, i) => {
      const op = this.live.ops[i]!;
      let s: boolean;
      if (b instanceof FigBlock) {
        const name = (op as FigOp).fig;
        let ops = figOps.get(name) ?? [];
        // reduced motion: a new figure appears whole, every `fig.show` of the answer on it at once
        if (this.reduced && figPlaced(figRenderer(b.base.kind)!, ops)) {
          const shows = live.filter(([o]) => o.k === 'fig.show' && o.fig === name).map(([o]) => [o as FigOp, 1] as const);
          ops = [...shows, ...ops.filter(([o]) => o.k !== 'fig.show')];
        }
        s = b.set(ops);
      } else {
        const p = prog.get(op.id) ?? 0;
        s = b instanceof LineBlock ? b.set(p, b.tag && !this.tagged.has(b.tag) ? { live: liveMarks.get(b.tag) } : undefined) : b.set(p);
      }
      const disp = s ? 'block' : 'none';
      if (b.el.style.display !== disp) b.el.style.display = disp;
    });
  }


  /** Where an element is in the world (= column coordinates: column 0 starts at x = 0), and `ke`, its own scale. */
  private offsetOf(el: HTMLElement): { x: number; y: number; ke: number } {
    const r = this.worldRect(el);
    return { x: r.x, y: r.y, ke: r.w > 0 ? r.w / COLUMN_W : 1 };
  }

  /** The path of a pen op in world units, and the element it is drawn in; null when it draws no stroke. */
  private penSource(p: PenOp, liveIdx = -1): { path: PenPath; el: HTMLElement; block: string; size: number } | null {
    const op = p.op;
    let local: PenPath | null = null;
    let el: HTMLElement | null = null;
    let block = op.id;
    let size: number = PEN.refSize;
    if (liveIdx >= 0) {
      const b = this.live.blocks[liveIdx];
      // v1.1: a new figure of the answer draws by its strokes, without the pen
      if (!b || b instanceof FigBlock) return null;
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
      // a figure pinned again on a later column: the pen draws on the newest copy on the board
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
    this.placePen();
  }

  /** The pen sprite on screen: the tip (world) through the camera as applied; 24 px whatever the zoom. */
  private placePen(): void {
    const tip = this.lastPen;
    if (!tip) {
      if (this.penEl.style.display !== 'none') this.penEl.style.display = 'none';
      return;
    }
    const v = this.cam.view;
    this.penEl.style.display = 'block';
    this.penEl.style.opacity = tip.alpha >= 1 ? '' : f2(tip.alpha);
    this.penEl.style.transform = `translate(${f2(tip.x * v.z + v.x - PEN.tipX)}px,${f2(tip.y * v.z + v.y - PEN.tipY)}px)`;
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


  /** Follow on / off; on: from far away the camera shows everything first, then follows the item being written. */
  setTracking(on: boolean): void {
    this.cam.setTracking(on);
  }
}

/** Screen-reader names of the figure kinds. */
const FIG_ZH: Record<string, string> = { solid3d: '立体图', plot2d: '函数图像', chem: '化学方程式', pedigree: '遗传系谱图', mol3d: '分子结构', line1d: '数轴', diagram: '示意图', plane2d: '平面图' };
