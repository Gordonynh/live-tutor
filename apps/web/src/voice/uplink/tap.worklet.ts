// tap.worklet.ts (docs/V05-ARCH.md §6.1, §6.2; AUDIO §6, §7): the resident capture worklet. Turns the
// microphone's mono float input at the context rate into 16 kHz Int16 frames of exactly 512 samples
// (32 ms, the frame of the whole uplink, of sileroWorker and of the `utter.open` PCM stream: 1024 bytes,
// docs/handoff/V07-contracts.md §2) and posts each frame's ArrayBuffer as a transferable.
//
// Rate conversion:
//   16 kHz context (preferred: `new AudioContext({sampleRate: 16000})` lets the browser resample
//     with its own high-quality resampler) → no filtering, only packing.
//   integer ratio (48 kHz → 3:1, 32 kHz, 96 kHz) → polyphase FIR decimation: a 31-tap (scaled with
//     the rate above 48 kHz) Kaiser-windowed low-pass evaluated only at the kept samples.
//   other rates (44.1 kHz, 22.05 kHz) → the same low-pass on every input sample, then linear
//     interpolation at fractional positions; the remainder is carried across render quanta, so the
//     long-run rate is exact and nothing drifts over a 45-minute lesson.
// The spec's three-point average loses only 3.5 dB at 8 kHz (AUDIO §34 item 7); the measured response
// of this filter is in docs/handoff/V07-A.md.
//
// The DSP core (`Decimator`, `lowpass`) is plain TypeScript, tested in Node. The processor class is
// only defined inside an AudioWorkletGlobalScope, so importing this module on the main thread (for the
// constants) or in vitest has no side effects.
//
// Loading (WP7-D, capture.ts): `import tapUrl from './uplink/tap.worklet.ts?worker&url'`, then
// `await ctx.audioWorklet.addModule(tapUrl)` and
// `new AudioWorkletNode(ctx, TAP_NAME, TAP_NODE_OPTIONS)`; graph: source → tap → gain(0) → destination.
// Messages to the node's port: `{t: 'reset'}` drops the partial frame and the filter history (after a
// device change, §6.2 revision 14). Messages from it: one `{b, t}` per frame: `b` the frame's
// ArrayBuffer (transferred; wrap in Int16Array), `t` the context time of the frame's middle in seconds
// (from the worklet's `currentFrame`, so it does not depend on when the main thread gets round to the
// message; uplink/index.ts `FrameClock` maps it onto performance.now()).

/** name passed to registerProcessor / AudioWorkletNode */
export const TAP_NAME = 'lt-tap';
/** output rate of the uplink */
export const TAP_RATE = 16000;
/** samples per frame: 512 = 32 ms = 1024 bytes */
export const FRAME_SAMPLES = 512;
/** pass-band edge we keep (speech energy for VAD and recognition is below 4 kHz) and the -6 dB point */
export const CUTOFF_HZ = 6400;
/** taps at 48 kHz (the length grows with the rate above that, so the transition band stays put) */
export const BASE_TAPS = 31;

export const TAP_NODE_OPTIONS: AudioWorkletNodeOptions = {
  numberOfInputs: 1,
  numberOfOutputs: 1,
  outputChannelCount: [1],
  channelCount: 1,
  channelCountMode: 'explicit',
};

function bessel0(x: number): number {
  // modified Bessel function of the first kind, order 0 (series; converges fast for the β used here)
  let sum = 1;
  let term = 1;
  for (let k = 1; k < 50; k++) {
    term *= (x / (2 * k)) ** 2;
    sum += term;
    if (term < 1e-12 * sum) break;
  }
  return sum;
}

/** Linear-phase low-pass FIR: windowed sinc (Kaiser, β = 6), unity gain at DC. `taps` must be odd. */
export function lowpass(taps: number, cutoffHz: number, rate: number, beta = 6): Float32Array {
  const h = new Float64Array(taps);
  const mid = (taps - 1) / 2;
  const fc = cutoffHz / rate; // cycles per sample
  const norm = bessel0(beta);
  let sum = 0;
  for (let i = 0; i < taps; i++) {
    const m = i - mid;
    const sinc = m === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * m) / (Math.PI * m);
    const r = m / mid;
    const w = bessel0(beta * Math.sqrt(Math.max(0, 1 - r * r))) / norm;
    h[i] = sinc * w;
    sum += h[i]!;
  }
  const out = new Float32Array(taps);
  for (let i = 0; i < taps; i++) out[i] = h[i]! / sum;
  return out;
}

/** Number of taps for a context rate: BASE_TAPS at 48 kHz and below, scaled up (odd) above. */
export function tapsFor(rate: number): number {
  const n = Math.max(BASE_TAPS, Math.ceil((BASE_TAPS * rate) / 48000));
  return n % 2 ? n : n + 1;
}

const toInt16 = (v: number): number => {
  const s = v > 1 ? 1 : v < -1 ? -1 : v;
  return s < 0 ? Math.round(s * 32768) : Math.round(s * 32767);
};

/**
 * Context-rate float samples in, 16 kHz Int16 frames of FRAME_SAMPLES out (via `onFrame`, one fresh
 * Int16Array per frame: the receiver may transfer its buffer). State carries across `push` calls of
 * any length, so render quanta of 128 (or anything else) give the same output as one long push.
 */
export class Decimator {
  readonly rate: number;
  /** input samples per output sample */
  readonly step: number;
  /** integer decimation factor, or 0 when the ratio is fractional (or the rate is 16 kHz: 1) */
  readonly factor: number;
  readonly taps: Float32Array | null;
  private hist: Float32Array; // doubled ring: sample written at p and p + n, so the window is contiguous
  private hp = 0;
  private phase = 0; // integer path: input samples since the last output
  private rel = 0; // fractional path: position of the next output relative to the current sample
  private prev = 0; // fractional path: previous filtered sample
  private frame = new Int16Array(FRAME_SAMPLES);
  private fill = 0;
  /** index (in the current `push`) of the input sample being consumed */
  private cur = 0;

  /**
   * `onFrame(frame, endIn)`: `endIn` = index, in the `push` call that completed the frame, of the input
   * sample just after the frame's last one (so the frame ends `endIn` samples into that push's input).
   */
  constructor(rate: number, private readonly onFrame: (frame: Int16Array, endIn: number) => void) {
    if (!(rate > 0)) throw new Error(`bad rate ${rate}`);
    this.rate = rate;
    this.step = rate / TAP_RATE;
    const ratio = Math.round(this.step);
    this.factor = rate === TAP_RATE ? 1 : Math.abs(this.step - ratio) < 1e-9 && ratio >= 2 ? ratio : 0;
    // below 16 kHz there is nothing to remove before interpolating up
    this.taps = rate > TAP_RATE ? lowpass(tapsFor(rate), CUTOFF_HZ, rate) : null;
    this.hist = new Float32Array(2 * (this.taps?.length ?? 1));
  }

  /** samples still waiting in the partial frame */
  get pending(): number {
    return this.fill;
  }

  /** Forgets the filter history, the fractional position and the partial frame. */
  reset(): void {
    this.hist.fill(0);
    this.hp = 0;
    this.phase = 0;
    this.rel = 0;
    this.prev = 0;
    this.frame = new Int16Array(FRAME_SAMPLES);
    this.fill = 0;
  }

  push(x: Float32Array): void {
    if (this.factor === 1) {
      for (let i = 0; i < x.length; i++) {
        this.cur = i;
        this.out(x[i]!);
      }
      return;
    }
    if (this.factor > 1) {
      for (let i = 0; i < x.length; i++) {
        this.cur = i;
        this.write(x[i]!);
        if (++this.phase === this.factor) {
          this.phase = 0;
          this.out(this.filtered());
        }
      }
      return;
    }
    for (let i = 0; i < x.length; i++) {
      this.cur = i;
      let f: number;
      if (this.taps) {
        this.write(x[i]!);
        f = this.filtered();
      } else f = x[i]!;
      while (this.rel <= 0) {
        this.out(this.prev + (f - this.prev) * (1 + this.rel));
        this.rel += this.step;
      }
      this.rel -= 1;
      this.prev = f;
    }
  }

  private write(v: number): void {
    const n = this.taps!.length;
    this.hist[this.hp] = v;
    this.hist[this.hp + n] = v;
    this.hp = (this.hp + 1) % n;
  }

  /** FIR output at the newest sample: Σ h[k]·x[n−k] over the contiguous window hist[hp .. hp+n) */
  private filtered(): number {
    const h = this.taps!;
    const n = h.length;
    let acc = 0;
    // hist[hp + n - 1] is the newest sample, hist[hp] the oldest; h is symmetric, so the order is free
    for (let k = 0; k < n; k++) acc += h[k]! * this.hist[this.hp + k]!;
    return acc;
  }

  private out(v: number): void {
    this.frame[this.fill++] = toInt16(v);
    if (this.fill === FRAME_SAMPLES) {
      const done = this.frame;
      this.frame = new Int16Array(FRAME_SAMPLES);
      this.fill = 0;
      this.onFrame(done, this.cur + 1);
    }
  }
}

// ---- AudioWorkletGlobalScope only -------------------------------------------------------------
interface WorkletScope {
  sampleRate: number;
  /** sample frame of the render quantum being processed (AudioWorkletGlobalScope) */
  currentFrame: number;
  AudioWorkletProcessor?: new () => { readonly port: MessagePort };
  registerProcessor?: (name: string, ctor: unknown) => void;
}
const scope = globalThis as unknown as WorkletScope;

if (typeof scope.AudioWorkletProcessor === 'function' && typeof scope.registerProcessor === 'function') {
  const Base = scope.AudioWorkletProcessor;
  class TapProcessor extends Base {
    private readonly dec: Decimator;
    /** context frame of the quantum being pushed */
    private base = 0;
    constructor() {
      super();
      const half = (FRAME_SAMPLES / 2) * (scope.sampleRate / TAP_RATE); // half a frame, in context samples
      this.dec = new Decimator(scope.sampleRate, (frame, endIn) => {
        const t = (this.base + endIn - half) / scope.sampleRate;
        this.port.postMessage({ b: frame.buffer, t }, [frame.buffer]);
      });
      this.port.onmessage = (e: MessageEvent<{ t?: string }>) => {
        if (e.data?.t === 'reset') this.dec.reset();
      };
    }
    process(inputs: Float32Array[][]): boolean {
      const ch = inputs[0]?.[0];
      if (ch && ch.length) {
        this.base = scope.currentFrame;
        this.dec.push(ch);
      }
      return true; // resident: the node lives as long as the lesson page
    }
  }
  scope.registerProcessor(TAP_NAME, TapProcessor);
}
