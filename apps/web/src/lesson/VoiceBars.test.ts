// voiceBars (24-band Goertzel, 16 kHz, 512-point Hann, 0–4 kHz), levelMeter and the bar geometry.
import { describe, expect, it } from 'vitest';
import { BANDS, BAR_MIN, FRAME, LevelMeter, TOP_BIN, bandBins, bandOf, barCount, easeBars, hannWindow, levelMeter, rmsOf, voiceBars } from './VoiceBars';

const RATE = 16000;
const tone = (hz: number, amp: number, n = FRAME): Int16Array => {
  const out = new Int16Array(n);
  for (let i = 0; i < n; i++) out[i] = Math.round(amp * 32767 * Math.sin((2 * Math.PI * hz * i) / RATE));
  return out;
};
/** deterministic white-ish noise (LCG), amplitude ±amp */
const noise = (amp: number, seed = 7): Int16Array => {
  const out = new Int16Array(FRAME);
  let x = seed;
  for (let i = 0; i < FRAME; i++) {
    x = (x * 1103515245 + 12345) >>> 0;
    out[i] = Math.round(((x / 2 ** 32) * 2 - 1) * amp * 32767);
  }
  return out;
};
const argmax = (a: Float32Array): number => a.reduce((best, v, i) => (v > a[best]! ? i : best), 0);

describe('bands', () => {
  it('splits bins 1..128 into 24 contiguous bands, skipping DC', () => {
    expect(TOP_BIN).toBe(128);
    expect(bandBins(0)).toEqual([1, 5]);
    expect(bandBins(23)[1]).toBe(128);
    for (let b = 1; b < BANDS; b++) expect(bandBins(b)[0]).toBe(bandBins(b - 1)[1]);
    for (let b = 0; b < BANDS; b++) expect(bandBins(b)[1]).toBeGreaterThan(bandBins(b)[0]);
  });

  it('Hann window: zero at both ends, one in the middle, symmetric', () => {
    const w = hannWindow();
    expect(w.length).toBe(512);
    expect(w[0]).toBeCloseTo(0, 6);
    expect(w[511]).toBeCloseTo(0, 6);
    expect(Math.max(...w)).toBeCloseTo(1, 4);
    for (let i = 0; i < 256; i++) expect(w[i]).toBeCloseTo(w[511 - i]!, 6);
  });

  it('silence is all zeros; a frame of the wrong length is all zeros', () => {
    expect([...voiceBars(new Int16Array(FRAME), 0)]).toEqual(new Array(24).fill(0));
    expect([...voiceBars(tone(500, 0.5, 480), 0)]).toEqual(new Array(24).fill(0));
  });

  it('a tone lights the band it falls in', () => {
    for (const hz of [250, 1000, 2000, 3500]) {
      const out = voiceBars(tone(hz, 0.3), 0);
      const bin = (hz / RATE) * FRAME;
      const want = [...Array(BANDS).keys()].find((b) => bin >= bandBins(b)[0] && bin < bandBins(b)[1])!;
      expect(argmax(out), `${hz} Hz`).toBe(want);
      expect(out[want]).toBeGreaterThan(0.5);
    }
  });

  it('a tone above 4 kHz leaves the bands nearly dark', () => {
    const out = voiceBars(tone(6000, 0.3), 0);
    expect(Math.max(...out)).toBeLessThan(0.15);
  });

  it('a full-scale sine centred on a bin reads magnitude about 1 (×4/N scaling)', () => {
    // bin 32 = 1000 Hz; value = (√m − 0.02) × 2.4 clamps to 1 for m ≈ 1
    expect(voiceBars(tone(1000, 1), 0)[bandOf(0, 1)]).toBe(0); // band 0 is far from 1 kHz
    expect(Math.max(...voiceBars(tone(1000, 1), 0))).toBe(1);
  });

  it('takes 1.6 × the noise floor off: quiet noise under a matching floor stays flat', () => {
    const quiet = noise(0.004);
    const floor = rmsOf(quiet);
    const raw = voiceBars(quiet, 0);
    const floored = voiceBars(quiet, floor);
    expect(Math.max(...raw)).toBeGreaterThan(0);
    expect(Math.max(...floored)).toBeLessThan(Math.max(...raw));
    expect(Math.max(...voiceBars(quiet, floor * 4))).toBe(0);
  });

  it('writes into the array it is given', () => {
    const out = new Float32Array(24).fill(9);
    expect(voiceBars(tone(500, 0.2), 0, out)).toBe(out);
    expect(Math.max(...out)).toBeLessThanOrEqual(1);
  });
});

describe('levelMeter', () => {
  it('RMS of a full-scale sine is about 0.707', () => {
    expect(rmsOf(tone(1000, 1))).toBeCloseTo(Math.SQRT1_2, 2);
    expect(rmsOf(new Int16Array(0))).toBe(0);
  });

  it('rises fast (55 %) and falls slow (18 %)', () => {
    const m = levelMeter();
    expect(m).toBeInstanceOf(LevelMeter);
    const target = Math.min(1, (Math.sqrt(0.1) - 0.02) * 3.2); // e = 0.1, floor 0
    expect(m.step(0.1, 0)).toBeCloseTo(target * 0.55, 6);
    for (let i = 0; i < 30; i++) m.step(0.1, 0);
    expect(m.value).toBeCloseTo(target, 3);
    const top = m.value;
    expect(m.step(0, 0)).toBeCloseTo(top * 0.82, 6);
  });

  it('is zero at the noise floor and below, and clamps at 1', () => {
    const m = new LevelMeter();
    expect(m.step(0.01, 0.01)).toBe(0); // 0.01 − 1.6 × 0.01 < 0
    for (let i = 0; i < 40; i++) m.step(1, 0);
    expect(m.value).toBeCloseTo(1, 3);
    expect(m.reset()).toBe(0);
  });
});

describe('bar geometry', () => {
  it('counts bars from the width (2 px bars, 2 px gaps), one with reduced motion', () => {
    expect(barCount(52, false)).toBe(13);
    expect(barCount(1, false)).toBe(1);
    expect(barCount(200, true)).toBe(1);
  });

  it('mirrors the bands: lowest in the middle, highest at both edges', () => {
    for (const n of [13, 12, 1, 2]) {
      const idx = [...Array(n).keys()].map((i) => bandOf(i, n));
      expect(idx).toEqual([...idx].reverse());
      expect(Math.min(...idx)).toBe(0);
      if (n > 2) expect(idx[0]).toBe(23);
    }
    expect([...Array(4).keys()].map((i) => bandOf(i, 4))).toEqual([23, 0, 0, 23]);
  });

  it('eases bars 32 % per step and flattens when not live or all still', () => {
    const bars = new Float32Array(5).fill(BAR_MIN);
    const vals = new Float32Array(24).fill(1);
    expect(easeBars(bars, vals, true, 36, false)).toBe(false);
    expect(bars[2]).toBeCloseTo(BAR_MIN + (36 * 0.92 - BAR_MIN) * 0.32, 5);
    expect(easeBars(bars, vals, false, 36, false)).toBe(true);
    expect([...bars]).toEqual([2, 2, 2, 2, 2]);
    expect(easeBars(bars, new Float32Array(24), true, 36, false)).toBe(true);
    const one = new Float32Array(1).fill(BAR_MIN);
    easeBars(one, [0.5], true, 36, true); // reduced motion: the level drives the single bar
    expect(one[0]).toBeGreaterThan(BAR_MIN);
  });
});

describe('cost', () => {
  it('one frame is at most 128 bins × 512 steps and runs well inside 32 ms', () => {
    const f = noise(0.2);
    const out = new Float32Array(24);
    const t0 = performance.now();
    for (let i = 0; i < 50; i++) voiceBars(f, 0.001, out);
    const per = (performance.now() - t0) / 50;
    expect(per).toBeLessThan(8);
  });
});
