// clock (docs/V05-ARCH.md §6.4 item 2): capture times of uplink frames on the performance.now() base,
// the base of the playback reference (`AudioEngine.level(ms)`) the echo gate aligns against.

/**
 * Capture time of a frame on the performance.now() base, from the worklet's context time (`t`, seconds,
 * the frame's middle) and the main-thread arrival time. The arrival lag (arrival − context time) is at
 * its smallest when the main thread was free; each frame uses the smallest lag of the last `window`
 * frames (≈ 2 s), so a long task that delays delivery by 100–250 ms does not move the frame in time,
 * while a real jump of the clocks (a context resumed after a suspension, clock drift) is followed
 * within one window.
 */
export class FrameClock {
  private readonly lags: Float64Array;
  private n = 0;
  private i = 0;
  constructor(window = 64) {
    this.lags = new Float64Array(window);
  }

  /** `ctxSec`: context time of the frame's middle; `arrivalMs`: performance.now() when it arrived. */
  at(ctxSec: number, arrivalMs: number): number {
    this.lags[this.i] = arrivalMs - ctxSec * 1000;
    this.i = (this.i + 1) % this.lags.length;
    if (this.n < this.lags.length) this.n++;
    let lag = Infinity;
    for (let k = 0; k < this.n; k++) if (this.lags[k]! < lag) lag = this.lags[k]!;
    return ctxSec * 1000 + lag;
  }

  /** Forget the lags (new device: the worklet's clock is reset with it). */
  reset(): void {
    this.n = 0;
    this.i = 0;
  }
}
