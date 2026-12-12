// FrameClock (review item 7): frame times from the worklet's context clock, not from main-thread arrival.
import { describe, expect, it } from 'vitest';
import { FrameClock } from './clock';

describe('FrameClock', () => {
  it('long tasks that delay delivery by 100–250 ms do not move the frame times; arrival times would', () => {
    let s = 3;
    const rnd = (): number => ((s = (s * 16807) % 2147483647) / 2147483647);
    const c = new FrameClock();
    const offset = 1234.5; // performance.now() at context time 0
    let busyUntil = -Infinity;
    let worstClock = 0;
    let worstArrival = 0;
    for (let i = 0; i < 3000; i++) {
      const mid = i * 0.032 + 0.016; // context time of the frame's middle, s
      const ready = offset + (mid + 0.016) * 1000 + 3; // the frame is complete 16 ms later, posted 3 ms after
      if (ready >= busyUntil && rnd() < 0.5 * 0.032) busyUntil = ready + 100 + 150 * rnd(); // 0.5 long tasks / s
      const arrival = Math.max(ready, busyUntil) + rnd();
      const truth = offset + mid * 1000;
      if (i > 64) {
        worstClock = Math.max(worstClock, Math.abs(c.at(mid, arrival) - truth - 19));
        worstArrival = Math.max(worstArrival, Math.abs(arrival - 16 - truth - 19));
      } else c.at(mid, arrival);
    }
    expect(worstClock).toBeLessThanOrEqual(1); // a constant offset (19 ms here) folds into the echo delay
    expect(worstArrival).toBeGreaterThan(100);
  });

  it('follows a real jump of the clocks within one window, and reset() forgets', () => {
    const c = new FrameClock(8);
    for (let i = 0; i < 8; i++) c.at(i * 0.032, 1000 + i * 32);
    expect(c.at(0.256, 1000 + 256)).toBeCloseTo(1256, 6);
    // the context was suspended for 2 s: its clock lags the page by 2 s more from now on
    let t = 0;
    for (let i = 0; i < 8; i++) t = c.at(0.288 + i * 0.032, 3288 + i * 32);
    expect(t).toBeCloseTo(3288 + 7 * 32, 6);
    c.reset();
    expect(c.at(5, 9000)).toBe(9000);
  });
});
