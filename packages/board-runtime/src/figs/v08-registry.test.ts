// v0.8 registry entries (WP8-0, docs/handoff/V08-0.md §6): `plane2d` is a figure kind with a renderer, generated
// pictures (`OpPic.gen`) have their own renderer slot. Both renderers are stubs that WP8-D / WP8-G replace; these tests
// pin the contract (registered, pure, height independent of the image), not the stub's look.
import { describe, expect, it } from 'vitest';
import type { OpPic, PlaneFig } from '@lt/contracts';
import { figRenderer, isPicGen, picRenderer } from './index';
import { plane2dRenderer } from './plane2d';
import type { FigOp, PicGenOp } from './registry';

const FIG: PlaneFig = {
  kind: 'plane2d',
  w: 450.9,
  h: 360,
  scale: 90.9,
  window: { x0: -0.48, x1: 4.48, y0: -0.48, y1: 3.48 },
  axes: false,
  xticks: [],
  yticks: [],
  pts: {
    A: { x: 43.6, y: 43.6, tex: 'A', side: 'sw', xtex: '0', ytex: '0' },
    B: { x: 407.2, y: 43.6, tex: 'B', side: 'se', xtex: '4', ytex: '0' },
    C: { x: 134.5, y: 316.3, tex: 'C', side: 'n', xtex: '1', ytex: '3' },
  },
  items: {
    ABC: { kind: 'poly', pts: ['A', 'B', 'C'], path: [], r: null, right: false, label: null, at: null, side: null },
  },
};
const show = (ents: string[], p = 1): [FigOp, number] => [{ id: 'b1.u1.1', at: 0, t: 0, dur: 1000, k: 'fig.show', fig: 'P', ents }, p];
const box = { w: 560, h: 408, dyaw: 0, dpitch: 0 };

const pic = (state: 'pending' | 'ready' | 'failed', img: string | null = null): OpPic => ({
  id: 'b1.u1.2', at: 0, t: 0, dur: 1200, k: 'pic', material: '', page: 0, quad: [0, 0, 1, 0, 1, 1, 0, 1], src: 'gen.1',
  gen: { caption: '一辆小车在光滑水平面上', n: 1, w: 1024, h: 768, state, img },
});

describe('plane2d registry entry', () => {
  it('is registered and pure; nothing shows before a fig.show', () => {
    const r = figRenderer('plane2d');
    expect(r).toBe(plane2dRenderer);
    expect(r!.height(FIG)).toBeGreaterThanOrEqual(FIG.h);
    expect(r!.svg(FIG, [], box)).not.toContain('<circle');
    const a = r!.svg(FIG, [show(['ABC', 'A', 'B', 'C'])], box);
    expect(a).toBe(r!.svg(FIG, [show(['ABC', 'A', 'B', 'C'])], box));
    expect(a.match(/<circle/g)).toHaveLength(3);
    expect(a).toContain('<path');
  });
});

describe('generated picture renderer', () => {
  it('is registered; a crop is not a generated picture', () => {
    expect(picRenderer()).toBeDefined();
    expect(isPicGen(pic('pending'))).toBe(true);
    const { gen: _gen, ...crop } = pic('pending');
    expect(isPicGen({ ...crop, material: 'D1', src: 'q1.fig1' })).toBe(false);
  });

  it('keeps the same height whether the image is there or not (no reflow), at the image aspect', () => {
    const r = picRenderer()!;
    const hs = (['pending', 'ready', 'failed'] as const).map((s) => r.height(pic(s, s === 'ready' ? 'pics/1.png' : null) as PicGenOp, 560));
    expect(new Set(hs).size).toBe(1);
    expect(hs[0]).toBe(360 + 42); // 1024 × 768 into at most 480 × 360
  });

  it('shows the image only when ready, a placeholder otherwise, and the caption and corner tag always', () => {
    const r = picRenderer()!;
    const at = (op: OpPic, url: string | null) => r.svg(op as PicGenOp, 1, { w: 560, h: 402, url });
    expect(at(pic('ready', 'pics/1.png'), '/l/x/pics/1.png')).toContain('<image href="/l/x/pics/1.png"');
    for (const s of ['pending', 'failed'] as const) {
      const svg = at(pic(s), null);
      expect(svg).not.toContain('<image');
      expect(svg).toContain('一辆小车在光滑水平面上');
      expect(svg).toContain('示意插图');
    }
    expect(r.svg(pic('pending') as PicGenOp, 0, { w: 560, h: 402, url: null })).toBe('');
  });
});
