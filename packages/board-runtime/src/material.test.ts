import { describe, expect, it } from 'vitest';
import type { MatStyle, Quad } from '@lt/contracts';
import { fitPage, focusPage, lerpTransform, markPaths, markSvg, textPage } from './material';

const quad: Quad = [0.58562, 0.13889, 0.79688, 0.13556, 0.79688, 0.19667, 0.58562, 0.2];
const nums = (d: string) => d.match(/-?\d+(\.\d+)?/g)!.map(Number);

describe('material marks', () => {
  it('are deterministic for a seed and differ between seeds', () => {
    const a = markPaths('rule', quad, 1600, 900, 7);
    expect(markPaths('rule', quad, 1600, 900, 7)).toEqual(a);
    expect(markPaths('rule', quad, 1600, 900, 8)).not.toEqual(a);
  });

  it('stay near their quad, in page pixels', () => {
    for (const style of ['rule', 'ring', 'frame', 'shade', 'bar'] as MatStyle[]) {
      const paths = markPaths(style, quad, 1600, 900, 3);
      expect(paths.length, style).toBeGreaterThan(0);
      for (const p of paths) {
        const v = nums(p.d);
        for (let i = 0; i < v.length; i += 2) {
          expect(v[i], style).toBeGreaterThan(0.58562 * 1600 - 70);
          expect(v[i], style).toBeLessThan(0.79688 * 1600 + 70);
          expect(v[i + 1], style).toBeGreaterThan(0.13556 * 900 - 40);
          expect(v[i + 1], style).toBeLessThan(0.2 * 900 + 40);
        }
      }
    }
    const rule = nums(markPaths('rule', quad, 1600, 900, 3)[0]!.d);
    expect(rule[1]).toBeGreaterThan(0.19 * 900); // under the text
    expect(markPaths('shade', quad, 1600, 900, 3)[0]!.width).toBeGreaterThan(30); // a highlighter
  });

  it('frames a whole figure block closely: the padding does not grow with the height of the block', () => {
    // the printed pedigree chart of d5.png (q1.fig1): 410 page px high
    const block: Quad = [0.20227, 0.42625, 0.60898, 0.42625, 0.60898, 0.88264, 0.20227, 0.88264];
    const v = markPaths('frame', block, 1600, 900, 3).flatMap((p) => nums(p.d));
    const [xs, ys] = [v.filter((_, i) => i % 2 === 0), v.filter((_, i) => i % 2 === 1)];
    expect(Math.min(...ys)).toBeGreaterThan(0.42625 * 900 - 20); // clear of the line of text above it
    expect(Math.max(...ys)).toBeLessThan(0.88264 * 900 + 20);
    expect(Math.min(...xs)).toBeGreaterThan(0.20227 * 1600 - 20);
    expect(Math.max(...xs)).toBeLessThan(0.60898 * 1600 + 20);
    expect(Math.min(...ys)).toBeLessThan(0.42625 * 900); // and still outside the block
  });

  it('reveals with stroke-dashoffset as a function of progress', () => {
    const paths = markPaths('ring', quad, 1600, 900, 3);
    expect(markSvg(paths, 0)).toBe('');
    expect(markSvg(paths, 1)).toContain('stroke-dashoffset="0"');
    expect(markSvg(paths, 0.3)).toMatch(/stroke-dashoffset="0\.\d+"/);
    expect(markSvg(paths, 0.3)).toBe(markSvg(paths, 0.3));
  });
});

describe('page transform', () => {
  it('fits the page and zooms to a region without blank edges', () => {
    const fit = fitPage(1600, 900, 640, 500);
    expect(fit).toEqual({ s: 0.4, x: 0, y: 0 });
    // a landscape page that already fills the width: no zoom, lines are never cut left and right
    expect(focusPage(quad, 1600, 900, 640, 500)).toEqual(fit);
    // a portrait page zooms in, capped at 1.8 × fit and at the page width
    const tall = fitPage(900, 1600, 640, 500);
    const f = focusPage(quad, 900, 1600, 640, 500);
    expect(f.s).toBeCloseTo(Math.min(tall.s * 1.8, 640 / 900));
    expect(900 * f.s).toBeLessThanOrEqual(640 + 1e-9);
    expect(f.y).toBeLessThanOrEqual(0);
    expect(f.y).toBeGreaterThanOrEqual(500 - 1600 * f.s);
    const whole = focusPage([0, 0, 1, 0, 1, 1, 0, 1], 1600, 900, 640, 500);
    expect(whole.s).toBeCloseTo(0.4);
    expect(lerpTransform(tall, f, 0)).toEqual(tall);
    expect(lerpTransform(tall, f, 1)).toEqual(f);
  });
});

describe('typed problem as a virtual page', () => {
  it('puts line i in the i-th band and spaces characters evenly, like the tutor service', () => {
    const page = textPage('PA ⊥ 底面\n\n(2)求二面角B-PC-D的大小。', 40, 60);
    expect([page.w, page.h]).toEqual([17 * 40, 2 * 60]); // longest line has 17 characters; blank lines are dropped
    expect(page.svg.match(/<text /g)).toHaveLength(5 + 17); // spaces inside a line are removed
    expect(page.svg).toContain('<text x="20" y="30">P</text>');
    expect(page.svg).toContain('<text x="660" y="90">。</text>');
    expect(textPage('').svg).toContain('空');
  });
});
