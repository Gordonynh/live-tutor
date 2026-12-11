// DOM side of the board: one <svg> per layout block, updated in place from op progress.
// Every setter is idempotent, so rendering the same time twice changes nothing.
import rough from 'roughjs';
import type { AnyFig, FigTable, Lesson, Material, Op, OpLineMark, Page, Run, TabStyle, TextRole } from '@lt/contracts';
import { cellProgress, figPlaced, figRenderer, tabHeight, tabSvg, tableHeight, tableSvg, type FigOp, type FigRenderer, type GridOp } from './figs';
import { roughLine, strokeReveal } from './figs/draw';
import { BOARD_FONT } from './font';
import { COLUMN_W, DEFAULT_LAYOUT, TERM, VET_ROW, estimateMeasurer, fragProgress, layoutColumn, glossSpot, picBox, tableItemId, vetSpot, type Block, type BoardItem, type Measurer } from './layout';
import { annotProgress, emphasisColor, inlineAnnots, lineMarkGeom, markPathsSvg, vetMarkSvg, type Annot, type LineMarkGeom } from './marks';
import { mathMarkup, typesetMath } from './typeset';
import { clamp, clamp01, easeOut, esc, f2, hashSeed } from './util';

const SVG_NS = 'http://www.w3.org/2000/svg';
export { BOARD_FONT };
export const ROLE_COLOR: Record<TextRole, string> = { headline: '#1f2a44', derive: '#1f2a44', remark: '#5c677d', conclusion: '#c92a2a', term: '#1f2a44', quote: '#5c677d' };
const LIVE_COLOR = '#1c6fd1';
/** v0.5: the explanation of a term, the bar beside a quoted question, the term card's tint */
const DIM_COLOR = '#5c677d';
const QUOTE_BAR = '#adb5bd';
const CARD_FILL = '#f1f3f7';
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

/**
 * A text or formula block. `set(p)` reveals it: characters fade in one by one, formulas are swept by a clip rect.
 * v0.5: emphasised runs (stress in the accent colour; shade / ring / rule strokes), `line.mark` ops on
 * its `#tag`, a term card, a quoted question's bar and the vet mark, all drawn in two extra layers
 * (under and over the ink) that only blocks with any of these get.
 */
class LineBlock {
  readonly el: HTMLDivElement;
  private last = -1;
  private readonly chars: { els: SVGElement[]; frag: Block['lines'][number]['frags'][number]; shown: number[] }[] = [];
  private readonly clips: { rect: SVGRectElement; frag: Block['lines'][number]['frags'][number]; w: number }[] = [];
  private frame: SVGPathElement | null = null;
  private readonly svg: SVGSVGElement;
  private readonly annots: Annot[];
  private readonly marks = new Map<string, MarkView>();
  private readonly glossLines = new Set<number>();
  private card: { frame: SVGPathElement; fill: SVGRectElement } | null = null;
  private under: SVGGElement | null = null;
  private over: SVGGElement | null = null;
  private layers = '';
  private readonly ink: (color: string) => string;

  constructor(readonly block: Block, private readonly color: string, private readonly measurer: Measurer = estimateMeasurer) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-${block.kind}${block.role ? ` lt-role-${block.role}` : ''}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    const svg = (this.svg = blockSvg(block.h));
    const parts: string[] = [];
    const id = `ltc${++uid}`;
    let nClip = 0;
    for (const line of block.lines) {
      const size = line.size ?? block.size;
      for (const frag of line.frags) {
        const fc = frag.mark === 'stress' ? emphasisColor('stress', color) : line.tone === 'dim' ? DIM_COLOR : color;
        if (frag.kind === 'text') {
          const weight = block.role === 'headline' ? ' font-weight="700"' : '';
          parts.push(`<text x="${f2(frag.x)}" y="${f2(line.y)}" font-size="${size}" fill="${fc}"${weight} style="font-family:${esc(BOARD_FONT)};white-space:pre" data-frag>` +
            [...frag.s].map((c) => `<tspan fill-opacity="0">${esc(c)}</tspan>`).join('') + '</text>');
        } else {
          const m = typesetMath(frag.s, block.kind === 'math');
          const cid = `${id}-${nClip++}`;
          const [top, hh] = [line.y - m.h * size - 3, (m.h + m.d) * size + 6];
          parts.push(`<clipPath id="${cid}"><rect x="${f2(frag.x - 2)}" y="${f2(top)}" width="0" height="${f2(hh)}"/></clipPath>` +
            `<g clip-path="url(#${cid})" data-frag>${mathMarkup(m, frag.x, line.y, size, fc)}</g>`);
        }
      }
    }
    if (block.role === 'conclusion') {
      // the teacher boxes the final answer: a rough frame drawn during the last fifth of the reveal
      const d = rough.generator().rectangle(DEFAULT_LAYOUT.padX - 8, 3, block.right - DEFAULT_LAYOUT.padX + 16, block.h - 8, { seed: hashSeed(block.id), roughness: 0.9, bowing: 0.6 });
      const path = d.sets.filter((s) => s.type === 'path').map((s) => rough.generator().opsToPath(s, 1)).join(' ');
      parts.push(`<path data-frame d="${path}" fill="none" stroke="${color}" stroke-width="1.6" stroke-opacity="0.85" stroke-linecap="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>`);
    }
    if (block.card) {
      // a term card: frame [0, 0.35], tint [0.3, 0.5], words [0.4, 1] (RENDER §20)
      const { x, w } = block.card;
      const h = block.h - 2;
      const r = TERM.radius;
      // a rounded rectangle as one stroke: each corner a quarter circle in four steps
      const corner = (cx: number, cy: number, a0: number): [number, number][] =>
        [1, 2, 3].map((k) => [cx + r * Math.cos(a0 + (k * Math.PI) / 8), cy + r * Math.sin(a0 + (k * Math.PI) / 8)] as [number, number]);
      const pts: [number, number][] = [
        [x + r, 1], [x + w - r, 1], ...corner(x + w - r, 1 + r, -Math.PI / 2), [x + w, 1 + r], [x + w, h - r], ...corner(x + w - r, h - r, 0), [x + w - r, h],
        [x + r, h], ...corner(x + r, h - r, Math.PI / 2), [x, h - r], [x, 1 + r], ...corner(x + r, 1 + r, Math.PI), [x + r, 1],
      ];
      const d = roughLine(pts, `${block.id}-card`, { roughness: 0.4, bowing: 0.2 });
      parts.unshift(`<rect data-card-fill x="${f2(x)}" y="1" width="${f2(w)}" height="${f2(h - 1)}" rx="${r}" fill="${CARD_FILL}" fill-opacity="0"/>`);
      parts.push(`<path data-card d="${d}" fill="none" stroke="${DIM_COLOR}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>`);
    }
    if (block.role === 'quote') parts.unshift(`<path data-quote d="M${f2(DEFAULT_LAYOUT.padX - 12)} 4V${f2(block.h - 4)}" stroke="${QUOTE_BAR}" stroke-width="3" stroke-linecap="round"/>`);
    svg.innerHTML = parts.join('');
    this.el.append(svg);
    const fragEls = [...svg.querySelectorAll<SVGElement>('[data-frag]')];
    let i = 0;
    for (const line of block.lines)
      for (const frag of line.frags) {
        const el = fragEls[i++]!;
        if (frag.kind === 'text') this.chars.push({ els: [...el.children] as SVGElement[], frag, shown: [] });
        else this.clips.push({ rect: el.previousElementSibling!.firstElementChild as SVGRectElement, frag, w: frag.w + 4 });
      }
    this.frame = svg.querySelector('[data-frame]');
    if (block.card) this.card = { frame: svg.querySelector('[data-card]')!, fill: svg.querySelector('[data-card-fill]')! };
    this.annots = block.kind === 'text' ? inlineAnnots(block, color, measurer) : [];
    for (const op of block.marks ?? []) this.addMark(op, block.glosses?.find((n) => n.op === op.id) ?? null);
    this.ink = (c) => block.lines.map((line) => line.frags.map((f) => {
      const size = line.size ?? block.size;
      return f.kind === 'text'
        ? `<text x="${f2(f.x)}" y="${f2(line.y)}" font-size="${size}" fill="${c}" style="font-family:${esc(BOARD_FONT)};white-space:pre">${esc(f.s)}</text>`
        : mathMarkup(typesetMath(f.s, block.kind === 'math'), f.x, line.y, size, c);
    }).join('')).join('');
    if (this.annots.length || this.marks.size || block.vet) this.ensureLayers();
  }

  private ensureLayers(): void {
    if (this.under) return;
    this.under = document.createElementNS(SVG_NS, 'g');
    this.over = document.createElementNS(SVG_NS, 'g');
    this.under.setAttribute('data-under', '');
    this.over.setAttribute('data-over', '');
    this.svg.insertBefore(this.under, this.svg.firstChild);
    this.svg.append(this.over);
  }

  private addMark(op: OpLineMark, laid: MarkView['spot']): MarkView {
    const geom = lineMarkGeom(this.block, op, this.measurer, this.color);
    let spot = laid;
    if (!spot && op.gloss?.length) {
      // a live answer's comment: beside the line, or under the block (outside it: the svg does not clip)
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

  /**
   * @param p     progress of the block
   * @param marks progress of `line.mark` ops on it (main track by op id, plus live ones)
   */
  set(p: number, marks?: { main?: (opId: string) => number; live?: readonly (readonly [OpLineMark, number])[] }): void {
    if (marks && (this.marks.size || marks.live?.length)) {
      for (const v of this.marks.values()) v.p = !v.live && marks.main ? marks.main(v.op.id) : 0;
      for (const [op, mp] of marks.live ?? []) {
        const v = this.marks.get(op.id) ?? (this.ensureLayers(), this.addMark(op, null));
        v.p = mp;
      }
    }
    if (p !== this.last) {
      this.last = p;
      this.el.style.display = p > 0 ? 'block' : 'none';
      // leave the last 20 % of a conclusion to its frame
      const tp = this.textProgress(p);
      for (const c of this.chars) {
        const n = c.els.length;
        const head = fragProgress(c.frag, tp) * n;
        for (let i = 0; i < n; i++) {
          const o = Math.round(clamp01(head - i) * 20) / 20;
          if (c.shown[i] !== o) {
            c.shown[i] = o;
            c.els[i]!.setAttribute('fill-opacity', String(o));
          }
        }
      }
      for (const c of this.clips) c.rect.setAttribute('width', f2(c.w * fragProgress(c.frag, tp)));
      this.frame?.setAttribute('stroke-dashoffset', f2(1 - clamp01((p - 0.8) / 0.2)));
      if (this.card) {
        this.card.frame.setAttribute('stroke-dashoffset', f2(1 - easeOut(clamp01(p / 0.35))));
        this.card.fill.setAttribute('fill-opacity', f2(clamp01((p - 0.3) / 0.2)));
      }
    }
    if (this.under) this.drawLayers(p);
  }

  private textProgress(p: number): number {
    return this.frame ? clamp01(p / 0.8) : this.card ? clamp01((p - 0.4) / 0.6) : p;
  }

  /** The under / over layers: inline strokes, line marks, comments and the vet mark. */
  private drawLayers(p: number): void {
    const tp = this.textProgress(p);
    const under: string[] = [];
    const over: string[] = [];
    for (const a of this.annots) (a.style === 'shade' ? under : over).push(markPathsSvg(a.paths, p > 0 ? annotProgress(a, tp) : 0));
    for (const v of this.marks.values()) {
      if (v.p <= 0 || p <= 0) continue;
      if (v.op.style === 'shade') under.push(markPathsSvg(v.geom.paths, v.p));
      else if (v.op.style === 'stress') {
        // the marked characters again, in the accent colour, fading in over the ink
        const cid = `${this.block.id}-${v.op.id}`.replace(/[^\w-]/g, '_');
        const rects = v.geom.boxes.map((b) => `<rect x="${f2(b.x - 1)}" y="${f2(b.top - 2)}" width="${f2(b.w + 2)}" height="${f2(b.h + 4)}"/>`).join('');
        over.push(`<clipPath id="lm-${cid}">${rects}</clipPath><g data-stress clip-path="url(#lm-${cid})" opacity="${f2(easeOut(v.p))}">${this.ink(emphasisColor('stress', this.color))}</g>`);
      } else over.push(markPathsSvg(v.geom.paths, v.p));
      if (v.spot && v.op.gloss?.length) {
        const o = clamp01((v.p - 0.5) / 0.5);
        if (o > 0) over.push(`<g data-gloss opacity="${f2(o)}">${runsLine(v.op.gloss, v.spot.x, v.spot.y, v.spot.size, emphasisColor(v.op.style === 'shade' ? 'rule' : v.op.style, this.color))}</g>`);
      }
    }
    const spot = vetSpot(this.block);
    if (spot && this.block.vet) over.push(vetMarkSvg(this.block.vet, this.block.vet_why, spot.x, spot.y, clamp01((p - 0.95) / 0.05)));
    const key = under.join('') + '\u0000' + over.join('');
    if (key === this.layers) return;
    this.layers = key;
    this.under!.innerHTML = under.join('');
    this.over!.innerHTML = over.join('');
  }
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

class FigBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';
  dyaw = 0;
  dpitch = 0;

  /** room the block has grown by, as last applied to the DOM */
  private grown = '0,0';

  constructor(readonly block: Block, readonly fig: AnyFig, private readonly renderer: FigRenderer, onChange: () => void, private readonly used?: ReadonlySet<string>) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-fig lt-fig-${fig.kind}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none;position:sticky;top:0;z-index:2;background:var(--lt-board-bg,#fffefb);user-select:none`;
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
      onChange();
    });
  }

  /** @returns whether the figure is on the board */
  set(ops: (readonly [FigOp, number])[]): boolean {
    // a figure enters the board with its first `fig.show`; flashes and marks alone do not place it
    const shown = figPlaced(this.renderer, ops);
    this.el.style.display = shown ? 'block' : 'none';
    if (!shown) return false;
    // v0.5: a figure with a vet mark keeps a row under the drawing for it
    const box = { w: COLUMN_W, h: this.block.h - (this.block.vet ? VET_ROW : 0), dyaw: this.dyaw, dpitch: this.dpitch, used: this.used };
    // a live answer may draw something the block keeps no room for: the block grows while it is there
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
}

/** v0.5 `tab`: a table the script writes, revealed frame → head → cells by its op's progress. */
class TabBlock {
  readonly el: HTMLDivElement;
  private readonly svg: SVGSVGElement;
  private last = '';
  private lastP = -1;

  constructor(readonly block: Block, private readonly tab: { id: string; rows: Run[][][]; style: TabStyle }) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-tab lt-tab-${tab.style}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
  }

  set(p: number): void {
    if (p === this.lastP) return;
    this.lastP = p;
    this.el.style.display = p > 0 ? 'block' : 'none';
    if (p <= 0) return;
    let html = tabSvg(this.tab, p, COLUMN_W);
    const spot = vetSpot(this.block);
    if (spot && this.block.vet) html += vetMarkSvg(this.block.vet, this.block.vet_why, spot.x, spot.y, clamp01((p - 0.95) / 0.05));
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
  }
}

/**
 * v0.5 `pic`: a card with the figure of a question cropped out of the material page (OPS §13.3, crop
 * only: no generated pictures in v0.5). The frame is drawn first, then the picture fades in.
 */
class PicBlock {
  readonly el: HTMLDivElement;
  private readonly frame: SVGPathElement;
  private readonly img: SVGGElement;
  private readonly vet: SVGGElement | null = null;
  private last = -1;

  constructor(readonly block: Block, page: Page, quad: Parameters<typeof picBox>[2], url: string) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-pic';
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    const svg = blockSvg(block.h);
    const b = picBox(page.w, page.h, quad, COLUMN_W);
    const [x0, y0, x1, y1] = [b.x - 6, b.y - 6, b.x + b.w + 6, b.y + b.h + 6];
    const d = roughLine([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]], `${block.id}-pic`, { roughness: 0.6, bowing: 0.3 });
    const c = b.crop;
    svg.innerHTML =
      `<g data-pic opacity="0"><svg x="${f2(b.x)}" y="${f2(b.y)}" width="${f2(b.w)}" height="${f2(b.h)}" viewBox="${f2(c.x)} ${f2(c.y)} ${f2(c.w)} ${f2(c.h)}" preserveAspectRatio="xMidYMid meet">` +
      `<image href="${esc(url)}" x="0" y="0" width="${page.w}" height="${page.h}" preserveAspectRatio="none"/></svg></g>` +
      strokeReveal(d, 0, '#5c677d', 1.6, ' data-pic-frame') +
      (block.vet ? `<g data-vet-slot opacity="0">${vetMarkSvg(block.vet, block.vet_why, vetSpot(block)!.x, vetSpot(block)!.y)}</g>` : '');
    this.el.append(svg);
    this.img = svg.querySelector('[data-pic]')!;
    this.frame = svg.querySelector('[data-pic-frame]')!;
    this.vet = svg.querySelector('[data-vet-slot]');
  }

  set(p: number): void {
    if (p === this.last) return;
    this.last = p;
    this.el.style.display = p > 0 ? 'block' : 'none';
    this.frame.setAttribute('stroke-dashoffset', f2(1 - easeOut(clamp01(p / 0.4))));
    this.img.setAttribute('opacity', f2(clamp01((p - 0.3) / 0.7)));
    this.vet?.setAttribute('opacity', f2(clamp01((p - 0.95) / 0.05)));
  }
}

/** Material page URL of a picture card; default: the page's `img` as it is. */
export type PicUrl = (alias: string, material: Material, page: Page) => string;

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
    else if (it.kind === 'pic') {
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

  constructor(readonly block: Block, readonly table: FigTable) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-table';
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
  }

  /** @returns whether anything of the table is visible */
  set(ops: (readonly [GridOp, number])[]): boolean {
    this.el.style.display = ops.length ? 'block' : 'none';
    if (!ops.length) return false;
    const html = tableSvg(this.table, cellProgress(ops), COLUMN_W);
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }
}

export interface BoardViewOptions {
  measurer: Measurer;
  /** called when the user rotates a figure and the board must be redrawn */
  onChange?: () => void;
  /** v0.5: URL of a material page image for picture cards (default: the page's `img` as it is) */
  picUrl?: PicUrl;
}

type LiveBlock = LineBlock | TabBlock;

export class BoardView {
  private readonly col: HTMLDivElement;
  private readonly liveBox: HTMLDivElement;
  private lines = new Map<string, LineBlock>();
  private figs = new Map<string, FigBlock>();
  private tables = new Map<string, TableBlock>();
  /** v0.5 script tables and picture cards, by block id */
  private cards = new Map<string, TabBlock | PicBlock>();
  /** v0.5: `#tag` -> its text / formula block (main track) */
  private tagged = new Map<string, LineBlock>();
  /** v0.5: block id -> the row wrapper it shares with other term cards */
  private rows = new Map<string, HTMLDivElement>();
  /** block ids in column order (top to bottom) */
  private order: string[] = [];
  private live: { key: string; blocks: LiveBlock[] } = { key: '', blocks: [] };
  private active = '';
  private picUrl: PicUrl | undefined;

  constructor(readonly root: HTMLElement, private readonly opts: BoardViewOptions) {
    root.classList.add('lt-board');
    this.picUrl = opts.picUrl;
    this.col = document.createElement('div');
    this.col.className = 'lt-col';
    this.liveBox = document.createElement('div');
    this.liveBox.className = 'lt-live';
    this.liveBox.style.cssText = 'position:sticky;bottom:0;z-index:3;display:none';
    root.replaceChildren(this.col, this.liveBox);
  }

  /** v0.5: where picture cards load material pages from; takes effect at the next `setLesson`. */
  setPicUrl(url: PicUrl | undefined): void {
    this.picUrl = url;
  }

  setLesson(lesson: Lesson, items: BoardItem[]): void {
    // a figure the lesson does not define (or of a kind this build cannot draw) is skipped rather than crashing the board
    const tableOf = (fig: string, table: string): FigTable | undefined => {
      const f = lesson.figs[fig];
      return f && 'tables' in f ? f.tables[table] : undefined;
    };
    const used = figUse(lesson);
    const sized = sizeItems(lesson, items, used);
    const byId = new Map(sized.map((it) => [it.id, it]));
    const layout = layoutColumn(sized, this.opts.measurer);
    this.lines.clear();
    this.figs.clear();
    this.tables.clear();
    this.cards.clear();
    this.tagged.clear();
    this.rows.clear();
    this.active = '';
    const els: HTMLElement[] = [];
    let i = 0;
    for (const b of layout.blocks) {
      const fig = b.kind === 'fig' ? lesson.figs[b.fig!]! : null;
      const it = byId.get(b.id);
      let view: LineBlock | FigBlock | TableBlock | TabBlock | PicBlock;
      if (fig) view = new FigBlock(b, fig, figRenderer(fig.kind)!, () => this.opts.onChange?.(), used.get(b.fig!) ?? new Set());
      else if (b.kind === 'table') view = new TableBlock(b, tableOf(b.fig!, b.table!)!);
      else if (it?.kind === 'tab') view = new TabBlock(b, { id: it.id, rows: it.rows, style: it.style });
      else if (it?.kind === 'pic') {
        const [alias, mat] = [it.material, lesson.materials[it.material]!];
        const page = mat.pages.find((pg) => pg.n === it.page)!;
        view = new PicBlock(b, page, it.quad, this.picUrl ? this.picUrl(alias, mat, page) : page.img);
      } else view = new LineBlock(b, ROLE_COLOR[b.role ?? 'derive'], this.opts.measurer);
      if (view instanceof FigBlock) this.figs.set(b.fig!, view);
      else if (view instanceof TableBlock) this.tables.set(b.id, view);
      else if (view instanceof TabBlock || view instanceof PicBlock) this.cards.set(b.id, view);
      else {
        this.lines.set(b.id, view);
        if (b.tag) this.tagged.set(b.tag, view);
      }
      const margin = `${f2(((i === 0 ? DEFAULT_LAYOUT.padTop : DEFAULT_LAYOUT.gap) / COLUMN_W) * 100)}%`;
      if (b.row) {
        // term cards side by side: one wrapper for the row, each card's svg spans the column
        let wrap = [...this.rows.values()].find((w) => w.dataset.row === b.row);
        if (!wrap) {
          wrap = document.createElement('div');
          wrap.className = 'lt-row';
          wrap.dataset.row = b.row;
          wrap.style.cssText = `position:relative;aspect-ratio:${COLUMN_W}/${f2(b.h)};display:none`;
          wrap.style.marginTop = margin;
          els.push(wrap);
          i++;
        }
        view.el.style.position = 'absolute';
        view.el.style.inset = '0';
        wrap.append(view.el);
        this.rows.set(b.id, wrap);
        continue;
      }
      view.el.style.marginTop = margin;
      els.push(view.el);
      i++;
    }
    this.order = layout.blocks.map((b) => b.id);
    this.col.replaceChildren(...els);
    this.root.scrollTop = 0;
  }

  /**
   * @param progress progress of a main-track op by id
   * @param figOps   per figure, the fig ops with progress > 0 in timeline order (main track, then live)
   * @param live     text / math ops of the live answer with their progress
   */
  render(progress: (opId: string) => number, figOps: Map<string, (readonly [FigOp, number])[]>, live: (readonly [Op, number])[]): void {
    const on = new Map<string, HTMLElement>();
    // v0.5: live marks on main-track blocks
    const liveMarks = new Map<string, (readonly [OpLineMark, number])[]>();
    for (const [op, p] of live) if (op.k === 'line.mark') (liveMarks.get(op.tag) ?? liveMarks.set(op.tag, []).get(op.tag)!).push([op, p]);
    for (const [id, view] of this.lines) {
      const p = progress(id);
      view.set(p, { main: progress, live: view.tag ? liveMarks.get(view.tag) : undefined });
      if (p > 0) on.set(id, view.el);
    }
    for (const [name, view] of this.figs) if (view.set(figOps.get(name) ?? [])) on.set(view.block.id, view.el);
    for (const [id, view] of this.tables) {
      const ops = (figOps.get(view.block.fig!) ?? []).filter((e): e is readonly [GridOp, number] => e[0].k === 'fig.grid' && tableItemId(e[0].fig, e[0].table) === id);
      if (view.set(ops)) on.set(id, view.el);
    }
    for (const [id, view] of this.cards) {
      const p = progress(id);
      view.set(p);
      if (p > 0) on.set(id, view.el);
    }
    // a row of term cards is on the board as soon as one of its cards is
    for (const [id, wrap] of this.rows) {
      const shown = [...wrap.children].some((c) => (c as HTMLElement).style.display !== 'none');
      wrap.style.display = shown ? 'block' : 'none';
      if (on.has(id)) on.set(id, wrap);
    }
    this.renderLive(live, liveMarks);
    // the lowest block that is on the board is the one being worked on: a line being written, or a
    // figure / table that has just been placed below everything written so far
    let active = '';
    for (const id of this.order) if (on.has(id)) active = id;
    if (active !== this.active) {
      this.active = active;
      this.follow(active ? on.get(active)! : null);
    }
  }

  private renderLive(live: (readonly [Op, number])[], liveMarks: Map<string, (readonly [OpLineMark, number])[]> = new Map()): void {
    const shown = live.filter(([op, p]) => p > 0 && (op.k === 'text' || op.k === 'math' || op.k === 'tab'));
    const key = shown.map(([op]) => op.id).join('|');
    if (key !== this.live.key) {
      const items: BoardItem[] = shown.map(([op]): BoardItem => {
        if (op.k === 'text') {
          // an answer writes in one voice; a quoted question and a term card keep their look
          const role: TextRole = op.role === 'quote' || op.role === 'term' ? op.role : 'remark';
          return { id: op.id, kind: 'text', role, runs: op.runs, ...(op.gloss?.length ? { gloss: op.gloss } : {}), ...(op.tag ? { tag: op.tag } : {}), ...(op.vet ? { vet: op.vet, ...(op.vet_why ? { vet_why: op.vet_why } : {}) } : {}) };
        }
        if (op.k === 'tab') return { id: op.id, kind: 'tab', rows: op.rows, style: op.style, h: tabHeight(op), ...(op.vet ? { vet: op.vet, ...(op.vet_why ? { vet_why: op.vet_why } : {}) } : {}) };
        const m = op as Extract<Op, { k: 'math' }>;
        return { id: m.id, kind: 'math', tex: m.tex, ...(m.tag ? { tag: m.tag } : {}), ...(m.vet ? { vet: m.vet, ...(m.vet_why ? { vet_why: m.vet_why } : {}) } : {}) };
      });
      const byId = new Map(items.map((it) => [it.id, it]));
      const blocks = layoutColumn(items, this.opts.measurer, { padTop: 6, gap: 4 }).blocks.map((b): LiveBlock => {
        const it = byId.get(b.id)!;
        return it.kind === 'tab' ? new TabBlock(b, { id: it.id, rows: it.rows, style: it.style }) : new LineBlock(b, LIVE_COLOR, this.opts.measurer);
      });
      this.live = { key, blocks };
      this.liveBox.replaceChildren(...blocks.map((b) => b.el));
      this.liveBox.style.display = blocks.length ? 'block' : 'none';
    }
    this.live.blocks.forEach((b, i) => {
      if (b instanceof LineBlock) b.set(shown[i]![1], b.tag && !this.tagged.has(b.tag) ? { live: liveMarks.get(b.tag) } : undefined);
      else b.set(shown[i]![1]);
    });
  }

  /** Keep the line being written in view; the user is free to scroll in between. */
  private follow(el: HTMLElement | null): void {
    const root = this.root;
    if (!el) {
      root.scrollTop = 0;
      return;
    }
    this.col.style.paddingBottom = '';
    const bottom = el.offsetTop + el.offsetHeight + 24;
    if (bottom > root.scrollTop + root.clientHeight) root.scrollTop = bottom - root.clientHeight;
    else if (el.offsetTop < root.scrollTop) root.scrollTop = Math.max(0, el.offsetTop - 24);
    this.snap(el);
  }

  /**
   * A figure that is on the board stays pinned to the top and the lines scroll away under it. The
   * scroll position that shows the active line usually leaves one line half under the figure (the
   * denominators of a fraction, the lower half of a boxed conclusion). Scroll that line out whole
   * (FIX3 §12), as long as the active block stays in view; at the end of the lesson the column
   * gets the room for it. Only when the board follows the lesson: the user's own scrolling is free.
   */
  private snap(active: HTMLElement): void {
    const root = this.root;
    const top = root.getBoundingClientRect().top;
    let cut = 0; // px below the top of the board that the pinned figure covers
    for (const fig of this.figs.values()) {
      if (fig.el === active || fig.el.style.display === 'none') continue;
      const r = fig.el.getBoundingClientRect();
      if (r.height > 0 && r.top - top < 1 && r.bottom - top > cut) cut = r.bottom - top;
    }
    if (cut <= 0) return;
    const at = active.getBoundingClientRect().top - top;
    for (const child of Array.from(this.col.children) as HTMLElement[]) {
      if (child === active || child.classList.contains('lt-fig')) continue;
      const r = child.getBoundingClientRect();
      const [a, b] = [r.top - top, r.bottom - top];
      if (r.height <= 0 || a >= cut - 1 || b <= cut + 1) continue;
      const more = b - cut + 2;
      if (more > SNAP_MAX || at - more < cut) return; // a tall block, or the active one would go under the figure
      const short = root.scrollTop + more - (root.scrollHeight - root.clientHeight);
      if (short > 0) this.col.style.paddingBottom = `${Math.ceil(short + parseFloat(getComputedStyle(this.col).paddingBottom || '0'))}px`;
      root.scrollTop += more;
      return;
    }
  }
}
