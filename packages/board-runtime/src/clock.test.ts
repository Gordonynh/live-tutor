import { describe, expect, it } from 'vitest';
import { AudioClock, ContextTime, FakeClock, PerfClock } from './clock';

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
