// Utterance audio through one AudioContext, scheduled against the clock's emit time so that what
// is heard matches clock.now() (see AudioClock).
//
// v0.7 (docs/V05-ARCH.md §6.4 item 1, §6.6): the engine is also the echo gate's exact playback
// reference. `preload` keeps a 32 ms RMS envelope of every decoded buffer, the engine remembers which
// buffer sample it scheduled at which context time, and models its own gain automation, so `level(ms)`
// answers "how loud was the speaker at this moment" without any window maximum. The output goes
//   source → fade gain (per source, 15 ms fade-out on stop) → dip gain → user gain → destination,
// `dip()` lowers the tutor to 0.2 with a 15 ms ramp and recovers by itself 0.8 s after the last call
// (the recovery is scheduled on the AudioParam, so a busy main thread cannot leave the tutor dipped).
import type { AudioClock, ContextTime } from './clock';
import type { TrackEntry } from './timeline';

/** v0.7: width of one envelope cell, ms (one capture frame: 512 samples at 16 kHz). */
export const ENVELOPE_MS = 32;
/** v0.7: dip gain while the student may be speaking (§6.4 item 6, §6.6); the echo gate may ask for a softer one first. */
export const DIP_LEVEL = 0.2;
/** v0.7: a dip with no renewal recovers this long after the last `dip()`, seconds. */
export const DIP_HOLD_S = 0.8;
/** v0.7: ramp of every dip / undip and of the fade-out on stop, seconds. */
export const FADE_S = 0.015;
/** v0.7: ramp of the learner's volume, seconds. */
export const VOLUME_RAMP_S = 0.03;
/** v0.7: how far back `level()` can look (delay estimation reads up to 2.3 s back), seconds. */
export const LEVEL_HISTORY_S = 4;

/**
 * v0.7: RMS envelope of a decoded buffer, one value per `cellMs` (the last cell may be shorter);
 * channels are averaged in power.
 */
export function rmsEnvelope(channels: ArrayLike<number>[], sampleRate: number, cellMs = ENVELOPE_MS): Float32Array {
  const len = channels.reduce((m, c) => Math.max(m, c.length), 0);
  const cell = Math.max(1, Math.round((cellMs / 1000) * sampleRate));
  const out = new Float32Array(Math.ceil(len / cell));
  if (!channels.length) return out;
  for (let i = 0; i < out.length; i++) {
    const a = i * cell;
    const b = Math.min(len, a + cell);
    let sum = 0;
    for (const ch of channels) for (let j = a; j < b && j < ch.length; j++) sum += ch[j]! * ch[j]!;
    out[i] = Math.sqrt(sum / ((b - a) * channels.length));
  }
  return out;
}

/** v0.7: envelope value at `sec` into the buffer: linear between cell centres, 0 outside [0, dur). */
export function envelopeAt(env: Float32Array, sec: number, dur: number, cellMs = ENVELOPE_MS): number {
  if (!(sec >= 0 && sec < dur) || !env.length) return 0;
  const x = (sec * 1000) / cellMs - 0.5;
  if (x <= 0) return env[0]!;
  const i = Math.floor(x);
  if (i >= env.length - 1) return env[env.length - 1]!;
  const f = x - i;
  return env[i]! * (1 - f) + env[i + 1]! * f;
}

/**
 * v0.7: a piecewise-linear gain curve in context time, the same shape the engine schedules on an
 * AudioParam (`setValueAtTime` + `linearRampToValueAtTime`). It lets the engine say what the gain was
 * at any recent moment, including inside a ramp.
 */
export class GainLine {
  /** (time, value) points, times ascending; the value holds before the first and after the last point */
  private pts: [number, number][];
  constructor(v = 1) {
    this.pts = [[-Infinity, v]];
  }
  at(t: number): number {
    const p = this.pts;
    if (t >= p[p.length - 1]![0]) return p[p.length - 1]![1];
    if (t <= p[0]![0]) return p[0]![1];
    let i = p.length - 1;
    while (i > 0 && p[i]![0] > t) i--;
    const [t0, v0] = p[i]!;
    const [t1, v1] = p[i + 1]!;
    if (!Number.isFinite(t0)) return v0;
    return t1 === t0 ? v1 : v0 + ((v1 - v0) * (t - t0)) / (t1 - t0);
  }
  /** Drops what was planned from `t` on and holds the value `t` had; returns that value. */
  hold(t: number): number {
    const v = this.at(t);
    this.pts = this.pts.filter(([pt]) => pt < t);
    this.pts.push([t, v]);
    return v;
  }
  /** Appends a linear ramp ending at (`t`, `v`); `t` must not be before the last point. */
  rampTo(t: number, v: number): void {
    this.pts.push([t, v]);
  }
  /** Appends a step: holds the current last value until `t`, then (`t`, `v`). */
  setAt(t: number, v: number): void {
    this.pts.push([t, v]);
  }
  /** Forgets points before `t` (keeps the one in force at `t`). */
  prune(t: number): void {
    let i = 0;
    while (i + 1 < this.pts.length && this.pts[i + 1]![0] <= t) i++;
    if (i > 0) this.pts = this.pts.slice(i);
  }
  /** for tests */
  get points(): readonly (readonly [number, number])[] {
    return this.pts;
  }
}

/** The part of AudioParam the engine uses. */
type Param = Pick<AudioParam, 'cancelScheduledValues' | 'setValueAtTime' | 'linearRampToValueAtTime'> & {
  cancelAndHoldAtTime?: (t: number) => AudioParam;
};

/** Moves `param` and `line` together: hold at `now`, then the given ramps (`[time, value, step?]`). */
function automate(param: Param, line: GainLine, now: number, steps: [t: number, v: number, step?: boolean][]): void {
  const v0 = line.hold(now);
  if (typeof param.cancelAndHoldAtTime === 'function') param.cancelAndHoldAtTime(now);
  else param.cancelScheduledValues(now);
  param.setValueAtTime(v0, now);
  for (const [t, v, step] of steps) {
    if (step) {
      line.setAt(t, v);
      param.setValueAtTime(v, t);
    } else {
      line.rampTo(t, v);
      param.linearRampToValueAtTime(v, t);
    }
  }
}

/** One scheduled source and where its samples land in context time. */
interface Voice {
  src: AudioBufferSourceNode;
  fade: GainNode;
  fadeLine: GainLine;
  /** raw context time of buffer position `offset` */
  start: number;
  offset: number;
  /** raw context time after which it is silent (end of buffer, or end of the fade-out) */
  until: number;
  /** a fade-out is under way */
  fading: boolean;
  dur: number;
  env: Float32Array | null;
}

export interface AudioEngineOptions {
  /** ms on the performance.now() time base (the base of `level()` and of capture frames) */
  perfNow?: () => number;
}

export class AudioEngine {
  /** v0.7: learner's volume (first gain stage) */
  private readonly userGain: GainNode;
  /** v0.7: dip (second gain stage) */
  private readonly dipGain: GainNode;
  private readonly userLine = new GainLine(1);
  private readonly dipLine = new GainLine(1);
  private readonly buffers = new Map<string, Promise<AudioBuffer | null>>();
  private readonly ready = new Map<string, AudioBuffer>();
  /** v0.7: 32 ms RMS envelope of each decoded buffer (null when the buffer gives no samples) */
  private readonly envelopes = new WeakMap<AudioBuffer, Float32Array | null>();
  private sources: AudioBufferSourceNode[] = [];
  /** v0.7: every source that sounds or sounded within LEVEL_HISTORY_S, for `level()` */
  private voices: Voice[] = [];
  /** `${epoch}:${utt id}` of what is scheduled */
  private scheduled = new Set<string>();
  private epoch = '';
  private readonly perfNow: () => number;

  /** `time` is the clock's time base; it says whether the context is live and maps back to context time. */
  constructor(
    readonly ctx: AudioContext,
    private readonly time: ContextTime,
    opts: AudioEngineOptions = {},
  ) {
    this.perfNow = opts.perfNow ?? (() => performance.now());
    this.dipGain = ctx.createGain();
    this.userGain = ctx.createGain();
    this.dipGain.connect(this.userGain);
    this.userGain.connect(ctx.destination);
  }

  /** The AudioContext is producing sound; false while it is suspended or stalled (the lesson then plays silently). */
  get live(): boolean {
    return this.time.live;
  }

  /** Number of utterance sources scheduled or sounding (for tests and diagnostics); fading ones are not counted. */
  get active(): number {
    return this.sources.length;
  }

  /** Fetches and decodes `url` once; resolves to null when it cannot be loaded (playback stays silent). */
  preload(url: string): Promise<AudioBuffer | null> {
    let p = this.buffers.get(url);
    if (!p) {
      p = fetch(url)
        .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`${r.status} ${url}`))))
        .then((data) => this.ctx.decodeAudioData(data))
        .then((buf) => {
          this.envelopes.set(buf, bufferEnvelope(buf));
          this.ready.set(url, buf);
          return buf;
        })
        .catch(() => null);
      this.buffers.set(url, p);
    }
    return p;
  }

  /** v0.7: the 32 ms RMS envelope of a preloaded `url` (before any gain); null when unknown. */
  envelope(url: string): Float32Array | null {
    const buf = this.ready.get(url);
    return (buf && this.envelopes.get(buf)) ?? null;
  }

  /** Call every frame while the clock runs: starts the current utterance's audio and pre-schedules the next. */
  sync(entries: TrackEntry[], urlOf: (e: TrackEntry) => string | null, clock: AudioClock): void {
    const live = this.time.live;
    const epoch = `${clock.epoch}/${this.time.generation}`;
    if (epoch !== this.epoch) {
      this.stop();
      this.epoch = epoch;
    }
    if (!clock.running || !live) return;
    const emit = clock.emitNow();
    for (const e of entries) {
      if (e.end <= emit) continue;
      if (e.start > emit + 400) break;
      const url = urlOf(e);
      const key = `${this.epoch}:${e.utt.id}`;
      if (!url || this.scheduled.has(key)) continue;
      const buf = this.ready.get(url);
      if (!buf) {
        void this.preload(url);
        continue;
      }
      const offset = (emit - e.start) / 1000;
      if (offset >= buf.duration) continue;
      const src = this.ctx.createBufferSource();
      src.buffer = buf;
      const fade = this.ctx.createGain();
      src.connect(fade);
      fade.connect(this.dipGain);
      const now = this.ctx.currentTime;
      const at = offset >= 0 ? now : this.time.toContext(clock.ctxTimeAt(e.start));
      if (offset >= 0) src.start(0, offset);
      else src.start(at);
      const off = Math.max(0, offset);
      const voice: Voice = { src, fade, fadeLine: new GainLine(1), start: at, offset: off, until: at + buf.duration - off, fading: false, dur: buf.duration, env: this.envelopes.get(buf) ?? null };
      this.voices.push(voice);
      this.sources.push(src);
      this.scheduled.add(key);
      src.onended = () => {
        this.sources = this.sources.filter((s) => s !== src);
        src.disconnect();
        fade.disconnect();
      };
    }
    this.prune();
  }

  /**
   * Stops everything scheduled. v0.7: what is sounding fades out over `fadeS` (15 ms, §5.4 / §6.6,
   * instead of a hard cut); what has not started yet is cancelled. `fadeS = 0` cuts at once.
   */
  stop(fadeS = FADE_S): void {
    const now = this.ctx.currentTime;
    for (const v of this.voices) {
      if (v.until <= now || v.fading) continue;
      const s = v.src;
      if (v.start > now || !(fadeS > 0)) {
        s.onended = null;
        try {
          s.stop();
        } catch {
          /* not started yet */
        }
        s.disconnect();
        v.fade.disconnect();
        v.until = Math.max(v.start, now);
        continue;
      }
      automate(v.fade.gain, v.fadeLine, now, [[now + fadeS, 0]]);
      v.until = Math.min(v.until, now + fadeS);
      v.fading = true;
      try {
        s.stop(now + fadeS);
      } catch {
        /* already stopped */
      }
    }
    this.sources = [];
    this.scheduled.clear();
    this.prune();
  }

  /**
   * The learner's volume (first gain stage), 30 ms ramp. Pages before v0.7 also dipped through this
   * (`volume × 0.2`); that still works, `dip()` is the v0.7 way.
   */
  setVolume(v: number): void {
    const now = this.ctx.currentTime;
    const x = Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 1;
    automate(this.userGain.gain, this.userLine, now, [[now + VOLUME_RAMP_S, x]]);
  }

  /**
   * v0.7 (§6.4 item 6): the student may be speaking. Dips to `level` (0.2; the echo gate asks for 0.5
   * first) with a 15 ms ramp; recovers by itself 0.8 s after the last call. Call it again (every capture
   * frame) to keep the dip.
   */
  dip(level = DIP_LEVEL): void {
    const now = this.ctx.currentTime;
    const v = Number.isFinite(level) ? Math.min(1, Math.max(0, level)) : DIP_LEVEL;
    automate(this.dipGain.gain, this.dipLine, now, [
      [now + FADE_S, v],
      [now + DIP_HOLD_S, v, true],
      [now + DIP_HOLD_S + FADE_S, 1],
    ]);
  }

  /** v0.7: back to full volume (15 ms ramp). */
  undip(): void {
    const now = this.ctx.currentTime;
    automate(this.dipGain.gain, this.dipLine, now, [[now + FADE_S, 1]]);
  }

  /** v0.7: the dip stage is below 1 right now. */
  get dipped(): boolean {
    return this.dipLine.at(this.ctx.currentTime) < 1;
  }

  /**
   * v0.7: raw context time of what the speaker emits at `perfMs` (performance.now() base). Prefers
   * `getOutputTimestamp()`; otherwise `currentTime − output latency`, moved by `perfMs − now`.
   */
  speakerTime(perfMs: number): number {
    const c = this.ctx as AudioContext & { getOutputTimestamp?: () => AudioTimestamp };
    const now = this.perfNow();
    try {
      const st = typeof c.getOutputTimestamp === 'function' ? c.getOutputTimestamp() : undefined;
      if (st && st.contextTime! > 0 && st.performanceTime! > 0) return st.contextTime! + (perfMs - st.performanceTime!) / 1000;
    } catch {
      /* fall through */
    }
    const lat = this.time.live ? this.time.latency.read(this.ctx) : 0;
    return this.ctx.currentTime - lat + (perfMs - now) / 1000;
  }

  /**
   * v0.7 (§6.4 item 1): RMS level the speaker emitted at `perfMs` (performance.now() base), from the
   * buffers' envelopes at the exact scheduled positions, times every gain stage at that moment.
   * 0 when nothing sounded; null when something sounded whose envelope is unknown.
   */
  level(perfMs: number): number | null {
    if (!this.voices.length) return 0;
    const t = this.speakerTime(perfMs);
    let sum = 0;
    for (const v of this.voices) {
      if (t < v.start || t >= v.until) continue;
      if (!v.env) return null;
      const x = envelopeAt(v.env, v.offset + (t - v.start), v.dur) * v.fadeLine.at(t);
      sum += x * x;
    }
    return sum > 0 ? Math.sqrt(sum) * this.dipLine.at(t) * this.userLine.at(t) : 0;
  }

  /** Forgets sources silent for longer than LEVEL_HISTORY_S. */
  private prune(): void {
    const old = this.ctx.currentTime - LEVEL_HISTORY_S;
    if (this.voices.some((v) => v.until < old)) this.voices = this.voices.filter((v) => v.until >= old);
    this.dipLine.prune(old);
    this.userLine.prune(old);
  }
}

/** Envelope of a decoded buffer; null when it exposes no samples (stand-ins in tests). */
function bufferEnvelope(buf: AudioBuffer): Float32Array | null {
  if (typeof buf.getChannelData !== 'function' || !(buf.sampleRate > 0)) return null;
  const chans: Float32Array[] = [];
  for (let i = 0; i < (buf.numberOfChannels || 1); i++) chans.push(buf.getChannelData(i));
  return rmsEnvelope(chans, buf.sampleRate);
}
