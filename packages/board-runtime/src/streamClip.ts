// streamClip.ts (docs/V05-ARCH.md §5.7, §6.1, §6.6; AUDIO §20, §21, §25): the main-thread side of streamed
// live answers. Binary frames of `/ws/session` (8-byte big-endian header: `stream` u32, `sample0` u32, then
// PCM16LE mono 24 kHz, docs/handoff/V08-0.md §7.3) are parsed here, kept per stream, and handed to
// `ring.worklet.ts` one stream at a time:
//
//   live.utt{stream}  → open(stream)       collect the stream's frames (frames of streams not opened are dropped)
//   binary frame      → push / feedFrame   keep; when it is the stream playing, convert and send at once
//   (player)          → play(stream, ms)   arm the ring (pre-buffer reset per stream) and send what is kept,
//                                          from `ms` into the sentence (a resumed sentence picks up where
//                                          the student stopped hearing it)
//   live.sealed       → seal(stream)       no more frames; the ring plays out what is left, then drains
//   halt / pause      → fadeOut()          15 ms fade, the frames played are frozen at once
//   cancel            → drop / stop        forget a stream's audio (in memory only; nothing is written anywhere)
//
// Rates: the ring runs at the AudioContext's rate. When that is not 24 kHz, every stream goes through
// `resample4` here; gaps and overlaps are then settled on the 24 kHz positions before resampling (same
// rule as the ring: ± 8 samples tolerance, at most 2 s of silence), so the ring receives a contiguous
// stream. At equal rates the ring settles them itself.
//
// Flow: at most 28 s ahead of what has been played sit in the ring (30 s ring, 2 s spare); the rest waits
// here and is sent as reports come in, so a server that synthesises much faster than real time never
// overflows the ring.
//
// Clock: `playedMs()` is the `ExternalTime` of `AudioClock.follow` (§5.7): frames played according to the
// last report, extrapolated with the context clock only while the ring is sounding and never past what it
// holds, so the board waits through the pre-buffer and through underruns.
import { QUANTUM, RING_MAX_GAP_S, RING_NAME, RING_NODE_OPTIONS, RING_SECONDS, RING_TOLERANCE, RingCore, type RingIn, type RingReport } from './ring.worklet';
import { resample4, type Resample4State } from './resample';

/** Sample rate of streamed answers (contracts.session STREAM_RATE). */
export const STREAM_RATE = 24000;
/** Header bytes of a downlink audio frame. */
export const STREAM_HEADER_BYTES = 8;
/** Largest PCM payload of one frame, bytes (1 s at 24 kHz). */
export const STREAM_MAX_PAYLOAD = 48000;
/** Spare room kept in the ring, seconds: the main thread sends at most RING_SECONDS − this ahead. */
export const STREAM_SPARE_S = 2;
/** History of output levels kept for the echo reference, seconds. */
export const STREAM_LEVEL_HISTORY_S = 4;

/** One parsed downlink audio frame. */
export interface StreamFrame {
  stream: number;
  sample0: number;
  pcm: Int16Array;
}

/**
 * Parses a downlink audio frame; null for a bad one (short header, stream 0, empty / odd / too long
 * payload). The PCM is copied out, so the frame's buffer is not kept.
 */
export function unpackStreamFrame(data: ArrayBuffer | ArrayBufferView): StreamFrame | null {
  const buf = data instanceof ArrayBuffer ? new Uint8Array(data) : new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  const n = buf.byteLength - STREAM_HEADER_BYTES;
  if (n < 2 || n > STREAM_MAX_PAYLOAD || n % 2) return null;
  const v = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  const stream = v.getUint32(0, false);
  const sample0 = v.getUint32(4, false);
  if (stream === 0) return null;
  const pcm = new Int16Array(n / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = v.getInt16(STREAM_HEADER_BYTES + 2 * i, true);
  return { stream, sample0, pcm };
}

/** Builds a downlink audio frame (tests and mocks; the server's twin is contracts.session.pack_stream_frame). */
export function packStreamFrame(stream: number, sample0: number, pcm: Int16Array): ArrayBuffer {
  const out = new ArrayBuffer(STREAM_HEADER_BYTES + pcm.length * 2);
  const v = new DataView(out);
  v.setUint32(0, stream >>> 0, false);
  v.setUint32(4, sample0 >>> 0, false);
  for (let i = 0; i < pcm.length; i++) v.setInt16(STREAM_HEADER_BYTES + 2 * i, pcm[i]!, true);
  return out;
}

/** The ring as the main thread sees it: messages in, reports out. */
export interface RingPort {
  post(m: RingIn, transfer?: Transferable[]): void;
  onReport: ((r: RingReport) => void) | null;
}

/**
 * The real ring: loads the worklet module from `url` and connects the node to `dest` (default: the
 * context's destination). Messages posted before the module is loaded wait and are sent in order.
 * `ready` resolves to false when the module cannot be loaded (streaming then stays off).
 */
export function ringPort(ctx: BaseAudioContext, url: string, dest?: AudioNode): { port: RingPort; ready: Promise<boolean> } {
  const queue: [RingIn, Transferable[]][] = [];
  let node: AudioWorkletNode | null = null;
  let failed = false;
  const port: RingPort = {
    onReport: null,
    post(m, transfer = []) {
      if (node) node.port.postMessage(m, transfer);
      else if (!failed) queue.push([m, transfer]);
    },
  };
  const ready = (async () => {
    try {
      await ctx.audioWorklet.addModule(url);
      node = new AudioWorkletNode(ctx, RING_NAME, RING_NODE_OPTIONS);
      node.port.onmessage = (e: MessageEvent<RingReport>) => port.onReport?.(e.data);
      node.connect(dest ?? ctx.destination);
      for (const [m, tr] of queue) node.port.postMessage(m, tr);
      queue.length = 0;
      return true;
    } catch {
      failed = true;
      queue.length = 0;
      return false;
    }
  })();
  return { port, ready };
}

/**
 * The ring rendered in-process, quantum by quantum, the way an OfflineAudioContext renders a worklet:
 * messages take effect at the current render time, reports arrive synchronously (cloned, as postMessage
 * would). For tests and offline measurements.
 */
export class OfflineRing implements RingPort {
  onReport: ((r: RingReport) => void) | null = null;
  readonly core: RingCore;
  /** render time, seconds (the worklet's currentTime) */
  time = 0;
  constructor(readonly rate: number) {
    this.core = new RingCore(rate, (r) => this.onReport?.({ ...r }));
  }
  post(m: RingIn): void {
    this.core.message(m.t === 'feed' ? { ...m, pcm: m.pcm.slice() } : m, this.time);
  }
  /** Renders `frames` (rounded up to whole quanta); returns the samples. */
  render(frames: number): Float32Array {
    const q = Math.ceil(frames / QUANTUM);
    const out = new Float32Array(q * QUANTUM);
    const block = new Float32Array(QUANTUM);
    for (let i = 0; i < q; i++) {
      this.core.process(block, this.time);
      out.set(block, i * QUANTUM);
      this.time += QUANTUM / this.rate;
    }
    return out;
  }
  /** Renders until `t` seconds of render time. */
  renderTo(t: number): Float32Array {
    return this.render(Math.max(0, Math.round((t - this.time) * this.rate)));
  }
}

/** What `AudioClock.follow` reads (clock.ts `ExternalTime`). */
export interface PlayedSource {
  playedMs(): number;
}

interface Kept {
  chunks: { sample0: number; pcm: Int16Array }[];
  sealed: boolean;
  /** ms played when the stream drained (from the start of the sentence); null before */
  drainedMs: number | null;
  /** some audio arrived */
  heard: boolean;
}

export interface StreamClipOptions {
  /** the AudioContext's (and so the ring's) sample rate */
  rate: number;
  /** rate of the streams, default 24000 */
  streamRate?: number;
  /** the AudioContext's currentTime, seconds */
  ctxTime: () => number;
}

export class StreamClip implements PlayedSource {
  readonly rate: number;
  readonly streamRate: number;
  private readonly ctxTime: () => number;
  private readonly kept = new Map<number, Kept>();
  /** stream armed in the ring; 0 = none */
  private cur = 0;
  private gen = 0;
  /** ms into the sentence the ring was armed at */
  private fromMs = 0;
  private fromSrc = 0;
  private last: RingReport | null = null;
  private frozen: number | null = null;
  private queue: { pos: number; pcm: Float32Array }[] = [];
  private posted = 0;
  private sealPending = false;
  private resampler: Resample4State | null = null;
  private srcNext = 0;
  private outPos = 0;
  private levels: { at: number; v: number }[] = [];
  /** frames of streams nobody opened (an interrupted answer's audio still in flight) */
  dropped = 0;
  /** underruns over the whole lesson */
  starves = 0;
  /** called after every report of the current stream (the player redraws on drain) */
  onChange: (() => void) | null = null;

  constructor(
    private readonly port: RingPort,
    opts: StreamClipOptions,
  ) {
    this.rate = opts.rate;
    this.streamRate = opts.streamRate ?? STREAM_RATE;
    this.ctxTime = opts.ctxTime;
    port.onReport = (r) => this.report(r);
  }

  /** Starts keeping the frames of `stream` (`live.utt` with `stream`). False for 0 or a stream already open. */
  open(stream: number): boolean {
    if (!(stream > 0) || this.kept.has(stream)) return false;
    this.kept.set(stream, { chunks: [], sealed: false, drainedMs: null, heard: false });
    return true;
  }

  has(stream: number): boolean {
    return this.kept.has(stream);
  }

  /** Some audio of `stream` has arrived. */
  heard(stream: number): boolean {
    return !!this.kept.get(stream)?.heard;
  }

  /** `stream` is sealed: no more frames will be kept (`live.sealed`, or the answer ended without one). */
  sealed(stream: number): boolean {
    return !!this.kept.get(stream)?.sealed;
  }

  /**
   * ms of `stream` that has arrived, from the start of the sentence to the end of its furthest chunk (0 when
   * nothing has). FIX8 #1: the length a stream cancelled without `live.sealed` is sealed at.
   */
  receivedMs(stream: number): number {
    const k = this.kept.get(stream);
    if (!k) return 0;
    let end = 0;
    for (const c of k.chunks) end = Math.max(end, c.sample0 + c.pcm.length);
    return (end / this.streamRate) * 1000;
  }

  /** The stream armed in the ring (0 = none). */
  get current(): number {
    return this.cur;
  }

  /** A binary frame from the session; false when it is bad or belongs to no open stream (dropped). */
  feedFrame(data: ArrayBuffer | ArrayBufferView): boolean {
    const f = unpackStreamFrame(data);
    return !!f && this.push(f.stream, f.sample0, f.pcm);
  }

  /** One chunk of `stream` at `sample0`; false when the stream is not open or already sealed. */
  push(stream: number, sample0: number, pcm: Int16Array): boolean {
    const k = this.kept.get(stream);
    if (!k || k.sealed) {
      this.dropped++;
      return false;
    }
    k.chunks.push({ sample0, pcm });
    k.heard = true;
    if (stream === this.cur) {
      this.enqueue(sample0, pcm);
      this.pump();
    }
    return true;
  }

  /** No more frames for `stream` (`live.sealed`). */
  seal(stream: number): void {
    const k = this.kept.get(stream);
    if (!k || k.sealed) return;
    k.sealed = true;
    if (stream === this.cur) this.sealCurrent();
  }

  /**
   * Plays `stream` from `fromMs` into the sentence: arms the ring (a fresh 60 ms pre-buffer) and sends what
   * has arrived. Another stream armed before is cut (no fade: the caller fades first when it was sounding).
   */
  play(stream: number, fromMs = 0): boolean {
    const k = this.kept.get(stream);
    if (!k) return false;
    this.gen++;
    this.cur = stream;
    this.fromMs = Math.max(0, fromMs);
    this.fromSrc = Math.round((this.fromMs * this.streamRate) / 1000);
    this.last = null;
    this.frozen = null;
    this.queue = [];
    this.posted = 0;
    this.sealPending = false;
    this.resampler = this.streamRate !== this.rate ? resample4(this.streamRate, this.rate) : null;
    this.srcNext = this.fromSrc;
    this.outPos = 0;
    if (k.drainedMs !== null && this.fromMs < k.drainedMs) k.drainedMs = null;
    this.port.post({ t: 'arm', stream, gen: this.gen });
    for (const c of k.chunks) this.enqueue(c.sample0, c.pcm);
    if (k.sealed) this.sealCurrent();
    this.pump();
    return true;
  }

  /** The stream has been played to its end (sealed and drained). */
  drained(stream: number): boolean {
    return this.kept.get(stream)?.drainedMs != null;
  }

  /** ms of `stream` played when it drained (from the start of the sentence); null before. */
  drainedMs(stream: number): number | null {
    return this.kept.get(stream)?.drainedMs ?? null;
  }

  /**
   * ms of the current stream handed to the audio device since `play` (not counting the `fromMs` it was
   * armed at): from the last report, extrapolated while the ring sounds, never beyond what it holds;
   * frozen at a fade-out. 0 before the first report.
   */
  playedMs(): number {
    return (this.playedFrames() / this.rate) * 1000;
  }

  private playedFrames(): number {
    if (this.frozen !== null) return this.frozen;
    const r = this.last;
    if (!r) return 0;
    if (!r.flowing || r.drained || r.faded) return r.consumed;
    const ex = r.consumed + Math.max(0, this.ctxTime() - r.ctxAt) * this.rate;
    return Math.min(ex, r.received);
  }

  /** Fades the current stream out over 15 ms; what was played is frozen now. */
  fadeOut(): void {
    if (!this.cur) return;
    this.frozen = this.playedFrames();
    this.cur = 0;
    this.queue = [];
    this.sealPending = false;
    this.gen++;
    this.port.post({ t: 'fade' });
  }

  /** Forgets `stream` (an answer sentence that will not play); fades it out when it is the one playing. */
  drop(stream: number): void {
    if (stream === this.cur) this.fadeOut();
    this.kept.delete(stream);
  }

  /** Fades out whatever plays and forgets every stream. */
  stop(): void {
    this.fadeOut();
    this.kept.clear();
  }

  /** The learner's volume (0..1). */
  setVolume(v: number): void {
    this.port.post({ t: 'volume', v });
  }

  /** The student may be speaking: 0.2 (or `level`) × volume, recovers by itself after 0.8 s. */
  dip(level?: number): void {
    this.port.post(level === undefined ? { t: 'dip' } : { t: 'dip', v: level });
  }

  undip(): void {
    this.port.post({ t: 'undip' });
  }

  /**
   * RMS output level of the ring around context time `t` (seconds): the report whose interval (the 4
   * quanta before it) holds `t`; 0 when nothing streamed was sounding then.
   */
  levelAt(t: number): number {
    const span = (4 * QUANTUM) / this.rate;
    for (const e of this.levels) if (e.at >= t) return e.at - span <= t + 1e-9 ? e.v : 0;
    return 0;
  }

  /** frames sent to the ring and not yet played, plus those waiting here (diagnostics) */
  get bufferedMs(): number {
    const waiting = this.queue.reduce((s, c) => s + c.pcm.length, 0);
    return (Math.max(0, this.posted + waiting - this.playedFrames()) / this.rate) * 1000;
  }

  // ---------------------------------------------------------------- inside

  private enqueue(sample0: number, pcm: Int16Array): void {
    let s0 = sample0;
    let x: Int16Array = pcm;
    // only what lies at or after the point the sentence is played from
    if (s0 + x.length <= this.fromSrc) return;
    if (s0 < this.fromSrc) {
      x = x.subarray(this.fromSrc - s0);
      s0 = this.fromSrc;
    }
    const r = this.resampler;
    if (!r) {
      const f = new Float32Array(x.length);
      for (let i = 0; i < x.length; i++) f[i] = x[i]! / 32768;
      this.queue.push({ pos: s0 - this.fromSrc, pcm: f });
      return;
    }
    // resampled: settle gaps / overlaps on the stream's own positions, then convert contiguously
    const d = s0 - this.srcNext;
    if (d > RING_TOLERANCE) {
      const zeros = Math.min(d, Math.round(RING_MAX_GAP_S * this.streamRate));
      this.out(r.push(new Float32Array(zeros)));
      // FIX8 #8: the whole gap is passed over (only 2 s of it is played as silence), so the chunks after it
      // are contiguous again
      this.srcNext += d;
    } else if (d < -RING_TOLERANCE) {
      if (-d >= x.length) return;
      x = x.subarray(-d);
    }
    this.srcNext += x.length;
    this.out(r.push(x));
  }

  private out(f: Float32Array): void {
    if (!f.length) return;
    this.queue.push({ pos: this.outPos, pcm: f });
    this.outPos += f.length;
  }

  private sealCurrent(): void {
    if (this.resampler) this.out(this.resampler.flush());
    this.sealPending = true;
    this.pump();
  }

  private pump(): void {
    if (!this.cur) return;
    const lead = (RING_SECONDS - STREAM_SPARE_S) * this.rate;
    const played = this.playedFrames();
    while (this.queue.length) {
      const c = this.queue[0]!;
      if (this.posted - played + c.pcm.length > lead) break;
      this.queue.shift();
      this.posted += c.pcm.length;
      this.port.post({ t: 'feed', stream: this.cur, pos: c.pos, pcm: c.pcm }, [c.pcm.buffer]);
    }
    if (this.sealPending && !this.queue.length) {
      this.sealPending = false;
      this.port.post({ t: 'seal', stream: this.cur });
    }
  }

  private report(r: RingReport): void {
    if (r.gen !== this.gen || r.stream !== this.cur) return;
    this.last = r;
    if (r.starved) this.starves++;
    const levels = this.levels;
    levels.push({ at: r.ctxAt, v: r.level });
    const old = r.ctxAt - STREAM_LEVEL_HISTORY_S;
    if (levels[0]!.at < old) this.levels = levels.filter((e) => e.at >= old);
    if (r.drained) {
      const k = this.kept.get(this.cur);
      if (k) k.drainedMs = this.fromMs + (r.consumed / this.rate) * 1000;
    }
    this.pump();
    this.onChange?.();
  }
}
