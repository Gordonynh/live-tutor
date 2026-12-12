// The audible clock. Everything on the board is a pure function of `now()`;
// pause, seek, interrupt and replay only move this clock (MVP-ARCH §4.3).

export interface Clock {
  /** Audible position in ms on the active track. */
  now(): number;
  readonly running: boolean;
  /** Bumped on every start / stop / set; audio scheduled under an older epoch is stale. */
  readonly epoch: number;
  start(): void;
  stop(): void;
  /** Jump to `ms`; keeps the running state. */
  set(ms: number): void;
  /**
   * v0.6: the learner's board-vs-sound offset in ms (`lt.pref.syncMs`, §5.3). It moves the board only
   * (`boardTime`); `now()`, and so every `pos` / `halt` report, never includes it.
   */
  syncMs?: number;
  /**
   * v0.8 (§5.7): external-source mode, for a streamed sentence of a live answer only. From `atMs` on, the
   * clock runs on the frames `src` reports played (the ring worklet), so it holds through the pre-buffer and
   * through underruns and never runs ahead of the sound. `set`, `stop` and `unfollow` leave the mode.
   */
  follow?(src: ExternalTime, atMs: number): void;
  /** v0.8: back to the clock's own time base, continuing from where the external source had it. */
  unfollow?(): void;
  /** v0.8: in external-source mode */
  readonly following?: boolean;
}

/** v0.8 (§5.7): what the clock follows in external-source mode (`StreamClip`). */
export interface ExternalTime {
  /**
   * ms of the source handed to the audio device since the clock started following it (before output
   * latency); it only grows while sound is produced. Not finite = nothing known yet (treated as 0).
   */
  playedMs(): number;
}

const playedOf = (src: ExternalTime): number => {
  const v = src.playedMs();
  return Number.isFinite(v) && v > 0 ? v : 0;
};

/** v0.6 (§5.3): the learner's offset is kept within ±this many ms. */
export const SYNC_LIMIT_MS = 300;

/** Clamps a board-vs-sound offset to [−300, 300] ms; anything that is not a finite number is 0. */
export function clampSyncMs(ms: unknown): number {
  const v = typeof ms === 'number' && Number.isFinite(ms) ? ms : 0;
  return Math.min(SYNC_LIMIT_MS, Math.max(-SYNC_LIMIT_MS, v)) || 0;
}

/**
 * v0.6 (§4.2, §5.3): the time the board is drawn at, `clock.now() + leadMs + syncMs`, never below 0.
 * `leadMs` is the frame lead (until the frame being drawn reaches the screen, `FrameCadence`). Both
 * the lead and the learner's offset only apply while the clock runs: a stopped board shows exactly
 * the reported position, so a pause or a poll gate never shows ink ahead of (or behind) the sound.
 * Only for drawing: audio is scheduled on `emitNow()` and positions are reported from `now()`.
 */
export function boardTime(clock: Clock, leadMs = 0): number {
  const t = clock.now();
  if (!clock.running) return t;
  return Math.max(0, t + (Number.isFinite(leadMs) ? leadMs : 0) + clampSyncMs(clock.syncMs));
}

/** Manual clock for tests and screenshots: time moves only through `advance` / `set`. */
export class FakeClock implements Clock {
  running = false;
  epoch = 0;
  private t = 0;
  private sync = 0;
  /** v0.8: external source and the time it was followed from */
  private ext: ExternalTime | null = null;
  private extAt = 0;
  get syncMs(): number {
    return this.sync;
  }
  set syncMs(ms: number) {
    this.sync = clampSyncMs(ms);
  }
  /** Same as assigning `syncMs`; returns the value kept. */
  setSyncMs(ms: number): number {
    this.syncMs = ms;
    return this.sync;
  }
  now(): number {
    if (this.ext && this.running) this.t = Math.max(this.t, this.extAt + playedOf(this.ext));
    return this.t;
  }
  start(): void {
    this.running = true;
    this.epoch++;
  }
  stop(): void {
    this.now();
    this.ext = null;
    this.running = false;
    this.epoch++;
  }
  set(ms: number): void {
    this.ext = null;
    this.t = Math.max(0, ms);
    this.epoch++;
  }
  /** Moves time forward if the clock is running (and not following a source); returns the new time. */
  advance(ms: number): number {
    if (this.running && !this.ext) this.t += ms;
    return this.now();
  }
  /** v0.8: runs on `src` from `atMs` (no output latency on a fake clock). */
  follow(src: ExternalTime, atMs: number): void {
    this.ext = src;
    this.extAt = Math.max(0, atMs);
    this.t = this.extAt;
    this.epoch++;
  }
  unfollow(): void {
    if (!this.ext) return;
    this.now();
    this.ext = null;
    this.epoch++;
  }
  get following(): boolean {
    return this.ext !== null;
  }
}

/** The part of AudioContext the clock needs (lets tests pass a stub). */
export interface AudioTimeSource {
  readonly currentTime: number;
  readonly outputLatency?: number;
  readonly baseLatency?: number;
  /** v0.6: read by `OutputLatency` to recognise the WebKit placeholder latency */
  readonly sampleRate?: number;
  /** v0.6: the timestamp method of `OutputLatency` (AudioContext.getOutputTimestamp) */
  getOutputTimestamp?(): { contextTime?: number; performanceTime?: number };
}

/** v0.6 (§5.3): latency assumed when nothing better is known, in seconds. */
export const LATENCY_ASSUMED_S = 0.025;
/** v0.6 (§5.3): the timestamp method is clamped to [0, this] seconds. */
export const LATENCY_CAP_S = 0.4;
/** v0.6 (§5.3): the estimate is renewed at most this often, in ms. */
export const LATENCY_EVERY_MS = 1000;

/**
 * Where the latency came from: `output` = `outputLatency`; `timing` = `getOutputTimestamp()`;
 * `base` = `baseLatency`; `assumed` = 25 ms.
 */
export type LatencyFrom = 'output' | 'timing' | 'base' | 'assumed';

export interface LatencyEstimate {
  /** seconds between a sample leaving `currentTime` and reaching the listener */
  seconds: number;
  from: LatencyFrom;
}

/** True when `v` is the placeholder some WebKit builds report for `outputLatency`: 512 / sampleRate. */
export function isPlaceholderLatency(v: number, sampleRate: number | undefined): boolean {
  return !!sampleRate && Number.isFinite(sampleRate) && sampleRate > 0 && Math.abs(v - 512 / sampleRate) < 1e-9;
}

const positive = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0;

/**
 * Output latency of an AudioContext (v0.6, §5.3): how far behind `currentTime` the listener hears.
 * In order of trust:
 *   1. `outputLatency`, when it is a positive finite number and not the WebKit placeholder 512 / sampleRate;
 *   2. the timestamp method, `currentTime − (contextTime + (perfNow − performanceTime) / 1000)`,
 *      clamped to [0, 0.4] s, when it is above 0 and the stamp's two times are positive (Safari may
 *      answer zeros, which would otherwise read as a large latency);
 *   3. `baseLatency`, when positive;
 *   4. 25 ms.
 * `read` renews the estimate at most once per second and otherwise answers the last one.
 */
export class OutputLatency {
  private last: LatencyEstimate = { seconds: LATENCY_ASSUMED_S, from: 'assumed' };
  private at = -Infinity;

  constructor(
    /** ms, the same time base as `getOutputTimestamp().performanceTime` (performance.now) */
    private readonly perfNow: () => number = () => performance.now(),
    private readonly everyMs = LATENCY_EVERY_MS,
  ) {}

  /** One estimate, no throttling. `perfNow` in ms on the performance.now time base. */
  static estimate(ctx: AudioTimeSource, perfNow: number): LatencyEstimate {
    const out = ctx.outputLatency;
    if (positive(out) && !isPlaceholderLatency(out, ctx.sampleRate)) return { seconds: out, from: 'output' };
    let stamp: { contextTime?: number; performanceTime?: number } | undefined;
    try {
      stamp = typeof ctx.getOutputTimestamp === 'function' ? ctx.getOutputTimestamp() : undefined;
    } catch {
      stamp = undefined;
    }
    const c = stamp?.contextTime;
    const p = stamp?.performanceTime;
    // a stamp of zeros (Safari before the first output) measures nothing
    if (positive(c) && positive(p) && Number.isFinite(perfNow)) {
      const atSpeaker = c + (perfNow - p) / 1000;
      const s = Math.min(LATENCY_CAP_S, Math.max(0, ctx.currentTime - atSpeaker));
      if (s > 0) return { seconds: s, from: 'timing' };
    }
    if (positive(ctx.baseLatency)) return { seconds: ctx.baseLatency, from: 'base' };
    return { seconds: LATENCY_ASSUMED_S, from: 'assumed' };
  }

  /** Seconds; re-estimated when the last estimate is at least `everyMs` old. */
  read(ctx: AudioTimeSource): number {
    const now = this.perfNow();
    if (!(now - this.at < this.everyMs)) {
      this.last = OutputLatency.estimate(ctx, now);
      this.at = now;
    }
    return this.last.seconds;
  }

  /** The estimate `read` answers now (without renewing it). */
  get current(): LatencyEstimate {
    return { ...this.last };
  }

  /** Forget the estimate: the next `read` measures again (e.g. after the output device changed). */
  reset(): void {
    this.at = -Infinity;
  }
}

/**
 * audible = base + (ctx.currentTime − t0) − outputLatency, never below `base`.
 * `emitNow()` is the same without the latency: the timeline position whose samples are being
 * handed to the audio device right now. Audio is scheduled against the emit time, the board
 * follows the audible time, so both meet at the listener's ear.
 *
 * v0.6: the latency is `OutputLatency`'s estimate (over a `ContextTime`, the one it keeps, which is 0
 * while the wall clock drives). `syncMs` is the learner's offset: it is kept here for `boardTime`
 * and never enters `now()`, `emitNow()` or `ctxTimeAt()`.
 */
export class AudioClock implements Clock {
  running = false;
  epoch = 0;
  private base = 0;
  private t0 = 0;
  private sync = 0;
  /** v0.8: external source (§5.7), the clock time it was followed from, and the highest time answered */
  private ext: ExternalTime | null = null;
  private extAt = 0;
  private extMax = 0;
  /** null when the time source estimates its own latency (`ContextTime`) */
  private readonly latency: OutputLatency | null;
  constructor(
    private readonly ctx: AudioTimeSource,
    latency?: OutputLatency | null,
  ) {
    this.latency = latency !== undefined ? latency : ctx instanceof ContextTime ? null : new OutputLatency();
  }

  get latencyMs(): number {
    const s = this.latency ? this.latency.read(this.ctx) : this.ctx.outputLatency;
    return positive(s) ? s * 1000 : 0;
  }
  /** v0.6: learner's board-vs-sound offset, clamped to [−300, 300] ms; board only (`boardTime`). */
  get syncMs(): number {
    return this.sync;
  }
  set syncMs(ms: number) {
    this.sync = clampSyncMs(ms);
  }
  /** Same as assigning `syncMs`; returns the value kept. */
  setSyncMs(ms: number): number {
    this.syncMs = ms;
    return this.sync;
  }
  /** v0.6: `boardTime(this, leadMs)`. */
  boardNow(leadMs = 0): number {
    return boardTime(this, leadMs);
  }
  emitNow(): number {
    if (this.ext && this.running) return this.extAt + playedOf(this.ext);
    return this.running ? this.base + (this.ctx.currentTime - this.t0) * 1000 : this.base;
  }
  now(): number {
    if (this.ext && this.running) {
      // v0.8: frames played minus the output latency, never backwards (a report may correct the
      // extrapolation of the previous one slightly downwards)
      this.extMax = Math.max(this.extMax, this.extAt + Math.max(0, playedOf(this.ext) - this.latencyMs));
      return this.extMax;
    }
    return this.running ? Math.max(this.base, this.emitNow() - this.latencyMs) : this.base;
  }
  /** AudioContext time at which samples for timeline position `ms` must be emitted. */
  ctxTimeAt(ms: number): number {
    return this.t0 + (ms - this.base) / 1000;
  }
  start(): void {
    if (this.running) return;
    this.t0 = this.ctx.currentTime;
    this.running = true;
    this.epoch++;
  }
  stop(): void {
    if (!this.running) return;
    this.base = this.now();
    this.ext = null;
    this.running = false;
    this.epoch++;
  }
  set(ms: number): void {
    this.ext = null;
    this.base = Math.max(0, ms);
    this.t0 = this.ctx.currentTime;
    this.epoch++;
  }
  /**
   * v0.8 (§5.7): external-source mode from `atMs`: `emitNow() = atMs + src.playedMs()`, `now()` = that minus
   * the output latency (held at `atMs` until the first sample is heard), never decreasing. Only for a
   * streamed sentence of a live answer; the main track never follows anything.
   */
  follow(src: ExternalTime, atMs: number): void {
    this.ext = src;
    this.extAt = Math.max(0, atMs);
    this.extMax = this.extAt;
    this.base = this.extAt;
    this.t0 = this.ctx.currentTime;
    this.epoch++;
  }
  /**
   * v0.8: back to the context clock without a jump: the heard position stays where it is and the emit
   * position keeps its lead of one output latency (what the ring already emitted is still on its way).
   */
  unfollow(): void {
    if (!this.ext) return;
    if (this.running) {
      const heard = this.now();
      const emit = this.emitNow();
      this.base = heard;
      this.t0 = this.ctx.currentTime - Math.max(0, emit - heard) / 1000;
    }
    this.ext = null;
    this.epoch++;
  }
  get following(): boolean {
    return this.ext !== null;
  }
}

/** The part of AudioContext that ContextTime watches. */
export interface AudioContextLike extends AudioTimeSource {
  readonly state?: string;
}

/**
 * AudioContext time that keeps going when the context does not: while the context is suspended
 * (autoplay policy) or stalled (no output device, a throttled page) it follows the wall clock, and
 * it switches back without a jump once the context moves again. Only differences of `currentTime`
 * are meaningful. Silent lessons therefore play everywhere; audio is only scheduled while `live`.
 */
export class ContextTime implements AudioTimeSource {
  /** bumped whenever the source switches between context and wall clock */
  generation = 0;
  private isLive = false;
  private offset = 0;
  private lastRaw = NaN;
  private lastMove = -Infinity;

  constructor(
    private readonly ctx: AudioContextLike,
    private readonly wall: () => number = () => performance.now() / 1000,
    /** seconds without progress after which a running context counts as stalled */
    private readonly stallS = 0.25,
    /** v0.6: output latency estimate of `ctx` */
    readonly latency: OutputLatency = new OutputLatency(),
  ) {}

  get currentTime(): number {
    const wall = this.wall();
    const raw = this.ctx.currentTime;
    if (raw !== this.lastRaw) {
      this.lastRaw = raw;
      this.lastMove = wall;
    }
    const live = (this.ctx.state ?? 'running') === 'running' && wall - this.lastMove < this.stallS;
    if (live !== this.isLive) {
      // keep the value the old source has right now, then continue on the new one
      const now = (this.isLive ? raw : wall) + this.offset;
      this.isLive = live;
      this.offset = now - (live ? raw : wall);
      this.generation++;
    }
    return (live ? raw : wall) + this.offset;
  }
  /** true while `currentTime` follows the AudioContext, i.e. while audio can be scheduled */
  get live(): boolean {
    void this.currentTime;
    return this.isLive;
  }
  /** v0.6: `OutputLatency`'s estimate while the context drives; 0 while the wall clock does. */
  get outputLatency(): number {
    return this.live ? this.latency.read(this.ctx) : 0;
  }
  /** Converts a time on this base to AudioContext time (valid while live). */
  toContext(t: number): number {
    return t - this.offset;
  }
}

/** Wall clock fallback when there is no AudioContext (silent playback only). */
export class PerfClock extends AudioClock {
  constructor(nowMs: () => number = () => performance.now()) {
    super(
      {
        get currentTime() {
          return nowMs() / 1000;
        },
      },
      null, // nothing is heard: no output latency
    );
  }
}
