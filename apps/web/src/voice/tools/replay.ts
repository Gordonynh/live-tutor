// Offline replay of a recording through the uplink (WP7-A, docs/V05-ARCH.md §9.3): WAV → (tap.worklet's
// Decimator when not 16 kHz) → 512-sample frames → frames.ts step() → a timeline of gate states,
// openings, closings and what audio would have gone up. No browser, no timers, no network; used by
// the uplink tests (fixtures/audio/) and by the CLI `node src/voice/tools/replay-uplink.mjs <wav>`.
//
// Privacy: works on buffers in memory only and never writes audio anywhere. Point it at the synthetic
// clips in fixtures/audio/ or at your own (adult) recording; do not feed it lesson audio of students.
import { Decimator, FRAME_SAMPLES } from '../uplink/tap.worklet';
import {
  createUplink, forceOpen, step, type Action, type GateState, type UplinkCtx, type UplinkEnv, type UplinkOptions,
} from '../uplink/frames';

export interface Wav {
  rate: number;
  /** mono PCM16 (the first channel when the file has more) */
  samples: Int16Array;
}

/** Minimal RIFF/WAVE reader: PCM 16-bit, any rate, first channel. */
export function readWav(data: ArrayBuffer | Uint8Array): Wav {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const tag = (at: number) => String.fromCharCode(...bytes.subarray(at, at + 4));
  if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE') throw new Error('not a WAV file');
  let at = 12;
  let rate = 0;
  let channels = 0;
  while (at + 8 <= bytes.length) {
    const id = tag(at);
    const size = v.getUint32(at + 4, true);
    const body = at + 8;
    if (id === 'fmt ') {
      if (v.getUint16(body, true) !== 1 || v.getUint16(body + 14, true) !== 16) throw new Error('WAV must be PCM 16-bit');
      channels = v.getUint16(body + 2, true);
      rate = v.getUint32(body + 4, true);
    } else if (id === 'data') {
      if (!rate) throw new Error('WAV data before fmt');
      const n = Math.floor(Math.min(size, bytes.length - body) / 2 / channels);
      const samples = new Int16Array(n);
      for (let i = 0; i < n; i++) samples[i] = v.getInt16(body + i * 2 * channels, true);
      return { rate, samples };
    }
    at = body + size + (size & 1);
  }
  throw new Error('WAV without data');
}

/** 16 kHz frames of a recording: as-is at 16 kHz, else through the worklet's Decimator (128-sample quanta, like a render thread). */
export function toFrames(wav: Wav): Int16Array[] {
  const frames: Int16Array[] = [];
  if (wav.rate === 16000) {
    for (let at = 0; at + FRAME_SAMPLES <= wav.samples.length; at += FRAME_SAMPLES) {
      frames.push(wav.samples.slice(at, at + FRAME_SAMPLES));
    }
    return frames;
  }
  const dec = new Decimator(wav.rate, (f) => frames.push(f));
  const q = new Float32Array(128);
  for (let at = 0; at < wav.samples.length; at += 128) {
    const n = Math.min(128, wav.samples.length - at);
    for (let i = 0; i < n; i++) q[i] = wav.samples[at + i]! / 32768;
    dec.push(n === 128 ? q : q.subarray(0, n));
  }
  return frames;
}

/** Deterministic PRNG (mulberry32) for repeatable noise. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Copies of the frames with white noise at `dbfs` RMS (e.g. −60) added; `gain` scales the original first. */
export function withNoise(frames: Int16Array[], dbfs: number, seed = 1, gain = 1): Int16Array[] {
  const r = rng(seed);
  const amp = 10 ** (dbfs / 20) * Math.sqrt(3) * 32768; // uniform noise of this RMS
  return frames.map((f) => {
    const o = new Int16Array(f.length);
    for (let i = 0; i < f.length; i++) {
      const v = f[i]! * gain + (r() * 2 - 1) * amp;
      o[i] = Math.max(-32768, Math.min(32767, Math.round(v)));
    }
    return o;
  });
}

/** Silence (or noise at `dbfs`) frames. */
export function quietFrames(n: number, dbfs: number | null = null, seed = 7): Int16Array[] {
  const z = Array.from({ length: n }, () => new Int16Array(FRAME_SAMPLES));
  return dbfs === null ? z : withNoise(z, dbfs, seed);
}

/** A tone burst frame sequence (amplitude `amp` of full scale). */
export function toneFrames(n: number, hz: number, amp: number): Int16Array[] {
  const out: Int16Array[] = [];
  for (let k = 0; k < n; k++) {
    const f = new Int16Array(FRAME_SAMPLES);
    for (let i = 0; i < FRAME_SAMPLES; i++) {
      f[i] = Math.round(amp * 32767 * Math.sin((2 * Math.PI * hz * (k * FRAME_SAMPLES + i)) / 16000));
    }
    out.push(f);
  }
  return out;
}

export interface Utterance {
  /** frame index where the gate opened */
  open: number;
  why: 'voice' | 'force';
  preMs: number;
  /** frame index where it closed (null: still open at the end) */
  close: number | null;
  reason: 'end' | 'max' | 'abort' | null;
  /** frame indices of everything sent, in order (pre-roll frames resolved by content) */
  sent: number[];
}

export interface ReplayResult {
  frames: number;
  /** gate state after each frame */
  states: GateState[];
  utterances: Utterance[];
  /** every action with its frame index (meter actions left out) */
  log: Array<{ i: number; a: Exclude<Action, { k: 'meter' }> }>;
  /** levelMeter value per frame */
  meter: number[];
  ctx: UplinkCtx;
}

export interface ReplayOptions {
  uplink?: UplinkOptions;
  /** environment per frame (default: nothing playing) */
  env?: (i: number) => UplinkEnv;
  /** manual interrupt at these frame indices (before the frame is stepped) */
  force?: number[];
  /** called after each step (e.g. to feed a simulated sileroWorker) */
  after?: (i: number, acts: Action[], ctx: UplinkCtx) => void;
}

const sameFrame = (a: Int16Array, b: Int16Array): boolean => {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
};

/**
 * Frame indices (before `before`) of the pre-roll copies `pre`, oldest first: the latest contiguous run
 * of frames equal to them (the usual case; identical silent frames resolve by position), else each
 * frame on its own, searching back (pre-rolls with frames skipped by the echo gate).
 */
function locate(frames: Int16Array[], pre: Int16Array[], before: number): number[] {
  const k = pre.length;
  for (let end = before - 1; end - k + 1 >= 0; end--) {
    let ok = true;
    for (let m = 0; m < k && ok; m++) ok = sameFrame(frames[end - k + 1 + m]!, pre[m]!);
    if (ok) return Array.from({ length: k }, (_, m) => end - k + 1 + m);
  }
  const out: number[] = [];
  let j = before - 1;
  for (let m = k - 1; m >= 0; m--) {
    while (j >= 0 && !sameFrame(frames[j]!, pre[m]!)) j--;
    out.unshift(j--);
  }
  return out;
}

/** Runs the frames through step() and records what the uplink did. */
export function replay(frames: Int16Array[], opts: ReplayOptions = {}): ReplayResult {
  const ctx = createUplink(opts.uplink);
  const res: ReplayResult = { frames: frames.length, states: [], utterances: [], log: [], meter: [], ctx };
  let cur: Utterance | null = null;
  const force = new Set(opts.force ?? []);
  frames.forEach((frame, i) => {
    if (force.has(i)) forceOpen(ctx);
    const acts = step(frame, ctx, opts.env?.(i) ?? { playing: false });
    let pre: Int16Array[] = [];
    const flushPre = () => {
      if (cur && pre.length) cur.sent.push(...locate(frames, pre, i));
      pre = [];
    };
    for (const a of acts) {
      if (a.k === 'meter') {
        res.meter.push(a.level);
        continue;
      }
      res.log.push({ i, a });
      if (a.k === 'send' && a.pre) {
        pre.push(a.pcm);
        continue;
      }
      flushPre();
      if (a.k === 'open') {
        cur = { open: i, why: a.why, preMs: a.preMs, close: null, reason: null, sent: [] };
        res.utterances.push(cur);
      } else if (a.k === 'send' && cur) {
        cur.sent.push(i);
      } else if (a.k === 'close' && cur) {
        cur.close = i;
        cur.reason = a.reason;
        cur = null;
      }
    }
    flushPre();
    opts.after?.(i, acts, ctx);
    res.states.push(ctx.gate.state);
  });
  return res;
}

/** Compact one-line-per-change timeline for the CLI. */
export function timeline(res: ReplayResult): string[] {
  const out: string[] = [];
  let last: GateState | null = null;
  res.states.forEach((s, i) => {
    if (s !== last) out.push(`${String(i * 32).padStart(6)} ms  frame ${String(i).padStart(4)}  gate ${s}`);
    last = s;
  });
  for (const { i, a } of res.log) {
    if (a.k === 'send' || a.k === 'vad') continue;
    const extra = a.k === 'open' ? ` ${a.why} pre_ms=${a.preMs}` : a.k === 'close' ? ` ${a.reason}` : a.k === 'detector' ? ` ${a.kind}` : '';
    out.push(`${String(i * 32).padStart(6)} ms  frame ${String(i).padStart(4)}  ${a.k}${extra}`);
  }
  return out.sort((a, b) => parseInt(a, 10) - parseInt(b, 10));
}
