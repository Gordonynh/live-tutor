import { describe, expect, it } from 'vitest';
import { CADENCE_SAMPLES, CADENCE_SEED_MS, FrameCadence } from './cadence';
import type { FrameCadencePort } from './player';

/** Feeds frames `dt` ms apart, starting at `from`; returns the last timestamp. */
function run(c: FrameCadence, from: number, dt: number, n: number): number {
  let ts = from;
  for (let i = 0; i < n; i++) c.sample((ts += dt));
  return ts;
}

describe('FrameCadence', () => {
  it('fits the player port (sample / period / restart)', () => {
    const port: FrameCadencePort = new FrameCadence();
    expect(port.period).toBe(CADENCE_SEED_MS);
  });

  it('starts at 16.7 ms; the first frame has no interval', () => {
    const c = new FrameCadence();
    expect(c.period).toBe(16.7);
    expect(c.sample(1000)).toBeNaN();
    expect(c.size).toBe(0);
    expect(c.period).toBe(16.7);
    expect(c.sample(1016)).toBe(16);
    expect(c.period).toBe(16);
  });

  it('is the median of the last 8 intervals (mean of the middle two when even)', () => {
    const c = new FrameCadence();
    let ts = 0;
    c.sample(ts);
    for (const dt of [16, 18]) c.sample((ts += dt));
    expect(c.period).toBe(17);
    for (const dt of [15, 40, 16]) c.sample((ts += dt)); // 15 16 16 18 40 → 16
    expect(c.period).toBe(16);
    for (const dt of [17, 17, 17, 17, 17, 17, 17]) c.sample((ts += dt)); // the oldest fall out of the ring
    expect(c.size).toBe(CADENCE_SAMPLES);
    expect(c.period).toBe(17);
  });

  it('ignores stalls, hidden-tab gaps, duplicates and time going backwards, but returns the raw interval', () => {
    const c = new FrameCadence();
    const ts = run(c, 0, 16.7, 1);
    expect(c.size).toBe(0);
    expect(c.sample(ts + 16.6)).toBeCloseTo(16.6);
    expect(c.sample(ts + 16.6 + 51)).toBeCloseTo(51); // > 3 × 16.7 = 50.1: not a frame
    expect(c.sample(ts + 16.6 + 51 + 1000)).toBeCloseTo(1000);
    const at = ts + 16.6 + 51 + 1000;
    expect(c.sample(at)).toBe(0); // same timestamp twice
    expect(c.sample(at - 5)).toBe(-5);
    expect(c.sample(NaN)).toBeNaN();
    expect(c.size).toBe(1);
    expect(c.period).toBeCloseTo(16.6);
    expect(c.sample(at - 5 + 50)).toBe(50); // 50 ≤ 50.1: a slow frame still counts
    expect(c.size).toBe(2);
  });

  it('tightens to a 120 Hz screen once the ring is full, and loosens for 30 Hz from the seed', () => {
    const fast = new FrameCadence();
    let ts = run(fast, 0, 8.333, 1 + CADENCE_SAMPLES);
    expect(fast.period).toBeCloseTo(8.333, 6);
    // the acceptance bound is now 3 × 8.333 = 25 ms: a 30 ms hitch no longer counts
    fast.sample((ts += 30));
    expect(fast.period).toBeCloseTo(8.333, 6);
    expect(fast.size).toBe(CADENCE_SAMPLES);

    const slow = new FrameCadence();
    run(slow, 0, 33.333, 1 + CADENCE_SAMPLES);
    expect(slow.period).toBeCloseTo(33.333, 6);
  });

  it('restart forgets the intervals and the last timestamp but keeps the learnt seed', () => {
    const c = new FrameCadence();
    const ts = run(c, 0, 8, 1 + CADENCE_SAMPLES);
    expect(c.period).toBe(8);
    c.restart();
    expect(c.size).toBe(0);
    expect(c.period).toBe(8); // the seed it learnt
    expect(c.sample(ts + 5000)).toBeNaN(); // idle gap after restart: no interval at all
    expect(c.sample(ts + 5016)).toBe(16); // ≤ 3 × 8 = 24: counts
    expect(c.period).toBe(16);

    const fresh = new FrameCadence();
    run(fresh, 0, 16, 3);
    fresh.restart();
    expect(fresh.period).toBe(16.7); // ring never filled: still the original seed
  });

  it('is deterministic: same timestamps, same periods', () => {
    const stamps = [0, 16.4, 33.5, 50.1, 66.6, 140, 156.9, 173.2, 190, 206.3, 222.9, 239.4];
    const a = new FrameCadence();
    const b = new FrameCadence();
    expect(stamps.map((t) => (a.sample(t), a.period))).toEqual(stamps.map((t) => (b.sample(t), b.period)));
  });

  it('rejects a bad seed', () => {
    expect(new FrameCadence(0).period).toBe(CADENCE_SEED_MS);
    expect(new FrameCadence(NaN).period).toBe(CADENCE_SEED_MS);
    expect(new FrameCadence(10).period).toBe(10);
  });
});
