// ring.worklet.ts, sample by sample (V05-ARCH §6.6, v0.8 acceptance; AUDIO §22): the ring core rendered
// offline quantum by quantum, as an OfflineAudioContext renders a worklet (Node has no Web Audio; the
// processor class itself is checked under a stand-in AudioWorkletGlobalScope at the end).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OfflineRing } from './streamClip';
import { QUANTUM, RING_NAME, RING_NODE_OPTIONS, type RingIn, type RingReport } from './ring.worklet';

const RATE = 24000;
const RAMP = 0.015 * RATE; // 360 samples
const START = 0.06 * RATE; // 1440
const REFILL = 0.3 * RATE; // 7200

function setup(rate = RATE) {
  const ring = new OfflineRing(rate);
  const reports: RingReport[] = [];
  ring.onReport = (r) => reports.push(r);
  return { ring, reports };
}
const fill = (n: number, v = 0.5) => new Float32Array(n).fill(v);
const ramp = (n: number, from = 0) => Float32Array.from({ length: n }, (_, i) => ((from + i) % 1000) / 1000 + 0.001);
const feed = (pos: number, pcm: Float32Array, stream = 1): RingIn => ({ t: 'feed', stream, pos, pcm });
/** first index with a non-zero sample */
const firstSound = (x: Float32Array) => x.findIndex((v) => v !== 0);

/** arms stream `s` and lets the gain reach 1 (a 400-sample stream that plays out) */
function warm(ring: OfflineRing, s = 99) {
  ring.post({ t: 'arm', stream: s, gen: 0 });
  ring.post(feed(0, fill(2000), s));
  ring.post({ t: 'seal', stream: s });
  ring.render(2048 + QUANTUM);
}

describe('ring.worklet: pre-buffer', () => {
  it('stays silent until 60 ms are buffered, then starts on the next quantum', () => {
    const { ring } = setup();
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(START - 1)));
    expect(firstSound(ring.render(4 * QUANTUM))).toBe(-1);
    ring.post(feed(START - 1, fill(1)));
    const out = ring.render(QUANTUM * 2);
    // the gain ramps up from 0: the very first sample is 0 × x, the next is x / 360
    expect(out[0]).toBe(0);
    expect(out[1]).toBeCloseTo(0.5 / RAMP, 9);
    expect(firstSound(out)).toBe(1);
  });

  it('a sealed stream shorter than the pre-buffer still plays, then drains', () => {
    const { ring, reports } = setup();
    ring.post({ t: 'arm', stream: 3, gen: 2 });
    ring.post(feed(0, fill(500), 3));
    expect(firstSound(ring.render(QUANTUM * 2))).toBe(-1);
    ring.post({ t: 'seal', stream: 3 });
    const out = ring.render(QUANTUM * 6);
    expect(firstSound(out)).toBe(1);
    expect(out.slice(500).every((v) => v === 0)).toBe(true);
    const drained = reports.find((r) => r.drained)!;
    expect(drained).toMatchObject({ stream: 3, gen: 2, consumed: 500, received: 500, flowing: false });
  });

  it('after an underrun waits for 300 ms, and EVERY new stream starts on 60 ms again (AUDIO §34 item 9)', () => {
    const { ring, reports } = setup();
    warm(ring);
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(START)));
    ring.render(START + QUANTUM * 2); // plays 1440, then runs dry
    expect(reports.some((r) => r.stream === 1 && r.starved)).toBe(true);
    expect(ring.core.startThreshold).toBe(REFILL);
    // after the underrun: 7199 more samples are not enough …
    ring.post(feed(START, fill(REFILL - 1)));
    expect(firstSound(ring.render(QUANTUM * 4))).toBe(-1);
    ring.post(feed(START + REFILL - 1, fill(1)));
    expect(firstSound(ring.render(QUANTUM))).toBe(1); // … one more and it sounds, on the start ramp (FIX8 #9)
    expect(reportsOf(reports, 1).at(-1)!.starves).toBe(1);

    // the next stream: the short pre-buffer again
    ring.post({ t: 'arm', stream: 2, gen: 2 });
    expect(ring.core.startThreshold).toBe(START);
    ring.post(feed(0, fill(START), 2));
    const out = ring.render(QUANTUM);
    expect(firstSound(out)).toBe(1); // every stream fades in from 0 (FIX8 #9)
    expect(reports.at(-1)!).toMatchObject({ stream: 2, starves: 0 });
  });
});

function reportsOf(rs: RingReport[], stream: number) {
  return rs.filter((r) => r.stream === stream);
}

describe('ring.worklet: positions (silence fill, overlap removal)', () => {
  /** every stream starts on the 15 ms ramp (FIX8 #9): exact comparisons begin after it */
  const R = Math.ceil(RAMP);
  function played(chunks: [number, Float32Array][], total: number) {
    const { ring } = setup();
    warm(ring);
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    for (const [pos, pcm] of chunks) ring.post(feed(pos, pcm));
    ring.post({ t: 'seal', stream: 1 });
    return { out: ring.render(total), ring };
  }

  it('fills a gap with silence so later audio keeps its position', () => {
    const a = ramp(2400);
    const b = ramp(2400, 500);
    const { out } = played([[0, a], [4800, b]], 7200 + QUANTUM);
    expect(Array.from(out.subarray(R, 2400))).toEqual(Array.from(a.subarray(R)));
    expect(out.subarray(2400, 4800).every((v) => v === 0)).toBe(true);
    expect(Array.from(out.subarray(4800, 7200))).toEqual(Array.from(b));
  });

  it('counts ± 8 samples as contiguous; 9 is a gap', () => {
    const a = ramp(2400);
    const b = ramp(100, 300);
    let { out } = played([[0, a], [2408, b]], 2600);
    expect(Array.from(out.subarray(2400, 2500))).toEqual(Array.from(b));
    ({ out } = played([[0, a], [2392, b]], 2600));
    expect(Array.from(out.subarray(2400, 2500))).toEqual(Array.from(b));
    ({ out } = played([[0, a], [2409, b]], 2600));
    expect(out.subarray(2400, 2409).every((v) => v === 0)).toBe(true);
    expect(Array.from(out.subarray(2409, 2509))).toEqual(Array.from(b));
  });

  it('drops the overlapping head of a chunk, and a chunk that overlaps entirely', () => {
    const a = ramp(2400);
    const b = ramp(800, 600);
    const c = ramp(300, 50);
    const { out, ring } = played([[0, a], [2000, b], [2500, c]], 3000);
    expect(Array.from(out.subarray(R, 2400))).toEqual(Array.from(a.subarray(R)));
    expect(Array.from(out.subarray(2400, 2800))).toEqual(Array.from(b.subarray(400)));
    expect(out.subarray(2800, 3000).every((v) => v === 0)).toBe(true); // c was already there: dropped
    expect(ring.core.ring.length).toBe(30 * RATE);
  });

  it('fills at most 2 s of silence for one gap', () => {
    const a = ramp(240);
    const b = ramp(240, 100);
    const { out } = played([[0, a], [240 + 3 * RATE, b]], 240 + 2 * RATE + 480);
    expect(out.subarray(240, 240 + 2 * RATE).every((v) => v === 0)).toBe(true);
    expect(Array.from(out.subarray(240 + 2 * RATE, 480 + 2 * RATE))).toEqual(Array.from(b));
  });

  it('drops feeds of another stream, and anything after the seal', () => {
    const { out } = played([[0, ramp(2000)], [2000, ramp(400)]], 2400);
    expect(firstSound(out)).toBe(1);
    const { ring } = setup();
    ring.post({ t: 'arm', stream: 5, gen: 1 });
    ring.post(feed(0, fill(2000), 6));
    ring.post({ t: 'seal', stream: 5 });
    ring.post(feed(0, fill(2000), 5));
    expect(firstSound(ring.render(4 * QUANTUM))).toBe(-1);
  });

  it('spills what does not fit in the 30 s ring (counted per stream)', () => {
    const { ring, reports } = setup();
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(31 * RATE)));
    ring.render(4 * QUANTUM);
    expect(reports.at(-1)!.spilled).toBe(RATE);
    expect(reports.at(-1)!.received).toBe(30 * RATE);
  });
});

describe('ring.worklet: gain, dip and fade-out', () => {
  it('ramps each start up from 0, per sample over 15 ms', () => {
    const { ring } = setup();
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(START + 1000)));
    const out = ring.render(START + 1000);
    for (const i of [0, 1, 100, 359, 360, 361, 1000]) expect(out[i]).toBeCloseTo(0.5 * Math.min(1, i / RAMP), 6);
  });

  it('fades out linearly over 15 ms, then silence; the played frames are frozen and nothing more is taken', () => {
    const { ring, reports } = setup();
    warm(ring);
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(RATE)));
    ring.render(4 * QUANTUM); // full gain now
    ring.post({ t: 'fade' });
    const out = ring.render(4 * QUANTUM);
    for (const i of [0, 1, 180, 359]) expect(out[i]).toBeCloseTo(0.5 * (1 - i / RAMP), 6);
    expect(Math.max(...out.subarray(Math.ceil(RAMP)).map(Math.abs))).toBeLessThan(1e-12);
    expect(out.subarray(Math.ceil(RAMP) + 1).every((v) => v === 0)).toBe(true);
    const faded = reports.find((r) => r.faded)!;
    expect(faded).toMatchObject({ stream: 1, flowing: false, gain: 0 });
    expect(faded.consumed).toBe(4 * QUANTUM + Math.ceil(RAMP / QUANTUM) * QUANTUM);
    expect(faded.received).toBe(faded.consumed); // the rest was dropped
    ring.post(feed(RATE, fill(RATE)));
    expect(firstSound(ring.render(8 * QUANTUM))).toBe(-1);
  });

  it('dips to 0.2 × volume with the 15 ms ramp and recovers by itself after 0.8 s', () => {
    const { ring } = setup();
    warm(ring);
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(2 * RATE)));
    ring.render(4 * QUANTUM);
    ring.post({ t: 'dip' });
    let out = ring.render(4 * QUANTUM);
    expect(out[0]).toBeCloseTo(0.5, 6);
    expect(out[400]).toBeCloseTo(0.1, 6);
    out = ring.render(Math.round(0.8 * RATE));
    expect(out.at(-1)).toBeCloseTo(0.5, 6);
    ring.post({ t: 'volume', v: 0.5 });
    out = ring.render(4 * QUANTUM);
    expect(out.at(-1)).toBeCloseTo(0.25, 6);
    ring.post({ t: 'dip', v: 0.4 });
    out = ring.render(4 * QUANTUM);
    expect(out.at(-1)).toBeCloseTo(0.1, 6);
    ring.post({ t: 'undip' });
    out = ring.render(4 * QUANTUM);
    expect(out.at(-1)).toBeCloseTo(0.25, 6);
  });
});

describe('ring.worklet: no hard edges (FIX8 #9)', () => {
  it('an underrun fades down over the last 15 ms, playback resumes on the ramp, the next stream fades in', () => {
    const { ring } = setup();
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(4800))); // 200 ms, not sealed
    const a = ring.render(60 * QUANTUM);
    const end = a.reduce((m, v, i) => (v !== 0 ? i : m), -1);
    expect(end).toBeLessThan(4800);
    // the last samples before silence approach 0 linearly; no step bigger than one ramp step
    for (let i = 1; i <= end + 1; i++) expect(Math.abs(a[i]! - a[i - 1]!)).toBeLessThanOrEqual(0.5 / RAMP + 1e-6);
    expect(a[end - Math.floor(RAMP / 2)]).toBeCloseTo(0.25, 2);
    ring.post(feed(4800, fill(9600)));
    const b = ring.render(80 * QUANTUM);
    const k = firstSound(b);
    expect(k).toBeGreaterThan(-1);
    expect(b[k]!).toBeLessThanOrEqual(0.5 / RAMP + 1e-6);
    expect(b[k + 180]!).toBeCloseTo(0.25, 2);
    ring.post({ t: 'seal', stream: 1 });
    ring.render(200 * QUANTUM);
    ring.post({ t: 'arm', stream: 2, gen: 2 });
    ring.post(feed(0, fill(4800), 2));
    ring.post({ t: 'seal', stream: 2 });
    const c = ring.render(20 * QUANTUM);
    const j = firstSound(c);
    expect(c[j]!).toBeLessThanOrEqual(0.5 / RAMP + 1e-6);
    for (let i = 1; i < 360; i++) expect(Math.abs(c[i]! - c[i - 1]!)).toBeLessThanOrEqual(0.5 / RAMP + 1e-6);
  });

  it('a gap of more than 2 s: positions after it move back, so the next chunk is contiguous (FIX8 #8)', () => {
    const { ring } = setup();
    ring.post({ t: 'arm', stream: 1, gen: 1 });
    ring.post(feed(0, fill(2400)));
    const jump = 2400 + 3 * RATE;
    ring.post(feed(jump, fill(960)));
    ring.post(feed(jump + 960, fill(960)));
    ring.post({ t: 'seal', stream: 1 });
    const out = ring.render(2400 + 2 * RATE + 1920 + 4 * QUANTUM);
    expect(out.subarray(2400 + 1, 2400 + 2 * RATE).every((v) => Math.abs(v) < 0.5 / RAMP + 1e-6)).toBe(true);
    // the two chunks after the gap play back to back (no second gap between them)
    expect(out.subarray(2400 + 2 * RATE + 400, 2400 + 2 * RATE + 1900).every((v) => v === 0.5)).toBe(true);
  });
});

describe('ring.worklet: reports', () => {
  it('reports every 4 quanta with absolute counts, the output RMS and the first sample\'s time', () => {
    const { ring, reports } = setup(48000);
    ring.post({ t: 'arm', stream: 9, gen: 4 });
    expect(reports).toHaveLength(1); // on arm
    ring.post(feed(0, fill(48000), 9));
    ring.render(16 * QUANTUM);
    const periodic = reports.slice(1);
    expect(periodic).toHaveLength(4);
    expect(periodic.map((r) => r.consumed)).toEqual([4, 8, 12, 16].map((q) => q * QUANTUM));
    const r = periodic.at(-1)!;
    expect(r).toMatchObject({ gen: 4, stream: 9, received: 48000, flowing: true, starved: false, startAt: 0 });
    expect(r.ctxAt).toBeCloseTo((16 * QUANTUM) / 48000, 9);
    expect(r.level).toBeCloseTo(0.5, 6); // full gain by then
    expect(periodic[0]!.level).toBeLessThan(0.5);
  });
});

describe('ring.worklet processor', () => {
  const g = globalThis as Record<string, unknown>;
  afterEach(() => {
    delete g.AudioWorkletProcessor;
    delete g.registerProcessor;
    delete g.sampleRate;
    delete g.currentTime;
    vi.resetModules();
  });

  it('registers under its name in an AudioWorkletGlobalScope and plays through its port', async () => {
    const registered: Record<string, new () => unknown> = {};
    class FakePort {
      onmessage: ((e: { data: unknown }) => void) | null = null;
      sent: unknown[] = [];
      postMessage(m: unknown) {
        this.sent.push(structuredClone(m));
      }
    }
    g.AudioWorkletProcessor = class {
      port = new FakePort();
    };
    g.registerProcessor = (name: string, ctor: new () => unknown) => (registered[name] = ctor);
    g.sampleRate = 24000;
    g.currentTime = 0;
    vi.resetModules();
    await import('./ring.worklet');
    expect(Object.keys(registered)).toEqual([RING_NAME]);
    expect(RING_NODE_OPTIONS).toMatchObject({ numberOfInputs: 0, outputChannelCount: [1] });
    const p = new registered[RING_NAME]!() as { port: FakePort; process(i: unknown[], o: Float32Array[][]): boolean };
    p.port.onmessage!({ data: { t: 'arm', stream: 1, gen: 1 } });
    p.port.onmessage!({ data: { t: 'feed', stream: 1, pos: 0, pcm: fill(START) } });
    const out = [[new Float32Array(QUANTUM)]];
    expect(p.process([], out)).toBe(true);
    expect(out[0]![0]![2]).toBeCloseTo(1 / RAMP, 6);
    expect((p.port.sent[0] as RingReport).t).toBe('ring.report');
  });
});
