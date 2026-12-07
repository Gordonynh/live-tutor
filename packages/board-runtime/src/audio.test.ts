import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Utt } from '@lt/contracts';
import { AudioEngine } from './audio';
import { AudioClock, ContextTime } from './clock';
import { appendEntry, emptyTrack } from './timeline';

// A stand-in for AudioContext that records what gets scheduled.
class FakeSource {
  started: [when: number, offset: number] | null = null;
  stopped = false;
  buffer: unknown = null;
  onended: (() => void) | null = null;
  connect(): void {}
  disconnect(): void {}
  start(when = 0, offset = 0): void {
    this.started = [when, offset];
  }
  stop(): void {
    this.stopped = true;
  }
}
class FakeContext {
  currentTime = 10;
  state = 'running';
  outputLatency = 0.04;
  destination = {};
  sources: FakeSource[] = [];
  volume: number[] = [];
  createGain() {
    return { connect: () => {}, gain: { cancelScheduledValues: () => {}, setTargetAtTime: (v: number) => this.volume.push(v) } };
  }
  createBufferSource(): FakeSource {
    const s = new FakeSource();
    this.sources.push(s);
    return s;
  }
  decodeAudioData(data: ArrayBuffer): Promise<{ duration: number }> {
    return Promise.resolve({ duration: data.byteLength / 1000 });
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
    engine = new AudioEngine(ctx as unknown as AudioContext, time);
    void time.currentTime; // the context is seen moving: live
    await Promise.all(track.entries.map((e) => e.utt.audio && engine.preload(urlOf(e)!)));
  });
  afterEach(() => vi.unstubAllGlobals());

  const tick = (dt: number): void => {
    ctx.currentTime += dt;
    wall += dt;
    engine.sync(track.entries, urlOf, clock);
  };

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

  it('ducks through the gain node', () => {
    engine.setVolume(0.2);
    engine.setVolume(1);
    expect(ctx.volume).toEqual([0.2, 1]);
  });
});
