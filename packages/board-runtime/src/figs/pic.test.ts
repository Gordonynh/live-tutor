// WP8-G generated pictures (figs/pic.ts): the card (no reflow, corner tag, failure card, reveal) and the page loader
// (8 s timeout, retries, never SVG). Fake fetch and fake timers only: nothing leaves the process.
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OpPic } from '@lt/contracts';
import { PIC_FRAME_END, PIC_LOAD, PIC_TAG, PIC_TEXT, PicLoader, mimeOk, picBox, picGenArea, picGenRenderer, sniffImage } from './pic';
import type { PicGenOp } from './registry';
import { readTip } from './sketch';

const op = (state: 'pending' | 'ready' | 'failed', img: string | null = null, w = 1024, h = 768): PicGenOp =>
  ({
    id: 'b1.u1.1', at: 3, t: 0, dur: 1200, k: 'pic', material: '', page: 0, quad: [0, 0, 1, 0, 1, 1, 0, 1], src: 'gen.1',
    gen: { caption: '一辆小车在光滑水平面上', n: 1, w, h, state, img },
  }) as OpPic as PicGenOp;
const R = picGenRenderer;
const box = (url: string | null = null) => ({ w: 560, h: 402, url });

describe('picture card', () => {
  it('reserves the same room in every state, at the image aspect (no reflow)', () => {
    for (const [w, h, want] of [[1024, 768, 402], [1024, 1024, 402], [1792, 1024, 316]] as const) {
      const hs = (['pending', 'ready', 'failed'] as const).map((s) => R.height(op(s, s === 'ready' ? 'pics/gen.1.png' : null, w, h), 560));
      expect(new Set(hs).size).toBe(1);
      expect(hs[0]).toBe(want);
    }
    const a = picGenArea(op('pending'), 560);
    expect(a).toEqual({ x: 40, y: 12, w: 480, h: 360 });
    expect(picGenArea(op('pending'), 360).w).toBe(320); // a narrow column: 20 px either side
  });

  it('draws the hand-drawn frame first, with the pen tip on it, then the inside', () => {
    const early = R.svg(op('pending'), PIC_FRAME_END / 2, box());
    expect(readTip(early)).not.toBeNull();
    expect(early).not.toContain(PIC_TAG);
    const done = R.svg(op('pending'), 1, box());
    expect(readTip(done)).toBeNull();
    expect(done).toContain(PIC_TAG);
    expect(done).toContain(PIC_TEXT.pending);
    expect(R.svg(op('pending'), 0, box())).toBe('');
    expect(R.svg(op('pending'), 0.8, box())).toBe(R.svg(op('pending'), 0.8, box())); // pure
  });

  it('shows the image only when ready and loaded; a failure card when it failed', () => {
    const ready = R.svg(op('ready', 'pics/gen.1.png'), 1, box('blob:x/1'));
    expect(ready).toContain('<image href="blob:x/1"');
    expect(ready).toContain('preserveAspectRatio="xMidYMid meet"');
    expect(ready).toContain(PIC_TAG);
    const loading = R.svg(op('ready', 'pics/gen.1.png'), 1, box(null));
    expect(loading).not.toContain('<image');
    expect(loading).toContain(PIC_TEXT.loading);
    const failed = R.svg(op('failed'), 1, box('blob:ignored'));
    expect(failed).not.toContain('<image');
    expect(failed).toContain(PIC_TEXT.failed);
    expect(failed).toContain(PIC_TEXT.failedSub);
    expect(failed).toContain('data-pic-state="failed"');
    for (const svg of [ready, loading, failed]) expect(svg).toContain('一辆小车在光滑水平面上');
  });

  it('puts the corner tag in the top right of the image area', () => {
    const svg = R.svg(op('pending'), 1, box());
    const m = /data-pic-tag="1"><rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)"/.exec(svg)!;
    const [x, y, w] = [Number(m[1]), Number(m[2]), Number(m[3])];
    expect(x + w).toBeCloseTo(40 + 480 - 8, 0);
    expect(y).toBe(20);
  });

  it('shrinks a long caption into the image width and escapes it', () => {
    const long = { ...op('pending'), gen: { ...op('pending').gen, caption: '<' + '一'.repeat(38) + '>' } } as PicGenOp;
    const svg = R.svg(long, 1, box());
    expect(svg).toContain('&lt;一一');
    const size = Number(/font-size="([\d.]+)"[^>]*data-pic-caption/.exec(svg)![1]);
    expect(size).toBeLessThan(15);
    expect(size).toBeGreaterThanOrEqual(10);
  });
});

// ------------------------------------------------------------------ loader

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52, 0, 0, 0, 1]);
const SVG = new TextEncoder().encode('<svg xmlns="http://www.w3.org/2000/svg"></svg>');
const respond = (bytes: Uint8Array, type: string, status = 200): Response =>
  new Response(status === 200 ? new Blob([bytes as BlobPart], { type }) : null, { status });

function loader(fetchImpl: (url: string, init: RequestInit) => Promise<Response>, onChange = vi.fn()) {
  let n = 0;
  const revoked: string[] = [];
  const l = new PicLoader({ fetch: fetchImpl, createUrl: () => `blob:test/${++n}`, revokeUrl: (u) => revoked.push(u), onChange, warn: () => {} });
  return { l, onChange, revoked };
}
// Blob reads settle outside the microtask queue: let the event loop turn (setImmediate is never faked here)
const flush = async (): Promise<void> => {
  for (let i = 0; i < 20; i++) await new Promise<void>((r) => setImmediate(r));
};
const fakeTimers = (): void => void vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });

afterEach(() => vi.useRealTimers());

describe('PicLoader', () => {
  it('checks the bytes and the declared type', () => {
    expect(sniffImage(PNG)).toBe('image/png');
    expect(sniffImage(new Uint8Array([0xff, 0xd8, 0xff, 0xe0]))).toBe('image/jpeg');
    expect(sniffImage(new TextEncoder().encode('RIFF\0\0\0\0WEBPVP8 '))).toBe('image/webp');
    expect(sniffImage(SVG)).toBeNull();
    expect(mimeOk('')).toBe(true);
    expect(mimeOk('image/PNG; charset=x')).toBe(true);
    expect(mimeOk('image/svg+xml')).toBe(false);
    expect(mimeOk('text/html')).toBe(false);
  });

  it('loads once, gives an object URL and tells the board', async () => {
    const f = vi.fn(async () => respond(PNG, 'image/png'));
    const { l, onChange } = loader(f);
    expect(l.urlFor('/api/lessons/x/pics/gen.1.png')).toBeNull();
    expect(l.state('/api/lessons/x/pics/gen.1.png')).toBe('loading');
    await flush();
    expect(l.urlFor('/api/lessons/x/pics/gen.1.png')).toBe('blob:test/1');
    expect(onChange).toHaveBeenCalledTimes(1);
    l.urlFor('/api/lessons/x/pics/gen.1.png');
    expect(f).toHaveBeenCalledTimes(1);
  });

  it('refuses SVG even when the header says PNG; retries once after 2 s, then fails', async () => {
    fakeTimers();
    const f = vi.fn(async () => respond(SVG, 'image/png'));
    const { l, onChange } = loader(f);
    l.urlFor('/p.png');
    await flush();
    expect(f).toHaveBeenCalledTimes(1); // a type error is not retried at once
    expect(l.state('/p.png')).toBe('loading');
    await vi.advanceTimersByTimeAsync(PIC_LOAD.retryDelayMs);
    await flush();
    expect(f).toHaveBeenCalledTimes(2);
    expect(l.state('/p.png')).toBe('failed');
    expect(l.failure('/p.png')).toBe('mime');
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it('times out after 8 s, retries at once, again after 2 s, then fails', async () => {
    fakeTimers();
    const f = vi.fn((_u: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal!.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    }));
    const { l } = loader(f);
    l.urlFor('/slow.png');
    await vi.advanceTimersByTimeAsync(PIC_LOAD.timeoutMs);
    expect(f).toHaveBeenCalledTimes(2); // the immediate retry
    await vi.advanceTimersByTimeAsync(PIC_LOAD.timeoutMs);
    expect(l.state('/slow.png')).toBe('loading');
    await vi.advanceTimersByTimeAsync(PIC_LOAD.retryDelayMs + PIC_LOAD.timeoutMs);
    expect(f).toHaveBeenCalledTimes(3);
    expect(l.state('/slow.png')).toBe('failed');
    expect(l.failure('/slow.png')).toBe('timeout');
  });

  it('a network error that heals on the immediate retry is ready; retry() and destroy() clean up', async () => {
    let n = 0;
    const f = vi.fn(async () => {
      if (n++ === 0) throw new TypeError('failed to fetch');
      return respond(PNG, '');
    });
    const { l, revoked } = loader(f);
    l.urlFor('/a.png');
    await flush();
    expect(l.urlFor('/a.png')).toBe('blob:test/1');
    l.retry('/a.png');
    expect(revoked).toEqual(['blob:test/1']);
    await flush();
    expect(l.urlFor('/a.png')).toBe('blob:test/2');
    l.destroy();
    expect(revoked).toEqual(['blob:test/1', 'blob:test/2']);
    expect(l.urlFor('/a.png')).toBeNull();
  });

  it('an HTTP error is retried once later, then the card turns into the failure card', async () => {
    fakeTimers();
    const { l } = loader(async () => respond(PNG, 'image/png', 404));
    const ready = op('ready', 'pics/gen.1.png');
    expect(picBox(ready, 560, '/api/lessons/x/', l).box.url).toBeNull();
    await flush();
    await vi.advanceTimersByTimeAsync(PIC_LOAD.retryDelayMs + 10);
    await flush();
    expect(l.failure('/api/lessons/x/pics/gen.1.png')).toBe('http');
    const shown = picBox(ready, 560, '/api/lessons/x/', l);
    expect(shown.op.gen.state).toBe('failed');
    expect(shown.box).toEqual({ w: 560, h: 402, url: null });
  });
});

describe('picBox', () => {
  it('resolves the image against the lesson base; nothing for pending / failed', () => {
    expect(picBox(op('ready', 'pics/gen.1.png'), 560, '/api/lessons/x/').box.url).toBe('/api/lessons/x/pics/gen.1.png');
    expect(picBox(op('pending'), 560, '/api/lessons/x/').box.url).toBeNull();
    expect(picBox(op('failed'), 560, '/api/lessons/x/').box).toEqual({ w: 560, h: 402, url: null });
  });
});
