// Generated illustrations, `pic gen := 图注` (v0.8, WP8-G; OPS §13.3, TEACH §11, RENDER §19; docs/handoff/V08-0.md §6,
// docs/handoff/V08-G.md). Optional and OFF by default: a lesson only has these cards when the teacher switched them on.
//
// A picture card is its own board block, not a figure (`PicRenderer` in registry.ts):
//
//   geometry      the image area is at most 480 × 360 at the `gen.w : gen.h` aspect, centred, 12 px from the top;
//                 under it 6 px, a 20 px caption line, 4 px: height = image height + 42. The height never depends on
//                 the state, so the board does not move when the image arrives or fails (placeholder never reflows).
//   reveal        p ∈ (0, 0.55]: a hand-drawn frame around the image area (rough 0.8, two passes, the pen tip on its
//                 front); p ∈ (0.55, 1]: the inside, the corner tag and the caption fade in.
//   inside        ready + url → the image (`<image>`, fitted, never cropped); ready without url (the browser is
//                 still loading it) → 「插图载入中」; pending → pale placeholder 「插图生成中」; failed → the failure
//                 card 「插图没有生成出来」 + 「不影响讲解」: the narration never depends on the picture.
//   corner tag    「示意插图」, top right inside the image area, on every state: the picture is an illustration, not
//                 data (exact geometry and graphs are plane2d / plot2d).
//
// `PicLoader` is the page's loader (RENDER §19.2–19.6): fetch with an 8 s timeout, the type decided by the bytes
// (PNG / JPEG / WebP; SVG and anything else refused, also when the header says image/*), one immediate retry on
// timeout / network, one more after 2 s, then failed. The board asks it for an object URL (`picBox`) and redraws on
// `onChange`. Pure renderer: same op, progress and box → same markup.
import { estimateMeasurer } from '../layout';
import { LIGHT_THEME } from '../theme';
import { esc, f2, resolveUrl } from '../util';
import { INK, boardText } from './draw';
import type { PicBox, PicGenOp, PicRenderer } from './registry';
import { ROUGH, sketchRect, sketchSvg } from './sketch';

export const PIC_MAX_W = 480;
export const PIC_MAX_H = 360;
/** caption line under the image: 6 px gap + 20 px line + 4 px */
export const PIC_CAPTION = { gap: 6, line: 20, bottom: 4, size: 15 } as const;
export const PIC_TAG = '示意插图';
/** progress at which the frame is drawn and the inside starts to show */
export const PIC_FRAME_END = 0.55;
export const PIC_TEXT = {
  pending: '插图生成中…',
  loading: '插图载入中…',
  failed: '插图没有生成出来',
  failedSub: '不影响讲解，接着听就好',
} as const;

const DIM = LIGHT_THEME.dim;
const PALE = '#e9ecef';
const WARM = '#fff4e6';

/** the image area of the card, in a column `w` wide */
export function picGenArea(op: PicGenOp, w: number): { x: number; y: number; w: number; h: number } {
  const g = op.gen;
  const k = Math.min(Math.min(PIC_MAX_W, w - 40) / Math.max(1, g.w), PIC_MAX_H / Math.max(1, g.h));
  const iw = Math.round(g.w * k), ih = Math.round(g.h * k);
  return { x: Math.round((w - iw) / 2), y: 12, w: iw, h: ih };
}

const seedOf = (op: PicGenOp): string => `pic:${op.gen.n}:${op.gen.caption}`;

function tag(a: { x: number; y: number; w: number }): string {
  const size = 12;
  const tw = estimateMeasurer.text(PIC_TAG, size) + 12;
  const x = a.x + a.w - 8 - tw, y = a.y + 8;
  return `<g data-pic-tag="1"><rect x="${f2(x)}" y="${f2(y)}" width="${f2(tw)}" height="20" rx="10" fill="${LIGHT_THEME.paper}" fill-opacity="0.88" stroke="${DIM}" stroke-width="0.8"/>` +
    boardText(PIC_TAG, x + tw / 2, y + 14.5, size, DIM, ' text-anchor="middle"') + '</g>';
}

function caption(op: PicGenOp, a: { x: number; y: number; w: number; h: number }): string {
  const text = op.gen.caption.trim();
  const natural = estimateMeasurer.text(text, PIC_CAPTION.size);
  const size = natural > a.w ? Math.max(10, (PIC_CAPTION.size * a.w) / natural) : PIC_CAPTION.size;
  return boardText(text, a.x, a.y + a.h + PIC_CAPTION.gap + PIC_CAPTION.line / 2 + size * 0.35, size, DIM, ' data-pic-caption="1"');
}

/** a small picture glyph (frame, hill, sun) with a slash: "the picture is not there" */
function brokenGlyph(cx: number, cy: number, seed: string): string {
  const w = 44, h = 32, x = cx - w / 2, y = cy - h / 2;
  const frame = sketchRect(x, y, w, h, `${seed}:g`, { width: 1.4, roughness: ROUGH.arc, single: true });
  return sketchSvg(frame, 1, DIM) +
    `<path d="M${f2(x + 4)} ${f2(y + h - 5)}L${f2(x + 16)} ${f2(y + 14)}L${f2(x + 25)} ${f2(y + 23)}L${f2(x + 31)} ${f2(y + 18)}L${f2(x + w - 4)} ${f2(y + h - 5)}" fill="none" stroke="${DIM}" stroke-width="1.4" stroke-linejoin="round"/>` +
    `<circle cx="${f2(x + w - 11)}" cy="${f2(y + 9)}" r="3.2" fill="none" stroke="${DIM}" stroke-width="1.3"/>` +
    `<path d="M${f2(x - 4)} ${f2(y + h + 4)}L${f2(x + w + 4)} ${f2(y - 4)}" stroke="#c92a2a" stroke-width="1.8" stroke-linecap="round"/>`;
}

function inside(op: PicGenOp, a: { x: number; y: number; w: number; h: number }, url: string | null): string {
  const cx = a.x + a.w / 2, cy = a.y + a.h / 2;
  const rect = (fill: string, opacity: number): string =>
    `<rect x="${f2(a.x)}" y="${f2(a.y)}" width="${f2(a.w)}" height="${f2(a.h)}" rx="8" fill="${fill}" fill-opacity="${f2(opacity)}"/>`;
  const st = op.gen.state;
  if (st === 'ready' && url)
    return `<image href="${esc(url)}" x="${f2(a.x)}" y="${f2(a.y)}" width="${f2(a.w)}" height="${f2(a.h)}" preserveAspectRatio="xMidYMid meet" data-pic-state="ready"/>`;
  if (st === 'failed')
    return `<g data-pic-state="failed">${rect(WARM, 0.9)}${brokenGlyph(cx, cy - 22, seedOf(op))}` +
      boardText(PIC_TEXT.failed, cx, cy + 22, 16, DIM, ' text-anchor="middle"') +
      boardText(PIC_TEXT.failedSub, cx, cy + 44, 13, DIM, ' text-anchor="middle" fill-opacity="0.8"') + '</g>';
  const text = st === 'ready' ? PIC_TEXT.loading : PIC_TEXT.pending;
  return `<g data-pic-state="${st === 'ready' ? 'loading' : 'pending'}">${rect(PALE, 0.5)}` +
    boardText(text, cx, cy + 5, 15, DIM, ' text-anchor="middle"') + '</g>';
}

export const picGenRenderer: PicRenderer = {
  height: (op, w) => picGenArea(op, w).h + PIC_CAPTION.gap + PIC_CAPTION.line + PIC_CAPTION.bottom + 12,
  svg(op: PicGenOp, p: number, box: PicBox): string {
    if (p <= 0) return '';
    const a = picGenArea(op, box.w);
    const frame = sketchRect(a.x - 2, a.y - 2, a.w + 4, a.h + 4, seedOf(op), { width: 1.6, roughness: ROUGH.arc });
    const pf = Math.min(1, p / PIC_FRAME_END);
    const pin = p <= PIC_FRAME_END ? 0 : Math.min(1, (p - PIC_FRAME_END) / (1 - PIC_FRAME_END));
    let out = `<g data-pic-gen="${op.gen.n}">`;
    if (pin > 0)
      out += `<g opacity="${f2(pin)}">${inside(op, a, box.url)}${tag(a)}${caption(op, a)}</g>`;
    out += sketchSvg(frame, pf, INK);
    return out + '</g>';
  },
};

// ------------------------------------------------------------------------------------------------- loader

export type PicLoadState = 'loading' | 'ready' | 'failed';
export type PicFailure = 'timeout' | 'network' | 'http' | 'mime';

export const PIC_LOAD = {
  /** one request */
  timeoutMs: 8000,
  /** the second, delayed retry after the immediate one failed */
  retryDelayMs: 2000,
  /** warn when a lesson asks for more distinct pictures than this */
  warnAfter: 6,
} as const;

/** PNG / JPEG / WebP by their first bytes; anything else (SVG, HTML, GIF…) is refused whatever the header says. */
export function sniffImage(head: Uint8Array): 'image/png' | 'image/jpeg' | 'image/webp' | null {
  const b = (i: number): number => head[i] ?? -1;
  if (b(0) === 0x89 && b(1) === 0x50 && b(2) === 0x4e && b(3) === 0x47 && b(4) === 0x0d && b(5) === 0x0a && b(6) === 0x1a && b(7) === 0x0a) return 'image/png';
  if (b(0) === 0xff && b(1) === 0xd8 && b(2) === 0xff) return 'image/jpeg';
  if (b(0) === 0x52 && b(1) === 0x49 && b(2) === 0x46 && b(3) === 0x46 && b(8) === 0x57 && b(9) === 0x45 && b(10) === 0x42 && b(11) === 0x50) return 'image/webp';
  return null;
}

/** the declared type must be an image and never SVG (`""` counts as image/png, RENDER §19.4) */
export function mimeOk(type: string): boolean {
  const m = (type.split(';')[0] ?? '').trim().toLowerCase() || 'image/png';
  return m.startsWith('image/') && m !== 'image/svg+xml';
}

class LoadError extends Error {
  constructor(readonly why: PicFailure) {
    super(why);
  }
}

interface Entry {
  state: PicLoadState;
  url: string | null;
  why?: PicFailure;
  ctl?: AbortController;
  timer?: ReturnType<typeof setTimeout>;
  gen: number;
}

export interface PicLoaderOpts {
  fetch?: (url: string, init: RequestInit) => Promise<Response>;
  createUrl?: (b: Blob) => string;
  revokeUrl?: (u: string) => void;
  /** a picture changed state (redraw the card) */
  onChange?: (src: string) => void;
  timeoutMs?: number;
  retryDelayMs?: number;
  warn?: (msg: string) => void;
}

export class PicLoader {
  private readonly entries = new Map<string, Entry>();
  private readonly o: Required<Omit<PicLoaderOpts, 'onChange'>> & Pick<PicLoaderOpts, 'onChange'>;
  private dead = false;
  private warned = false;

  constructor(opts: PicLoaderOpts = {}) {
    this.o = {
      fetch: opts.fetch ?? ((u, i) => fetch(u, i)),
      createUrl: opts.createUrl ?? ((b) => URL.createObjectURL(b)),
      revokeUrl: opts.revokeUrl ?? ((u) => URL.revokeObjectURL(u)),
      onChange: opts.onChange,
      timeoutMs: opts.timeoutMs ?? PIC_LOAD.timeoutMs,
      retryDelayMs: opts.retryDelayMs ?? PIC_LOAD.retryDelayMs,
      warn: opts.warn ?? ((m) => console.warn(m)),
    };
  }

  /** The object URL of a ready picture; otherwise starts (or keeps) loading it and returns null. */
  urlFor(src: string): string | null {
    const e = this.entries.get(src);
    if (e) return e.state === 'ready' ? e.url : null;
    this.start(src);
    return null;
  }

  state(src: string): PicLoadState | undefined {
    return this.entries.get(src)?.state;
  }

  failure(src: string): PicFailure | undefined {
    return this.entries.get(src)?.why;
  }

  /** Load again (a failed picture, the student asked); a picture still loading is left alone. */
  retry(src: string): void {
    const e = this.entries.get(src);
    if (e?.state === 'loading') return;
    this.evict(src);
    this.start(src);
  }

  destroy(): void {
    this.dead = true;
    for (const src of [...this.entries.keys()]) this.evict(src);
  }

  private evict(src: string): void {
    const e = this.entries.get(src);
    if (!e) return;
    e.ctl?.abort();
    if (e.timer) clearTimeout(e.timer);
    if (e.url) this.o.revokeUrl(e.url);
    this.entries.delete(src);
  }

  private start(src: string): void {
    if (this.dead) return;
    if (!this.warned && this.entries.size >= PIC_LOAD.warnAfter) {
      this.warned = true;
      this.o.warn(`more than ${PIC_LOAD.warnAfter} pictures in one lesson`);
    }
    const e: Entry = { state: 'loading', url: null, gen: 0 };
    this.entries.set(src, e);
    void this.run(src, e, 0);
  }

  private async run(src: string, e: Entry, attempt: number): Promise<void> {
    const gen = ++e.gen;
    try {
      const blob = await this.once(src, e);
      if (this.stale(src, e, gen)) return;
      e.state = 'ready';
      e.url = this.o.createUrl(blob);
      e.why = undefined;
      this.o.onChange?.(src);
    } catch (err) {
      if (this.stale(src, e, gen)) return;
      const why = err instanceof LoadError ? err.why : 'network';
      if (attempt === 0 && (why === 'timeout' || why === 'network')) return this.run(src, e, 1); // immediate retry
      if (attempt <= 1) {
        // one more, later (RENDER §19.6)
        e.timer = setTimeout(() => {
          e.timer = undefined;
          if (!this.stale(src, e, gen)) void this.run(src, e, 2);
        }, this.o.retryDelayMs);
        return;
      }
      e.state = 'failed';
      e.why = why;
      this.o.onChange?.(src);
    }
  }

  private stale(src: string, e: Entry, gen: number): boolean {
    return this.dead || this.entries.get(src) !== e || e.gen !== gen;
  }

  private async once(src: string, e: Entry): Promise<Blob> {
    const ctl = new AbortController();
    e.ctl = ctl;
    let timedOut = false;
    const t = setTimeout(() => {
      timedOut = true;
      ctl.abort();
    }, this.o.timeoutMs);
    try {
      let res: Response;
      try {
        res = await this.o.fetch(src, { signal: ctl.signal, cache: 'default', credentials: 'same-origin' });
      } catch {
        throw new LoadError(timedOut ? 'timeout' : 'network');
      }
      if (!res.ok) throw new LoadError('http');
      let blob: Blob;
      try {
        blob = await res.blob();
      } catch {
        throw new LoadError(timedOut ? 'timeout' : 'network');
      }
      if (!mimeOk(blob.type)) throw new LoadError('mime');
      const kind = sniffImage(new Uint8Array(await blob.slice(0, 16).arrayBuffer()));
      if (!kind) throw new LoadError('mime');
      return blob.type === kind ? blob : new Blob([blob], { type: kind });
    } finally {
      clearTimeout(t);
      if (e.ctl === ctl) e.ctl = undefined;
    }
  }
}

/**
 * What the board passes to `picGenRenderer.svg` for a generated picture: the box with the image URL once the loader
 * has it, and the op as the card should show it (a picture the page could not load shows the failure card). `base`:
 * the lesson base URL (`gen.img` is relative to it). Without a loader the resolved URL is used as is.
 */
export function picBox(op: PicGenOp, w: number, base: string, loader?: PicLoader): { op: PicGenOp; box: PicBox } {
  const h = picGenRenderer.height(op, w);
  const g = op.gen;
  if (g.state !== 'ready' || !g.img) return { op, box: { w, h, url: null } };
  const src = resolveUrl(g.img, base);
  if (!loader) return { op, box: { w, h, url: src } };
  const url = loader.urlFor(src);
  if (loader.state(src) === 'failed') return { op: { ...op, gen: { ...g, state: 'failed', img: null } }, box: { w, h, url: null } };
  return { op, box: { w, h, url } };
}

