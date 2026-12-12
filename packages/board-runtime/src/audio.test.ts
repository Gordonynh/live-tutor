import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Utt } from '@lt/contracts';
import { AudioEngine, DIP_HOLD_S, DIP_LEVEL, ENVELOPE_MS, FADE_S, GainLine, VOLUME_RAMP_S, envelopeAt, rmsEnvelope } from './audio';
import { AudioClock, ContextTime } from './clock';
import { appendEntry, emptyTrack } from './timeline';

// A stand-in for AudioContext that records what gets scheduled.
class FakeSource {
  started: [when: number, offset: number] | null = null;
  stopped = false;
  stopAt: number | undefined;
  buffer: unknown = null;
  onended: (() => void) | null = null;
  connect(): void {}
  disconnect(): void {}
  start(when = 0, offset = 0): void {
    this.started = [when, offset];
  }
  stop(when?: number): void {
    this.stopped = true;
    this.stopAt = when;
  }
}
type Ev = [kind: 'set' | 'ramp' | 'cancel', value: number, time: number];
class FakeParam {
  events: Ev[] = [];
  cancelScheduledValues(t: number): void {
    this.events.push(['cancel', NaN, t]);
  }
  setValueAtTime(v: number, t: number): void {
    this.events.push(['set', v, t]);
  }
  linearRampToValueAtTime(v: number, t: number): void {
    this.events.push(['ramp', v, t]);
  }
}
class FakeGain {
  gain = new FakeParam();
  connect(): void {}
  disconnect(): void {}
}
const RATE = 8000;
class FakeContext {
  currentTime = 10;
  state = 'running';
  outputLatency = 0.04;
  destination = {};
  sources: FakeSource[] = [];
  gains: FakeGain[] = [];
  /** performance.now() of the test, ms */
  perf = 1000;
  stamp = true;
  createGain(): FakeGain {
    const g = new FakeGain();
    this.gains.push(g);
    return g;
  }
  createBufferSource(): FakeSource {
    const s = new FakeSource();
    this.sources.push(s);
    return s;
  }
  /** the speaker plays what was rendered 40 ms ago */
  getOutputTimestamp(): { contextTime: number; performanceTime: number } {
    return this.stamp ? { contextTime: this.currentTime - 0.04, performanceTime: this.perf } : { contextTime: 0, performanceTime: 0 };
  }
  /** `byteLength / 1000` seconds of DC: 0.5 in the first second, 0.25 after */
  decodeAudioData(data: ArrayBuffer): Promise<unknown> {
    const duration = data.byteLength / 1000;
    const ch = new Float32Array(duration * RATE).map((_, i) => (i < RATE ? 0.5 : 0.25));
    return Promise.resolve({ duration, sampleRate: RATE, numberOfChannels: 1, getChannelData: () => ch });
  }
}

const utt = (id: string, dur: number, audio: string | null = `audio/${id}.mp3`): Utt => ({ id, say: id, audio, dur, timing: 'tts', times: [], ops: [] });
const urlOf = (e: { utt: Utt }): string | null => e.utt.audio && `/base/${e.utt.audio}`;

describe('AudioEngine', () => {
  let ctx: FakeContext;
  let wall: number;
  let time: ContextTime;
  let clock: AudioClock;
  let engine: AudioEngine;
  const track = emptyTrack();
  appendEntry(track, utt('u1', 2000)); // 0..2000
  appendEntry(track, utt('u2', 3000)); // 2350..5350
  appendEntry(track, utt('u3', 1000, null)); // silent

  beforeEach(async () => {
    // every "file" decodes to a 2-second buffer, except the missing one
    vi.stubGlobal('fetch', (url: string) => Promise.resolve({ ok: !url.includes('missing'), status: 404, arrayBuffer: () => Promise.resolve(new ArrayBuffer(2000)) }));
    ctx = new FakeContext();
    wall = 500;
    time = new ContextTime(ctx, () => wall);
    clock = new AudioClock(time);
    engine = new AudioEngine(ctx as unknown as AudioContext, time, { perfNow: () => ctx.perf });
    void time.currentTime; // the context is seen moving: live
    await Promise.all(track.entries.map((e) => e.utt.audio && engine.preload(urlOf(e)!)));
  });
  afterEach(() => vi.unstubAllGlobals());

  const tick = (dt: number): void => {
    ctx.currentTime += dt;
    ctx.perf += dt * 1000;
    wall += dt;
    engine.sync(track.entries, urlOf, clock);
  };
  /** performance.now() at which the speaker emits context time `t` (inverse of speakerTime) */
  const perfAt = (t: number): number => ctx.perf + (t - (ctx.currentTime - 0.04)) * 1000;

  it('starts the current utterance at the emit position and pre-schedules the next one', () => {
    clock.set(500);
    clock.start();
    tick(0);
    expect(ctx.sources).toHaveLength(1);
    expect(ctx.sources[0]!.started).toEqual([0, 0.5]); // now, half a second into u1
    tick(0.5);
    expect(ctx.sources).toHaveLength(1); // nothing new: u1 is already playing
    tick(1.0); // emit = 2000: u2 starts in 350 ms
    expect(ctx.sources).toHaveLength(2);
    const [when, offset] = ctx.sources[1]!.started!;
    expect(offset).toBe(0);
    expect(when).toBeCloseTo(ctx.currentTime + 0.35); // sample-accurate start in the future
    expect(engine.active).toBe(2);
  });

  it('what is heard matches the audible clock: audio leads by the output latency', () => {
    clock.start();
    tick(1);
    expect(clock.emitNow()).toBeCloseTo(1000);
    expect(clock.now()).toBeCloseTo(960); // 40 ms of latency between emission and the ear
  });

  it('stops on pause and reschedules from the new position after a seek', () => {
    clock.start();
    tick(0.2);
    clock.stop();
    engine.sync(track.entries, urlOf, clock);
    expect(ctx.sources[0]!.stopped).toBe(true);
    expect(engine.active).toBe(0);
    clock.set(3350); // one second into u2
    clock.start();
    tick(0);
    expect(ctx.sources).toHaveLength(2);
    expect(ctx.sources[1]!.started).toEqual([0, 1]);
  });

  it('stays silent, without errors, when the file is missing or the context is not running', async () => {
    expect(await engine.preload('/base/missing.mp3')).toBeNull();
    ctx.state = 'suspended';
    clock.start();
    tick(0.3);
    expect(ctx.sources).toHaveLength(0);
    expect(engine.live).toBe(false);
    expect(clock.now()).toBeCloseTo(300); // the wall clock keeps the lesson moving
    ctx.state = 'running'; // e.g. after the first user gesture
    tick(0.1);
    expect(engine.live).toBe(true);
    expect(ctx.sources).toHaveLength(1);
    expect(ctx.sources[0]!.started![1]).toBeCloseTo(0.4);
  });

  // ---------------- v0.7 (docs/V05-ARCH.md §6.4 item 1, §6.6)

  it('keeps a 32 ms RMS envelope of every decoded buffer', () => {
    const env = engine.envelope('/base/audio/u1.mp3')!;
    expect(env).toBeInstanceOf(Float32Array);
    expect(env.length).toBe(Math.ceil((2 * 1000) / ENVELOPE_MS));
    expect(env[0]).toBeCloseTo(0.5);
    expect(env[env.length - 1]).toBeCloseTo(0.25);
    expect(engine.envelope('/base/never-loaded.mp3')).toBeNull();
  });

  it('level() is the envelope at the exact scheduled position, not a window maximum', () => {
    clock.start();
    tick(0); // u1 starts now (context time 10), offset 0
    const t0 = ctx.currentTime;
    expect(engine.level(perfAt(t0 - 0.1))).toBe(0); // before it starts
    expect(engine.level(perfAt(t0 + 0.5))).toBeCloseTo(0.5);
    expect(engine.level(perfAt(t0 + 1.5))).toBeCloseTo(0.25); // the second half is quieter
    // between cell centres at the 0.5 → 0.25 step: interpolated, never the maximum of the two
    const mid = engine.level(perfAt(t0 + 1.0))!;
    expect(mid).toBeGreaterThan(0.25);
    expect(mid).toBeLessThan(0.5);
    expect(engine.level(perfAt(t0 + 2.1))).toBe(0); // after u1, before u2
  });

  it('maps performance time to the speaker through getOutputTimestamp, or currentTime − latency', () => {
    expect(engine.speakerTime(ctx.perf)).toBeCloseTo(ctx.currentTime - 0.04);
    expect(engine.speakerTime(ctx.perf + 100)).toBeCloseTo(ctx.currentTime - 0.04 + 0.1);
    ctx.stamp = false; // Safari before the first output: zeros → the latency estimate
    expect(engine.speakerTime(ctx.perf)).toBeCloseTo(ctx.currentTime - 0.04);
  });

  it('two gain stages: the learner volume (30 ms ramp) times the dip; both are in level()', () => {
    clock.start();
    tick(0);
    const t0 = ctx.currentTime;
    engine.setVolume(0.5);
    const [user] = ctx.gains.slice(1, 2); // [dip stage, user stage, ...fade per source]
    expect(user!.gain.events.at(-1)).toEqual(['ramp', 0.5, t0 + VOLUME_RAMP_S]);
    expect(engine.level(perfAt(t0 + VOLUME_RAMP_S / 2))).toBeCloseTo(0.5 * 0.75); // mid-ramp
    expect(engine.level(perfAt(t0 + 0.5))).toBeCloseTo(0.25);
    engine.setVolume(7); // clamped
    expect(user!.gain.events.at(-1)![1]).toBe(1);
  });

  it(`dip(): ${DIP_LEVEL} in ${FADE_S * 1000} ms, back by itself ${DIP_HOLD_S} s after the last call; undip() at once`, () => {
    clock.start();
    tick(0);
    const t0 = ctx.currentTime;
    engine.dip();
    const dipParam = ctx.gains[0]!.gain;
    expect(dipParam.events).toEqual([
      ['cancel', NaN, t0],
      ['set', 1, t0],
      ['ramp', DIP_LEVEL, t0 + FADE_S],
      ['set', DIP_LEVEL, t0 + DIP_HOLD_S],
      ['ramp', 1, t0 + DIP_HOLD_S + FADE_S],
    ]);
    expect(engine.dipped).toBe(false); // the ramp has not moved yet at t0
    expect(engine.level(perfAt(t0 + 0.3))).toBeCloseTo(0.5 * DIP_LEVEL);
    expect(engine.level(perfAt(t0 + DIP_HOLD_S + FADE_S + 0.01))).toBeCloseTo(0.5); // recovered
    tick(0.5);
    expect(engine.dipped).toBe(true);
    engine.dip(); // renewed at t0 + 0.5: still dipped at t0 + 0.9
    expect(engine.level(perfAt(t0 + 0.9))).toBeCloseTo(0.5 * DIP_LEVEL);
    expect(engine.level(perfAt(t0 + 0.5 + DIP_HOLD_S + FADE_S + 0.01))).toBeCloseTo(0.25); // (second half of u1)
    engine.undip();
    expect(dipParam.events.at(-1)).toEqual(['ramp', 1, ctx.currentTime + FADE_S]);
    expect(engine.level(perfAt(ctx.currentTime + 0.1))).toBeCloseTo(0.5);
    engine.dip(0.4); // the echo gate's soft dip
    expect(dipParam.events.at(-3)![1]).toBe(0.4);
  });

  it('a dip in the middle of a ramp holds the value it had (no jump)', () => {
    clock.start();
    tick(0);
    engine.dip();
    tick(FADE_S / 2); // half-way down: 0.6
    engine.undip();
    const ev = ctx.gains[0]!.gain.events;
    expect(ev.at(-2)![0]).toBe('set');
    expect(ev.at(-2)![1]).toBeCloseTo(0.6);
  });

  it('stop() fades what sounds out over 15 ms and cancels what has not started', () => {
    clock.set(1960);
    clock.start();
    tick(0); // u1 now (40 ms left), u2 scheduled 390 ms ahead
    expect(ctx.sources).toHaveLength(2);
    const t0 = ctx.currentTime;
    engine.stop();
    const [u1, u2] = ctx.sources;
    expect(u1!.stopAt).toBeCloseTo(t0 + FADE_S); // stops when the fade is over
    expect(u2!.stopped).toBe(true);
    expect(u2!.stopAt).toBeUndefined(); // cancelled at once
    const fade = ctx.gains[2]!.gain.events; // u1's own gain
    expect(fade.at(-1)).toEqual(['ramp', 0, t0 + FADE_S]);
    expect(engine.active).toBe(0);
    // the reference follows the fade: half-way, then silent
    expect(engine.level(perfAt(t0 + FADE_S / 2))).toBeCloseTo(0.25 * 0.5); // u1 is in its quieter second
    expect(engine.level(perfAt(t0 + FADE_S + 0.001))).toBe(0);
    expect(engine.level(perfAt(t0 + 0.5))).toBe(0); // u2 never sounds
    engine.stop(); // a second stop changes nothing
    expect(u1!.stopAt).toBeCloseTo(t0 + FADE_S);
  });

  it('stop(0) cuts at once', () => {
    clock.start();
    tick(0);
    engine.stop(0);
    expect(ctx.sources[0]!.stopped).toBe(true);
    expect(ctx.sources[0]!.stopAt).toBeUndefined();
    expect(engine.level(perfAt(ctx.currentTime + 0.001))).toBe(0);
  });

  it('level() is null while something plays whose envelope is unknown', async () => {
    const plain = new FakeContext();
    plain.decodeAudioData = (data: ArrayBuffer) => Promise.resolve({ duration: data.byteLength / 1000 }); // no samples
    const t = new ContextTime(plain, () => wall);
    const c = new AudioClock(t);
    const e = new AudioEngine(plain as unknown as AudioContext, t, { perfNow: () => plain.perf });
    void t.currentTime;
    await e.preload('/base/audio/u1.mp3');
    expect(e.level(plain.perf)).toBe(0); // nothing scheduled yet
    c.start();
    e.sync(track.entries, urlOf, c);
    expect(e.level(plain.perf + 200)).toBeNull();
  });
});

describe('envelope helpers', () => {
  it('rmsEnvelope: one RMS per 32 ms, channels averaged in power, a short last cell', () => {
    const rate = 1000; // 32 samples per cell
    const sine = Float32Array.from({ length: 64 + 10 }, (_, i) => Math.sin((2 * Math.PI * i) / 8));
    const env = rmsEnvelope([sine], rate);
    expect(env).toHaveLength(3);
    expect(env[0]).toBeCloseTo(Math.SQRT1_2, 3);
    const two = rmsEnvelope([new Float32Array(32).fill(0.6), new Float32Array(32).fill(0.8)], rate);
    expect(two[0]).toBeCloseTo(Math.sqrt((0.36 + 0.64) / 2));
    expect(rmsEnvelope([], rate)).toHaveLength(0);
  });

  it('envelopeAt: linear between cell centres, held at the ends, 0 outside the buffer', () => {
    const env = Float32Array.from([0.2, 0.4, 0.8]);
    const dur = 0.096;
    expect(envelopeAt(env, 0.016, dur)).toBeCloseTo(0.2);
    expect(envelopeAt(env, 0.032, dur)).toBeCloseTo(0.3);
    expect(envelopeAt(env, 0.005, dur)).toBeCloseTo(0.2);
    expect(envelopeAt(env, 0.09, dur)).toBeCloseTo(0.8);
    expect(envelopeAt(env, -0.001, dur)).toBe(0);
    expect(envelopeAt(env, 0.096, dur)).toBe(0);
  });

  it('GainLine follows holds, steps and ramps, and forgets old points', () => {
    const g = new GainLine(1);
    expect(g.at(5)).toBe(1);
    expect(g.hold(10)).toBe(1);
    g.rampTo(10.1, 0.2);
    g.setAt(11, 0.2);
    g.rampTo(11.1, 1);
    expect(g.at(9)).toBe(1);
    expect(g.at(10.05)).toBeCloseTo(0.6);
    expect(g.at(10.5)).toBeCloseTo(0.2);
    expect(g.at(11.05)).toBeCloseTo(0.6);
    expect(g.at(12)).toBe(1);
    expect(g.hold(10.05)).toBeCloseTo(0.6); // re-plan from the middle of the ramp
    expect(g.at(10.5)).toBeCloseTo(0.6);
    g.rampTo(10.2, 0);
    g.prune(10.15);
    expect(g.points.length).toBeLessThanOrEqual(2);
    expect(g.at(10.15)).toBeCloseTo(0.2); // 0.6 at 10.05 → 0 at 10.2
  });
});
