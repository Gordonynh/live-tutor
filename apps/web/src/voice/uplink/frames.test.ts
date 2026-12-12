// frames.ts step(): the per-frame pipeline around levelVad and the gate (synthetic signals, stubbed
// echoGate / sileroWorker / bargeVerdict from the other v0.7 packages).
import { describe, expect, it } from 'vitest';
import {
  ECHO_TAIL_FRAMES, FORCE_VALID_FRAMES, createUplink, dropUtterance, fallback, forceOpen, step, upgrade,
  type Action, type NeuralEdge, type UplinkCtx, type UplinkEnv,
} from './frames';
import { quietFrames, replay, toneFrames } from '../tools/replay';

const noise = (n: number, seed = 3) => quietFrames(n, -60, seed);
const tone = (n: number, amp = 0.1) => toneFrames(n, 300, amp);
const ks = (acts: Action[]) => acts.filter((a) => a.k !== 'meter' && a.k !== 'send' && a.k !== 'vad').map((a) => a.k);

/** steps frames with one env; returns all non-meter actions with their frame offsets */
function run(ctx: UplinkCtx, frames: Int16Array[], env: UplinkEnv | ((i: number) => UplinkEnv)) {
  const out: Array<[number, Action]> = [];
  frames.forEach((f, i) => {
    for (const a of step(f, ctx, typeof env === 'function' ? env(i) : env)) if (a.k !== 'meter') out.push([i, a]);
  });
  return out;
}

const idle: UplinkEnv = { playing: false };

describe('step: idle (nothing playing)', () => {
  it('rejects frames that are not 512 samples', () => {
    expect(() => step(new Int16Array(511), createUplink(), idle)).toThrow(/511/);
  });

  it('silence → speech → silence: one utterance, opened with the full 864 ms pre-roll, closed with `end`', () => {
    const frames = [...noise(40), ...tone(30), ...noise(30, 5)];
    const res = replay(frames);
    expect(res.utterances).toHaveLength(1);
    const u = res.utterances[0]!;
    expect(u).toMatchObject({ open: 41, why: 'voice', preMs: 864, reason: 'end' });
    // levelVad quiet comes 13 frames after the last loud one (69): frame 82; tail 1 frame → closes there
    expect(u.close).toBe(82);
    // what went up: the 27 frames before the opening frame, then the opening frame onwards, contiguous
    expect(u.sent).toEqual(Array.from({ length: 82 - 14 + 1 }, (_, i) => 14 + i));
    // gate state sequence (end of each frame)
    const seq = res.states.filter((s, i) => i === 0 || s !== res.states[i - 1]);
    expect(seq).toEqual(['closed', 'open', 'closed']);
  });

  it('two phrases with a 1.5 s pause give two utterances; a 300 ms pause does not split one', () => {
    const two = replay([...noise(30), ...tone(20), ...noise(47, 4), ...tone(20), ...noise(30, 6)]);
    expect(two.utterances.map((u) => u.reason)).toEqual(['end', 'end']);
    const one = replay([...noise(30), ...tone(20), ...noise(9, 4), ...tone(20), ...noise(30, 6)]);
    expect(one.utterances).toHaveLength(1);
  });

  it('pre-roll is shorter when less audio was heard before the voice', () => {
    const res = replay([...noise(12), ...tone(10), ...noise(20)]);
    expect(res.utterances[0]!.preMs).toBe(13 * 32); // frames 0..12 (the onset frame included)
  });

  it('meter shows the level when idle', () => {
    const res = replay([...noise(10), ...tone(5)]);
    expect(res.meter[3]).toBeGreaterThan(0);
    expect(res.meter[12]).toBeGreaterThan(0.05);
  });
});

describe('step: muted', () => {
  it('drops frames, aborts an open utterance, forgets the floor; resumes after unmute', () => {
    const ctx = createUplink();
    run(ctx, [...noise(20), ...tone(5)], idle);
    expect(ctx.gate.state).toBe('open');
    const first = step(tone(1)[0]!, ctx, { playing: false, muted: true });
    expect(ks(first)).toEqual(['close', 'reset']);
    expect(first.find((a) => a.k === 'close')).toEqual({ k: 'close', reason: 'abort' });
    expect(first.at(-1)).toEqual({ k: 'meter', level: 0, show: false });
    expect(step(tone(1)[0]!, ctx, { playing: false, muted: true })).toEqual([]);
    expect(ctx.level.ready).toBe(false);
    expect(ctx.gate.pre.size).toBe(0);
    const after = run(ctx, [...noise(20), ...tone(5)], idle);
    expect(after.filter(([, a]) => a.k === 'open')).toHaveLength(1);
  });
});

describe('step: playback', () => {
  it('playing on speakers (verdict echo) holds a voice the echo gate has not confirmed: onset, then blocked at 19 frames', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    const env: UplinkEnv = { playing: true, echo: { verified: false, dipOk: true, thr: 0.01 } };
    const out = run(ctx, tone(30), env);
    expect(out.map(([i, a]) => `${i}:${a.k}`).filter((s) => !/send|vad/.test(s))).toEqual(['1:onset', '20:blocked']);
    expect(ctx.gate.state).toBe('closed');
    // the echo gate confirms: opens on the next frame, pre-roll included
    const opened = step(tone(1)[0]!, ctx, { ...env, echo: { verified: true, dipOk: true, thr: 0.01 } });
    // the voice-like run (30 frames) with 3 frames of lead-in from before the playback
    expect(opened.find((a) => a.k === 'open')).toMatchObject({ why: 'voice', preMs: (30 + 3) * 32 });
  });

  it('headphones (verdict allow) opens during playback without the echo gate', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    const out = run(ctx, tone(5), { playing: true, verdict: 'allow' });
    expect(out.some(([, a]) => a.k === 'open')).toBe(true);
  });

  it('opens at 3.8 × floor during playback (levelVad multiple follows `playing`)', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    step(noise(1)[0]!, ctx, { playing: true, verdict: 'allow' });
    expect(ctx.level.threshold).toBeCloseTo(ctx.level.floor * 3.8, 9);
  });

  it('playback stop with the gate closed: 13 frames of echo tail (no detection, no pre-roll, meter 0), detectors reset', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    run(ctx, noise(10), { playing: true });
    const gen = ctx.gen;
    const stop = step(tone(1)[0]!, ctx, idle);
    expect(ks(stop)).toEqual(['reset']);
    expect(ctx.gen).toBe(gen + 1);
    expect(ctx.gate.pre.size).toBe(0);
    const tail = run(ctx, tone(ECHO_TAIL_FRAMES - 1), idle);
    expect(tail).toEqual([]);
    expect(ctx.echoTail).toBe(0);
    expect(ctx.gate.pre.size).toBe(0);
    // the speaker tone was the tutor; the first frames after the tail are judged afresh
    const after = run(ctx, tone(3), idle);
    expect(after.some(([, a]) => a.k === 'open')).toBe(true);
  });

  it('no echo tail with AEC + sileroWorker (trusted), nor when the gate is open', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    upgrade(ctx);
    step(noise(1)[0]!, ctx, idle);
    expect(ctx.kind).toBe('silero');
    run(ctx, noise(5), { playing: true, aec: true });
    step(noise(1)[0]!, ctx, { playing: false, aec: true });
    expect(ctx.echoTail).toBe(0);

    const c2 = createUplink();
    run(c2, [...noise(20), ...tone(3)], { playing: true, verdict: 'allow' });
    expect(c2.gate.state).toBe('open');
    step(tone(1)[0]!, c2, idle);
    expect(c2.echoTail).toBe(0);
    expect(c2.gate.state).toBe('open');
  });

  it('meter stays at 0 in echo mode until the echo gate verifies or the gate opens', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    const m = (env: UplinkEnv) => step(tone(1)[0]!, ctx, env).find((a) => a.k === 'meter')!;
    expect(m({ playing: true })).toEqual({ k: 'meter', level: 0, show: false });
    const shown = m({ playing: true, echo: { verified: true, dipOk: true, thr: 0.01 } });
    expect(shown).toMatchObject({ show: true });
  });
});

describe('step: sileroWorker hand-over', () => {
  /** env with sileroWorker edges scripted by frame offset, tagged with the ctx's current gen */
  const neural = (ctx: UplinkCtx, script: Record<number, NeuralEdge['edge']>) => (i: number): UplinkEnv => ({
    playing: false,
    neural: script[i] ? [{ edge: script[i]!, gen: ctx.gen }] : [],
  });

  it('upgrade waits for a closed gate and no voice, then emits `detector` and feeds frames to the worker', () => {
    const ctx = createUplink();
    run(ctx, [...noise(20), ...tone(3)], idle);
    upgrade(ctx);
    expect(ks(step(tone(1)[0]!, ctx, idle))).not.toContain('detector'); // mid-voice
    const out = run(ctx, noise(15), idle); // quiet 13 frames after the last loud one → tail → closed
    const close = out.find(([, a]) => a.k === 'close')![0];
    const det = out.filter(([, a]) => a.k === 'detector');
    expect(det).toEqual([[close + 1, { k: 'detector', kind: 'silero' }]]);
    expect(ctx.kind).toBe('silero');
    expect(step(noise(1)[0]!, ctx, idle).some((a) => a.k === 'vad' && a.gen === ctx.gen)).toBe(true);
  });

  it('with sileroWorker in charge: its edges drive the gate, the tail is 7 frames, levelVad edges are ignored', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    upgrade(ctx);
    step(noise(1)[0]!, ctx, idle);
    const frames = [...noise(10), ...tone(10), ...noise(20)];
    const out = run(ctx, frames, neural(ctx, { 11: 'onset', 13: 'voiced', 22: 'quiet' }));
    const marks = out.filter(([, a]) => !['send', 'vad'].includes(a.k)).map(([i, a]) => `${i}:${a.k}`);
    expect(marks).toEqual(['11:onset', '13:open', '28:close']); // quiet at 22 + 7 tail frames → closes at 28
  });

  it('edges of an older gen (before a clean-up) are ignored', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    upgrade(ctx);
    step(noise(1)[0]!, ctx, idle);
    const stale = run(ctx, noise(3), () => ({ playing: false, neural: [{ edge: 'voiced', gen: ctx.gen - 1 }] }));
    expect(stale.some(([, a]) => a.k === 'open')).toBe(false);
  });

  it('fallback to levelVad: `detector rms`, an utterance opened on the worker word ends via the tail', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    upgrade(ctx);
    step(noise(1)[0]!, ctx, idle);
    run(ctx, noise(2), () => ({ playing: false, neural: [{ edge: 'voiced', gen: ctx.gen }] }));
    expect(ctx.gate.state).toBe('open');
    const acts = fallback(ctx);
    expect(acts[0]).toEqual({ k: 'detector', kind: 'rms' });
    expect(ctx.gate.state).toBe('tail');
    expect(ks(step(noise(1)[0]!, ctx, idle))).toContain('close');
    expect(fallback(ctx)).toEqual([]);
  });
});

describe('step: manual interrupt and drop', () => {
  it('forceOpen opens on the next frame and closes with abort after 94 frames of silence', () => {
    const res = replay(noise(150), { force: [30] });
    expect(res.utterances).toEqual([
      expect.objectContaining({ open: 30, why: 'force', preMs: 864, close: 30 + 93, reason: 'abort' }),
    ]);
  });

  it('forceOpen in echo mode sends only the voice-like run (the rest may hold the tutor)', () => {
    const res = replay(noise(60), { force: [40], env: () => ({ playing: true, echo: { verified: false, dipOk: true, thr: 0 } }) });
    expect(res.utterances[0]).toMatchObject({ why: 'force', preMs: 40 * 32 });
    const echo = replay(noise(60), { force: [40], env: () => ({ playing: true, echo: { verified: false, dipOk: false, thr: 1 } }) });
    expect(echo.utterances[0]).toMatchObject({ why: 'force', preMs: 0 });
  });

  it('forceOpen requested while muted runs on the first unmuted frame within 5 s, not later', () => {
    const ctx = createUplink();
    run(ctx, noise(20), idle);
    step(noise(1)[0]!, ctx, { playing: false, muted: true });
    forceOpen(ctx);
    run(ctx, noise(10), { playing: false, muted: true });
    expect(ks(step(noise(1)[0]!, ctx, idle))).toContain('open');

    const c2 = createUplink();
    step(noise(1)[0]!, c2, { playing: false, muted: true });
    forceOpen(c2);
    run(c2, noise(FORCE_VALID_FRAMES + 1), { playing: false, muted: true });
    expect(ks(step(noise(1)[0]!, c2, idle))).not.toContain('open');
  });

  it('dropUtterance closes with abort and clears the pre-roll', () => {
    const ctx = createUplink();
    run(ctx, [...noise(20), ...tone(3)], idle);
    expect(dropUtterance(ctx)).toEqual([{ k: 'close', reason: 'abort' }]);
    expect(ctx.gate.pre.size).toBe(0);
  });
});
