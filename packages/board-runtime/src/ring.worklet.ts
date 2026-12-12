// ring.worklet.ts (docs/V05-ARCH.md §6.1, §6.6, §5.7; AUDIO §22): plays one streamed live-answer sentence at
// a time from a 30 s ring buffer on the audio thread.
//
//  - positions: every `feed` carries the position (`pos`, samples at the context rate, from the first
//    sample of the stream) of its first sample. A gap of more than 8 samples is filled with silence (at
//    most 2 s; the positions after a longer gap move back by the rest, FIX8 #8); an overlap of more than 8 samples drops the samples already written (a whole chunk that
//    overlaps is dropped). So what plays stays on the time axis of the server's character timing.
//  - pre-buffer: a stream starts sounding once 60 ms are buffered (or once it is sealed with anything
//    left). After an underrun it waits for 300 ms. Unlike the naive approach (AUDIO §34 item 9), the
//    60 ms threshold is restored for EVERY stream (`arm`), so one underrun does not cost every later
//    sentence 300 ms.
//  - gain: one linear ramp of 15 ms full scale, stepped per sample, for the start of a stream (from 0, and
//    again from 0 after an underrun), the learner's volume, the dip (0.2 × volume, recovers by itself
//    after 0.8 s) and the fade-out. An open stream about to run dry fades down over its last 15 ms, so an
//    underrun is never a hard edge (FIX8 #9). A fade-out ends the stream: what is left is dropped, nothing more is
//    accepted until the next `arm`, and the frames played stay frozen in the last report.
//  - reports (`ring.report`) every 4 render quanta, on `arm`, on any change of the gain target, when the
//    stream has drained and when a fade-out completes: frames consumed / received (absolute counts since
//    `arm`), the context time they were taken at, whether the ring is sounding (`flowing`), underruns, the
//    RMS output level since the previous report (the echo gate's reference for streamed sentences, §6.4
//    item 1), and the context time of the stream's first sample.
//
// The core (`RingCore`) is plain TypeScript, tested sample by sample in Node with an offline renderer
// (src/ring.worklet.test.ts). The processor class exists only inside an AudioWorkletGlobalScope, so
// importing this module on the main thread or in vitest has no side effects. The module imports nothing
// (it is loaded on its own by `audioWorklet.addModule`).
//
// Loading (streamClip.ts `ringPort`): the host passes the module URL (`import ringUrl from
// '…/board-runtime/src/ring.worklet.ts?worker&url'`) as `PlayerOptions.ringUrl`; the node is
// `new AudioWorkletNode(ctx, RING_NAME, RING_NODE_OPTIONS)` → destination.

/** name passed to registerProcessor / AudioWorkletNode */
export const RING_NAME = 'lt-ring';
/** ring capacity, seconds */
export const RING_SECONDS = 30;
/** first pre-buffer of every stream, seconds */
export const RING_START_S = 0.06;
/** pre-buffer after an underrun, seconds */
export const RING_REFILL_S = 0.3;
/** full-scale gain ramp, seconds */
export const RING_RAMP_S = 0.015;
/** dip gain, times the learner's volume */
export const RING_DIP = 0.2;
/** a dip recovers by itself after this long, seconds */
export const RING_DIP_HOLD_S = 0.8;
/** positions within ± this many samples count as contiguous */
export const RING_TOLERANCE = 8;
/** the most silence one gap is filled with, seconds */
export const RING_MAX_GAP_S = 2;
/** render quanta between two reports (512 frames: 10.7 ms at 48 kHz, 21.3 ms at 24 kHz) */
export const RING_REPORT_QUANTA = 4;
/** frames per render quantum */
export const QUANTUM = 128;

export const RING_NODE_OPTIONS: AudioWorkletNodeOptions = {
  numberOfInputs: 0,
  numberOfOutputs: 1,
  outputChannelCount: [1],
};

/** Messages to the ring (main thread → worklet). `gen` is echoed in every report. */
export type RingIn =
  | { t: 'arm'; stream: number; gen: number }
  | { t: 'feed'; stream: number; pos: number; pcm: Float32Array }
  | { t: 'seal'; stream: number }
  | { t: 'fade' }
  | { t: 'volume'; v: number }
  | { t: 'dip'; v?: number }
  | { t: 'undip' };

/** Reports (worklet → main thread). */
export interface RingReport {
  t: 'ring.report';
  gen: number;
  /** stream number; 0 = none (before the first arm, after a fade-out) */
  stream: number;
  /** frames read since `arm` (absolute, monotonic) */
  consumed: number;
  /** frames written since `arm` (absolute, includes filled silence) */
  received: number;
  /** context time (s) at which `consumed` was reached */
  ctxAt: number;
  /** the ring is sounding the stream (past its pre-buffer, not in an underrun) */
  flowing: boolean;
  /** sealed and everything played */
  drained: boolean;
  /** a fade-out completed (`consumed` is frozen at what was played) */
  faded: boolean;
  /** an underrun happened since the previous report */
  starved: boolean;
  /** underruns of this stream */
  starves: number;
  /** RMS of the output since the previous report */
  level: number;
  /** context time (s) of the stream's first sample, -1 before it */
  startAt: number;
  /** current gain and its target */
  gain: number;
  aim: number;
  /** samples dropped because the ring was full (this stream) */
  spilled: number;
}

/** The ring's state machine and DSP; `process` fills one output block. */
export class RingCore {
  readonly cap: number;
  readonly ring: Float32Array;
  private readonly startFrames: number;
  private readonly refillFrames: number;
  private readonly gainStep: number;
  private readonly maxGap: number;
  private received = 0;
  private consumed = 0;
  /** FIX8 #8: stream positions skipped by gaps longer than RING_MAX_GAP_S (position − shift = ring frame) */
  private shift = 0;
  private stream = 0;
  private gen = 0;
  private active = false;
  private flowing = false;
  private sealed = false;
  private drained = false;
  private fading = false;
  private faded = false;
  private gain = 0;
  private aim = 1;
  private volume = 1;
  private dipped = false;
  private dipLevel = RING_DIP;
  private dipUntil = 0;
  private starved = false;
  private starves = 0;
  private threshold: number;
  private blocks = 0;
  private sumSq = 0;
  private sumN = 0;
  private startAt = -1;
  private spilled = 0;
  private now = 0;
  private readonly report: RingReport;

  constructor(
    readonly rate: number,
    private readonly post: (r: RingReport) => void,
  ) {
    this.cap = Math.ceil(RING_SECONDS * rate);
    this.ring = new Float32Array(this.cap);
    this.startFrames = Math.ceil(RING_START_S * rate);
    this.refillFrames = Math.ceil(RING_REFILL_S * rate);
    this.gainStep = 1 / (RING_RAMP_S * rate);
    this.maxGap = Math.round(RING_MAX_GAP_S * rate);
    this.threshold = this.startFrames;
    // one report object, reused (postMessage clones it)
    this.report = {
      t: 'ring.report', gen: 0, stream: 0, consumed: 0, received: 0, ctxAt: 0, flowing: false, drained: false,
      faded: false, starved: false, starves: 0, level: 0, startAt: -1, gain: 0, aim: 1, spilled: 0,
    };
  }

  /** current pre-buffer threshold in frames (tests) */
  get startThreshold(): number {
    return this.threshold;
  }

  message(m: RingIn, currentTime = this.now): void {
    this.now = currentTime;
    switch (m.t) {
      case 'arm': {
        this.stream = m.stream >>> 0;
        this.gen = m.gen;
        this.received = this.consumed = 0;
        this.shift = 0;
        this.active = true;
        this.flowing = this.sealed = this.drained = this.fading = this.faded = this.dipped = false;
        this.starved = false;
        this.starves = 0;
        this.threshold = this.startFrames; // every stream starts on the short pre-buffer (AUDIO §34 item 9)
        this.blocks = 0;
        this.sumSq = this.sumN = 0;
        this.startAt = -1;
        this.spilled = 0;
        // FIX8 #9: every stream fades in from 0 (a stream that drained, or was cut, left the gain at its
        // target, and its successor's first sample would otherwise be a hard edge)
        this.gain = 0;
        this.aim = this.volume;
        this.send();
        return;
      }
      case 'feed':
        this.feed(m.stream >>> 0, m.pos, m.pcm);
        return;
      case 'seal':
        if (m.stream >>> 0 === this.stream && this.active) this.sealed = true;
        return;
      case 'fade':
        if (!this.active || this.fading) return;
        this.fading = true;
        this.dipped = false;
        this.setAim(0);
        return;
      case 'volume': {
        const v = Number.isFinite(m.v) ? Math.min(1, Math.max(0, m.v)) : 1;
        this.volume = v;
        if (!this.fading) this.setAim(this.dipped ? this.dipLevel * v : v);
        return;
      }
      case 'dip': {
        if (this.fading) return;
        const lv = m.v !== undefined && Number.isFinite(m.v) ? Math.min(1, Math.max(0, m.v)) : RING_DIP;
        this.dipped = true;
        this.dipLevel = lv;
        this.dipUntil = this.now + RING_DIP_HOLD_S;
        this.setAim(lv * this.volume);
        return;
      }
      case 'undip':
        this.undip();
        return;
    }
  }

  private undip(): void {
    if (!this.dipped || this.fading) return;
    this.dipped = false;
    this.setAim(this.volume);
  }

  private setAim(v: number): void {
    if (v === this.aim) return;
    this.aim = v;
    this.send();
  }

  private feed(stream: number, pos: number, pcm: Float32Array): void {
    if (stream !== this.stream || !this.active || this.fading || this.sealed) return;
    let from = 0;
    const d = Math.round(pos) - this.shift - this.received;
    if (d > RING_TOLERANCE) {
      // a gap: silence up to the chunk's position (at most 2 s), so later audio stays on its time axis.
      // FIX8 #8: a longer gap is cut to 2 s once; the positions after it move back by the rest, so the
      // next contiguous chunk is not taken for another gap
      const fillN = Math.min(d, this.maxGap);
      this.write(null, 0, fillN);
      this.shift += d - fillN;
    } else if (d < -RING_TOLERANCE) {
      // an overlap: those samples are already in the ring
      from = -d;
      if (from >= pcm.length) return;
    }
    this.write(pcm, from, pcm.length - from);
  }

  /** Writes `n` samples of `src` from `from` (null: silence); what does not fit is dropped. */
  private write(src: Float32Array | null, from: number, n: number): void {
    const room = this.cap - (this.received - this.consumed);
    const m = Math.min(n, room);
    let w = this.received % this.cap;
    for (let i = 0; i < m; i++) {
      this.ring[w] = src ? src[from + i]! : 0;
      if (++w === this.cap) w = 0;
    }
    this.received += m;
    if (m < n) this.spilled += n - m;
  }

  /** Fills `out` (one render quantum or less) at context time `currentTime` (seconds). */
  process(out: Float32Array, currentTime: number): void {
    this.now = currentTime;
    const L = out.length;
    if (this.dipped && !this.fading && currentTime >= this.dipUntil) this.undip();
    let n = 0;
    let dry = false;
    if (this.active) {
      const avail = this.received - this.consumed;
      if (!this.flowing && avail > 0 && (avail >= this.threshold || this.sealed)) this.flowing = true;
      if (this.flowing) {
        n = Math.min(L, avail);
        let r = this.consumed % this.cap;
        let g = this.gain;
        const aim = this.aim;
        const step = this.gainStep;
        let sq = 0;
        // FIX8 #9: an open stream about to run dry fades down over its last 15 ms, so an underrun does not
        // cut the sound in one sample (more audio in time: the gain ramps back up at the same rate)
        const tail = this.sealed ? Infinity : avail - 1;
        for (let i = 0; i < n; i++) {
          const lim = (tail - i) * step;
          if (g > lim) g = Math.max(0, lim);
          const s = this.ring[r]! * g;
          out[i] = s;
          sq += s * s;
          if (++r === this.cap) r = 0;
          g = g < aim ? Math.min(aim, g + step) : g > aim ? Math.max(aim, g - step) : g;
        }
        this.gain = g;
        this.sumSq += sq;
        if (n > 0 && this.startAt < 0) this.startAt = currentTime;
        this.consumed += n;
        if (n < L && !this.sealed) {
          // underrun: silence, and wait for the longer pre-buffer
          this.starved = true;
          this.starves++;
          this.flowing = false;
          dry = true;
          this.threshold = this.refillFrames;
        }
      }
      this.sumN += L;
    }
    for (let i = n; i < L; i++) out[i] = 0;
    // the ramp goes on through silence while fading (so a fade-out always reaches 0) and through an
    // underrun; a stream waiting for its pre-buffer keeps its gain, so its first sample still fades in
    const rest = this.fading || n > 0 ? (L - n) * this.gainStep : 0;
    if (this.gain < this.aim) this.gain = Math.min(this.aim, this.gain + rest);
    else if (this.gain > this.aim) this.gain = Math.max(this.aim, this.gain - rest);
    if (dry) this.gain = 0; // FIX8 #9: playback after an underrun starts on the ramp again

    if (this.active && this.sealed && !this.drained && this.consumed >= this.received) {
      this.drained = true;
      this.active = false;
      this.flowing = false;
      this.fading = false;
      this.send(currentTime + L / this.rate);
      return;
    }
    if (this.fading && this.gain === 0) {
      // fade-out done: drop the rest, freeze what was played
      this.fading = false;
      this.active = false;
      this.flowing = false;
      this.sealed = false;
      this.faded = true;
      this.received = this.consumed;
      this.send(currentTime + L / this.rate);
      this.stream = 0;
      return;
    }
    if (this.active && ++this.blocks % RING_REPORT_QUANTA === 0) this.send(currentTime + L / this.rate);
  }

  private send(at = this.now): void {
    const r = this.report;
    r.gen = this.gen;
    r.stream = this.stream;
    r.consumed = this.consumed;
    r.received = this.received;
    r.ctxAt = at;
    r.flowing = this.flowing;
    r.drained = this.drained;
    r.faded = this.faded;
    r.starved = this.starved;
    r.starves = this.starves;
    r.level = this.sumN > 0 ? Math.sqrt(this.sumSq / this.sumN) : 0;
    r.startAt = this.startAt;
    r.gain = this.gain;
    r.aim = this.aim;
    r.spilled = this.spilled;
    this.starved = false;
    this.sumSq = this.sumN = 0;
    this.post(r);
  }
}

// ---------------------------------------------------------------- the processor (worklet scope only)

interface WorkletScope {
  AudioWorkletProcessor?: new () => { readonly port: MessagePort };
  registerProcessor?: (name: string, ctor: unknown) => void;
  sampleRate?: number;
  currentTime?: number;
}
const scope = globalThis as unknown as WorkletScope;

if (typeof scope.AudioWorkletProcessor === 'function' && typeof scope.registerProcessor === 'function') {
  const Base = scope.AudioWorkletProcessor;
  class RingProcessor extends Base {
    private readonly core: RingCore;
    constructor() {
      super();
      this.core = new RingCore(scope.sampleRate ?? 48000, (r) => this.port.postMessage(r));
      this.port.onmessage = (e: MessageEvent<RingIn>) => this.core.message(e.data, scope.currentTime ?? 0);
    }
    process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
      const out = outputs[0]?.[0];
      if (out) this.core.process(out, scope.currentTime ?? 0);
      return true;
    }
  }
  scope.registerProcessor(RING_NAME, RingProcessor);
}
