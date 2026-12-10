// DOM side of the board: one <svg> per layout block, updated in place from op progress.
// Every setter is idempotent, so rendering the same time twice changes nothing.
import rough from 'roughjs';
import type { AnyFig, FigTable, Lesson, Op, TextRole } from '@lt/contracts';
import { cellProgress, figPlaced, figRenderer, tableHeight, tableSvg, type FigOp, type FigRenderer, type GridOp } from './figs';
import { BOARD_FONT } from './font';
import { COLUMN_W, DEFAULT_LAYOUT, fragProgress, layoutColumn, tableItemId, type Block, type BoardItem, type Measurer } from './layout';
import { mathMarkup, typesetMath } from './typeset';
import { clamp, clamp01, esc, f2, hashSeed } from './util';

const SVG_NS = 'http://www.w3.org/2000/svg';
export { BOARD_FONT };
export const ROLE_COLOR: Record<TextRole, string> = { headline: '#1f2a44', derive: '#1f2a44', remark: '#5c677d', conclusion: '#c92a2a' };
const LIVE_COLOR = '#1c6fd1';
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

/** A text or formula block. `set(p)` reveals it: characters fade in one by one, formulas are swept by a clip rect. */
class LineBlock {
  readonly el: HTMLDivElement;
  private last = -1;
  private readonly chars: { els: SVGElement[]; frag: Block['lines'][number]['frags'][number]; shown: number[] }[] = [];
  private readonly clips: { rect: SVGRectElement; frag: Block['lines'][number]['frags'][number]; w: number }[] = [];
  private frame: SVGPathElement | null = null;

  constructor(readonly block: Block, color: string) {
    this.el = document.createElement('div');
    this.el.className = `lt-block lt-${block.kind}${block.role ? ` lt-role-${block.role}` : ''}`;
    this.el.dataset.id = block.id;
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${f2(block.h)};display:none`;
    const svg = blockSvg(block.h);
    const parts: string[] = [];
    const id = `ltc${++uid}`;
    let nClip = 0;
    for (const line of block.lines) {
      for (const frag of line.frags) {
        if (frag.kind === 'text') {
          const weight = block.role === 'headline' ? ' font-weight="700"' : '';
          parts.push(`<text x="${f2(frag.x)}" y="${f2(line.y)}" font-size="${block.size}" fill="${color}"${weight} style="font-family:${esc(BOARD_FONT)};white-space:pre" data-frag>` +
            [...frag.s].map((c) => `<tspan fill-opacity="0">${esc(c)}</tspan>`).join('') + '</text>');
        } else {
          const m = typesetMath(frag.s, block.kind === 'math');
          const cid = `${id}-${nClip++}`;
          const [top, hh] = [line.y - m.h * block.size - 3, (m.h + m.d) * block.size + 6];
          parts.push(`<clipPath id="${cid}"><rect x="${f2(frag.x - 2)}" y="${f2(top)}" width="0" height="${f2(hh)}"/></clipPath>` +
            `<g clip-path="url(#${cid})" data-frag>${mathMarkup(m, frag.x, line.y, block.size, color)}</g>`);
        }
      }
    }
    if (block.role === 'conclusion') {
      // the teacher boxes the final answer: a rough frame drawn during the last fifth of the reveal
      const d = rough.generator().rectangle(DEFAULT_LAYOUT.padX - 8, 3, block.right - DEFAULT_LAYOUT.padX + 16, block.h - 8, { seed: hashSeed(block.id), roughness: 0.9, bowing: 0.6 });
      const path = d.sets.filter((s) => s.type === 'path').map((s) => rough.generator().opsToPath(s, 1)).join(' ');
      parts.push(`<path data-frame d="${path}" fill="none" stroke="${color}" stroke-width="1.6" stroke-opacity="0.85" stroke-linecap="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>`);
    }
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
  }

  set(p: number): void {
    if (p === this.last) return;
    this.last = p;
    this.el.style.display = p > 0 ? 'block' : 'none';
    // leave the last 20 % of a conclusion to its frame
    const tp = this.frame ? clamp01(p / 0.8) : p;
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
  }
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
    const box = { w: COLUMN_W, h: this.block.h, dyaw: this.dyaw, dpitch: this.dpitch, used: this.used };
    // a live answer may draw something the block keeps no room for: the block grows while it is there
    const extra = this.renderer.extra?.(this.fig, ops, box) ?? { top: 0, bottom: 0 };
    const grown = `${f2(extra.top)},${f2(extra.bottom)}`;
    if (grown !== this.grown) {
      this.grown = grown;
      const h = this.block.h + extra.top + extra.bottom;
      this.svg.setAttribute('viewBox', `0 ${f2(-extra.top)} ${COLUMN_W} ${f2(h)}`);
      this.el.style.aspectRatio = `${COLUMN_W}/${f2(h)}`;
    }
    const html = this.renderer.svg(this.fig, ops, box);
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
    return true;
  }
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
}

export class BoardView {
  private readonly col: HTMLDivElement;
  private readonly liveBox: HTMLDivElement;
  private lines = new Map<string, LineBlock>();
  private figs = new Map<string, FigBlock>();
  private tables = new Map<string, TableBlock>();
  /** block ids in column order (top to bottom) */
  private order: string[] = [];
  private live: { key: string; blocks: LineBlock[] } = { key: '', blocks: [] };
  private active = '';

  constructor(readonly root: HTMLElement, private readonly opts: BoardViewOptions) {
    root.classList.add('lt-board');
    this.col = document.createElement('div');
    this.col.className = 'lt-col';
    this.liveBox = document.createElement('div');
    this.liveBox.className = 'lt-live';
    this.liveBox.style.cssText = 'position:sticky;bottom:0;z-index:3;display:none';
    root.replaceChildren(this.col, this.liveBox);
  }

  setLesson(lesson: Lesson, items: BoardItem[]): void {
    // a figure the lesson does not define (or of a kind this build cannot draw) is skipped rather than crashing the board
    const tableOf = (fig: string, table: string): FigTable | undefined => {
      const f = lesson.figs[fig];
      return f && 'tables' in f ? f.tables[table] : undefined;
    };
    // what the lesson itself shows on each figure: a block keeps room for that, not for what only an answer draws
    const used = new Map<string, Set<string>>();
    for (const stanza of lesson.stanzas)
      for (const utt of stanza.utts)
        for (const op of utt.ops) {
          if (op.k !== 'fig.show') continue;
          if (!used.has(op.fig)) used.set(op.fig, new Set());
          for (const e of op.ents) used.get(op.fig)!.add(e);
        }
    const sized: BoardItem[] = [];
    for (const it of items) {
      if (it.kind === 'fig') {
        const fig = lesson.figs[it.fig];
        const renderer = fig && figRenderer(fig.kind);
        if (fig && renderer) sized.push({ ...it, h: renderer.height(fig, used.get(it.fig) ?? new Set()) });
      } else if (it.kind === 'table') {
        const table = tableOf(it.fig, it.table);
        if (table) sized.push({ ...it, h: tableHeight(table) });
      } else sized.push(it);
    }
    const layout = layoutColumn(sized, this.opts.measurer);
    this.lines.clear();
    this.figs.clear();
    this.tables.clear();
    this.active = '';
    const els: HTMLElement[] = [];
    layout.blocks.forEach((b, i) => {
      const fig = b.kind === 'fig' ? lesson.figs[b.fig!]! : null;
      const view = fig
        ? new FigBlock(b, fig, figRenderer(fig.kind)!, () => this.opts.onChange?.(), used.get(b.fig!) ?? new Set())
        : b.kind === 'table'
          ? new TableBlock(b, tableOf(b.fig!, b.table!)!)
          : new LineBlock(b, ROLE_COLOR[b.role ?? 'derive']);
      if (view instanceof FigBlock) this.figs.set(b.fig!, view);
      else if (view instanceof TableBlock) this.tables.set(b.id, view);
      else this.lines.set(b.id, view);
      view.el.style.marginTop = `${f2(((i === 0 ? DEFAULT_LAYOUT.padTop : DEFAULT_LAYOUT.gap) / COLUMN_W) * 100)}%`;
      els.push(view.el);
    });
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
    for (const [id, view] of this.lines) {
      const p = progress(id);
      view.set(p);
      if (p > 0) on.set(id, view.el);
    }
    for (const [name, view] of this.figs) if (view.set(figOps.get(name) ?? [])) on.set(view.block.id, view.el);
    for (const [id, view] of this.tables) {
      const ops = (figOps.get(view.block.fig!) ?? []).filter((e): e is readonly [GridOp, number] => e[0].k === 'fig.grid' && tableItemId(e[0].fig, e[0].table) === id);
      if (view.set(ops)) on.set(id, view.el);
    }
    this.renderLive(live);
    // the lowest block that is on the board is the one being worked on: a line being written, or a
    // figure / table that has just been placed below everything written so far
    let active = '';
    for (const id of this.order) if (on.has(id)) active = id;
    if (active !== this.active) {
      this.active = active;
      this.follow(active ? on.get(active)! : null);
    }
  }

  private renderLive(live: (readonly [Op, number])[]): void {
    const shown = live.filter(([op, p]) => p > 0 && (op.k === 'text' || op.k === 'math'));
    const key = shown.map(([op]) => op.id).join('|');
    if (key !== this.live.key) {
      const items: BoardItem[] = shown.map(([op]) => (op.k === 'text' ? { id: op.id, kind: 'text', role: 'remark', runs: op.runs } : { id: op.id, kind: 'math', tex: (op as Extract<Op, { k: 'math' }>).tex }));
      const blocks = layoutColumn(items, this.opts.measurer, { padTop: 6, gap: 4 }).blocks.map((b) => new LineBlock(b, LIVE_COLOR));
      this.live = { key, blocks };
      this.liveBox.replaceChildren(...blocks.map((b) => b.el));
      this.liveBox.style.display = blocks.length ? 'block' : 'none';
    }
    this.live.blocks.forEach((b, i) => b.set(shown[i]![1]));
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
