// DOM side of the board: one <svg> per layout block, updated in place from op progress.
// Every setter is idempotent, so rendering the same time twice changes nothing.
import rough from 'roughjs';
import type { Fig, Lesson, Op, TextRole } from '@lt/contracts';
import { figState, figSvg, type FigOp } from './fig3d';
import { COLUMN_W, DEFAULT_LAYOUT, fragProgress, layoutColumn, type Block, type BoardItem, type Measurer } from './layout';
import { mathMarkup, typesetMath } from './typeset';
import { clamp, clamp01, esc, f2, hashSeed } from './util';

const SVG_NS = 'http://www.w3.org/2000/svg';
export const BOARD_FONT = '"LXGW WenKai Screen", "Kaiti SC", KaiTi, STKaiti, serif';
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

  constructor(readonly block: Block, readonly fig: Fig, onChange: () => void) {
    this.el = document.createElement('div');
    this.el.className = 'lt-block lt-fig';
    this.el.dataset.id = block.id;
    this.el.title = '拖动旋转，双击复位';
    this.el.style.cssText = `aspect-ratio:${COLUMN_W}/${block.h};display:none;position:sticky;top:0;z-index:2;background:var(--lt-board-bg,#fffefb);cursor:grab;touch-action:none;user-select:none`;
    this.svg = blockSvg(block.h);
    this.el.append(this.svg);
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

  set(ops: (readonly [FigOp, number])[]): void {
    // a figure enters the board with its first `fig.show`; flashes and marks alone do not place it
    const shown = ops.some(([op]) => op.k === 'fig.show');
    this.el.style.display = shown ? 'block' : 'none';
    if (!shown) return;
    const html = figSvg(this.fig, figState(this.fig, ops), { w: COLUMN_W, h: this.block.h, dyaw: this.dyaw, dpitch: this.dpitch });
    if (html !== this.last) {
      this.last = html;
      this.svg.innerHTML = html;
    }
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
    // a figure the lesson does not define is skipped rather than crashing the board
    const layout = layoutColumn(items.filter((it) => it.kind !== 'fig' || lesson.figs[it.fig]), this.opts.measurer);
    this.lines.clear();
    this.figs.clear();
    this.active = '';
    const els: HTMLElement[] = [];
    layout.blocks.forEach((b, i) => {
      const view = b.kind === 'fig' ? new FigBlock(b, lesson.figs[b.fig!]!, () => this.opts.onChange?.()) : new LineBlock(b, ROLE_COLOR[b.role ?? 'derive']);
      if (view instanceof FigBlock) this.figs.set(b.fig!, view);
      else this.lines.set(b.id, view);
      view.el.style.marginTop = `${f2(((i === 0 ? DEFAULT_LAYOUT.padTop : DEFAULT_LAYOUT.gap) / COLUMN_W) * 100)}%`;
      els.push(view.el);
    });
    this.col.replaceChildren(...els);
    this.root.scrollTop = 0;
  }

  /**
   * @param progress progress of a main-track op by id
   * @param figOps   per figure, the fig ops with progress > 0 in timeline order (main track, then live)
   * @param live     text / math ops of the live answer with their progress
   */
  render(progress: (opId: string) => number, figOps: Map<string, (readonly [FigOp, number])[]>, live: (readonly [Op, number])[]): void {
    let active = '';
    for (const [id, view] of this.lines) {
      const p = progress(id);
      view.set(p);
      if (p > 0) active = id;
    }
    for (const [name, view] of this.figs) view.set(figOps.get(name) ?? []);
    this.renderLive(live);
    if (active !== this.active) {
      this.active = active;
      this.follow(active ? this.lines.get(active)!.el : null);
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
    const bottom = el.offsetTop + el.offsetHeight + 24;
    if (bottom > root.scrollTop + root.clientHeight) root.scrollTop = bottom - root.clientHeight;
    else if (el.offsetTop < root.scrollTop) root.scrollTop = Math.max(0, el.offsetTop - 24);
  }
}
