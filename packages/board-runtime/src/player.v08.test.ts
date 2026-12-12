// @vitest-environment jsdom
// v0.8 streamed live answers in the player (V05-ARCH §5.7, §6.6; V08-0 §7.2): the answer track's clock follows
// the ring (offline-rendered), live.times re-times ops not yet started and only extends the one being
// written, live.sealed ends the sentence where its audio ends, and the first sound comes ≤ 300 ms after the
// first chunk.
import { beforeEach, describe, expect, it } from 'vitest';
import type { Op, TimeSpan, Utt } from '@lt/contracts';
import { FakeClock } from './clock';
import { golden } from './golden';
import { ANSWER_TAIL_MS, PEN_FLY_MS, Player, cueTime, retimeOps } from './player';
import { OfflineRing, StreamClip, packStreamFrame } from './streamClip';
import { UTT_GAP } from './timeline';

const RATE = 24000;
const lesson = golden('p01');
let clock: FakeClock;
let ring: OfflineRing;
let clip: StreamClip;
let player: Player;
let heardOut: Float32Array[];

const startOf = (id: string) => player.track.entries.find((e) => e.utt.id === id)!.start;
/** `ms` of audio rendered and of clock time, then a frame */
const step = (ms: number) => {
  if (ms > 0) heardOut.push(ring.render(Math.round((ms * RATE) / 1000)));
  clock.advance(ms);
  player.render();
};
const jot = (id: string, at: number, t: number, dur: number): Op => ({ id, at, t, dur, k: 'text', role: 'remark', runs: [{ t: 'text', s: id }] });
const say = '因为垂足落在边上。';
const live = (id: string, dur: number, ops: Op[] = []): Utt => ({ id, say, audio: null, dur, timing: 'interp', times: [[0, say.length, 0, dur]], ops });
const pcm = (n: number, from = 0) => Int16Array.from({ length: n }, (_, i) => Math.round(6000 * Math.sin((from + i) / 5)) || 1);
/** `ms` of a stream as 40 ms frames from `fromMs` */
const frames = (stream: number, ms: number, fromMs = 0): ArrayBuffer[] => {
  const out: ArrayBuffer[] = [];
  for (let t = fromMs; t < fromMs + ms; t += 40) {
    const s0 = (t * RATE) / 1000;
    out.push(packStreamFrame(stream, s0, pcm(Math.min(40, fromMs + ms - t) * 24, s0)));
  }
  return out;
};

beforeEach(async () => {
  document.body.innerHTML = '<div id="b"></div><div id="m"></div>';
  const board = document.getElementById('b')!;
  const material = document.getElementById('m')!;
  clock = new FakeClock();
  ring = new OfflineRing(RATE);
  clip = new StreamClip(ring, { rate: RATE, ctxTime: () => ring.time });
  heardOut = [];
  player = new Player({ board, material, clock, stream: clip, cadence: null });
  const loaded = player.load(lesson, '/fixtures/golden/');
  material.querySelector('img')!.dispatchEvent(new Event('load'));
  await loaded;
  player.seek(startOf('b2.u3') + 1000);
  player.play();
});

describe('Player: streamed answer sentences', () => {
  it('can stream with a stream player; the clock holds until audio is heard, then follows the ring', async () => {
    expect(player.canStream).toBe(true);
    expect(await player.streamReady).toBe(true);
    const frozen = player.time;
    expect(player.beginAnswer({ turn: 1 })).toBe(true);
    const u = live('qa.live1.u1', 1800, [jot('qa.live1.u1.1', 0, 0, 600)]);
    expect(player.appendUtt(u, 1, 7)).toBe(true);
    expect(clip.current).toBe(7); // armed at once
    step(300); // no audio yet: the sentence does not start
    expect(player.position()).toMatchObject({ utt: 'qa.live1.u1', ms: 0, state: 'answering' });
    expect(player.time).toBe(frozen);
    for (const f of frames(7, 1700)) expect(player.feedStream(f)).toBe(true);
    step(100);
    const ms = player.position().ms;
    expect(ms).toBeGreaterThan(80);
    expect(ms).toBeLessThanOrEqual(100 + 6); // the offline ring renders whole 128-frame quanta
    step(500);
    expect(player.position().ms).toBeGreaterThan(560);
    // the real length arrives; the ring plays out and the sentence ends there
    expect(player.liveSealed('qa.live1.u1', 1700)).toBe(true);
    step(1200);
    expect(clip.drained(7)).toBe(true);
    const entry = (player as unknown as { answer: { track: { entries: { end: number; start: number }[] } } }).answer.track.entries[0]!;
    expect(entry.end - entry.start).toBeCloseTo(1700, 0);
    player.endAnswer(null, 1);
    step(ANSWER_TAIL_MS + 50);
    expect(player.state).toBe('playing');
    expect(player.time).toBeGreaterThanOrEqual(startOf('b2.u3'));
  });

  it('first audible sample ≤ 300 ms after the first chunk arrives (chunks arriving in real time)', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.l.u1', 2000), 1, 3);
    step(200); // model + synthesis time before the first chunk: not counted
    const before = heardOut.length;
    let heard = -1;
    for (let i = 0; i < 10 && heard < 0; i++) {
      player.feedStream(packStreamFrame(3, i * 960, pcm(960, i * 960)));
      step(40);
      const out = heardOut[heardOut.length - 1]!;
      const k = out.findIndex((v) => v !== 0);
      if (k >= 0) heard = (heardOut.length - 1 - before) * 40 + (k / RATE) * 1000;
    }
    expect(heard).toBeGreaterThan(0);
    expect(heard).toBeLessThan(300);
    expect(player.position().ms).toBeGreaterThan(0); // and the board moves with it
  });

  it('holds the board through an underrun and a wait between sentences', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.l.u1', 1000), 1, 3);
    player.appendUtt(live('qa.l.u2', 800), 1, 4);
    frames(3, 400).forEach((f) => player.feedStream(f));
    step(600);
    const held = player.position().ms;
    expect(held).toBeCloseTo(400, -1); // ran dry at 400 ms of audio
    step(500);
    expect(player.position()).toMatchObject({ utt: 'qa.l.u1', ms: held });
    frames(3, 600, 400).forEach((f) => player.feedStream(f));
    player.liveSealed('qa.l.u1', 1000);
    frames(4, 800).forEach((f) => player.feedStream(f)); // the next sentence's audio is kept meanwhile
    step(1000); // 300 ms refill + the rest
    expect(clip.drained(3)).toBe(true);
    step(UTT_GAP + 50);
    expect(player.position().utt).toBe('qa.l.u2');
    expect(clip.current).toBe(4);
    step(300);
    expect(player.position().ms).toBeGreaterThan(200);
  });

  it('live.times re-times the ops that have not started; the one being written only gets longer', () => {
    player.beginAnswer({ turn: 1 });
    const u = live('qa.t.u1', 1800, [jot('qa.t.u1.1', 2, 0, 600), jot('qa.t.u1.2', 5, 1000, 400)]);
    player.appendUtt(u, 1, 9);
    frames(9, 1800).forEach((f) => player.feedStream(f));
    step(200);
    const times: TimeSpan[] = [[0, 2, 0, 300], [2, 5, 300, 900], [5, 9, 900, 1700]];
    expect(player.liveTimes('qa.t.u1', times)).toBe(true);
    expect(player.liveTimes('nope', times)).toBe(false);
    const entry = (player as unknown as { answer: { track: { entries: { utt: Utt }[] } } }).answer.track.entries[0]!;
    const [a, b] = entry.utt.ops as [Op, Op];
    expect(a.t).toBe(0); // being written: start kept …
    expect(a.dur).toBe(900); // … and longer: the new cue (300) + its 600 ms
    expect(b.t).toBe(900 + PEN_FLY_MS); // new cue 900, after the pen is free (900) + 80
    expect(entry.utt.times).toEqual(times);
    expect(u.ops[0]!.dur).toBe(600); // the message's own utterance is not touched
  });

  it('dropPending forgets a streamed sentence not started; its frames are refused', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.d.u1', 500), 1, 11);
    player.appendUtt(live('qa.d.u2', 500), 1, 12);
    frames(11, 500).forEach((f) => player.feedStream(f));
    step(200);
    player.dropPending();
    expect(player.feedStream(frames(12, 40)[0]!)).toBe(false);
    expect(player.feedStream(frames(11, 40, 500)[0]!)).toBe(true);
    expect(clip.has(12)).toBe(false);
  });

  it('a new turn drops the streams of the old one (late audio of an interrupted answer)', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.o.u1', 900), 1, 20);
    frames(20, 200).forEach((f) => player.feedStream(f));
    step(100);
    player.beginAnswer({ turn: 2 });
    expect(clip.current).toBe(0); // faded out
    expect(player.feedStream(frames(20, 40, 200)[0]!)).toBe(false);
    expect(player.appendUtt(live('qa.o.u1', 900), 1, 21)).toBe(false); // old turn
    expect(player.appendUtt(live('qa.n.u1', 900), 2, 22)).toBe(true);
  });

  it('pause fades out and freezes; play goes on from what was heard', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.p.u1', 2000), 1, 30);
    frames(30, 2000).forEach((f) => player.feedStream(f));
    step(700);
    player.pause();
    const at = player.position().ms;
    expect(clip.current).toBe(0);
    step(500);
    expect(player.position().ms).toBe(at);
    player.play();
    expect(player.state).toBe('answering');
    expect(clip.current).toBe(30);
    step(300);
    const ms = player.position().ms;
    expect(ms).toBeGreaterThan(at + 200);
    expect(ms).toBeLessThanOrEqual(at + 300 + 12); // whole quanta
  });

  it('the same sentence without a stream before any audio replaces the streamed one (server fallback)', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.f.u1', 800), 1, 40);
    step(100);
    expect(player.position()).toMatchObject({ utt: 'qa.f.u1', ms: 0 }); // held: no audio
    expect(player.appendUtt(live('qa.f.u1', 800), 1, null)).toBe(true);
    expect(clip.has(40)).toBe(false);
    step(300);
    expect(player.position()).toMatchObject({ utt: 'qa.f.u1' });
    expect(player.position().ms).toBeGreaterThanOrEqual(300);
  });
});

describe('Player without a stream player', () => {
  it('plays a streamed sentence silently on its estimate', async () => {
    document.body.innerHTML = '<div id="b2"></div>';
    const c = new FakeClock();
    const p = new Player({ board: document.getElementById('b2')!, clock: c, cadence: null });
    await p.load(golden('p02'), '/fixtures/golden/');
    expect(p.canStream).toBe(false);
    expect(await p.streamReady).toBe(false);
    p.play();
    p.beginAnswer({ turn: 1 });
    p.appendUtt(live('qa.s.u1', 1000), 1, 5);
    expect(p.feedStream(packStreamFrame(5, 0, pcm(10)))).toBe(false);
    c.advance(400);
    p.render();
    expect(p.position()).toMatchObject({ utt: 'qa.s.u1', ms: 400 });
  });
});

describe('FIX8 #1: a streamed sentence cancelled without live.sealed', () => {
  const answerEntries = () => (player as unknown as { answer: { track: { entries: { utt: Utt }[] } } }).answer.track.entries;
  it('halt mid-sentence, then resume + turn.end: the rest that arrived plays and the answer ends', () => {
    expect(player.beginAnswer({ turn: 1 })).toBe(true);
    player.appendUtt(live('qa.l.u1', 2000), 1, 5);
    for (const f of frames(5, 600)) player.feedStream(f);
    step(400);
    // halt: the page pauses and drops what has not started; the server cancels the stream (no live.sealed)
    player.pause();
    player.dropPending();
    // echo false alarm / ruling "resume": the page plays on and the server's Resume sends turn.end only
    player.play();
    player.endAnswer(null, 1);
    expect(clip.sealed(5)).toBe(true);
    for (let i = 0; i < 60; i++) step(50);
    expect(player.position().state).not.toBe('answering');
  });

  it('the socket drops mid-sentence (the machine sends turn.end): sealed at the audio received', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.l.u1', 3000), 1, 6);
    player.appendUtt(live('qa.l.u2', 2000), 1, 9); // never got any audio
    for (const f of frames(6, 800)) player.feedStream(f);
    step(300);
    player.endAnswer(null, 1);
    expect(clip.sealed(6)).toBe(true);
    const e = answerEntries().find((x) => x.utt.id === 'qa.l.u1')!;
    expect(e.utt.dur).toBe(800);
    expect(clip.sealed(9)).toBe(true);
    for (let i = 0; i < 40 && player.position().state === 'answering'; i++) step(100);
    expect(player.position().state).not.toBe('answering');
  });

  it('turn.end after live.sealed changes nothing (normal order)', () => {
    player.beginAnswer({ turn: 1 });
    player.appendUtt(live('qa.l.u1', 1000), 1, 4);
    for (const f of frames(4, 1000)) player.feedStream(f);
    player.liveSealed('qa.l.u1', 1000);
    player.endAnswer(null, 1);
    expect(answerEntries()[0]!.utt.dur).toBe(1000);
  });
});

describe('retimeOps (pure)', () => {
  const u = live('x.u1', 1800, [jot('x.1', 0, 0, 500), jot('x.2', 4, 0, 500), jot('x.3', 4, 580, 300)]);
  const times: TimeSpan[] = [[0, 4, 0, 200], [4, 9, 200, 1500]];

  it('moves ops not started to their new cue, queued on one pen, never before now', () => {
    expect(cueTime(times, 4, 1800)).toBe(200);
    expect(cueTime(times, 9, 1800)).toBe(1800);
    const r = retimeOps(u, times, -1);
    expect(r.ops.map((o) => [o.t, o.dur])).toEqual([[0, 500], [580, 500], [1160, 300]]);
    const v = live('x.u2', 1800, [jot('x.1', 0, 0, 300), jot('x.2', 4, 900, 300)]);
    // x.1 done; x.2 not started: its new cue (200) is in the past, so it starts now
    expect(retimeOps(v, times, 800).ops.map((o) => o.t)).toEqual([0, 800]);
  });

  it('extends an op being written to where the new timing ends it; never shortens', () => {
    const v = live('y.u1', 1000, [jot('y.1', 6, 300, 400)]);
    const longer = retimeOps(v, [[0, 6, 0, 600], [6, 9, 600, 1000]], 400);
    expect(longer.ops[0]).toMatchObject({ t: 300, dur: 700 }); // new cue 600 + 400 − 300
    const shorter = retimeOps(v, [[0, 6, 0, 100], [6, 9, 100, 1000]], 400);
    expect(shorter.ops[0]).toMatchObject({ t: 300, dur: 400 });
  });

  it('leaves ops off the pen out of the queue', () => {
    const pulse = { id: 'z.2', at: 0, t: 0, dur: 300, k: 'fig.pulse', fig: 'F', ents: ['A'] } as unknown as Op;
    const w = live('z.u1', 1000, [jot('z.1', 0, 0, 800), pulse]);
    const r = retimeOps(w, [[0, 9, 100, 1000]], -1);
    expect(r.ops.map((o) => o.t)).toEqual([100, 100]);
  });
});
