// resample4 (V05-ARCH §6.6): exact lengths and positions, streaming = whole buffer, and the measured
// improvement over linear interpolation (AUDIO §21.4 / §34 item 8) on tones and on the 24 k → 48 k image.
import { describe, expect, it } from 'vitest';
import { hermite4, resample4, resampleAll, resamplePos } from './resample';

const sine = (n: number, hz: number, rate: number, amp = 0.5, phase = 0): Float32Array => {
  const x = new Float32Array(n);
  for (let i = 0; i < n; i++) x[i] = amp * Math.sin((2 * Math.PI * hz * i) / rate + phase);
  return x;
};

/** the spec's linear stream resampler, for comparison (AUDIO §21.4) */
function linear(x: Float32Array, src: number, dst: number): Float32Array {
  const out = new Float32Array(Math.ceil((x.length * dst) / src));
  for (let k = 0; k < out.length; k++) {
    const p = (k * src) / dst;
    const i = Math.floor(p);
    const f = p - i;
    out[k] = (x[i] ?? 0) * (1 - f) + (x[i + 1] ?? 0) * f;
  }
  return out;
}

/** amplitude of frequency `hz` in `x` (Goertzel over the whole buffer) */
function tone(x: Float32Array, hz: number, rate: number): number {
  const w = (2 * Math.PI * hz) / rate;
  let re = 0;
  let im = 0;
  for (let i = 0; i < x.length; i++) {
    re += x[i]! * Math.cos(w * i);
    im -= x[i]! * Math.sin(w * i);
  }
  return (2 * Math.hypot(re, im)) / x.length;
}

const rmsErr = (a: Float32Array, b: Float32Array, from: number, to: number): number => {
  let s = 0;
  for (let i = from; i < to; i++) s += (a[i]! - b[i]!) ** 2;
  return Math.sqrt(s / (to - from));
};
const db = (v: number) => 20 * Math.log10(v);

describe('resample4', () => {
  it('keeps exact lengths: one output per position before the end of the input', () => {
    expect(resampleAll(new Float32Array(24000), 24000, 48000)).toHaveLength(48000);
    expect(resampleAll(new Float32Array(24000), 24000, 44100)).toHaveLength(44100);
    expect(resampleAll(new Float32Array(1001), 24000, 44100)).toHaveLength(Math.ceil((1001 * 44100) / 24000));
    expect(resampleAll(new Float32Array(10), 24000, 24000)).toHaveLength(10);
    expect(resamplePos(960, 24000, 48000)).toBe(1920);
    expect(() => resample4(0, 48000)).toThrow(RangeError);
  });

  it('passes input samples through where an output falls on them (24 k → 48 k: every other output)', () => {
    const x = sine(500, 700, 24000);
    const y = resampleAll(x, 24000, 48000);
    for (let k = 0; k < 500; k++) expect(y[2 * k]).toBeCloseTo(x[k]!, 6);
    expect(resampleAll(x, 24000, 24000)).toEqual(x);
  });

  it('streams: any chunking gives exactly the whole-buffer result (Int16 input scaled by 1/32768)', () => {
    let seed = 7;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1;
    const pcm = new Int16Array(7777).map(() => Math.round(rnd() * 20000));
    for (const dst of [48000, 44100, 16000]) {
      const whole = resampleAll(pcm, 24000, dst);
      const r = resample4(24000, dst);
      const parts: Float32Array[] = [];
      for (let i = 0; i < pcm.length; ) {
        const n = 1 + Math.floor(Math.abs(rnd()) * 900);
        parts.push(r.push(pcm.subarray(i, i + n)));
        i += n;
      }
      parts.push(r.flush());
      const joined = new Float32Array(parts.reduce((s, p) => s + p.length, 0));
      let o = 0;
      for (const p of parts) joined.set(p, (o += p.length) - p.length);
      expect(joined.length).toBe(whole.length);
      expect(Array.from(joined)).toEqual(Array.from(whole));
      expect(r.taken).toBe(pcm.length);
      expect(r.given).toBe(whole.length);
      expect(() => r.push(new Int16Array(4))).toThrow();
    }
    expect(Math.abs(resampleAll(new Int16Array([16384]), 24000, 48000)[0]!)).toBeCloseTo(0.5, 6);
  });

  it('holds back only two input samples until the next chunk', () => {
    const r = resample4(24000, 48000);
    expect(r.push(new Float32Array(10))).toHaveLength(16); // positions 0 … 7.5
    expect(r.push(new Float32Array(1))).toHaveLength(2);
    expect(r.flush()).toHaveLength(4); // up to position 10.5
  });

  it('is the Catmull-Rom cubic', () => {
    expect(hermite4(0, 1, 2, 3, 0.5)).toBeCloseTo(1.5, 12); // a line stays a line
    expect(hermite4(5, 1, 3, 9, 0)).toBe(1);
    expect(hermite4(5, 1, 3, 9, 1)).toBeCloseTo(3, 12);
  });

  it('is much closer to the ideal tone than linear interpolation (24 k → 48 k and → 44.1 k)', () => {
    const n = 24000;
    const rows: string[] = [];
    for (const dst of [48000, 44100])
      for (const hz of [1000, 4000, 8000]) {
        const x = sine(n, hz, 24000);
        const ideal = sine(Math.ceil((n * dst) / 24000), hz, dst);
        const m = ideal.length;
        const eH = rmsErr(resampleAll(x, 24000, dst), ideal, 100, m - 100);
        const eL = rmsErr(linear(x, 24000, dst), ideal, 100, m - 100);
        rows.push(`${dst} ${hz} Hz: hermite ${db(eH / 0.5).toFixed(1)} dB, linear ${db(eL / 0.5).toFixed(1)} dB`);
        expect(eH).toBeLessThan(eL);
        if (hz <= 4000) expect(db(eH / 0.5)).toBeLessThan(-35);
      }
    // measured numbers go to docs/handoff/V08-B.md
  });

  it('keeps the image of a 9 kHz tone (at 15 kHz after 24 k → 48 k) lower than linear does', () => {
    const x = sine(24000, 9000, 24000);
    const h = resampleAll(x, 24000, 48000);
    const l = linear(x, 24000, 48000);
    const imgH = tone(h, 15000, 48000) / tone(h, 9000, 48000);
    const imgL = tone(l, 15000, 48000) / tone(l, 9000, 48000);
    expect(imgH).toBeLessThan(imgL);
    const x4 = sine(24000, 4000, 24000);
    const img4H = tone(resampleAll(x4, 24000, 48000), 20000, 48000) / 0.5;
    const img4L = tone(linear(x4, 24000, 48000), 20000, 48000) / 0.5;
    expect(db(img4H)).toBeLessThan(db(img4L) - 10);
  });
});
