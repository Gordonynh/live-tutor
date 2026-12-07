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
}

/** Manual clock for tests and screenshots: time moves only through `advance` / `set`. */
export class FakeClock implements Clock {
  running = false;
  epoch = 0;
  private t = 0;
  now(): number {
    return this.t;
  }
  start(): void {
    this.running = true;
    this.epoch++;
  }
  stop(): void {
    this.running = false;
    this.epoch++;
  }
  set(ms: number): void {
    this.t = Math.max(0, ms);
    this.epoch++;
  }
  /** Moves time forward if the clock is running; returns the new time. */
  advance(ms: number): number {
    if (this.running) this.t += ms;
    return this.t;
  }
}

/** The part of AudioContext the clock needs (lets tests pass a stub). */
export interface AudioTimeSource {
  readonly currentTime: number;
  readonly outputLatency?: number;
  readonly baseLatency?: number;
}

/**
 * audible = base + (ctx.currentTime − t0) − outputLatency, never below `base`.
 * `emitNow()` is the same without the latency: the timeline position whose samples are being
 * handed to the audio device right now. Audio is scheduled against the emit time, the board
 * follows the audible time, so both meet at the listener's ear.
 */
export class AudioClock implements Clock {
  running = false;
  epoch = 0;
  private base = 0;
  private t0 = 0;
  constructor(private readonly ctx: AudioTimeSource) {}

  get latencyMs(): number {
    const l = this.ctx.outputLatency || this.ctx.baseLatency || 0;
    return Number.isFinite(l) ? l * 1000 : 0;
  }
  emitNow(): number {
    return this.running ? this.base + (this.ctx.currentTime - this.t0) * 1000 : this.base;
  }
  now(): number {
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
    this.running = false;
    this.epoch++;
  }
  set(ms: number): void {
    this.base = Math.max(0, ms);
    this.t0 = this.ctx.currentTime;
    this.epoch++;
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
  get outputLatency(): number {
    return this.isLive ? this.ctx.outputLatency || this.ctx.baseLatency || 0 : 0;
  }
  /** Converts a time on this base to AudioContext time (valid while live). */
  toContext(t: number): number {
    return t - this.offset;
  }
}

/** Wall clock fallback when there is no AudioContext (silent playback only). */
export class PerfClock extends AudioClock {
  constructor(nowMs: () => number = () => performance.now()) {
    super({
      get currentTime() {
        return nowMs() / 1000;
      },
    });
  }
}
