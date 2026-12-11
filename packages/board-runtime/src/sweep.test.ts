// v0.6 fake-pen mask (sweep.ts): the path only goes right, the same units give the same path, progress → arc is monotone.
import { describe, expect, it } from 'vitest';
import { SWEEP, cjkJitter, letterPeak, sweepArc, sweepD, sweepFront, sweepPlan, sweepPoint, sweepRow, sweepState, textUnits, type SweepRow, type SweepUnit } from './sweep';

/** A row of text at 22 px: units laid at 0.52 em for Latin letters, 1 em for CJK, 0.3 em for a space. */
function row(text: string, x = 26, size = 22): SweepRow {
  const units: SweepUnit[] = [];
  let at = x;
  let last = 0;
  for (const u of textUnits(text)) {
    for (const c of text.slice(last, u.i)) at += /\s/.test(c) ? size * 0.3 : 0;
    const w = [...u.s].reduce((a, c) => a + (/[一-鿿]/.test(c) ? size : size * 0.52), 0);
    units.push({ kind: /^[A-Za-z0-9]/.test(u.s) ? 'word' : 'char', s: u.s, x0: at, x1: at + w });
    at += w;
    last = u.i + u.s.length;
  }
  return { base: 30, size, top: 30 - size * 0.88, h: size * 1.12, units };
}

const xs = (xy: number[]): number[] => xy.filter((_, i) => i % 2 === 0);

describe('sweep', () => {
  it('splits text into reveal units: Latin words, numbers and contractions whole, CJK one by one, no spaces', () => {
    expect(textUnits('设 x = 3.14, don\'t 停').map((u) => u.s)).toEqual(['设', 'x', '=', '3.14', ',', "don't", '停']);
    expect(textUnits('ab  cd').map((u) => u.i)).toEqual([0, 4]);
  });

  it('runs monotonically to the right, over every unit, in one polyline', () => {
    for (const text of ['已知等差数列的首项为 2', 'Hey, quick brown fox', '函数 f(x) 在 x=1 处取得极值']) {
      const s = sweepRow(row(text));
      const x = xs(s.xy);
      for (let i = 1; i < x.length; i++) expect(x[i]!).toBeGreaterThanOrEqual(x[i - 1]!);
      expect(s.spans).toHaveLength(textUnits(text).length);
      expect(s.spans[0]![0]).toBe(0);
      expect(s.spans[s.spans.length - 1]![1]).toBeCloseTo(s.total, 6);
      for (let k = 1; k < s.spans.length; k++) expect(s.spans[k]![0]).toBe(s.spans[k - 1]![1]);
      expect(sweepD(s).match(/M/g)).toHaveLength(1);
      expect(s.girth).toBeCloseTo(SWEEP.girth * s.h, 6);
    }
  });

  it('is deterministic: the same units give the same path, byte for byte', () => {
    const a = sweepRow(row('三角形 ABC 中，角 A 为直角'));
    const b = sweepRow(row('三角形 ABC 中，角 A 为直角'));
    expect(sweepD(a)).toBe(sweepD(b));
    expect(a.spans).toEqual(b.spans);
    // a different character gets a different N (the jitter hash)
    expect(sweepD(sweepRow(row('甲')))).not.toBe(sweepD(sweepRow(row('乙'))));
    expect(cjkJitter(0x7532)).toBe(cjkJitter(0x7532));
    expect(cjkJitter(0x7532)).toBeGreaterThanOrEqual(0);
    expect(cjkJitter(0x7532)).toBeLessThan(1);
  });

  it('gives each Latin letter a peak by its class and a valley', () => {
    expect(letterPeak('H')).toBe(SWEEP.peakTall);
    expect(letterPeak('7')).toBe(SWEEP.peakTall);
    expect(letterPeak('y')).toBe(SWEEP.peakDeep);
    expect(letterPeak('e')).toBe(SWEEP.peakMid);
    const r = row('Hey');
    const s = sweepRow(r);
    const ys = s.xy.filter((_, i) => i % 2 === 1);
    // the H peak is the highest point, the y dips below the baseline
    expect(Math.min(...ys)).toBeCloseTo(r.base - r.size * SWEEP.peakTall, 6);
    expect(Math.max(...ys)).toBeCloseTo(r.base - r.size * SWEEP.peakDeep, 6);
  });

  it('maps progress to arc monotonically, by unit time', () => {
    const s = sweepRow(row('解：由 a_1=2 得'));
    let prev = -1;
    for (let k = 0; k <= 200; k++) {
      const a = sweepArc(s, k / 200);
      expect(a).toBeGreaterThanOrEqual(prev);
      prev = a;
    }
    expect(sweepArc(s, 0)).toBe(0);
    expect(sweepArc(s, 1)).toBe(s.total);
    // the front never goes back either
    let fx = -Infinity;
    for (let k = 0; k <= 50; k++) {
      const x = sweepFront(s, sweepArc(s, k / 50));
      expect(x).toBeGreaterThanOrEqual(fx);
      fx = x;
    }
    expect(sweepPoint(s, s.total).x).toBeCloseTo(s.right, 6);
  });

  it('plans a block over its rows and reports the units done', () => {
    const plan = sweepPlan([sweepRow(row('第一行')), sweepRow(row('第二行文字'))]);
    expect(plan.units).toBe(8);
    expect(plan.at[0]).toBe(0);
    expect(plan.at[2]).toBe(1);
    expect(sweepState(plan, 0).done).toBe(0);
    expect(sweepState(plan, 0.5).row).toBe(1); // 3 of 8 units are on the first row
    expect(sweepState(plan, 0.5).done).toBeCloseTo(4, 6);
    expect(sweepState(plan, 1)).toMatchObject({ row: 2, done: 8 });
    let prev = -1;
    for (let k = 0; k <= 100; k++) {
      const st = sweepState(plan, k / 100);
      expect(st.done).toBeGreaterThanOrEqual(prev);
      prev = st.done;
    }
  });

  it('sweeps a formula glyph run with five points inside the row box', () => {
    const r: SweepRow = { base: 30, size: 22, top: 10, h: 26, units: [{ kind: 'glyph', s: '', x0: 40, x1: 60 }] };
    const s = sweepRow(r);
    const ys = s.xy.filter((_, i) => i % 2 === 1);
    expect(Math.min(...ys)).toBeGreaterThanOrEqual(r.top);
    expect(Math.max(...ys)).toBeLessThanOrEqual(r.top + r.h);
    expect(s.ms).toEqual([SWEEP.glyphMs]);
  });
});
