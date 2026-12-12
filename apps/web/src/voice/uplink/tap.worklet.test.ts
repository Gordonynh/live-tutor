// tap.worklet.ts: frame format, long-run rate, and the measured response of the decimation filter.
import { describe, expect, it } from 'vitest';
import { BASE_TAPS, Decimator, FRAME_SAMPLES, TAP_NAME, lowpass, tapsFor } from './tap.worklet';

/** Runs `seconds` of a sine at `hz` through a Decimator in render quanta of `quantum`; returns the 16 kHz output. */
function run(rate: number, hz: number, seconds: number, amp = 0.5, quantum = 128): Int16Array {
  const frames: Int16Array[] = [];
  const dec = new Decimator(rate, (f) => frames.push(f));
  const total = Math.round(rate * seconds);
  for (let at = 0; at < total; at += quantum) {
    const n = Math.min(quantum, total - at);
    const x = new Float32Array(n);
    for (let i = 0; i < n; i++) x[i] = amp * Math.sin((2 * Math.PI * hz * (at + i)) / rate);
    dec.push(x);
  }
  const out = new Int16Array(frames.length * FRAME_SAMPLES);
  frames.forEach((f, i) => out.set(f, i * FRAME_SAMPLES));
  return out;
}

/** Output RMS relative to the input sine's RMS, in dB, skipping the filter's start-up. */
function gainDb(rate: number, hz: number): number {
  const y = run(rate, hz, 1.2);
  let s = 0;
  const from = 1600;
  for (let i = from; i < y.length; i++) s += (y[i]! / 32768) ** 2;
  const rms = Math.sqrt(s / (y.length - from));
  return 20 * Math.log10(rms / (0.5 / Math.SQRT2));
}

describe('tap.worklet frame format', () => {
  it('emits 512-sample Int16 frames, a fresh buffer each time (transferable)', () => {
    const frames: Int16Array[] = [];
    const dec = new Decimator(16000, (f) => frames.push(f));
    dec.push(new Float32Array(1500).fill(0.25));
    expect(frames).toHaveLength(2);
    expect(dec.pending).toBe(1500 - 1024);
    expect(frames[0]!.length).toBe(FRAME_SAMPLES);
    expect(frames[0]!.buffer.byteLength).toBe(1024);
    expect(frames[0]!.buffer).not.toBe(frames[1]!.buffer);
    expect(TAP_NAME).toBe('lt-tap');
  });

  it('reports where in the render quantum each frame ended (the worklet turns it into the frame\'s context time)', () => {
    for (const rate of [16000, 48000, 44100]) {
      const ends: number[] = [];
      let base = 0;
      const dec = new Decimator(rate, (_f, endIn) => ends.push(base + endIn));
      for (; base < rate * 2; base += 128) dec.push(new Float32Array(128));
      // frame k ends after (k + 1) × 512 × rate / 16000 input samples (± two input samples: the interpolating path lags by up to one)
      ends.forEach((e, k) => expect(Math.abs(e - ((k + 1) * 512 * rate) / 16000), `${rate} frame ${k}`).toBeLessThanOrEqual(2));
    }
  });

  it('scales asymmetrically and clips: −1 → −32768, +1 → 32767', () => {
    const frames: Int16Array[] = [];
    const dec = new Decimator(16000, (f) => frames.push(f));
    const x = new Float32Array(512);
    x[0] = -1; x[1] = 1; x[2] = 2; x[3] = -3; x[4] = 0.5;
    dec.push(x);
    expect(Array.from(frames[0]!.subarray(0, 5))).toEqual([-32768, 32767, 32767, -32768, 16384]);
  });

  it('is independent of the render quantum (state carries across push calls)', () => {
    for (const rate of [48000, 44100]) {
      const a = run(rate, 440, 0.5, 0.5, 128);
      const b = run(rate, 440, 0.5, 0.5, 4096);
      const c = run(rate, 440, 0.5, 0.5, 97);
      expect(b).toEqual(a);
      expect(c).toEqual(a);
    }
  });

  it('keeps the exact long-run rate at 44.1 kHz and 48 kHz (no drift)', () => {
    for (const rate of [44100, 48000, 22050, 32000, 96000]) {
      let got = 0;
      const dec = new Decimator(rate, () => (got += FRAME_SAMPLES));
      const seconds = 60;
      const q = new Float32Array(128);
      let left = rate * seconds;
      for (; left >= 128; left -= 128) dec.push(q);
      dec.push(new Float32Array(left));
      const total = got + dec.pending;
      expect(Math.abs(total - 16000 * seconds)).toBeLessThanOrEqual(1);
    }
  });

  it('reset drops the partial frame and the history', () => {
    const frames: Int16Array[] = [];
    const dec = new Decimator(48000, (f) => frames.push(f));
    dec.push(new Float32Array(1000).fill(0.9));
    expect(dec.pending).toBeGreaterThan(0);
    dec.reset();
    expect(dec.pending).toBe(0);
    dec.push(new Float32Array(3 * 512));
    expect(frames).toHaveLength(1);
    expect(frames[0]!.every((v) => v === 0)).toBe(true); // no ringing from before the reset
  });
});

describe('decimation low-pass', () => {
  it('has unity DC gain, odd symmetric taps, 31 at 48 kHz', () => {
    const h = lowpass(BASE_TAPS, 6400, 48000);
    expect(h.length).toBe(31);
    expect(h.reduce((a, b) => a + b, 0)).toBeCloseTo(1, 6);
    for (let i = 0; i < 15; i++) expect(h[i]).toBeCloseTo(h[30 - i]!, 7);
    expect(tapsFor(44100)).toBe(31);
    expect(tapsFor(96000)).toBe(63);
  });

  // measured numbers go into docs/handoff/V07-A.md
  const table: Array<[number, number, number, number]> = [];
  it.each([
    // rate, Hz, min dB, max dB
    [48000, 300, -0.2, 0.2],
    [48000, 1000, -0.3, 0.2],
    [48000, 3400, -1.0, 0.2],
    [48000, 4000, -1.5, 0.2],
    [48000, 9000, -200, -20], // would fold onto 7 kHz
    [48000, 12000, -200, -40], // would fold onto 4 kHz
    [48000, 14000, -200, -50], // would fold onto 2 kHz
    [44100, 1000, -0.3, 0.2],
    [44100, 3400, -1.5, 0.2],
    [44100, 12000, -200, -35], // folds onto 4 kHz
    [44100, 14000, -200, -40], // folds onto 2 kHz
  ])('%i Hz context, %i Hz tone: gain within [%f, %f] dB', (rate, hz, lo, hi) => {
    const db = gainDb(rate, hz);
    table.push([rate, hz, lo, Math.round(db * 10) / 10]);
    expect(db).toBeGreaterThanOrEqual(lo);
    expect(db).toBeLessThanOrEqual(hi);
  });

  it('prints the measured response (for the handoff)', () => {
    const at8k = gainDb(48000, 8000);
    console.info('[tap] response', JSON.stringify({ table: table.map(([r, f, , d]) => `${r}/${f}:${d}`), at8k: Math.round(at8k * 10) / 10 }));
    expect(at8k).toBeLessThan(-6); // the spec's three-point average: −3.5 dB
  });
});
