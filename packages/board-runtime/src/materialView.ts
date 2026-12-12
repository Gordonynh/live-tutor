import type { Material, Op, Page } from '@lt/contracts';
import type { Quad } from '@lt/contracts';
import { fitPage, focusPage, lerpTransform, markPaths, markSvg, quadsBox, textPage, type MarkPath, type PageTransform } from './material';
import { f2, hashSeed } from './util';

export type MatOp = Extract<Op, { mat: string }>;

/** The uploaded page (PNG) with an SVG overlay in page-pixel coordinates. */
export class MaterialView {
  private readonly pageEl: HTMLDivElement;
  private readonly img: HTMLImageElement;
  private readonly svg: SVGSVGElement;
  private readonly textSvg: SVGSVGElement;
  private page: Page | null = null;
  /** a typed problem wraps its long lines: the service's quads (unwrapped layout) are mapped onto the wrapped page */
  private remap: ((q: Quad) => Quad[]) | null = null;
  private paths = new Map<string, MarkPath[]>();
  private lastOps: (readonly [MatOp, number])[] = [];
  private lastSvg = '';
  private lastTransform = '';
  private observer: ResizeObserver | null = null;

  constructor(readonly root: HTMLElement) {
    root.classList.add('lt-material');
    root.style.position ||= 'relative';
    root.style.overflow = 'hidden';
    this.pageEl = document.createElement('div');
    this.pageEl.className = 'lt-matpage';
    this.pageEl.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;will-change:transform';
    this.img = document.createElement('img');
    this.img.alt = '题目原图';
    this.img.draggable = false;
    this.img.style.cssText = 'display:block;width:100%;height:100%';
    const layer = (blend: string): SVGSVGElement => {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.style.cssText = `position:absolute;inset:0;width:100%;height:100%;${blend}`;
      return svg;
    };
    this.textSvg = layer('font-family:"Songti SC",SimSun,serif');
    this.svg = layer('mix-blend-mode:multiply');
    this.pageEl.append(this.img, this.textSvg, this.svg);
    root.replaceChildren(this.pageEl);
    if (typeof ResizeObserver !== 'undefined') {
      this.observer = new ResizeObserver(() => this.render(this.lastOps));
      this.observer.observe(root);
    }
  }

  /** A `mat.view` quad as it falls on the page shown: a typed problem's wrapped rows boxed, else the quad itself. */
  viewQuad(q: Quad): Quad {
    return this.remap ? (quadsBox(this.remap(q)) ?? q) : q;
  }

  /** Size of the page being shown (image pixels, or the virtual page of a typed problem). */
  get pageSize(): { w: number; h: number } | null {
    return this.page && { w: this.page.w, h: this.page.h };
  }

  /**
   * Shows page 0 of `mat`, or the typed text laid out as a virtual page when it has no pages.
   * Resolves once the image has loaded (or failed to).
   */
  setMaterial(mat: Material | null, urlOf: (page: Page) => string): Promise<void> {
    const typed = mat && !mat.pages.length && mat.text ? textPage(mat.text) : null;
    this.page = mat?.pages[0] ?? (typed ? { n: 0, w: typed.w, h: typed.h, img: '' } : null);
    this.remap = typed ? typed.remap : null;
    this.paths.clear();
    this.lastSvg = this.lastTransform = '';
    this.svg.innerHTML = '';
    this.textSvg.innerHTML = typed?.svg ?? '';
    this.pageEl.style.display = this.page ? 'block' : 'none';
    this.img.style.display = typed ? 'none' : 'block';
    // v0.8: a typed problem is drawn in the light theme's ink; the page marks itself so a dark theme keeps it on paper
    this.pageEl.classList.toggle('lt-typed', !!typed);
    if (!this.page) return Promise.resolve();
    const { w, h } = this.page;
    this.pageEl.style.width = `${w}px`;
    this.pageEl.style.height = `${h}px`;
    this.svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    this.textSvg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    if (typed) return Promise.resolve();
    return new Promise((done) => {
      this.img.onload = this.img.onerror = () => done();
      this.img.src = urlOf(this.page!);
    });
  }

  /** `ops`: the material ops of this page in timeline order, with their progress. */
  render(ops: (readonly [MatOp, number])[]): void {
    this.lastOps = ops;
    const page = this.page;
    if (!page) return;
    const [cw, ch] = [this.root.clientWidth, this.root.clientHeight];
    let t: PageTransform = fitPage(page.w, page.h, cw, ch);
    let svg = '';
    for (const [op, p] of ops) {
      if (p <= 0 || op.page !== page.n) continue;
      if (op.k === 'mat.view') {
        t = lerpTransform(t, focusPage(this.viewQuad(op.quad), page.w, page.h, cw, ch), p);
      } else {
        let paths = this.paths.get(op.id);
        if (!paths) {
          const remap = this.remap;
          // a frame stays one frame round what it encloses; underlines and rings follow each wrapped row
          const quads = !remap ? op.quads : op.style === 'frame' ? [quadsBox(op.quads.flatMap(remap))].filter((q): q is Quad => !!q) : op.quads.flatMap(remap);
          paths = quads.flatMap((q, i) => markPaths(op.style, q, page.w, page.h, hashSeed(`${op.id}/${i}`)));
          this.paths.set(op.id, paths);
        }
        svg += markSvg(paths, p);
      }
    }
    if (svg !== this.lastSvg) {
      this.lastSvg = svg;
      this.svg.innerHTML = svg;
    }
    const css = `translate(${f2(t.x)}px,${f2(t.y)}px) scale(${Math.round(t.s * 1e4) / 1e4})`;
    if (css !== this.lastTransform) {
      this.lastTransform = css;
      this.pageEl.style.transform = css;
    }
  }

  destroy(): void {
    this.observer?.disconnect();
  }
}
