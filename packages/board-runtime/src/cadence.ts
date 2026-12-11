// FrameCadence (v0.6, docs/V05-ARCH.md §4.2, §5.3): the screen's frame period, as the median of the
// last 8 animation-frame intervals. What is drawn in an animation-frame callback reaches the screen at
// the next refresh, about `rafTs + period`; the player draws the board for that moment
// (`boardTime(clock, rafTs + period − performance.now())`). Only for drawing, never for audio.
//
// Rules: the period starts at a seed of 16.7 ms; an interval counts only when 0 < Δ ≤ 3 × seed (a stall,
// a background tab or the first frame after idling is ignored); the period is the median of the kept
// intervals (mean of the middle two for an even count), the seed while there are none; once 8 intervals
// are kept the seed follows the median, so a 120 Hz screen tightens its own acceptance bound.

/** Frame period assumed before any frame was measured, in ms (60 Hz). */
export const CADENCE_SEED_MS = 16.7;
/** Intervals the median is taken over. */
export const CADENCE_SAMPLES = 8;
/** An interval above this many seeds is not a frame interval (stall, hidden tab, idle restart). */
export const CADENCE_SPAN = 3;

export class FrameCadence {
  private readonly ring = new Float64Array(CADENCE_SAMPLES);
  private readonly sorted = new Float64Array(CADENCE_SAMPLES);
  private count = 0;
  private next = 0;
  private lastTs = NaN;
  private seed: number;
  private current: number;

  constructor(seedMs = CADENCE_SEED_MS) {
    this.seed = Number.isFinite(seedMs) && seedMs > 0 ? seedMs : CADENCE_SEED_MS;
    this.current = this.seed;
  }

  /** Frame period in ms: median of the kept intervals, or the seed while there are none. */
  get period(): number {
    return this.current;
  }

  /** Number of intervals kept (0 … 8). */
  get size(): number {
    return this.count;
  }

  /**
   * Feeds one animation-frame timestamp (ms). Returns the raw interval since the previous one (NaN for
   * the first frame after construction or `restart`), whether or not it was kept.
   */
  sample(ts: number): number {
    if (!Number.isFinite(ts)) return NaN;
    const dt = ts - this.lastTs;
    this.lastTs = ts;
    if (!(dt > 0 && dt <= CADENCE_SPAN * this.seed)) return dt;
    this.ring[this.next] = dt;
    this.next = (this.next + 1) % CADENCE_SAMPLES;
    if (this.count < CADENCE_SAMPLES) this.count++;
    this.current = this.median();
    if (this.count === CADENCE_SAMPLES) this.seed = this.current;
    return dt;
  }

  /** Forget the intervals (call when the frame loop stops): the next frame starts a fresh measurement. */
  restart(): void {
    this.count = 0;
    this.next = 0;
    this.lastTs = NaN;
    this.current = this.seed;
  }

  private median(): number {
    const n = this.count;
    const s = this.sorted.subarray(0, n);
    s.set(this.ring.subarray(0, n));
    s.sort();
    const h = n >> 1;
    return n % 2 ? s[h]! : (s[h - 1]! + s[h]!) / 2;
  }
}
