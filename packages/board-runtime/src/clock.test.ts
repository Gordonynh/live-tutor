import { describe, expect, it } from 'vitest';
import {
  AudioClock,
  boardTime,
  clampSyncMs,
  ContextTime,
  FakeClock,
  isPlaceholderLatency,
  LATENCY_ASSUMED_S,
  LATENCY_CAP_S,
  OutputLatency,
  PerfClock,
  SYNC_LIMIT_MS,
  type AudioTimeSource,
} from './clock';

describe('FakeClock', () => {
  it('moves only while running and only through advance/set', () => {
    const c = new FakeClock();
    expect(c.now()).toBe(0);
    c.advance(500);
    expect(c.now()).toBe(0); // not running
    c.start();
    c.advance(500);
    c.advance(250);
    expect(c.now()).toBe(750);
    c.stop();
    c.advance(1000);
    expect(c.now()).toBe(750);
    c.set(3000);
    expect(c.now()).toBe(3000);
    expect(c.running).toBe(false);
    c.set(-5);
    expect(c.now()).toBe(0);
  });

  it('bumps the epoch on every transport change', () => {
    const c = new FakeClock();
    const e0 = c.epoch;
    c.start();
    c.set(10);
    c.stop();
    expect(c.epoch).toBe(e0 + 3);
  });
});

describe('AudioClock', () => {
  const ctx = { currentTime: 10, outputLatency: 0.05 };

  it('is audible time: context time minus start minus output latency', () => {
    ctx.currentTime = 10;
    const c = new AudioClock(ctx);
    c.set(2000);
    c.start();
    expect(c.now()).toBe(2000); // nothing audible yet
    ctx.currentTime = 10.03;
    expect(c.now()).toBe(2000); // still inside the output latency
    expect(c.emitNow()).toBeCloseTo(2030);
    ctx.currentTime = 11;
    expect(c.now()).toBeCloseTo(2950);
    expect(c.emitNow()).toBeCloseTo(3000);
    expect(c.ctxTimeAt(4000)).toBeCloseTo(12); // samples for t=4000 leave at ctx time 12
  });

  it('freezes on stop and continues from there', () => {
    ctx.currentTime = 20;
    const c = new AudioClock(ctx);
    c.start();
    ctx.currentTime = 21;
    c.stop();
    expect(c.now()).toBeCloseTo(950);
    ctx.currentTime = 30;
    expect(c.now()).toBeCloseTo(950);
    c.start();
    ctx.currentTime = 30.55;
    expect(c.now()).toBeCloseTo(1450);
  });

  it('seeks while running', () => {
    ctx.currentTime = 40;
    const c = new AudioClock(ctx);
    c.start();
    ctx.currentTime = 41;
    c.set(9000);
    ctx.currentTime = 41.25;
    expect(c.now()).toBeCloseTo(9200);
    expect(c.running).toBe(true);
  });

  it('PerfClock runs on a wall clock without latency', () => {
    let ms = 1000;
    const c = new PerfClock(() => ms);
    c.start();
    ms = 1400;
    expect(c.now()).toBeCloseTo(400);
  });
});

describe('ContextTime', () => {
  it('follows the context while it runs, the wall clock while it is suspended or stalled, without jumps', () => {
    const ctx = { currentTime: 0, state: 'suspended', outputLatency: 0.02 };
    let wall = 100;
    const time = new ContextTime(ctx, () => wall);
    const clock = new AudioClock(time);
    clock.start();
    wall = 101; // suspended (autoplay policy): the wall clock drives
    expect(clock.now()).toBeCloseTo(1000);
    expect(time.live).toBe(false);
    expect(time.outputLatency).toBe(0);

    ctx.state = 'running'; // resumed after a user gesture
    ctx.currentTime = 0.5;
    wall = 101.1;
    expect(clock.emitNow()).toBeCloseTo(1100); // no jump at the switch
    expect(time.live).toBe(true);
    ctx.currentTime = 1.5;
    wall = 102.4; // the context is the master now, the wall clock is ignored
    expect(clock.emitNow()).toBeCloseTo(2100);
    expect(clock.now()).toBeCloseTo(2080); // minus output latency
    expect(time.toContext(clock.ctxTimeAt(3100))).toBeCloseTo(2.5);

    wall = 102.6; // context stops advancing: tolerated for 0.25 s ...
    expect(clock.emitNow()).toBeCloseTo(2100);
    wall = 102.7; // ... then the wall clock takes over from where it was
    expect(clock.emitNow()).toBeCloseTo(2100);
    expect(time.live).toBe(false);
    wall = 103.7;
    expect(clock.now()).toBeCloseTo(3100);
    expect(time.generation).toBe(2);
  });
});

// ---------------- v0.6 (docs/V05-ARCH.md §5.3)

/** A stand-in AudioContext with every member OutputLatency reads. */
interface FakeCtx {
  currentTime: number;
  sampleRate?: number;
  outputLatency?: number;
  baseLatency?: number;
  state?: string;
  stamp?: { contextTime?: number; performanceTime?: number } | (() => never);
  getOutputTimestamp?(): { contextTime?: number; performanceTime?: number };
}
function fakeCtx(init: Omit<FakeCtx, 'getOutputTimestamp'>): FakeCtx {
  const ctx: FakeCtx = { ...init };
  if ('stamp' in init)
    ctx.getOutputTimestamp = () => {
      const s = ctx.stamp;
      return typeof s === 'function' ? s() : (s ?? {});
    };
  return ctx;
}

describe('OutputLatency', () => {
  it('discards the WebKit placeholder 512 / sampleRate', () => {
    expect(isPlaceholderLatency(512 / 24000, 24000)).toBe(true);
    expect(isPlaceholderLatency(512 / 48000, 48000)).toBe(true);
    expect(isPlaceholderLatency(512 / 44100 + 2e-9, 44100)).toBe(false);
    expect(isPlaceholderLatency(512 / 24000, undefined)).toBe(false); // no rate known: cannot tell
    const ctx = fakeCtx({ currentTime: 3, sampleRate: 24000, outputLatency: 512 / 24000 });
    expect(OutputLatency.estimate(ctx, 1000)).toEqual({ seconds: LATENCY_ASSUMED_S, from: 'assumed' });
    // with a base latency it falls back to that, never to the placeholder
    ctx.baseLatency = 0.01;
    expect(OutputLatency.estimate(ctx, 1000)).toEqual({ seconds: 0.01, from: 'base' });
    // a real value just beside the placeholder is kept
    ctx.outputLatency = 512 / 24000 + 1e-6;
    expect(OutputLatency.estimate(ctx, 1000).from).toBe('output');
  });

  it('trusts a real outputLatency first, even when a timestamp is available', () => {
    const ctx = fakeCtx({ currentTime: 10, sampleRate: 48000, outputLatency: 0.032, stamp: { contextTime: 9.9, performanceTime: 5000 } });
    expect(OutputLatency.estimate(ctx, 5000)).toEqual({ seconds: 0.032, from: 'output' });
  });

  it('uses the timestamp method otherwise, clamped to [0, 0.4] s', () => {
    // the sample at context time 9.95 reaches the speaker at perf 5000 ms; now is perf 5010 ms:
    // the speaker plays 9.96 while currentTime is 10.0 → 40 ms
    const ctx = fakeCtx({ currentTime: 10, sampleRate: 24000, outputLatency: 512 / 24000, stamp: { contextTime: 9.95, performanceTime: 5000 } });
    const e = OutputLatency.estimate(ctx, 5010);
    expect(e.from).toBe('timing');
    expect(e.seconds).toBeCloseTo(0.04, 9);
    // an absurd stamp (2 s behind) is capped at 0.4 s
    ctx.stamp = { contextTime: 8, performanceTime: 5000 };
    expect(OutputLatency.estimate(ctx, 5000)).toEqual({ seconds: LATENCY_CAP_S, from: 'timing' });
    // a stamp ahead of currentTime clamps to 0, which is not an estimate: fall back
    ctx.stamp = { contextTime: 10.2, performanceTime: 5000 };
    expect(OutputLatency.estimate(ctx, 5000)).toEqual({ seconds: LATENCY_ASSUMED_S, from: 'assumed' });
    // Safari may answer zeros: not a measurement (it would read as 5 s, capped to 0.4)
    ctx.stamp = { contextTime: 0, performanceTime: 0 };
    expect(OutputLatency.estimate(ctx, 5000).from).toBe('assumed');
    ctx.stamp = { contextTime: 9.95, performanceTime: 0 };
    expect(OutputLatency.estimate(ctx, 5000).from).toBe('assumed');
    // missing or non-numeric fields, or a throwing method: not a timestamp
    ctx.stamp = { contextTime: 9.95 };
    expect(OutputLatency.estimate(ctx, 5010).from).toBe('assumed');
    ctx.stamp = () => {
      throw new Error('not supported');
    };
    expect(OutputLatency.estimate(ctx, 5010).from).toBe('assumed');
  });

  it('falls back to baseLatency, then 25 ms; ignores zero, negative and non-finite values', () => {
    for (const bad of [0, -0.01, NaN, Infinity, undefined]) {
      expect(OutputLatency.estimate({ currentTime: 1, outputLatency: bad, baseLatency: 0.005 }, 0)).toEqual({ seconds: 0.005, from: 'base' });
      expect(OutputLatency.estimate({ currentTime: 1, outputLatency: bad, baseLatency: bad }, 0)).toEqual({ seconds: 0.025, from: 'assumed' });
    }
  });

  it('re-estimates at most once per 1000 ms', () => {
    let perf = 0;
    const ctx = fakeCtx({ currentTime: 1, outputLatency: 0.05 });
    const lat = new OutputLatency(() => perf);
    expect(lat.read(ctx)).toBe(0.05);
    ctx.outputLatency = 0.08;
    perf = 999;
    expect(lat.read(ctx)).toBe(0.05);
    expect(lat.current).toEqual({ seconds: 0.05, from: 'output' });
    perf = 1000;
    expect(lat.read(ctx)).toBe(0.08);
    ctx.outputLatency = 0.02;
    perf = 1500;
    expect(lat.read(ctx)).toBe(0.08);
    lat.reset(); // e.g. the output device changed
    expect(lat.read(ctx)).toBe(0.02);
  });
});

describe('AudioClock v0.6: estimated latency', () => {
  it('ignores the placeholder: a WebKit context at 24 kHz is read with 25 ms, not 21.3 ms', () => {
    const ctx = fakeCtx({ currentTime: 0, sampleRate: 24000, outputLatency: 512 / 24000 });
    const c = new AudioClock(ctx as AudioTimeSource);
    c.start();
    ctx.currentTime = 1;
    expect(c.latencyMs).toBeCloseTo(25, 9);
    expect(c.now()).toBeCloseTo(975, 9);
  });

  it('uses the timestamp method on a context without a usable outputLatency', () => {
    let perf = 5010;
    const ctx = fakeCtx({ currentTime: 0, sampleRate: 48000, stamp: { contextTime: 0, performanceTime: 0 } });
    const c = new AudioClock(ctx as AudioTimeSource, new OutputLatency(() => perf));
    c.start();
    ctx.currentTime = 10;
    ctx.stamp = { contextTime: 9.95, performanceTime: 5000 };
    expect(c.latencyMs).toBeCloseTo(40, 6);
    expect(c.now()).toBeCloseTo(9960, 6);
    ctx.stamp = { contextTime: 3, performanceTime: 5000 };
    perf = 6100;
    expect(c.latencyMs).toBeCloseTo(400, 9); // clamped
  });

  it('ContextTime estimates while the context drives and reports 0 while the wall clock does', () => {
    let wall = 100;
    let perf = 0;
    const ctx = fakeCtx({ currentTime: 0, state: 'running', sampleRate: 24000, outputLatency: 512 / 24000, baseLatency: 0.012 });
    const time = new ContextTime(ctx, () => wall, 0.25, new OutputLatency(() => perf));
    const clock = new AudioClock(time);
    clock.start();
    ctx.currentTime = 0.5;
    wall = 100.5;
    expect(time.outputLatency).toBe(0.012); // placeholder dropped, base latency used
    expect(clock.latencyMs).toBeCloseTo(12, 9);
    expect(clock.now()).toBeCloseTo(488, 6);
    ctx.state = 'suspended';
    wall = 101;
    perf = 2000;
    expect(time.outputLatency).toBe(0);
    expect(clock.latencyMs).toBe(0);
  });

  it('PerfClock has no latency at all', () => {
    let ms = 0;
    const c = new PerfClock(() => ms);
    expect(c.latencyMs).toBe(0);
    c.start();
    ms = 250;
    expect(c.now()).toBe(250);
  });
});

describe('syncMs v0.6: board only', () => {
  it('clamps to [−300, 300] and treats non-numbers as 0', () => {
    expect(SYNC_LIMIT_MS).toBe(300);
    expect(clampSyncMs(120)).toBe(120);
    expect(clampSyncMs(-80)).toBe(-80);
    expect(clampSyncMs(301)).toBe(300);
    expect(clampSyncMs(-1e9)).toBe(-300);
    expect(clampSyncMs(NaN)).toBe(0);
    expect(clampSyncMs(Infinity)).toBe(0);
    expect(clampSyncMs('200')).toBe(0);
    expect(clampSyncMs(undefined)).toBe(0);
    expect(Object.is(clampSyncMs(-0), 0)).toBe(true);
    const c = new AudioClock({ currentTime: 0 }, null);
    expect(c.setSyncMs(-500)).toBe(-300);
    c.syncMs = 40;
    expect(c.syncMs).toBe(40);
    const f = new FakeClock();
    expect(f.setSyncMs(999)).toBe(300);
    f.syncMs = Number.NaN;
    expect(f.syncMs).toBe(0);
  });

  it('moves the board while running; now(), emitNow() and ctxTimeAt() (pos.ms, halt.ms, audio) never include it', () => {
    const ctx = { currentTime: 10, outputLatency: 0.05 };
    const c = new AudioClock(ctx, null); // latency read from ctx.outputLatency directly
    const ref = new AudioClock(ctx, null);
    c.syncMs = 200;
    for (const k of [c, ref]) {
      k.set(1000);
      k.start();
    }
    ctx.currentTime = 11;
    expect(c.now()).toBe(ref.now()); // what pos / halt report
    expect(c.now()).toBeCloseTo(1950);
    expect(c.emitNow()).toBe(ref.emitNow()); // what audio is scheduled on
    expect(c.ctxTimeAt(3000)).toBe(ref.ctxTimeAt(3000));
    expect(c.boardNow()).toBeCloseTo(2150); // the board runs 200 ms ahead
    expect(boardTime(c, 12)).toBeCloseTo(2162); // plus the frame lead
    c.syncMs = -300;
    expect(c.boardNow(12)).toBeCloseTo(1662);
    expect(c.now()).toBeCloseTo(1950);
    // stop: the board shows exactly the stopped position, no offset, no lead
    c.stop();
    expect(c.now()).toBeCloseTo(1950);
    expect(c.boardNow(16)).toBeCloseTo(1950);
    // never below 0
    c.set(100);
    c.start();
    expect(c.boardNow()).toBe(0);
  });

  it('works on any Clock, including FakeClock and clocks without syncMs', () => {
    const f = new FakeClock();
    f.syncMs = -50;
    f.set(1000);
    expect(boardTime(f, 10)).toBe(1000); // stopped
    f.start();
    expect(boardTime(f, 10)).toBe(960);
    expect(f.now()).toBe(1000);
    expect(boardTime(f, NaN)).toBe(950); // a broken lead counts as none
    const bare = { now: () => 500, running: true, epoch: 0, start() {}, stop() {}, set() {} };
    expect(boardTime(bare, 8)).toBe(508);
  });
});
