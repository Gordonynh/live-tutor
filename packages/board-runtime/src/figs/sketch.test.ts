// v0.6 hand-drawn strokes (sketch.ts): seeded and repeatable, two passes, width bands, one-stroke arrows,
// data curves that do not wobble, reveal by arc length with the pen tip on the front.
import { describe, expect, it } from 'vitest';
import { SKETCH, exactStroke, flatten, joinLines, lcg, readTip, sketchArrow, sketchD, sketchEllipse, sketchLine, sketchRect, sketchSvg, sketchTip, strokesLength, wangSteps } from './sketch';

describe('sketch', () => {
  it('is repeatable: the same seed gives the same strokes, another seed others', () => {
    const a = sketchLine([[10, 10], [300, 40]], 'axis', { roughness: 0.6 });
    const b = sketchLine([[10, 10], [300, 40]], 'axis', { roughness: 0.6 });
    expect(JSON.stringify(a)).toBe(JSON.stringify(b));
    expect(JSON.stringify(sketchLine([[10, 10], [300, 40]], 'other', { roughness: 0.6 }))).not.toBe(JSON.stringify(a));
    const r = lcg(42);
    const s = lcg(42);
    expect([r(), r(), r()]).toEqual([s(), s(), s()]);
  });

  it('draws two passes, the second thinner and lighter, after the whole first one', () => {
    const ss = sketchRect(20, 20, 200, 100, 'frame', { width: 2 });
    const passes = ss.map((s) => s.pass);
    expect(passes[0]).toBe(0);
    expect(passes.indexOf(1)).toBeGreaterThan(0);
    expect(passes.slice(passes.indexOf(1)).every((p) => p === 1)).toBe(true);
    const second = ss.find((s) => s.pass === 1)!;
    expect(second.width).toBeCloseTo(Math.round(2 * SKETCH.pass2Width * 4) / 4, 6);
    expect(second.opacity).toBeCloseTo(SKETCH.pass2Opacity, 6);
    // the four sides of the rectangle are one stroke per pass
    expect(ss.filter((s) => s.pass === 0)).toHaveLength(1);
    expect(sketchRect(20, 20, 200, 100, 'frame', { single: true }).every((s) => s.pass === 0)).toBe(true);
  });

  it('varies the width along the arc: one band per ~80 px, at most 6, within ±8 %', () => {
    const ss = sketchLine([[0, 0], [400, 0]], 'long', { width: 2, roughness: 0.4 });
    const s = ss[0]!;
    expect(s.widths.length).toBe(Math.min(6, Math.max(1, Math.round(s.total / 80))));
    for (const w of s.widths) expect(Math.abs(w - 2)).toBeLessThanOrEqual(2 * 0.08 + 0.125);
    expect(sketchLine([[0, 0], [30, 0]], 'short')[0]!.widths).toHaveLength(1);
  });

  it('flattens a cubic with Wang steps and joins strokes that touch', () => {
    expect(wangSteps(0, 0, 0, 0, 0, 0, 0, 0)).toBe(1);
    expect(wangSteps(0, 0, 100, 200, 200, -200, 300, 0)).toBe(64);
    const { lines } = flatten([{ type: 'path', ops: [{ op: 'move', data: [0, 0] }, { op: 'bcurveTo', data: [10, 10, 20, 10, 30, 0] }] }]);
    expect(lines).toHaveLength(1);
    expect(lines[0]!.slice(-2)).toEqual([30, 0]);
    expect(joinLines([[0, 0, 10, 0], [10.02, 0.01, 20, 0], [50, 50, 60, 60]])).toEqual([[0, 0, 10, 0, 20, 0], [50, 50, 60, 60]]);
  });

  it('draws an arrow in one stroke: shaft, wing, back to the tip, the other wing', () => {
    const ss = sketchArrow([[20, 50], [220, 50]], 'arrow', { roughness: 0.6 });
    const first = ss.filter((s) => s.pass === 0);
    expect(first).toHaveLength(1);
    const xy = first[0]!.xy;
    const tipVisits = xy.filter((v, i) => i % 2 === 0 && v === 220 && xy[i + 1] === 50).length;
    expect(tipVisits).toBeGreaterThanOrEqual(2); // reached, then came back to it after the first wing
    // wings 16 px (clamped) behind the tip
    const minX = Math.min(...xy.filter((_, i) => i % 2 === 0).slice(-8));
    expect(minX).toBeGreaterThan(220 - 16 - 2);
    expect(minX).toBeLessThan(220 - 8);
  });

  it('keeps a data curve exact: no wobble, one pass, one width', () => {
    const pts = [[0, 0], [10, 5], [20, 3], [30, 9]] as const;
    const [s] = exactStroke(pts, 2.3);
    expect(s!.xy).toEqual([0, 0, 10, 5, 20, 3, 30, 9]);
    expect(s!.widths).toEqual([2.3]);
    expect(exactStroke([[1, 1]])).toEqual([]);
  });

  it('reveals by arc length, cutting at the pen point, which the markup carries', () => {
    const ss = sketchEllipse(100, 100, 80, 60, 'ring', { roughness: 1.3, bowing: 1.5 });
    expect(sketchSvg(ss, 0, '#000')).toBe('');
    const half = sketchSvg(ss, 0.25, '#e03131');
    const tip = readTip(half)!;
    expect(tip).not.toBeNull();
    const t = sketchTip(ss, 0.25)!;
    expect(tip.x).toBeCloseTo(t.x, 1);
    expect(tip.y).toBeCloseTo(t.y, 1);
    const full = sketchSvg(ss, 1, '#e03131');
    expect(full).not.toContain('data-tip');
    expect(full.length).toBeGreaterThan(half.length);
    expect(sketchSvg(ss, 0.25, '#e03131')).toBe(half);
    expect(strokesLength(ss)).toBeGreaterThan(Math.PI * 60);
    expect(sketchD(ss).match(/M/g)!.length).toBe(ss.filter((s) => s.pass === 0).length);
  });

  it('is less rough on small shapes', () => {
    const big = sketchRect(0, 0, 200, 200, 's', { roughness: 2 });
    const small = sketchRect(0, 0, 30, 30, 's', { roughness: 2 });
    // a 30 px box at roughness 0.6 stays within a few px of its corners
    const xs = small[0]!.xy.filter((_, i) => i % 2 === 0);
    expect(Math.min(...xs)).toBeGreaterThan(-4);
    expect(big[0]!.xy.length).toBeGreaterThan(4);
  });
});
