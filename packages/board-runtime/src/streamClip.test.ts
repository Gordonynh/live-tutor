// streamClip.ts and the clock's external-source mode (V05-ARCH §5.7, §6.6; V08-0 §7.3): frame parsing,
// per-stream keeping, resampling to the context rate, flow control, played time, and the first audible
// sample after the first chunk (v0.8 acceptance: ≤ 300 ms).
import { describe, expect, it } from 'vitest';
import { AudioClock, FakeClock, OutputLatency, type AudioTimeSource } from './clock';
import { QUANTUM, type RingIn } from './ring.worklet';
import { OfflineRing, STREAM_RATE, StreamClip, packStreamFrame, unpackStreamFrame, type RingPort } from './streamClip';

const tone = (n: number, from = 0, amp = 8000) => Int16Array.from({ length: n }, (_, i) => Math.round(amp * Math.sin((from + i) / 7)));

function setup(rate = 24000) {
  const ring = new OfflineRing(rate);
  const clip = new StreamClip(ring, { rate, ctxTime: () => ring.time });
  return { ring, clip };
}
/** records what the clip posts, without a ring */
function spy(rate = 24000) {
  const sent: RingIn[] = [];
  const port: RingPort = { onReport: null, post: (m) => sent.push(m) };
  return { sent, port, clip: new StreamClip(port, { rate, ctxTime: () => 0 }) };
}

describe('downlink frames', () => {
  it('parses the 8-byte big-endian header and little-endian PCM (V08-0 §7.3 example)', () => {
    const buf = packStreamFrame(7, 960, Int16Array.from([1, -1]));
    expect(Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join(' ')).toBe('00 00 00 07 00 00 03 c0 01 00 ff ff');
    const f = unpackStreamFrame(buf)!;
    expect(f.stream).toBe(7);
    expect(f.sample0).toBe(960);
    expect(Array.from(f.pcm)).toEqual([1, -1]);
    // a view into a larger buffer works too, and u32 values use the full range
    const big = new Uint8Array(20);
    big.set(new Uint8Array(packStreamFrame(0xffffffff, 0xfffffffe, Int16Array.from([300]))), 4);
    expect(unpackStreamFrame(big.subarray(4, 14))).toMatchObject({ stream: 0xffffffff, sample0: 0xfffffffe });
  });

  it('rejects bad frames: short, stream 0, empty / odd / too long payload', () => {
    expect(unpackStreamFrame(new ArrayBuffer(8))).toBeNull();
    expect(unpackStreamFrame(new ArrayBuffer(11))).toBeNull();
    expect(unpackStreamFrame(packStreamFrame(0, 0, Int16Array.from([1])))).toBeNull();
    expect(unpackStreamFrame(packStreamFrame(1, 0, new Int16Array(24000)))).not.toBeNull();
    expect(unpackStreamFrame(packStreamFrame(1, 0, new Int16Array(24001)))).toBeNull();
  });
});

describe('StreamClip', () => {
  it('keeps only streams it was told about (audio of an interrupted answer is dropped)', () => {
    const { clip, sent } = spy();
    expect(clip.feedFrame(packStreamFrame(5, 0, tone(480)))).toBe(false);
    expect(clip.dropped).toBe(1);
    expect(clip.open(5)).toBe(true);
    expect(clip.open(5)).toBe(false);
    expect(clip.open(0)).toBe(false);
    expect(clip.feedFrame(packStreamFrame(5, 0, tone(480)))).toBe(true);
    expect(clip.heard(5)).toBe(true);
    expect(sent).toHaveLength(0); // kept until played
    clip.play(5);
    expect(sent.map((m) => m.t)).toEqual(['arm', 'feed']);
    const f = sent[1] as Extract<RingIn, { t: 'feed' }>;
    expect(f.pos).toBe(0);
    expect(f.pcm[1]).toBeCloseTo(tone(480)[1]! / 32768, 9);
    clip.feedFrame(packStreamFrame(5, 480, tone(480, 480)));
    expect(sent.at(-1)).toMatchObject({ t: 'feed', stream: 5, pos: 480 });
    clip.seal(5);
    expect(sent.at(-1)).toEqual({ t: 'seal', stream: 5 });
    expect(clip.push(5, 960, tone(10))).toBe(false); // nothing after the seal
    clip.drop(5);
    expect(sent.at(-1)).toEqual({ t: 'fade' });
    expect(clip.has(5)).toBe(false);
  });

  it('plays a sentence from a point inside it (resume after a pause): positions rebased on that point', () => {
    const { clip, sent } = spy();
    clip.open(2);
    clip.push(2, 0, tone(2400));
    clip.push(2, 2400, tone(2400, 2400));
    clip.play(2, 150); // 3600 samples in
    const feeds = sent.filter((m): m is Extract<RingIn, { t: 'feed' }> => m.t === 'feed');
    expect(feeds.map((m) => [m.pos, m.pcm.length])).toEqual([[0, 1200]]);
    expect(feeds[0]!.pcm[0]).toBeCloseTo(tone(1, 3600)[0]! / 32768, 9);
  });

  it('resamples 24 k → 48 k contiguously and settles gaps / overlaps on the 24 k positions first', () => {
    const { ring, clip } = setup(48000);
    clip.open(1);
    clip.play(1);
    clip.push(1, 0, tone(2400));
    clip.push(1, 4800, tone(2400, 4800)); // a 100 ms gap
    clip.push(1, 6000, tone(2400, 6000)); // overlaps by 1200
    clip.seal(1);
    const out = ring.render(48000);
    // 2400 + 2400 (silence) + 2400 + 1200 samples at 24 k = 8400 → 16800 at 48 k
    const last = out.reduce((m, v, i) => (v !== 0 ? i : m), -1);
    expect(last).toBeLessThan(16800);
    expect(last).toBeGreaterThan(16800 - 20);
    expect(out.subarray(4800 + 10, 9600 - 10).every((v) => v === 0)).toBe(true);
    expect(clip.drained(1)).toBe(true);
    expect(clip.drainedMs(1)).toBeCloseTo(350, 0);
  });

  it('FIX8 #8: a gap of more than 2 s is played as 2 s of silence once, at 24 k and at 48 k', () => {
    for (const rate of [24000, 48000]) {
      const { ring, clip } = setup(rate);
      clip.open(1);
      clip.play(1);
      clip.push(1, 0, Int16Array.from({ length: 12000 }, () => 8000)); // 0.5 s
      const jump = 12000 + 72000; // a 3 s jump
      for (let k = 0; k < 25; k++) clip.push(1, jump + k * 960, Int16Array.from({ length: 960 }, () => 8000));
      clip.seal(1);
      const out = ring.render(rate * 6);
      const ms = (i: number) => (i / rate) * 1000;
      const loud = (i: number) => Math.abs(out[i]!) > 0.05;
      // sound 0–500 ms, silence 500–2500 ms, then 1 s of sound without another hole, then nothing
      let holes = 0;
      for (let i = Math.round(rate * 0.52); i < Math.round(rate * 2.48); i++) if (loud(i)) holes++;
      expect(holes).toBe(0);
      for (let i = Math.round(rate * 2.52); i < Math.round(rate * 3.48); i++) expect(loud(i), `${rate} @${ms(i)}`).toBe(true);
      expect(out.subarray(Math.round(rate * 3.52)).every((v) => Math.abs(v) < 0.05)).toBe(true);
      expect(clip.drainedMs(1)).toBeCloseTo(3500, -1);
    }
  });

  it('keeps at most 28 s in the ring and sends the rest as it plays; nothing spills', () => {
    const { ring, clip } = setup();
    let posted = 0;
    const post = ring.post.bind(ring);
    ring.post = (m: RingIn) => {
      if (m.t === 'feed') posted += m.pcm.length;
      post(m);
    };
    clip.open(3);
    clip.play(3);
    for (let i = 0; i < 40; i++) clip.push(3, i * STREAM_RATE, tone(STREAM_RATE, i * STREAM_RATE)); // 40 s at once
    expect(posted).toBe(28 * STREAM_RATE);
    expect(clip.bufferedMs).toBeCloseTo(40000, -1);
    ring.render(5 * STREAM_RATE);
    expect(posted).toBe(32 * STREAM_RATE); // 28 s ahead of the 5 s played (whole 1 s chunks)
    clip.seal(3);
    const reports: number[] = [];
    ring.onReport = ((orig) => (r) => {
      reports.push(r.spilled);
      orig?.(r);
    })(ring.onReport);
    ring.render(36 * STREAM_RATE);
    expect(posted).toBe(40 * STREAM_RATE);
    expect(Math.max(...reports)).toBe(0);
    expect(clip.drainedMs(3)).toBe(40000);
  });

  it('played time: 0 through the pre-buffer, extrapolated while sounding, capped in an underrun, frozen at a fade-out', () => {
    const { ring, clip } = setup();
    clip.open(4);
    clip.play(4);
    expect(clip.playedMs()).toBe(0);
    clip.push(4, 0, tone(1000)); // below the 60 ms pre-buffer
    ring.render(10 * QUANTUM);
    expect(clip.playedMs()).toBe(0);
    clip.push(4, 1000, tone(1400, 1000)); // 2400 = 100 ms
    ring.render(4 * QUANTUM + 1);
    const p1 = clip.playedMs();
    expect(p1).toBeGreaterThan(0);
    ring.time += 0.004; // the context moved on since the last report
    expect(clip.playedMs()).toBeCloseTo(p1 + 4, 6);
    ring.render(30 * QUANTUM); // runs dry: no further than what it held
    expect(clip.playedMs()).toBe(100);
    ring.time += 1;
    expect(clip.playedMs()).toBe(100);
    clip.push(4, 2400, tone(24000, 2400));
    ring.render(STREAM_RATE * 0.5);
    const p2 = clip.playedMs();
    clip.fadeOut();
    ring.render(STREAM_RATE * 0.2);
    expect(clip.playedMs()).toBe(p2);
    expect(clip.current).toBe(0);
    expect(clip.starves).toBe(1);
  });

  it('answers the output level of the ring at a context time (echo reference)', () => {
    const { ring, clip } = setup();
    clip.open(6);
    clip.play(6);
    clip.push(6, 0, tone(24000));
    ring.render(12000);
    expect(clip.levelAt(0.4)).toBeGreaterThan(0.1);
    expect(clip.levelAt(0.4)).toBeLessThan(0.3);
    expect(clip.levelAt(0.9)).toBe(0); // not rendered yet
  });

  it('first audible sample ≤ 300 ms after the first chunk arrives (40 ms chunks arriving in real time)', () => {
    const rows: string[] = [];
    for (const rate of [24000, 48000, 44100]) {
      const { ring, clip } = setup(rate);
      clip.open(1);
      clip.play(1); // armed when live.utt arrives (the sentence is due)
      ring.render(4 * QUANTUM); // some time passes before audio arrives
      const arrived = ring.time;
      let out: Float32Array = new Float32Array(0);
      let heardAt = -1;
      for (let i = 0; i < 25 && heardAt < 0; i++) {
        clip.push(1, i * 960, tone(960, i * 960));
        const t0 = ring.time;
        out = ring.render(Math.round(0.04 * rate));
        const k = out.findIndex((v) => v !== 0);
        if (k >= 0) heardAt = t0 + k / rate;
      }
      const ms = (heardAt - arrived) * 1000;
      rows.push(`${rate} Hz: first audible sample ${ms.toFixed(1)} ms after the first chunk (+ output latency)`);
      expect(ms).toBeGreaterThan(0);
      expect(ms + 40).toBeLessThan(300); // with a generous 40 ms output latency on top
    }
  });
});

describe('AudioClock / FakeClock external-source mode (§5.7)', () => {
  class Ctx implements AudioTimeSource {
    currentTime = 10;
    outputLatency = 0.03;
  }

  it('AudioClock: holds at the start until the first sample is heard, then follows the frames played minus latency', () => {
    const ctx = new Ctx();
    const clock = new AudioClock(ctx, new OutputLatency(() => 0));
    let played = 0;
    clock.start();
    clock.set(500);
    clock.follow({ playedMs: () => played }, 500);
    expect(clock.following).toBe(true);
    ctx.currentTime += 0.2; // the context runs, nothing is played (pre-buffer)
    expect(clock.now()).toBe(500);
    played = 20; // still inside the output latency
    expect(clock.now()).toBe(500);
    played = 130;
    expect(clock.now()).toBeCloseTo(600, 9);
    expect(clock.emitNow()).toBe(630);
    played = 120; // a report corrects the extrapolation downwards: never backwards
    expect(clock.now()).toBeCloseTo(600, 9);
    played = NaN;
    expect(clock.now()).toBeCloseTo(600, 9);
    played = 230;
    // back to the context clock without a jump, the emit position keeping its latency lead
    clock.unfollow();
    expect(clock.following).toBe(false);
    expect(clock.now()).toBeCloseTo(700, 6);
    expect(clock.emitNow()).toBeCloseTo(730, 6);
    ctx.currentTime += 0.1;
    expect(clock.now()).toBeCloseTo(800, 6);
  });

  it('AudioClock: stop and set leave the mode; stop keeps the heard position', () => {
    const ctx = new Ctx();
    const clock = new AudioClock(ctx, new OutputLatency(() => 0));
    clock.start();
    clock.follow({ playedMs: () => 330 }, 1000);
    expect(clock.now()).toBeCloseTo(1300, 6);
    clock.stop();
    expect(clock.following).toBe(false);
    expect(clock.now()).toBeCloseTo(1300, 6);
    clock.start();
    clock.follow({ playedMs: () => 0 }, 0);
    clock.set(42);
    expect(clock.following).toBe(false);
    expect(clock.now()).toBe(42);
  });

  it('FakeClock: follows the source (no latency), advance does not move it meanwhile', () => {
    const clock = new FakeClock();
    let played = 0;
    clock.start();
    clock.follow({ playedMs: () => played }, 200);
    clock.advance(1000);
    expect(clock.now()).toBe(200);
    played = 75;
    expect(clock.now()).toBe(275);
    clock.unfollow();
    clock.advance(25);
    expect(clock.now()).toBe(300);
  });
});
