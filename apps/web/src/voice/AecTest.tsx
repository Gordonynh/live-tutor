// /aec-test (docs/V05-ARCH.md §6.4, §9.3 WP7-G): field test of the acoustic echo gate on a laptop's own
// loudspeakers. The numbers it exports decide whether the `vad` setting may default to on
// (docs/AEC-RESULT.md has the procedure, in Chinese, for the person running it).
//
// What runs here is the v0.7 page pipeline, not a copy of it:
//   microphone (getUserMedia, echoCancellation as chosen) → uplink/tap.worklet.ts (16 kHz, 512-sample
//   frames) → uplink/levelVad.ts (`onset` / `voiced` / `quiet`) → echo gate → bargeVerdict.ts
//   (allow / echo / reject) → dip to 0.2 or halt (15 ms fade), then the gate's recheck after the halt.
// The echo gate is `EchoGate` from echoGate.ts (WP7-C) with the lessons' per-device store
// (`lt.echoGate`), driven through `wrapEchoGate`; `?gate=fallback` swaps in `fallbackEchoGate`, a plain
// reading of §6.4 items 1–5, for comparison (the export says which one ran, `parts.echoGate`). The
// tutor's voice is played the way the lesson player plays it (an AudioContext and an
// AudioBufferSourceNode), and the reference is exact: the 32 ms RMS envelope of the decoded buffer at
// the position the speaker sounds at a given moment, times the gain at that moment (§6.4 item 1).
//
// The test (all lengths can be changed in the address, see `planFromQuery`):
//   warm   20 s  the tutor plays, the tester is silent: the gate learns the coupling and the delay
//   quiet 300 s  still silent: every halt is a false trigger, every dip an audible false dip
//   talk   20 ×  a cue「现在说话」every 7 s: the tester says a short sentence at normal volume; a halt
//                within 3.5 s of the cue is a hit, no halt is a miss
//   first   5 ×  the playback stops, the gate is rebuilt from what was saved for this output device (as
//                in a new lesson), the playback starts and the cue comes 0.3 s later: the first sentence
//                of a lesson must be interruptible (§6.4 item 4)
//   soft    5 ×  like talk, spoken softly (for information, not part of the verdict)
//
// Privacy (§6.9): raw audio exists only in the worklet's message for one frame; this page keeps one
// number per frame (its RMS). The export holds levels, counts and timings, never audio or text.

import { useEffect, useRef, useState } from 'react';
import { bargeVerdict } from './bargeVerdict';
import { ECHO_STORE_KEY, EchoGate, localEchoStore, outputKey, type EchoStore } from './echoGate';
import { frameRms, LevelVad } from './uplink/levelVad';
import { FRAME_MS, PRE_FRAMES } from './uplink/preRoll';
import { FrameClock } from './uplink/clock';
import { TAP_NAME, TAP_NODE_OPTIONS, TAP_RATE } from './uplink/tap.worklet';

// ---- constants -------------------------------------------------------------------------------

/** a cue stays on screen this long */
const CUE_SHOW_MS = 2500;
/** a halt this soon after a cue is a hit */
const CUE_WINDOW_MS = 3500;
/** the first cue of talk / soft comes this long after the phase starts */
const CUE_LEAD_MS = 1500;
/** a cue waits until the tutor has been audible this long again (after a halt) */
const CUE_AFTER_PLAY_MS = 500;
/** after a halt the test resumes the tutor this much later (the recheck runs in between) */
const RESUME_MS = 1500;
/** a voice that has not been let through after 608 ms is "blocked" (§6.4 item 9) */
const BLOCKED_MS = 608;
/** dip level and its timing (§6.4 item 6) */
const DIP = 0.2;
const DIP_HOLD_MS = 800;
const DIP_MAX_MS = 1000;
/** first: silence before each round and the cue's delay after the tutor starts */
const FIRST_PAUSE_MS = 2000;
const FIRST_CUE_MS = 300;

/** echo gate (§6.4 items 1–5); LEARN_MIN_REF and the 512-ratio ring follow the spec */
export const GATE = {
  floor: 0.004,
  margin: 1.2,
  pct: 0.75,
  learnMinRef: 0.01,
  ratios: 512,
  minRatios: 32,
  window: 16,
  confirm: 10,
  dipOk: 2,
  alignFrames: Math.round(2000 / FRAME_MS), // 62: the first 2 s of each playback
  maxLag: Math.floor(300 / FRAME_MS), // 9 frames ≤ 300 ms
  minCorr: 0.3,
  recheckSkip: 5,
  recheckFrames: 10,
  recheckRatio: 0.3,
  bump: 1.25,
} as const;

export type Phase = 'warm' | 'quiet' | 'talk' | 'first' | 'soft';
export const PHASES: readonly Phase[] = ['warm', 'quiet', 'talk', 'first', 'soft'];
const PHASE_LABEL: Record<Phase, string> = { warm: '标定', quiet: '安静', talk: '插话', first: '第一句', soft: '小声' };

export interface Plan {
  warmS: number;
  quietS: number;
  /** talk cues */
  cues: number;
  gapS: number;
  /** first-sentence rounds */
  firstN: number;
  /** soft cues */
  softN: number;
}
export const DEFAULT_PLAN: Plan = { warmS: 20, quietS: 300, cues: 20, gapS: 7, firstN: 5, softN: 5 };

/** `?warm=20&quiet=300&cues=20&gap=7&first=5&soft=5` (0 skips a phase) */
export function planFromQuery(search: string): Plan {
  const q = new URLSearchParams(search);
  const num = (key: string, fallback: number, min: number, max: number) => {
    const raw = q.get(key);
    const v = raw === null || raw === '' ? NaN : Number(raw);
    return Number.isFinite(v) ? Math.min(max, Math.max(min, v)) : fallback;
  };
  return {
    warmS: num('warm', DEFAULT_PLAN.warmS, 0, 120),
    quietS: num('quiet', DEFAULT_PLAN.quietS, 0, 1800),
    cues: Math.round(num('cues', DEFAULT_PLAN.cues, 0, 100)),
    gapS: num('gap', DEFAULT_PLAN.gapS, 4, 30),
    firstN: Math.round(num('first', DEFAULT_PLAN.firstN, 0, 20)),
    softN: Math.round(num('soft', DEFAULT_PLAN.softN, 0, 50)),
  };
}

// ---- small helpers ---------------------------------------------------------------------------

export function quantile(xs: ArrayLike<number>, q: number): number | null {
  if (!xs.length) return null;
  const s = Float64Array.from(xs as ArrayLike<number>).sort();
  return s[Math.min(s.length - 1, Math.max(0, Math.floor(q * s.length)))]!;
}

const db = (ratio: number) => 20 * Math.log10(Math.max(ratio, 1e-9));
const round = (x: number | null, digits = 1) => (x === null || !Number.isFinite(x) ? null : Number(x.toFixed(digits)));
const sig = (x: number) => (x === 0 ? 0 : Number(x.toPrecision(3)));

/** 32-bit FNV-1a, hex: the output device is remembered by a hash of its label, never the label (§6.4 item 4) */
export function labelHash(label: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < label.length; i++) {
    h ^= label.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}

/** headset-like output names: the acoustic gate is skipped there (§6.4 item 7), and this test is meaningless */
export const HEADSET = /headphone|headset|earphone|earbud|airpods|buds|耳机|耳麦/i;

/** RMS per 32 ms of the mono mix of `channels` at `rate`: the exact reference of §6.4 item 1 */
export function envelopeOf(channels: Float32Array[], rate: number, frameMs = FRAME_MS): Float32Array {
  const len = channels[0]?.length ?? 0;
  const hop = Math.max(1, Math.round((rate * frameMs) / 1000));
  const out = new Float32Array(Math.ceil(len / hop));
  const n = channels.length || 1;
  for (let f = 0; f < out.length; f++) {
    let s = 0;
    const a = f * hop;
    const b = Math.min(len, a + hop);
    for (let i = a; i < b; i++) {
      let v = 0;
      for (const ch of channels) v += ch[i]!;
      v /= n;
      s += v * v;
    }
    out[f] = b > a ? Math.sqrt(s / (b - a)) : 0;
  }
  return out;
}

/** Pearson correlation of mic[i] with ref[i - lag] over the overlap; the lag in frames with the highest value */
export function bestLag(mic: ArrayLike<number>, ref: ArrayLike<number>, maxLag: number): { lag: number; corr: number } {
  let best = { lag: 0, corr: -Infinity };
  const n = Math.min(mic.length, ref.length);
  for (let lag = 0; lag <= maxLag && lag < n - 2; lag++) {
    let sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0;
    const m = n - lag;
    for (let i = lag; i < n; i++) {
      const x = mic[i]!;
      const y = ref[i - lag]!;
      sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y;
    }
    const vx = sxx - (sx * sx) / m;
    const vy = syy - (sy * sy) / m;
    const corr = vx > 0 && vy > 0 ? (sxy - (sx * sy) / m) / Math.sqrt(vx * vy) : 0;
    if (corr > best.corr) best = { lag, corr };
  }
  return best;
}

// ---- echo gate seam --------------------------------------------------------------------------

/** One frame as the page hands it to a gate. */
export interface GateFrame {
  mic: number;
  /** exact reference now (× gain) */
  ref: number;
  /** ms, monotonic (performance.now() on the page) */
  at: number;
  /** levelVad says voice */
  voiced: boolean;
  /** exact reference at any recent time `ms` (× the gain then); absent → `ref` for every time */
  level?: (ms: number) => number | null;
}

/** What the gate says for one frame while the tutor plays. */
export interface GateStep {
  /** this frame is louder than the expected echo */
  hot: boolean;
  /** ≥ 2 hot frames in the window: may dip */
  dipOk: boolean;
  /** ≥ 10 hot frames in the window: a voice */
  confirmed: boolean;
  /** the reference after the delay alignment */
  refAligned: number;
  threshold: number;
  /** the gate's own dip decision, when it makes one (echoGate.ts does, §6.4 item 6) */
  dip?: boolean;
}

/** The echo gate as this page drives it. `wrapEchoGate` maps echoGate.ts (WP7-C) onto it. */
export interface EchoGatePart {
  readonly name: string;
  /** a playback starts: the delay is measured again over its first 2 s */
  start(at: number): void;
  /** the playback stopped */
  stop(at: number): void;
  /** one frame while the tutor plays */
  observe(f: GateFrame): GateStep;
  /** the tutor was halted by a confirmed voice: arm the recheck (the level that opened it, the time) */
  armRecheck(openMic: number, at: number): void;
  /** frames after the halt; returns the verdict once it has one, else null */
  recheck(mic: number): 'echo' | 'voice' | null;
  /** coupling in use (null: not learnt and nothing saved) */
  readonly k: number | null;
  readonly delayMs: number | null;
  /** may judge a frame hot */
  readonly calibrated: boolean;
  /** where the coupling came from */
  readonly source: 'saved' | 'learnt' | 'none';
  /** remember the coupling for this output device */
  save(): void;
}

export interface Saved {
  k: number;
  d: number | null;
  bump: number;
}
export interface GateStore {
  load(): Saved | null;
  save(s: Saved): void;
  clear(): void;
}

/** localStorage under `lt.aecTest.gate.<hash of the output device label>` (the page's own key; see V07-G.md) */
export function localGateStore(deviceHash: string, storage: Storage | null = typeof localStorage === 'undefined' ? null : localStorage): GateStore {
  const key = `lt.aecTest.gate.${deviceHash}`;
  return {
    load() {
      try {
        const v = JSON.parse(storage?.getItem(key) ?? 'null') as Partial<Saved> | null;
        if (!v || !(typeof v.k === 'number' && v.k > 0 && v.k < 10)) return null;
        return { k: v.k, d: typeof v.d === 'number' && v.d >= 0 && v.d <= GATE.maxLag ? Math.round(v.d) : null, bump: typeof v.bump === 'number' && v.bump >= 1 ? v.bump : 1 };
      } catch {
        return null;
      }
    },
    save: (s) => storage?.setItem(key, JSON.stringify(s)),
    clear: () => storage?.removeItem(key),
  };
}

export function memoryGateStore(init: Saved | null = null): GateStore & { value: Saved | null } {
  const box = {
    value: init,
    load: () => (box.value ? { ...box.value } : null),
    save: (s: Saved) => void (box.value = { ...s }),
    clear: () => void (box.value = null),
  };
  return box;
}

/**
 * §6.4 items 1–5 as written: exact reference aligned by a delay measured over the first 2 s of every
 * playback (cross-correlation of the two envelopes, 0–288 ms); coupling = 75th percentile of mic / ref
 * over frames that are not hot and whose reference is ≥ 0.01; threshold = max(0.004, k × ref × 1.2);
 * 10 hot frames in 16 confirm, 2 allow a dip; the coupling and delay are saved per output device; the
 * recheck after a halt multiplies the coupling by 1.25 when the room went quiet with the tutor
 * (mean of 10 frames after skipping 5 < 0.3 × the opening level) and never clears what was learnt.
 */
export function fallbackEchoGate(store: GateStore, opts: { tail?: number } = {}): EchoGatePart {
  // tail (not in §6.4, off by default, `?tail=0.6` on the page): the reference never falls faster than
  // × tail per frame, so the room's reverberation after a loud syllable is expected as echo too
  const tail = Math.min(0.95, Math.max(0, opts.tail ?? 0));
  let held = 0;
  const saved = store.load();
  const ratios = new Float32Array(GATE.ratios);
  let n = 0;
  let w = 0;
  let bump = saved?.bump ?? 1;
  let learntK: number | null = null;
  let d: number | null = saved?.d ?? null;
  const refs = new Float32Array(GATE.maxLag + 1); // last refs, newest at (ri - 1)
  let ri = 0;
  let refCount = 0;
  let align: { mic: number[]; ref: number[] } | null = null;
  const hot = new Uint8Array(GATE.window);
  let hi = 0;
  let hotCount = 0;
  let check: { open: number; seen: number; sum: number } | null = null;

  const k = (): number | null => (n >= GATE.minRatios && learntK !== null ? learntK * bump : saved ? saved.k : null);
  const refBack = (lag: number) => (refCount > lag ? refs[(ri - 1 - lag + refs.length * 2) % refs.length]! : 0);
  const resetWindow = () => {
    hot.fill(0);
    hotCount = 0;
    hi = 0;
  };
  const relearn = () => {
    const s = Float64Array.from(ratios.subarray(0, n)).sort();
    learntK = s[Math.min(n - 1, Math.floor(GATE.pct * n))]!;
  };

  const save = () => {
    const kk = k();
    if (kk !== null) store.save({ k: kk, d, bump });
  };

  return {
    name: tail > 0 ? `fallback+tail${tail}` : 'fallback',
    get k() {
      return k();
    },
    get delayMs() {
      return d === null ? null : d * FRAME_MS;
    },
    get calibrated() {
      return k() !== null;
    },
    get source() {
      return n >= GATE.minRatios ? 'learnt' : saved ? 'saved' : 'none';
    },
    start(_at: number) {
      align = { mic: [], ref: [] };
      refs.fill(0);
      refCount = 0;
      held = 0;
      resetWindow();
      check = null;
    },
    stop(_at: number) {
      align = null;
      resetWindow();
    },
    observe({ mic, ref }) {
      refs[ri] = ref;
      ri = (ri + 1) % refs.length;
      refCount++;
      if (align) {
        align.mic.push(mic);
        align.ref.push(ref);
        if (align.mic.length >= GATE.alignFrames) {
          const best = bestLag(align.mic, align.ref, GATE.maxLag);
          if (best.corr >= GATE.minCorr) {
            if (d === null) {
              // the ratios so far were taken against the window maximum; learn these 2 s again, aligned,
              // so that learning and judging use the same reference
              n = w = 0;
              for (let i = best.lag; i < align.mic.length; i++) {
                const r = align.ref[i - best.lag]!;
                if (r < GATE.learnMinRef) continue;
                ratios[w] = align.mic[i]! / r;
                w = (w + 1) % GATE.ratios;
                if (n < GATE.ratios) n++;
              }
              learntK = null;
              if (n) relearn();
            }
            d = best.lag;
          }
          align = null;
        }
      }
      // until a delay is known, the largest reference over the possible lags (conservative)
      let refAligned = 0;
      if (d !== null) refAligned = refBack(d);
      else for (let lag = 0; lag <= GATE.maxLag; lag++) refAligned = Math.max(refAligned, refBack(lag));
      if (tail > 0) refAligned = held = Math.max(refAligned, held * tail);
      const kk = k();
      const threshold = Math.max(GATE.floor, (kk ?? 0) * refAligned * GATE.margin);
      const isHot = kk !== null && mic >= threshold;
      if (!isHot && refAligned >= GATE.learnMinRef) {
        ratios[w] = mic / refAligned;
        w = (w + 1) % GATE.ratios;
        if (n < GATE.ratios) n++;
        if (n <= GATE.minRatios || w % 8 === 0) relearn();
      }
      hotCount += (isHot ? 1 : 0) - hot[hi]!;
      hot[hi] = isHot ? 1 : 0;
      hi = (hi + 1) % GATE.window;
      return { hot: isHot, dipOk: hotCount >= GATE.dipOk, confirmed: hotCount >= GATE.confirm, refAligned, threshold };
    },
    armRecheck(openMic, _at) {
      check = openMic > 0 ? { open: openMic, seen: 0, sum: 0 } : null;
    },
    recheck(mic) {
      if (!check) return null;
      check.seen++;
      if (check.seen <= GATE.recheckSkip) return null;
      check.sum += mic;
      if (check.seen < GATE.recheckSkip + GATE.recheckFrames) return null;
      const echo = check.sum / GATE.recheckFrames < check.open * GATE.recheckRatio;
      check = null;
      if (echo) {
        bump *= GATE.bump;
        if (saved && n < GATE.minRatios) saved.k *= GATE.bump;
        save();
      }
      return echo ? 'echo' : 'voice';
    },
    save,
  };
}

/**
 * echoGate.ts's `EchoGate` (WP7-C) as an `EchoGatePart`. Its own store and device key are used, so a
 * calibration here is the one the lesson page loads (except with AEC off, see `loadEchoGate`). It makes
 * its own dip decision (`dip`), which the run follows; save() has nothing to do (end() persists).
 */
export function wrapEchoGate(g: EchoGate): EchoGatePart {
  return {
    name: 'echoGate.ts',
    start: (at) => g.begin(at),
    stop: (at) => g.end(at),
    observe: (f) => {
      const level = f.level ?? (() => f.ref);
      const v = g.observe({ mic: f.mic, at: f.at, voiced: f.voiced }, { level });
      const k = g.coupling;
      return {
        hot: v.hot,
        dipOk: v.dipOk,
        confirmed: v.verified,
        refAligned: Number.isFinite(v.echo) && k > 0 ? v.echo / k : 0,
        threshold: v.threshold,
        dip: v.dip,
      };
    },
    armRecheck: (_open, at) => g.halted(at),
    recheck: (mic) => {
      const r = g.recheck(mic);
      return r === 'echo' || r === 'voice' ? r : null;
    },
    save: () => {},
    get k() {
      return g.coupling;
    },
    get delayMs() {
      return g.delayMs;
    },
    get calibrated() {
      return g.calibrated;
    },
    get source() {
      const s = g.snapshot();
      return s.n >= g.k.minRatios ? 'learnt' : s.calibrated ? 'saved' : 'none';
    },
  };
}

/** Removes one device from echoGate.ts's localStorage table (the page's "clear" button). */
export function forgetEchoDevice(device: string, storage: Pick<Storage, 'getItem' | 'setItem'> | null = typeof localStorage === 'undefined' ? null : localStorage): void {
  try {
    const all = JSON.parse(storage?.getItem(ECHO_STORE_KEY) ?? '{}') as Record<string, unknown>;
    if (all && typeof all === 'object' && device in all) {
      delete all[device];
      storage?.setItem(ECHO_STORE_KEY, JSON.stringify(all));
    }
  } catch {
    /* nothing stored */
  }
}

export interface GateChoice {
  make: () => EchoGatePart;
  name: string;
  remark: string;
  /** forget what this choice remembers for the device */
  clear: () => void;
}

/**
 * The gate for this run. Default: echoGate.ts with its store, device = `outputKey(label)`; with
 * browser AEC off the key gets `:noaec`, so the much larger coupling of the no-AEC test never lands in
 * the table the lessons (AEC on) load. `?gate=fallback` (optionally `&tail=0.6`): the page's own §6.4
 * gate under `lt.aecTest.gate.*`.
 */
export function loadEchoGate(search: string, label: string, aec: boolean, store: EchoStore | null = localEchoStore()): GateChoice {
  const q = new URLSearchParams(search);
  if (q.get('gate') === 'fallback') {
    const tail = Number(q.get('tail') ?? '') || 0;
    const gs = localGateStore(labelHash(label) + (aec ? '' : ':noaec'));
    return {
      make: () => fallbackEchoGate(gs, { tail }),
      name: fallbackEchoGate(memoryGateStore(), { tail }).name,
      remark: '地址里指定了 gate=fallback：用的是测试页内置的 §6.4 实现，不能用来定默认值',
      clear: () => gs.clear(),
    };
  }
  const device = outputKey(label) + (aec ? '' : ':noaec');
  return { make: () => wrapEchoGate(new EchoGate({ store, device })), name: 'echoGate.ts', remark: '', clear: () => forgetEchoDevice(device) };
}

// ---- the run: per-frame decisions, the schedule and the tallies (pure, no DOM) ------------------

export interface FrameIn {
  /** ms, monotonic */
  t: number;
  /** RMS of the 32 ms microphone frame (full scale 1) */
  mic: number;
  /** exact reference: envelope at the sounding position × current gain; 0 when silent */
  ref: number;
  /** the tutor is audible */
  playing: boolean;
  /** exact reference at any recent time (for gates that align it themselves) */
  level?: (ms: number) => number | null;
}

export type Act =
  | { k: 'play' }
  | { k: 'stop' }
  | { k: 'gain'; v: number }
  | { k: 'cue'; text: string | null }
  | { k: 'phase'; phase: Phase }
  | { k: 'done' };

export interface PhaseStats {
  /** wall time and audible time in the phase */
  ms: number;
  playMs: number;
  /** levelVad onsets while the tutor played (echo raises them too: the echo gate is what decides) */
  onsets: number;
  dips: number;
  halts: number;
  cues: number;
  hits: number;
  misses: number;
  /** halts outside any cue window (talk, first, soft) */
  strays: number;
  /** voices still not let through 608 ms after their onset */
  blocked: number;
  cueLatency: number[];
  /** first hot frame of the voice → halt (the levelVad onset is no use here: echo keeps it voiced) */
  onsetLatency: number[];
  /** recheck verdicts after halts */
  echoRechecks: number;
  voiceRechecks: number;
  /** mic / aligned ref while playing with ref ≥ 0.01 (warm, quiet): the measured coupling */
  ratios: number[];
  /** per hit / miss: mean mic over the threshold (dB) during the voice in the cue window */
  hitMarginDb: number[];
  missMarginDb: number[];
}

const emptyStats = (): PhaseStats => ({
  ms: 0, playMs: 0, onsets: 0, dips: 0, halts: 0, cues: 0, hits: 0, misses: 0, strays: 0, blocked: 0,
  cueLatency: [], onsetLatency: [], echoRechecks: 0, voiceRechecks: 0, ratios: [], hitMarginDb: [], missMarginDb: [],
});

/** trace flags (one byte per frame) */
export const FLAG = { playing: 1, voiced: 2, hot: 4, dipOk: 8, confirmed: 16, dipped: 32, cue: 64, halt: 128 } as const;

export interface RunParts {
  gate: () => EchoGatePart;
  vad: () => LevelVad;
  /** browser AEC is actually on (for bargeVerdict) */
  aec: boolean;
}

interface Cue {
  at: number;
  hit: boolean;
  hidden: boolean;
  margin: number[];
}

export interface Snapshot {
  phase: Phase | 'done' | null;
  /** seconds left (warm, quiet) or cues / rounds left */
  left: number;
  leftUnit: 's' | '次';
  k: number | null;
  delayMs: number | null;
  calibrated: boolean;
  mic: number;
  ref: number;
  threshold: number;
  floor: number;
  dipped: boolean;
}

export class AecRun {
  readonly stats: Record<Phase, PhaseStats> = { warm: emptyStats(), quiet: emptyStats(), talk: emptyStats(), first: emptyStats(), soft: emptyStats() };
  /** [t ms since start, mic, ref, aligned ref, flags, phase index] per frame */
  readonly rows: number[][] = [];
  gate: EchoGatePart;
  readonly vad: LevelVad;
  /** coupling when the run started and when calibration was first reached */
  readonly startK: number | null;
  readonly startSource: EchoGatePart['source'];
  calibratedAtMs: number | null = null;
  finished = false;

  private readonly order: Phase[];
  private idx = -1;
  private t0 = -1;
  private phaseAt = 0;
  private last: number | null = null;
  private lastFrame: FrameIn | null = null;
  private wasPlaying = false;
  private wantPlay = false;
  private playAsked = -Infinity;
  private playAt = -Infinity;
  private stopAt = -Infinity;
  private firstAudibleAt: number | null = null;
  // barge state
  private onsetAt: number | null = null;
  private blockedDone = false;
  private dipped = false;
  private dipAt = 0;
  private renewAt = 0;
  private dipSpent = false;
  private hotMic: number[] = [];
  /** first hot frame of the current voice, and the last hot frame (onset → halt latency) */
  private hotStartAt: number | null = null;
  private lastHotAt: number | null = null;
  private rechecking = false;
  // schedule state
  private cue: Cue | null = null;
  private shown = 0;
  private nextCueAt = 0;
  private lastClose = 0;
  private round = 0;
  private roundStage: 'pause' | 'wait' | 'live' = 'pause';
  private roundAt = 0;
  private snap: Snapshot = { phase: null, left: 0, leftUnit: 's', k: null, delayMs: null, calibrated: false, mic: 0, ref: 0, threshold: 0, floor: 0, dipped: false };

  constructor(readonly plan: Plan, private readonly parts: RunParts, private readonly trace = true) {
    this.order = PHASES.filter((p) => (p === 'warm' ? plan.warmS : p === 'quiet' ? plan.quietS : p === 'talk' ? plan.cues : p === 'first' ? plan.firstN : plan.softN) > 0);
    this.gate = parts.gate();
    this.vad = parts.vad();
    this.startK = this.gate.k;
    this.startSource = this.gate.source;
  }

  get phase(): Phase | 'done' | null {
    return this.finished ? 'done' : this.idx >= 0 ? this.order[this.idx]! : null;
  }

  snapshot(): Snapshot {
    return { ...this.snap };
  }

  /** Stops early (the tester pressed stop): the phase in progress keeps what it counted. */
  abort(): Act[] {
    if (this.finished) return [];
    const acts: Act[] = [];
    if (this.lastFrame) this.account(this.lastFrame.t);
    this.finish(acts);
    return acts;
  }

  step(f: FrameIn): Act[] {
    const acts: Act[] = [];
    if (this.finished) return acts;
    if (this.t0 < 0) {
      this.t0 = f.t;
      this.last = f.t;
      this.enter(0, f.t, acts);
    }
    const phase = this.phase as Phase;
    const st = this.stats[phase];
    this.account(f.t, f.playing);
    this.lastFrame = f;

    // playback edges
    if (f.playing && !this.wasPlaying) {
      this.gate.start(f.t);
      this.vad.setPlaying(true);
      this.playAt = f.t;
      this.rechecking = false;
      if (this.firstAudibleAt === null) this.firstAudibleAt = f.t;
    }
    if (!f.playing && this.wasPlaying) {
      this.gate.stop(f.t);
      this.vad.setPlaying(false);
      this.stopAt = f.t;
      this.endDip(acts);
      this.onsetAt = null;
    }
    this.wasPlaying = f.playing;

    // detectors
    const edge = this.vad.push(f.mic);
    const voiced = this.vad.talking;
    let g: GateStep = { hot: false, dipOk: false, confirmed: false, refAligned: 0, threshold: 0 };
    let flags = 0;
    if (f.playing) {
      g = this.gate.observe({ mic: f.mic, ref: f.ref, at: f.t, voiced, level: f.level });
      flags |= FLAG.playing;
      if (this.calibratedAtMs === null && this.gate.calibrated && this.firstAudibleAt !== null) this.calibratedAtMs = f.t - this.firstAudibleAt;
      if ((phase === 'warm' || phase === 'quiet') && g.refAligned >= GATE.learnMinRef && st.ratios.length < 20000) st.ratios.push(f.mic / g.refAligned);
      if (g.hot) {
        if (t0Hot(this.lastHotAt, f.t)) this.hotStartAt = f.t;
        this.lastHotAt = f.t;
      }
      this.hotMic.push(g.hot ? f.mic : -1);
      if (this.hotMic.length > GATE.window) this.hotMic.shift();
    } else if (this.rechecking) {
      const r = this.gate.recheck(f.mic);
      if (r) {
        this.rechecking = false;
        if (r === 'echo') st.echoRechecks++;
        else st.voiceRechecks++;
      }
    }
    if (voiced) flags |= FLAG.voiced;
    if (g.hot) flags |= FLAG.hot;
    if (g.dipOk) flags |= FLAG.dipOk;
    if (g.confirmed) flags |= FLAG.confirmed;

    // barge-in: onset → dip → confirm → halt (§6.5), only while the tutor is audible
    if (f.playing) {
      if (edge === 'onset' || (voiced && this.onsetAt === null)) {
        this.onsetAt = f.t;
        this.blockedDone = false;
        this.dipSpent = false;
        st.onsets++;
      }
      if (this.cue && (voiced || g.hot) && g.threshold > 0) this.cue.margin.push(f.mic / g.threshold);
      // bargeVerdict: `allow` lets a confirmed voice halt, `echo` hands it to the echo gate, `reject` holds
      const act = bargeVerdict({ playing: true, vadKind: 'rms', aec: this.parts.aec, sinceUttStartMs: f.t - this.playAt, echoGate: true }).act;
      const halt = voiced && (act === 'allow' || (act === 'echo' && g.confirmed));
      if (halt) {
        flags |= FLAG.halt;
        this.halt(f, st, acts);
      } else if (g.dip !== undefined) {
        // the gate decides the dip itself (echoGate.ts): follow it
        const want = act === 'echo' && g.dip;
        if (want && !this.dipped) {
          this.dipped = true;
          this.dipAt = this.renewAt = f.t;
          st.dips++;
          acts.push({ k: 'gain', v: DIP });
        } else if (!want && this.dipped) this.endDip(acts);
      } else {
        const dip = voiced && act === 'echo' && g.dipOk;
        if (dip && !this.dipped && !this.dipSpent) {
          this.dipped = true;
          this.dipSpent = true;
          this.dipAt = this.renewAt = f.t;
          st.dips++;
          acts.push({ k: 'gain', v: DIP });
        } else if (this.dipped && dip) this.renewAt = f.t;
        if (this.dipped && (!voiced || f.t - this.renewAt > DIP_HOLD_MS || f.t - this.dipAt > DIP_MAX_MS)) this.endDip(acts);
      }
      if (!halt && voiced && this.onsetAt !== null && !this.blockedDone && f.t - this.onsetAt >= BLOCKED_MS) {
        this.blockedDone = true;
        st.blocked++;
      }
      if (edge === 'quiet') this.onsetAt = null;
    }
    if (this.dipped) flags |= FLAG.dipped;
    if (this.cue) flags |= FLAG.cue;

    this.schedule(f, acts);

    if (this.trace) this.rows.push([Math.round(f.t - this.t0), sig(f.mic), sig(f.ref), sig(g.refAligned), flags, this.idx]);
    this.snap = {
      phase: this.phase,
      ...this.leftNow(f.t),
      k: this.gate.k,
      delayMs: this.gate.delayMs,
      calibrated: this.gate.calibrated,
      mic: f.mic,
      ref: f.ref,
      threshold: g.threshold,
      floor: this.vad.floor,
      dipped: this.dipped,
    };
    return acts;
  }

  // -- pieces --

  private account(t: number, playing = false): void {
    if (this.last === null || this.idx < 0 || this.finished) return;
    const dt = Math.max(0, Math.min(t - this.last, 500));
    const st = this.stats[this.order[this.idx]!];
    st.ms += dt;
    if (playing) st.playMs += dt;
    this.last = t;
  }

  private halt(f: FrameIn, st: PhaseStats, acts: Act[]): void {
    st.halts++;
    const cue = this.cue;
    if (cue && !cue.hit && f.t >= cue.at && f.t - cue.at <= CUE_WINDOW_MS) {
      cue.hit = true;
      st.hits++;
      st.cueLatency.push(f.t - cue.at);
      if (this.hotStartAt !== null) st.onsetLatency.push(f.t - this.hotStartAt);
      const m = meanDb(cue.margin);
      if (m !== null) st.hitMarginDb.push(m);
    } else if (this.phase !== 'warm' && this.phase !== 'quiet') st.strays++;
    else if (this.hotStartAt !== null) st.onsetLatency.push(f.t - this.hotStartAt);
    const loud = this.hotMic.filter((x) => x >= 0);
    this.gate.armRecheck(loud.length ? loud.reduce((a, b) => a + b, 0) / loud.length : f.mic, f.t);
    this.rechecking = true;
    this.dipped = false;
    this.onsetAt = null;
    acts.push({ k: 'stop' });
    if (this.phase === 'first') this.wantPlay = false;
  }

  private endDip(acts: Act[]): void {
    if (!this.dipped) return;
    this.dipped = false;
    acts.push({ k: 'gain', v: 1 });
  }

  private enter(i: number, t: number, acts: Act[]): void {
    this.gate.save();
    if (i >= this.order.length) return this.finish(acts);
    this.idx = i;
    this.phaseAt = t;
    const p = this.order[i]!;
    acts.push({ k: 'phase', phase: p });
    this.cue = null;
    this.shown = 0;
    if (p === 'first') {
      this.round = 0;
      this.startRound(t, acts);
    } else {
      this.wantPlay = true;
      this.nextCueAt = t + CUE_LEAD_MS;
    }
  }

  private finish(acts: Act[]): void {
    this.gate.save();
    this.finished = true;
    this.wantPlay = false;
    if (this.cue && !this.cue.hidden) acts.push({ k: 'cue', text: null });
    this.cue = null;
    acts.push({ k: 'gain', v: 1 }, { k: 'stop' }, { k: 'done' });
  }

  private startRound(t: number, acts: Act[]): void {
    this.roundStage = 'pause';
    this.roundAt = t;
    this.wantPlay = false;
    if (this.wasPlaying) acts.push({ k: 'stop' });
  }

  private showCue(t: number, text: string, acts: Act[]): void {
    this.cue = { at: t, hit: false, hidden: false, margin: [] };
    this.shown++;
    this.stats[this.phase as Phase].cues++;
    acts.push({ k: 'cue', text });
  }

  /** hides the cue on time and closes its window; true when the window closed on this frame */
  private tickCue(t: number, acts: Act[]): boolean {
    const cue = this.cue;
    if (!cue) return false;
    if (!cue.hidden && t - cue.at >= CUE_SHOW_MS) {
      cue.hidden = true;
      acts.push({ k: 'cue', text: null });
    }
    if (t - cue.at < CUE_WINDOW_MS) return false;
    if (!cue.hit) {
      const st = this.stats[this.phase as Phase];
      st.misses++;
      const m = meanDb(cue.margin);
      if (m !== null) st.missMarginDb.push(m);
    }
    this.cue = null;
    this.lastClose = t;
    return true;
  }

  private schedule(f: FrameIn, acts: Act[]): void {
    const t = f.t;
    const p = this.phase as Phase;
    const plan = this.plan;
    if (p === 'warm' || p === 'quiet') {
      if (t - this.phaseAt >= (p === 'warm' ? plan.warmS : plan.quietS) * 1000) return this.enter(this.idx + 1, t, acts);
    } else if (p === 'talk' || p === 'soft') {
      const n = p === 'talk' ? plan.cues : plan.softN;
      this.tickCue(t, acts);
      if (!this.cue && this.shown < n && t >= this.nextCueAt && f.playing && t - this.playAt >= CUE_AFTER_PLAY_MS) {
        this.showCue(t, p === 'talk' ? `现在说话！（${this.shown + 1}/${n}）` : `小声说一句（${this.shown + 1}/${n}）`, acts);
        this.nextCueAt = t + plan.gapS * 1000;
      }
      if (this.shown >= n && !this.cue && t - this.lastClose >= 500) return this.enter(this.idx + 1, t, acts);
    } else {
      if (this.roundStage === 'pause' && t - this.roundAt >= FIRST_PAUSE_MS) {
        // a new lesson on this device: the gate comes back from what was saved, nothing else
        this.gate.save();
        this.gate = this.parts.gate();
        this.roundStage = 'wait';
        this.wantPlay = true;
      } else if (this.roundStage === 'wait' && f.playing && this.playAt >= this.roundAt) {
        this.roundStage = 'live';
      }
      if (this.roundStage === 'live') {
        if (!this.cue && this.shown === this.round && t - this.playAt >= FIRST_CUE_MS) this.showCue(t, `现在说话！（第一句 ${this.round + 1}/${plan.firstN}）`, acts);
        if (this.tickCue(t, acts)) {
          this.round++;
          if (this.round >= plan.firstN) return this.enter(this.idx + 1, t, acts);
          this.startRound(t, acts);
        }
      }
    }
    // keep the tutor playing when the phase wants it (resume after a halt)
    if (this.wantPlay && !f.playing && t - this.stopAt >= RESUME_MS && t - this.playAsked >= 1000) {
      this.playAsked = t;
      acts.push({ k: 'gain', v: 1 }, { k: 'play' });
    }
  }

  private leftNow(t: number): { left: number; leftUnit: 's' | '次' } {
    const p = this.phase;
    if (p === 'warm' || p === 'quiet') return { left: Math.max(0, Math.ceil((p === 'warm' ? this.plan.warmS : this.plan.quietS) - (t - this.phaseAt) / 1000)), leftUnit: 's' };
    if (p === 'talk') return { left: this.plan.cues - this.shown, leftUnit: '次' };
    if (p === 'soft') return { left: this.plan.softN - this.shown, leftUnit: '次' };
    if (p === 'first') return { left: this.plan.firstN - this.round, leftUnit: '次' };
    return { left: 0, leftUnit: 's' };
  }
}

/** a hot frame after a full window without any starts a new voice */
const t0Hot = (lastHotAt: number | null, t: number) => lastHotAt === null || t - lastHotAt > GATE.window * FRAME_MS;

function meanDb(ratios: number[]): number | null {
  if (!ratios.length) return null;
  return round(db(ratios.reduce((a, b) => a + b, 0) / ratios.length), 1);
}

// ---- result: summary, verdict, export ----------------------------------------------------------

export interface TestEnv {
  userAgent: string;
  aecRequested: boolean;
  aecActual: boolean | null;
  noiseSuppression: boolean | null;
  autoGainControl: boolean | null;
  captureRate: number;
  playRate: number;
  outputLatencyMs: number | null;
  baseLatencyMs: number | null;
  outputHash: string;
  headset: boolean;
  audio: 'sample' | 'file';
  parts: { uplink: string; echoGate: string; remark: string };
}

export type Verdict = 'pass' | 'fail' | 'incomplete';

export interface AecResult {
  schema: 'lt-aec-test/1';
  at: string;
  plan: Plan;
  env: TestEnv;
  gate: {
    kStart: number | null;
    kStartSource: EchoGatePart['source'];
    kEnd: number | null;
    delayMs: number | null;
    calibratedAfterMs: number | null;
    /** measured, independent of the gate: median / 75th percentile of mic ÷ aligned ref in warm + quiet */
    couplingMedian: number | null;
    couplingP75: number | null;
    /** the same in dB (negative: the echo is that much below the tutor's own level) */
    couplingDb: number | null;
    noiseFloor: number;
  };
  phases: Record<Phase, Omit<PhaseStats, 'ratios' | 'cueLatency' | 'onsetLatency' | 'hitMarginDb' | 'missMarginDb'> & {
    cueLatencyMs: { median: number | null; p90: number | null };
    onsetLatencyMs: { median: number | null; p90: number | null };
    hitMarginDb: number | null;
    missMarginDb: number | null;
  }>;
  numbers: {
    /** false halts per 10 minutes of audible tutor in the quiet phase (target ≤ 1) */
    falsePer10Min: number | null;
    /** audible dips per minute while nobody spoke (quiet) */
    dipsPerMin: number | null;
    /** talk misses / cues (target ≤ 0.10) */
    missRate: number | null;
    /** first-sentence hits / rounds (target ≥ 4/5) */
    firstHits: string | null;
    softHits: string | null;
    /** onset → halt in talk, median (ms) */
    onsetToHaltMs: number | null;
    /** share of talk hits whose onset → halt fits in the pre-roll (27 frames ≈ 864 ms) */
    preRollCovers: number | null;
  };
  verdict: Verdict;
  reasons: string[];
  trace?: { frameMs: number; cols: string[]; flags: typeof FLAG; phases: Phase[]; rows: number[][] };
}

const QUIET_MIN_PLAY_MS = 240_000;

export function summarize(run: AecRun, env: TestEnv, withTrace: boolean, at = new Date()): AecResult {
  const s = run.stats;
  const phases = {} as AecResult['phases'];
  for (const p of PHASES) {
    const x = s[p];
    const { ratios: _r, cueLatency, onsetLatency, hitMarginDb, missMarginDb, ...rest } = x;
    phases[p] = {
      ...rest,
      ms: Math.round(x.ms),
      playMs: Math.round(x.playMs),
      cueLatencyMs: { median: quantile(cueLatency, 0.5), p90: quantile(cueLatency, 0.9) },
      onsetLatencyMs: { median: quantile(onsetLatency, 0.5), p90: quantile(onsetLatency, 0.9) },
      hitMarginDb: round(quantile(hitMarginDb, 0.5)),
      missMarginDb: round(quantile(missMarginDb, 0.5)),
    };
  }
  const ratios = [...s.warm.ratios, ...s.quiet.ratios];
  const cMed = quantile(ratios, 0.5);
  const q = s.quiet;
  const falsePer10Min = q.playMs > 0 ? round((q.halts * 600_000) / q.playMs, 2) : null;
  const missRate = s.talk.cues ? round(s.talk.misses / s.talk.cues, 3) : null;
  const firstOk = s.first.cues ? s.first.hits >= Math.ceil(s.first.cues * 0.8) : null;
  const preRollMs = PRE_FRAMES * FRAME_MS;
  const numbers: AecResult['numbers'] = {
    falsePer10Min,
    dipsPerMin: q.playMs > 0 ? round((q.dips * 60_000) / q.playMs, 2) : null,
    missRate,
    firstHits: s.first.cues ? `${s.first.hits}/${s.first.cues}` : null,
    softHits: s.soft.cues ? `${s.soft.hits}/${s.soft.cues}` : null,
    onsetToHaltMs: quantile(s.talk.onsetLatency, 0.5),
    preRollCovers: s.talk.onsetLatency.length ? round(s.talk.onsetLatency.filter((x) => x <= preRollMs).length / s.talk.onsetLatency.length, 2) : null,
  };

  const reasons: string[] = [];
  let incomplete = false;
  if (env.headset) reasons.push('输出设备像耳机：这次结果不代表外放，请拔掉耳机重测');
  if (env.aecActual !== true) reasons.push('浏览器回声消除实际没开（echoCancellation ≠ true）：默认开 vad 的前提不成立');
  if (q.playMs < QUIET_MIN_PLAY_MS) {
    incomplete = true;
    reasons.push(`安静段可听时长 ${Math.round(q.playMs / 1000)} s，少于 ${QUIET_MIN_PLAY_MS / 1000} s：误打断率只作参考`);
  } else if (falsePer10Min !== null && falsePer10Min > 1) reasons.push(`误打断 ${q.halts} 次 = 每 10 分钟 ${falsePer10Min} 次（要求 ≤ 1）`);
  if (missRate === null || s.talk.cues < 10) {
    incomplete = true;
    reasons.push('插话少于 10 次：漏打断率不够算');
  } else if (missRate > 0.1) reasons.push(`漏打断 ${s.talk.misses}/${s.talk.cues} = ${Math.round(missRate * 100)}%（要求 ≤ 10%）`);
  if (firstOk === null) {
    incomplete = true;
    reasons.push('没测第一句');
  } else if (!firstOk) reasons.push(`第一句只命中 ${s.first.hits}/${s.first.cues}（要求 ≥ ${Math.ceil(s.first.cues * 0.8)}）`);
  const failed = reasons.some((r) => !r.includes('只作参考') && !r.includes('不够算') && !r.includes('没测'));
  const verdict: Verdict = failed ? 'fail' : incomplete ? 'incomplete' : 'pass';
  if (verdict === 'pass') reasons.push('三项都达标');

  const result: AecResult = {
    schema: 'lt-aec-test/1',
    at: at.toISOString(),
    plan: run.plan,
    env,
    gate: {
      kStart: round(run.startK, 4),
      kStartSource: run.startSource,
      kEnd: round(run.gate.k, 4),
      delayMs: run.gate.delayMs,
      calibratedAfterMs: run.calibratedAtMs === null ? null : Math.round(run.calibratedAtMs),
      couplingMedian: round(cMed, 4),
      couplingP75: round(quantile(ratios, 0.75), 4),
      couplingDb: cMed === null ? null : round(db(cMed), 1),
      noiseFloor: sig(run.vad.floor),
    },
    phases,
    numbers,
    verdict,
    reasons,
  };
  if (withTrace) result.trace = { frameMs: FRAME_MS, cols: ['t', 'mic', 'ref', 'refAligned', 'flags', 'phase'], flags: FLAG, phases: PHASES.filter((p) => phaseOn(run.plan, p)), rows: run.rows };
  return result;
}

const phaseOn = (plan: Plan, p: Phase) => (p === 'warm' ? plan.warmS : p === 'quiet' ? plan.quietS : p === 'talk' ? plan.cues : p === 'first' ? plan.firstN : plan.softN) > 0;

const show = (x: number | string | null | undefined, unit = '') => (x === null || x === undefined ? '—' : `${x}${unit}`);
const onOff = (x: boolean | null) => (x === null ? '未知' : x ? '开' : '关');

/** Markdown for docs/AEC-RESULT.md: one table row (§3 of that file) and a detail block */
export function markdownOf(r: AecResult, machine = '（填机型）'): string {
  const n = r.numbers;
  const verdict = r.verdict === 'pass' ? '达标' : r.verdict === 'fail' ? '不达标' : '不完整';
  const row = `| ${machine} | ${r.env.aecActual ? '开' : '关'} | ${show(r.gate.kEnd)} | ${show(r.gate.delayMs, ' ms')} | ${r.phases.quiet.halts} 次 / ${Math.round(r.phases.quiet.playMs / 1000)} s = ${show(n.falsePer10Min)} | ${r.phases.talk.misses}/${r.phases.talk.cues} = ${n.missRate === null ? '—' : `${Math.round(n.missRate * 100)}%`} | ${show(n.firstHits)} | ${show(n.softHits)} | ${show(n.onsetToHaltMs, ' ms')} | ${verdict} |`;
  return [
    `### ${machine}，${r.at.slice(0, 16).replace('T', ' ')}（UTC）`,
    '',
    '表格一行（贴到第 3 节的表里）：',
    '',
    row,
    '',
    `- 浏览器：${r.env.userAgent}`,
    `- 回声消除：请求 ${r.env.aecRequested ? '开' : '关'}，实际 ${r.env.aecActual === null ? '未知' : r.env.aecActual ? '开' : '关'}；降噪 ${onOff(r.env.noiseSuppression)}；自动增益 ${onOff(r.env.autoGainControl)}`,
    `- 采集 ${r.env.captureRate} Hz，播放 ${r.env.playRate} Hz，输出时延 ${show(r.env.outputLatencyMs, ' ms')}；输出设备哈希 ${r.env.outputHash}${r.env.headset ? '（像耳机！）' : ''}`,
    `- 上行：${r.env.parts.uplink}；回声门：${r.env.parts.echoGate}${r.env.parts.remark ? `（${r.env.parts.remark}）` : ''}`,
    `- 耦合系数 k：开始 ${show(r.gate.kStart)}（${r.gate.kStartSource === 'saved' ? '本机记住的' : r.gate.kStartSource === 'learnt' ? '已学到' : '无'}）→ 结束 ${show(r.gate.kEnd)}；实测耦合中位 ${show(r.gate.couplingMedian)}（${show(r.gate.couplingDb, ' dB')}），75 分位 ${show(r.gate.couplingP75)}；时延 d ${show(r.gate.delayMs, ' ms')}；开播后 ${show(r.gate.calibratedAfterMs, ' ms')} 标定完成；噪底 ${r.gate.noiseFloor}`,
    `- 安静段：可听 ${Math.round(r.phases.quiet.playMs / 1000)} s，误打断 ${r.phases.quiet.halts} 次（每 10 分钟 ${show(n.falsePer10Min)}），压低 ${r.phases.quiet.dips} 次（每分钟 ${show(n.dipsPerMin)}），复检判回声 ${r.phases.quiet.echoRechecks} 次`,
    `- 插话：命中 ${r.phases.talk.hits}/${r.phases.talk.cues}，窗口外停播 ${r.phases.talk.strays} 次，被拦 608 ms 以上 ${r.phases.talk.blocked} 次；提示 → 停播 中位 ${show(r.phases.talk.cueLatencyMs.median, ' ms')}；开口 → 停播 中位 ${show(r.phases.talk.onsetLatencyMs.median, ' ms')} / 90 分位 ${show(r.phases.talk.onsetLatencyMs.p90, ' ms')}；预录覆盖 ${n.preRollCovers === null ? '—' : `${Math.round(n.preRollCovers * 100)}%`}；人声高出阈值 中位 ${show(r.phases.talk.hitMarginDb, ' dB')}（漏掉的 ${show(r.phases.talk.missMarginDb, ' dB')}）`,
    `- 第一句：命中 ${show(n.firstHits)}；小声：命中 ${show(n.softHits)}`,
    `- 结论：**${verdict}**。${r.reasons.join('；')}`,
    '',
  ].join('\n');
}

/**
 * Offline replay of an exported trace through another gate (and a fresh levelVad): counts, per phase,
 * how often a voice would have been let through (rising edges of voiced ∧ confirmed while playing).
 * For tuning the gate on recorded levels without asking for a new field test; the playback in the
 * recording already reflects the original halts.
 */
export function replayTrace(rows: number[][], phases: Phase[], gate: EchoGatePart, vad = new LevelVad()): Record<string, number> {
  const out: Record<string, number> = {};
  const ts = rows.map((r) => r[0] ?? 0);
  // the recorded reference as a step function of time (for gates that align it themselves)
  const level = (ms: number): number | null => {
    let lo = 0;
    let hi = ts.length - 1;
    if (hi < 0 || ms < ts[0]!) return 0;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (ts[mid]! <= ms) lo = mid;
      else hi = mid - 1;
    }
    return rows[lo]![2] ?? 0;
  };
  let was = false;
  let playing = false;
  for (const [t = 0, mic = 0, ref = 0, , flags = 0, pi = 0] of rows) {
    const on = (flags & FLAG.playing) !== 0;
    if (on && !playing) {
      gate.start(t);
      vad.setPlaying(true);
    }
    if (!on && playing) {
      gate.stop(t);
      vad.setPlaying(false);
    }
    playing = on;
    vad.push(mic);
    const through = on && gate.observe({ mic, ref, at: t, voiced: vad.talking, level }).confirmed && vad.talking;
    const name = phases[pi] ?? String(pi);
    if (through && !was) out[name] = (out[name] ?? 0) + 1;
    was = through;
  }
  return out;
}

// ---- browser side: capture, playback ------------------------------------------------------------

interface Capture {
  rate: number;
  settings: MediaTrackSettings;
  stop(): void;
}

/**
 * microphone → tap.worklet.ts (16 kHz, 512 samples) → onLevel(rms, at) per frame; the frame itself is
 * dropped. `at` = the frame's capture time on the performance.now() base (worklet clock via FrameClock,
 * as in the lesson's uplink), so main-thread hiccups do not shift it.
 */
async function openCapture(aec: boolean, onLevel: (rms: number, at: number) => void): Promise<Capture & { stream: MediaStream }> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: aec, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  let ctx: AudioContext;
  try {
    ctx = new AudioContext({ sampleRate: TAP_RATE });
  } catch {
    ctx = new AudioContext(); // Firefox with a MediaStream: device rate, the worklet decimates
  }
  try {
    const { default: tapUrl } = await import('./uplink/tap.worklet.ts?worker&url');
    await ctx.audioWorklet.addModule(tapUrl);
    const src = ctx.createMediaStreamSource(stream);
    const tap = new AudioWorkletNode(ctx, TAP_NAME, TAP_NODE_OPTIONS);
    const sink = ctx.createGain();
    sink.gain.value = 0;
    const clock = new FrameClock();
    tap.port.onmessage = (e: MessageEvent<ArrayBuffer | { b: ArrayBuffer; t: number }>) => {
      const d = e.data;
      const now = performance.now();
      if (d instanceof ArrayBuffer) onLevel(frameRms(new Int16Array(d)), now - FRAME_MS / 2);
      else if (d?.b instanceof ArrayBuffer) onLevel(frameRms(new Int16Array(d.b)), Number.isFinite(d.t) ? clock.at(d.t, now) : now - FRAME_MS / 2);
    };
    src.connect(tap).connect(sink).connect(ctx.destination);
    await ctx.resume();
    return {
      rate: ctx.sampleRate,
      settings: stream.getAudioTracks()[0]?.getSettings() ?? {},
      stream,
      stop: () => {
        tap.port.onmessage = null;
        stream.getTracks().forEach((x) => x.stop());
        void ctx.close();
      },
    };
  } catch (e) {
    stream.getTracks().forEach((x) => x.stop());
    void ctx.close();
    throw e;
  }
}

interface Player {
  rate: number;
  outputLatencyMs: number | null;
  baseLatencyMs: number | null;
  /** sound is coming out of the speaker now */
  audible(): boolean;
  play(): void;
  /** 15 ms fade, then stop; the next play continues from here */
  stop(): void;
  gain(v: number): void;
  /** envelope at the sounding position × gain (0 when silent) */
  refNow(): number;
  /** the same at any recent time `ms` (performance.now() base): what echoGate.ts aligns by itself */
  level(ms: number): number;
  close(): void;
}

/** History kept for `level(ms)`: the echo gate looks back at most 300 ms (plus a frame). */
const HISTORY_S = 5;

/** the tutor's voice through an AudioContext and a looping AudioBufferSourceNode, like the lesson player */
async function openPlayer(url: string): Promise<Player> {
  const ctx = new AudioContext();
  try {
    const buffer = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
    const channels = Array.from({ length: buffer.numberOfChannels }, (_, i) => buffer.getChannelData(i));
    const env = envelopeOf(channels, buffer.sampleRate);
    const out = ctx.createGain();
    out.connect(ctx.destination);
    await ctx.resume();
    const dur = buffer.duration;
    let src: AudioBufferSourceNode | null = null;
    let offset = 0;
    let gainNow = 1;
    /** what played when, in context time (end = Infinity while playing) */
    const runs: { start: number; offset: number; end: number }[] = [];
    /** gain set points in context time */
    const gains: { at: number; v: number }[] = [{ at: 0, v: 1 }];
    /** context time the speaker sounds at performance time `ms` */
    const speakerAt = (ms: number): number => {
      const ts = typeof ctx.getOutputTimestamp === 'function' ? ctx.getOutputTimestamp() : null;
      if (ts && ts.contextTime !== undefined && ts.performanceTime !== undefined && ts.performanceTime > 0)
        return ts.contextTime + (ms - ts.performanceTime) / 1000;
      return ctx.currentTime - (ctx.outputLatency || 0) + (ms - performance.now()) / 1000;
    };
    const trim = () => {
      const old = ctx.currentTime - HISTORY_S;
      while (runs.length > 1 && runs[0]!.end < old) runs.shift();
      while (gains.length > 1 && gains[1]!.at < old) gains.shift();
    };
    const levelAtCtx = (t: number): number => {
      let run = null;
      for (let i = runs.length - 1; i >= 0; i--) {
        const r = runs[i]!;
        if (t >= r.start && t < r.end) {
          run = r;
          break;
        }
      }
      if (!run) return 0;
      const pos = (((run.offset + t - run.start) % dur) + dur) % dur;
      let g = gains[0]!.v;
      for (const x of gains) if (x.at <= t) g = x.v;
      return (env[Math.floor(pos / (FRAME_MS / 1000))] ?? 0) * g;
    };
    const setGain = (v: number, t: number) => {
      gains.push({ at: t, v });
      trim();
    };
    return {
      rate: ctx.sampleRate,
      outputLatencyMs: Number.isFinite(ctx.outputLatency) ? Math.round(ctx.outputLatency * 1000) : null,
      baseLatencyMs: Number.isFinite(ctx.baseLatency) ? Math.round(ctx.baseLatency * 1000) : null,
      audible: () => src !== null && speakerAt(performance.now()) >= runs[runs.length - 1]!.start,
      play() {
        if (src) return;
        const t = ctx.currentTime;
        out.gain.cancelScheduledValues(t);
        out.gain.setValueAtTime(gainNow, t);
        setGain(gainNow, t);
        src = ctx.createBufferSource();
        src.buffer = buffer;
        src.loop = true;
        src.connect(out);
        src.start(t, offset % dur);
        runs.push({ start: t, offset: offset % dur, end: Infinity });
        trim();
      },
      stop() {
        if (!src) return;
        const t = ctx.currentTime;
        const run = runs[runs.length - 1]!;
        // continue next time from what the speaker is sounding now
        offset = (((run.offset + speakerAt(performance.now()) - run.start) % dur) + dur) % dur;
        run.end = t + 0.015;
        out.gain.cancelScheduledValues(t);
        out.gain.setTargetAtTime(0, t, 0.005); // ≈ 15 ms to silence
        src.stop(t + 0.02);
        src = null;
      },
      gain(v) {
        gainNow = v;
        if (!src) return;
        const t = ctx.currentTime;
        out.gain.cancelScheduledValues(t);
        out.gain.setTargetAtTime(v, t, 0.015);
        setGain(v, t);
      },
      refNow: () => levelAtCtx(speakerAt(performance.now())),
      level: (ms) => levelAtCtx(speakerAt(ms)),
      close: () => void ctx.close(),
    };
  } catch (e) {
    void ctx.close();
    throw e;
  }
}

/** the output device in use: its label stays in memory only; `hash` is echoGate.ts's `outputKey` */
async function outputDevice(): Promise<{ label: string; hash: string; headset: boolean }> {
  let label = '';
  try {
    const all = await navigator.mediaDevices.enumerateDevices();
    const outs = all.filter((d) => d.kind === 'audiooutput');
    label = (outs.find((d) => d.deviceId === 'default') ?? outs[0])?.label ?? '';
  } catch {
    /* no list: the default key */
  }
  return { label, hash: outputKey(label), headset: HEADSET.test(label) };
}

function download(name: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- page --------------------------------------------------------------------------------------

const samples = import.meta.glob<string>('./assets/aec-sample.mp3', { eager: true, query: '?url', import: 'default' });
const search = typeof location === 'undefined' ? '' : location.search;

type Stage = 'setup' | 'starting' | 'running' | 'done' | 'failed';

export function AecTest() {
  const plan = useRef(planFromQuery(search)).current;
  const [aec, setAec] = useState(true);
  const [withTrace, setWithTrace] = useState(true);
  const [machine, setMachine] = useState('');
  const [audioUrl, setAudioUrl] = useState(new URLSearchParams(search).get('audio') ?? Object.values(samples)[0] ?? '');
  const [stage, setStage] = useState<Stage>('setup');
  const [message, setMessage] = useState('');
  const [cue, setCue] = useState<string | null>(null);
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [counts, setCounts] = useState<Record<Phase, PhaseStats> | null>(null);
  const [result, setResult] = useState<AecResult | null>(null);
  const [savedRemark, setSavedRemark] = useState('');
  const cleanup = useRef<() => void>(() => {});
  const runRef = useRef<{ run: AecRun; env: TestEnv; finish: () => void } | null>(null);

  useEffect(() => () => cleanup.current(), []);

  async function clearSaved() {
    const dev = await outputDevice();
    for (const on of [true, false]) loadEchoGate(search, dev.label, on).clear();
    setSavedRemark(`已清除本机（输出设备 ${dev.hash}）记住的耦合系数`);
  }

  async function start() {
    setStage('starting');
    setMessage('');
    setResult(null);
    setCue(null);
    let capture: (Capture & { stream: MediaStream }) | null = null;
    let player: Player | null = null;
    let run: AecRun | null = null;
    let frames = 0;
    const stopAll = () => {
      capture?.stop();
      player?.stop();
      setTimeout(() => player?.close(), 100);
    };
    cleanup.current = stopAll;
    try {
      let gate: GateChoice | null = null;
      const apply = (acts: Act[]) => {
        for (const a of acts) {
          if (a.k === 'play') player?.play();
          else if (a.k === 'stop') player?.stop();
          else if (a.k === 'gain') player?.gain(a.v);
          else if (a.k === 'cue') setCue(a.text);
          else if (a.k === 'done') finish();
        }
      };
      const onLevel = (rms: number, at: number) => {
        if (!run || !player || run.finished) return;
        apply(run.step({ t: at, mic: rms, ref: player.refNow(), playing: player.audible(), level: player.level }));
        if (++frames % 4 === 0) {
          setSnap(run.snapshot());
          setCounts({ ...run.stats });
        }
      };
      capture = await openCapture(aec, onLevel);
      const dev = await outputDevice();
      player = await openPlayer(audioUrl);
      const settings = capture.settings;
      gate = loadEchoGate(search, dev.label, settings.echoCancellation === true);
      const env: TestEnv = {
        userAgent: navigator.userAgent,
        aecRequested: aec,
        aecActual: typeof settings.echoCancellation === 'boolean' ? settings.echoCancellation : null,
        noiseSuppression: typeof settings.noiseSuppression === 'boolean' ? settings.noiseSuppression : null,
        autoGainControl: typeof settings.autoGainControl === 'boolean' ? settings.autoGainControl : null,
        captureRate: capture.rate,
        playRate: player.rate,
        outputLatencyMs: player.outputLatencyMs,
        baseLatencyMs: player.baseLatencyMs,
        outputHash: dev.hash,
        headset: dev.headset,
        audio: audioUrl.startsWith('blob:') ? 'file' : 'sample',
        parts: { uplink: 'tap.worklet.ts + levelVad.ts + bargeVerdict.ts', echoGate: gate.name, remark: gate.remark },
      };
      const choice = gate;
      run = new AecRun(plan, { gate: () => choice.make(), vad: () => new LevelVad(), aec: env.aecActual === true }, true);
      const finish = () => {
        if (!run) return;
        stopAll();
        setCue(null);
        setSnap(run.snapshot());
        setCounts({ ...run.stats });
        setResult(summarize(run, env, true));
        setStage('done');
      };
      runRef.current = { run, env, finish };
      setMessage(gate.remark);
      setStage('running');
    } catch (e) {
      stopAll();
      setMessage(`启动失败：${String(e)}`);
      setStage('failed');
    }
  }

  function stopEarly() {
    const r = runRef.current;
    if (!r) return;
    r.run.abort();
    r.finish();
  }

  const busy = stage === 'starting' || stage === 'running';
  const phase = snap?.phase;
  const exported = result ? (withTrace ? result : { ...result, trace: undefined }) : null;
  const fileName = result ? `aec-${(machine || 'laptop').replace(/[^\w一-鿿-]+/g, '_')}-${result.env.aecActual ? 'aec' : 'noaec'}-${result.at.slice(0, 16).replace(/[:T]/g, '')}.json` : '';
  const stats = counts;
  const totalMin = Math.round((plan.warmS + plan.quietS + plan.cues * plan.gapS + plan.firstN * 6.5 + plan.softN * plan.gapS) / 60);

  return (
    <main style={{ maxWidth: 760, margin: '32px auto', padding: '0 16px', font: '16px/1.6 system-ui, sans-serif' }}>
      <p style={{ margin: 0 }}>
        <a href="/">回首页</a>
      </p>
      <h1 style={{ fontSize: 22 }}>外放回声实测</h1>
      <p>
        用<strong>笔记本自带扬声器外放</strong>（拔掉耳机、断开蓝牙音箱），系统音量调到平时听课的大小，人坐在平时的位置。整个测试约 {totalMin} 分钟，按屏幕提示做：
        先保持安静 {plan.warmS + plan.quietS} 秒；然后屏幕出现「现在说话」{plan.cues} 次，每次用<strong>平常音量</strong>说一句短话（「等一下，这里没听懂」「老师我有个问题」，每次换一句）；
        再测 {plan.firstN} 次「第一句」和 {plan.softN} 次小声。详细步骤见 <code>docs/AEC-RESULT.md</code>。
      </p>
      <fieldset disabled={busy} style={{ border: '1px solid #ccc', borderRadius: 8, padding: 12 }}>
        <label style={{ display: 'block' }}>
          <input type="checkbox" checked={aec} onChange={(e) => setAec(e.target.checked)} /> 麦克风开启浏览器回声消除（echoCancellation，正式课程就是开的）
        </label>
        <label style={{ display: 'block' }}>
          <input type="checkbox" checked={withTrace} onChange={(e) => setWithTrace(e.target.checked)} /> 导出时带逐帧电平（每 32 ms 一个音量数字，不含声音，用来离线调参）
        </label>
        <label style={{ display: 'block' }}>
          机器名{' '}
          <input value={machine} placeholder="例如 MacBook Air M2" onChange={(e) => setMachine(e.target.value)} style={{ width: 240 }} />
        </label>
        <label style={{ display: 'block' }}>
          讲解音频{' '}
          <input type="file" accept="audio/*" onChange={(e) => e.target.files?.[0] && setAudioUrl(URL.createObjectURL(e.target.files[0]))} />
          <small> {audioUrl ? (audioUrl.startsWith('blob:') ? '已选文件' : '内置样例（p01 讲解，67 秒循环）') : '没有内置样例，请选一个文件'}</small>
        </label>
        <p style={{ margin: '8px 0 0' }}>
          <button type="button" onClick={() => void clearSaved()}>清除本机记住的耦合系数</button> <small>{savedRemark || '每台电脑第一次测之前点一下，让「标定」从零开始'}</small>
        </p>
      </fieldset>
      <p>
        <button onClick={busy ? stopEarly : () => void start()} disabled={(!audioUrl && !busy) || stage === 'starting'} style={{ fontSize: 18, padding: '6px 20px' }}>
          {busy ? '停止' : stage === 'done' ? '再测一次' : '开始测试'}
        </button>{' '}
        <span data-testid="stage">
          {stage === 'starting' && '正在打开麦克风和播放…'}
          {stage === 'running' && phase && phase !== 'done' && `${PHASE_LABEL[phase]}：${phase === 'warm' || phase === 'quiet' ? '保持安静，' : ''}还剩 ${snap?.left ?? 0} ${snap?.leftUnit ?? ''}`}
          {stage === 'done' && '完成'}
          {stage === 'failed' && ''}
        </span>
      </p>
      {message && <p style={{ color: '#b45309' }}>{message}</p>}
      {stage === 'running' && (
        <p data-testid="cue" style={{ fontSize: 36, textAlign: 'center', minHeight: 60, color: '#c2410c', margin: 0 }}>
          {cue ?? ''}
        </p>
      )}
      {snap && (
        <p style={{ fontVariantNumeric: 'tabular-nums', fontSize: 13, color: '#555' }}>
          麦克风 {snap.mic.toFixed(4)} · 参考 {snap.ref.toFixed(4)} · 阈值 {snap.threshold.toFixed(4)} · 噪底 {snap.floor.toFixed(4)} · k {snap.k === null ? '—' : snap.k.toFixed(3)} · 时延{' '}
          {snap.delayMs === null ? '—' : `${snap.delayMs} ms`} · {snap.calibrated ? '已标定' : '未标定'}
          {snap.dipped ? ' · 压低中' : ''}
        </p>
      )}
      {stats && (
        <table style={{ borderCollapse: 'collapse', fontVariantNumeric: 'tabular-nums' }}>
          <thead>
            <tr>
              {['', '可听 s', '压低', '停播', '提示', '命中', '窗口外', '被拦'].map((h) => (
                <th key={h} style={{ padding: '2px 10px', textAlign: 'right', fontWeight: 500 }}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {PHASES.filter((p) => phaseOn(plan, p)).map((p) => (
              <tr key={p} data-testid={`row-${p}`}>
                <td style={{ padding: '2px 10px' }}>{PHASE_LABEL[p]}</td>
                {[Math.round(stats[p].playMs / 1000), stats[p].dips, stats[p].halts, stats[p].cues, stats[p].hits, stats[p].strays, stats[p].blocked].map((v, i) => (
                  <td key={i} style={{ padding: '2px 10px', textAlign: 'right' }}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {result && exported && (
        <>
          <h2 style={{ fontSize: 18 }}>
            结论：{result.verdict === 'pass' ? '达标' : result.verdict === 'fail' ? '不达标' : '不完整'}
          </h2>
          <ul>
            {result.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <p>
            <button onClick={() => download(fileName, JSON.stringify(exported))}>下载 JSON（{fileName}）</button>
          </p>
          <p>把下面这段贴进 <code>docs/AEC-RESULT.md</code> 第 4 节：</p>
          <textarea readOnly data-testid="report" value={markdownOf(result, machine || undefined)} style={{ width: '100%', height: 300, font: '12px/1.5 ui-monospace, monospace' }} />
        </>
      )}
    </main>
  );
}
