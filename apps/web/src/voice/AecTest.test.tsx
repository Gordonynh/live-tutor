// Tests for apps/web/src/voice/AecTest.tsx (WP7-G; moved into the repo at v0.7 integration).
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from 'vitest';
import {
  loadEchoGate,
  AecRun, AecTest, bestLag, DEFAULT_PLAN, forgetEchoDevice, wrapEchoGate, envelopeOf, fallbackEchoGate, FLAG, GATE, HEADSET, labelHash,
  localGateStore, markdownOf, memoryGateStore, planFromQuery, replayTrace, summarize, type Act, type Plan, type TestEnv,
} from './AecTest';
import { LevelVad } from './uplink/levelVad';
import { EchoGate, ECHO_STORE_KEY, localEchoStore, memoryEchoStore, outputKey } from './echoGate';

/** deterministic PRNG */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

/** a speech-like tutor envelope (per 32 ms frame): syllables ~0.1 RMS, short gaps, sentence pauses */
function tutorEnvelope(frames: number, seed = 1): Float32Array {
  const r = rng(seed);
  const env = new Float32Array(frames);
  let i = 0;
  while (i < frames) {
    const words = 6 + Math.floor(r() * 10);
    for (let w = 0; w < words && i < frames; w++) {
      const on = 4 + Math.floor(r() * 4);
      for (let k = 0; k < on && i < frames; k++) env[i++] = 0.06 + r() * 0.08;
      const off = 1 + Math.floor(r() * 2);
      for (let k = 0; k < off && i < frames; k++) env[i++] = 0.003 + r() * 0.004;
    }
    const pause = 10 + Math.floor(r() * 12);
    for (let k = 0; k < pause && i < frames; k++) env[i++] = 0.001 * r();
  }
  return env;
}

interface World {
  coupling: number;
  delayFrames: number;
  noise: number;
  /** the tester's voice RMS at the microphone */
  voice: number;
  /** tester starts this long after a cue and talks this long */
  replyMs: number;
  talkMs: number;
  seed?: number;
  /** reverberation: echo power also gets reverb^k × the k-th earlier frame (0 = none) */
  reverb?: number;
}

/** Runs a whole AecRun against a simulated laptop: player, echo path, room noise and a tester who answers cues. */
function simulate(plan: Plan, world: World, store = memoryGateStore(), tail = 0, real: ReturnType<typeof memoryEchoStore> | null = null) {
  const r = rng(world.seed ?? 7);
  const env = tutorEnvelope(4000, (world.seed ?? 7) + 1);
  const gate = real ? () => wrapEchoGate(new EchoGate({ store: real, device: 'sim' })) : () => fallbackEchoGate(store, { tail });
  const run = new AecRun(plan, { gate, vad: () => new LevelVad(), aec: true });
  let playing = false;
  let pos = 0;
  let gain = 1;
  const outHist: number[] = []; // what the speaker emitted per frame (for the echo path)
  let talkUntil = -1;
  let cueAt: number | null = null;
  let done = false;
  const acts: Act[] = [];
  for (let f = 0; f < 40000 && !done; f++) {
    const t = f * 32;
    const ref = playing ? env[pos % env.length]! * gain : 0;
    outHist.push(ref);
    let echoPow = 0;
    for (let k = 0, a = 1; k < 12 && a > 1e-3; k++, a *= world.reverb ?? 0) {
      const o = outHist[outHist.length - 1 - world.delayFrames - k] ?? 0;
      echoPow += a * o * o;
    }
    const echo = world.coupling * Math.sqrt(echoPow);
    const noise = world.noise * (0.7 + 0.6 * r());
    if (cueAt !== null && t >= cueAt + world.replyMs) {
      talkUntil = t + world.talkMs;
      cueAt = null;
    }
    // syllabic voice: 80 % of frames voiced while talking
    const voice = t < talkUntil && r() < 0.8 ? world.voice * (0.7 + 0.6 * r()) : 0;
    const mic = Math.sqrt(echo * echo + noise * noise + voice * voice);
    const out = run.step({ t, mic, ref, playing, level: (ms) => outHist[Math.floor(ms / 32)] ?? 0 });
    acts.push(...out);
    for (const a of out) {
      if (a.k === 'play') playing = true;
      else if (a.k === 'stop') playing = false;
      else if (a.k === 'gain') gain = a.v;
      else if (a.k === 'cue' && a.text) cueAt = t;
      else if (a.k === 'done') done = true;
    }
    if (playing) pos++;
  }
  return { run, acts, store, done };
}

const ENV: TestEnv = {
  userAgent: 'test', aecRequested: true, aecActual: true, noiseSuppression: true, autoGainControl: true, captureRate: 16000,
  playRate: 48000, outputLatencyMs: 20, baseLatencyMs: 10, outputHash: labelHash('MacBook Speakers'), headset: false, audio: 'sample',
  parts: { uplink: 'tap.worklet.ts + levelVad.ts + bargeVerdict.ts', echoGate: 'fallback', remark: '' },
};

const NORMAL: World = { coupling: 0.4, delayFrames: 3, noise: 0.002, voice: 0.05, replyMs: 400, talkMs: 1500 };

describe('helpers', () => {
  it('picks the gate: echoGate.ts by default (own key per device, :noaec without AEC), fallback on request', () => {
    const store = memoryEchoStore();
    const real = loadEchoGate('', 'MacBook Speakers', true, store);
    expect(real.name).toBe('echoGate.ts');
    expect(real.remark).toBe('');
    const g = real.make();
    expect(g.name).toBe('echoGate.ts');
    expect(g.calibrated).toBe(false);
    const forced = loadEchoGate('?gate=fallback&tail=0.6', 'MacBook Speakers', true, store);
    expect(forced.name).toBe('fallback+tail0.6');
    expect(forced.remark).toContain('gate=fallback');
    expect(forced.make().name).toBe('fallback+tail0.6');
  });

  it('reads the plan from the address and clamps it', () => {
    expect(planFromQuery('')).toEqual(DEFAULT_PLAN);
    expect(planFromQuery('?quiet=120&cues=10&gap=2&first=0&soft=abc&warm=-5')).toEqual({ ...DEFAULT_PLAN, quietS: 120, cues: 10, gapS: 4, firstN: 0, warmS: 0 });
  });

  it('hashes device labels (stable, no label kept) and spots headsets', () => {
    expect(labelHash('MacBook Air Speakers')).toBe(labelHash('MacBook Air Speakers'));
    expect(labelHash('MacBook Air Speakers')).not.toBe(labelHash('MacBook Air Speakers '));
    expect(labelHash('')).toMatch(/^[0-9a-f]{8}$/);
    expect(HEADSET.test('AirPods Pro')).toBe(true);
    expect(HEADSET.test('外接耳机')).toBe(true);
    expect(HEADSET.test('MacBook Pro Speakers')).toBe(false);
  });

  it('computes the exact 32 ms envelope of a buffer (mono mix)', () => {
    const rate = 48000;
    const a = new Float32Array(rate); // 1 s: 0.5 s of a 0.2 sine, then silence
    for (let i = 0; i < rate / 2; i++) a[i] = 0.2 * Math.sin((2 * Math.PI * 440 * i) / rate);
    const env = envelopeOf([a, a], rate);
    expect(env.length).toBe(Math.ceil(rate / 1536));
    expect(env[3]).toBeCloseTo(0.2 / Math.SQRT2, 2);
    expect(env[env.length - 2]).toBe(0);
  });

  it('finds the delay between the two envelopes', () => {
    const ref = tutorEnvelope(62, 3);
    for (const d of [0, 2, 5, 9]) {
      const mic = Array.from(ref, (_, i) => 0.3 * (ref[i - d] ?? 0) + 0.001);
      expect(bestLag(mic, ref, 9).lag).toBe(d);
    }
  });
});

describe('fallbackEchoGate (§6.4 items 1–5)', () => {
  function feed(gate = fallbackEchoGate(memoryGateStore()), frames = 200, c = 0.4, d = 3, voice = 0, seed = 5) {
    const ref = tutorEnvelope(frames + 20, seed);
    const r = rng(seed);
    const steps = [];
    gate.start(0);
    for (let i = 0; i < frames; i++) {
      const echo = c * (ref[i - d] ?? 0);
      const v = voice * (0.7 + 0.6 * r());
      steps.push(gate.observe({ mic: Math.sqrt(echo * echo + 1e-6 + v * v), ref: ref[i]!, at: i * 32, voiced: v > 0 }));
    }
    return { gate, steps };
  }

  it('cannot judge before it has learnt or loaded a coupling, then learns the delay and the coupling', () => {
    const gate = fallbackEchoGate(memoryGateStore());
    expect(gate.calibrated).toBe(false);
    expect(gate.source).toBe('none');
    const { steps } = feed(gate);
    expect(steps.slice(0, 5).every((s) => !s.hot)).toBe(true);
    expect(gate.calibrated).toBe(true);
    expect(gate.source).toBe('learnt');
    expect(gate.delayMs).toBe(96);
    expect(gate.k!).toBeGreaterThan(0.35);
    expect(gate.k!).toBeLessThan(0.6);
  });

  it('never confirms the echo alone, and confirms a voice at a normal level', () => {
    const store = memoryGateStore();
    const echo = feed(fallbackEchoGate(store), 600);
    expect(echo.steps.slice(100).some((s) => s.confirmed)).toBe(false);
    echo.gate.save();
    const voice = feed(fallbackEchoGate(store), 40, 0.4, 3, 0.05, 9);
    expect(voice.steps.findIndex((s) => s.confirmed)).toBeGreaterThanOrEqual(GATE.confirm - 1);
    expect(voice.steps.findIndex((s) => s.confirmed)).toBeLessThan(20);
    expect(voice.steps.findIndex((s) => s.dipOk)).toBeLessThan(voice.steps.findIndex((s) => s.confirmed));
  });

  it('remembers coupling and delay per device: a new gate judges from its first frame', () => {
    const store = memoryGateStore();
    const a = feed(fallbackEchoGate(store), 300);
    a.gate.save();
    expect(store.value?.k).toBeCloseTo(a.gate.k!, 6);
    expect(store.value?.d).toBe(3);
    const b = fallbackEchoGate(store);
    expect(b.calibrated).toBe(true);
    expect(b.source).toBe('saved');
    expect(b.delayMs).toBe(96);
    b.start(0);
    expect(b.observe({ mic: 0.2, ref: 0.05, at: 0, voiced: true }).hot).toBe(true); // first frame, loud voice over a quiet tutor
  });

  it('rechecks after a halt: quiet room → echo, coupling × 1.25 (not cleared); voice still there → voice', () => {
    const store = memoryGateStore({ k: 0.4, d: 2, bump: 1 });
    const g = fallbackEchoGate(store);
    g.armRecheck(0.1, 0);
    const out = Array.from({ length: 15 }, () => g.recheck(0.01));
    expect(out.slice(0, 14).every((x) => x === null)).toBe(true);
    expect(out[14]).toBe('echo');
    expect(g.k).toBeCloseTo(0.5, 6);
    expect(store.value?.k).toBeCloseTo(0.5, 6);
    g.armRecheck(0.1, 0);
    const v = Array.from({ length: 15 }, () => g.recheck(0.05));
    expect(v[14]).toBe('voice');
    expect(g.k).toBeCloseTo(0.5, 6);
    expect(g.recheck(0.01)).toBe(null); // not armed
  });

  it('keeps stored values sane', () => {
    const mem = new Map<string, string>();
    const storage = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v), removeItem: (k: string) => void mem.delete(k) } as unknown as Storage;
    const s = localGateStore('abcd1234', storage);
    expect(s.load()).toBe(null);
    s.save({ k: 0.3, d: 4, bump: 1.25 });
    expect([...mem.keys()]).toEqual(['lt.aecTest.gate.abcd1234']);
    expect(s.load()).toEqual({ k: 0.3, d: 4, bump: 1.25 });
    mem.set('lt.aecTest.gate.abcd1234', '{"k":-1}');
    expect(s.load()).toBe(null);
    mem.set('lt.aecTest.gate.abcd1234', '{"k":0.2,"d":99}');
    expect(s.load()).toEqual({ k: 0.2, d: null, bump: 1 });
    mem.set('lt.aecTest.gate.abcd1234', 'not json');
    expect(s.load()).toBe(null);
    s.clear();
    expect(mem.size).toBe(0);
  });
});

describe('wrapEchoGate (echoGate.ts, WP7-C)', () => {
  it('drives the real EchoGate: aligned reference from level(ms), verified → confirmed, its dip, halted → recheck', () => {
    const store = memoryEchoStore();
    const env = tutorEnvelope(400, 21);
    const level = (ms: number) => env[Math.floor(ms / 32)] ?? 0;
    const g = wrapEchoGate(new EchoGate({ store, device: outputKey('MacBook Speakers') }));
    expect(g.source).toBe('none');
    g.start(0);
    let confirmed = -1;
    let dipped = false;
    for (let i = 0; i < 300; i++) {
      const t = i * 32;
      const echo = 0.4 * level(t - 96);
      const voice = i >= 250 ? 0.06 : 0;
      const st = g.observe({ mic: Math.sqrt(echo * echo + 4e-6 + voice * voice), ref: level(t), at: t, voiced: voice > 0, level });
      if (i < 250) expect(st.confirmed).toBe(false);
      if (st.dip) dipped = true;
      if (st.confirmed && confirmed < 0) confirmed = i;
    }
    expect(confirmed).toBeGreaterThanOrEqual(259);
    expect(confirmed).toBeLessThan(275);
    expect(dipped).toBe(true);
    // the test's reference is a 32 ms step function: lags 65–96 ms all read the right frame
    expect(g.delayMs!).toBeGreaterThanOrEqual(64);
    expect(g.delayMs!).toBeLessThanOrEqual(96);
    expect(g.calibrated).toBe(true);
    expect(g.source).toBe('learnt');
    expect(g.k!).toBeGreaterThan(0.3);
    g.armRecheck(0.06, confirmed * 32 + 32);
    const out = Array.from({ length: 15 }, () => g.recheck(0.06));
    expect(out.filter((x) => x !== null)).toEqual(['voice']);
    expect(store.data.get(outputKey('MacBook Speakers'))?.d).toBe(g.delayMs);
  });

  it('forgets one device in the lesson store and leaves the others', () => {
    const mem = new Map<string, string>();
    const storage = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) };
    const st = localEchoStore(storage);
    st.save('aaaa', { q: 0.3, d: 64, at: 1 });
    st.save('bbbb', { q: 0.2, d: 32, at: 2 });
    forgetEchoDevice('aaaa', storage);
    expect(Object.keys(JSON.parse(mem.get(ECHO_STORE_KEY)!))).toEqual(['bbbb']);
    forgetEchoDevice('zzzz', storage);
    forgetEchoDevice('bbbb', null);
  });
});

describe('AecRun against a simulated laptop', () => {
  it('runs the whole default plan: no false triggers, every cue hit, first sentences hit, verdict pass', () => {
    const { run, acts, done, store } = simulate(DEFAULT_PLAN, NORMAL);
    expect(done).toBe(true);
    const s = run.stats;
    expect(acts.filter((a) => a.k === 'phase').map((a) => (a as { phase: string }).phase)).toEqual(['warm', 'quiet', 'talk', 'first', 'soft']);
    expect(s.warm.playMs).toBeGreaterThan(19_000);
    expect(s.quiet.playMs).toBeGreaterThan(295_000);
    expect(s.quiet.halts).toBe(0);
    expect(s.talk.cues).toBe(20);
    expect(s.talk.hits).toBe(20);
    expect(s.talk.misses).toBe(0);
    expect(s.first.cues).toBe(5);
    expect(s.first.hits).toBe(5);
    expect(s.soft.cues).toBe(5);
    expect(s.talk.echoRechecks).toBe(0);
    expect(s.talk.voiceRechecks).toBe(20);
    // onset → halt: 10 hot frames at least, well inside the 864 ms pre-roll
    for (const ms of s.talk.onsetLatency) {
      expect(ms).toBeGreaterThanOrEqual(9 * 32);
      expect(ms).toBeLessThan(864);
    }
    expect(store.value?.k).toBeGreaterThan(0.3);

    const r = summarize(run, ENV, true, new Date('2026-12-11T10:00:00Z'));
    expect(r.verdict).toBe('pass');
    expect(r.numbers.falsePer10Min).toBe(0);
    expect(r.numbers.missRate).toBe(0);
    expect(r.numbers.firstHits).toBe('5/5');
    expect(r.numbers.preRollCovers).toBe(1);
    expect(r.gate.delayMs).toBe(96);
    expect(r.gate.couplingMedian!).toBeGreaterThan(0.3);
    expect(r.gate.couplingMedian!).toBeLessThan(0.5);
    expect(r.gate.couplingDb!).toBeLessThan(-6);
    expect(r.gate.kStartSource).toBe('none');
    expect(r.trace!.phases).toEqual(['warm', 'quiet', 'talk', 'first', 'soft']);
    expect(r.trace!.rows.length).toBe(run.rows.length);
    // export: JSON has no audio, only numbers; one row per 32 ms frame
    const json = JSON.stringify(r);
    expect(json.length).toBeLessThan(800_000);
    expect(r.trace!.rows.every((row) => row.length === 6 && row.every((x) => typeof x === 'number'))).toBe(true);
    const md = markdownOf(r, 'Sim laptop');
    expect(md).toContain('| Sim laptop | 开 |');
    expect(md).toContain('达标');
    expect(md).toContain('0/20 = 0%');
  });

  it('runs the whole default plan with echoGate.ts (WP7-C) as the gate', () => {
    const real = memoryEchoStore();
    const { run, done } = simulate(DEFAULT_PLAN, NORMAL, memoryGateStore(), 0, real);
    expect(done).toBe(true);
    const r = summarize(run, { ...ENV, parts: { ...ENV.parts, echoGate: 'echoGate.ts' } }, true);
    console.log(`REAL default plan: quiet halts ${r.phases.quiet.halts}, dips ${r.phases.quiet.dips}, talk ${r.phases.talk.hits}/${r.phases.talk.cues}, first ${r.numbers.firstHits}, soft ${r.numbers.softHits}, onset→halt ${r.numbers.onsetToHaltMs} ms, d ${r.gate.delayMs}, k ${r.gate.kEnd}, verdict ${r.verdict}`);
    expect(r.phases.quiet.halts).toBe(0);
    expect(r.numbers.missRate!).toBeLessThanOrEqual(0.1);
    expect(r.numbers.firstHits).toBe('5/5');
    expect(r.verdict).toBe('pass');
    expect(real.data.get('sim')?.q).toBeGreaterThan(0);
    // the same recording replayed through a fresh echoGate.ts: nothing let through while silent
    const again = replayTrace(r.trace!.rows, r.trace!.phases, wrapEchoGate(new EchoGate({ store: memoryEchoStore(), device: 'x' })));
    expect(again.quiet ?? 0).toBe(0);
    expect(again.talk ?? 0).toBeGreaterThanOrEqual(15);
  });

  it('a gate that lets echo through is caught: false triggers fail the verdict, and recheck raises k', () => {
    const store = memoryGateStore({ k: 0.05, d: 3, bump: 1 }); // badly under-estimated coupling, saved
    const plan: Plan = { warmS: 0, quietS: 300, cues: 10, gapS: 7, firstN: 2, softN: 0 };
    const { run } = simulate(plan, { ...NORMAL, coupling: 0.6 }, store);
    expect(run.stats.quiet.halts).toBeGreaterThan(0);
    expect(run.stats.quiet.echoRechecks).toBeGreaterThan(0);
    const r = summarize(run, ENV, false);
    expect(r.verdict).toBe('fail');
    expect(r.reasons.join()).toContain('误打断');
    expect(r.trace).toBeUndefined();
  });

  it('a voice under the threshold floor is missed', () => {
    const plan: Plan = { warmS: 10, quietS: 30, cues: 10, gapS: 7, firstN: 0, softN: 0 };
    const { run } = simulate(plan, { ...NORMAL, coupling: 0.8, voice: 0.0035 }); // under the 0.004 floor
    expect(run.stats.talk.misses).toBe(10);
    const r = summarize(run, ENV, false);
    expect(r.verdict).toBe('fail'); // the miss rate fails even though the quiet part is too short
    expect(r.reasons.join()).toContain('漏打断');
    expect(r.reasons.join()).toContain('只作参考');
    expect(r.phases.talk.missMarginDb).not.toBe(null);
  });

  it('short runs are incomplete, AEC off or a headset is reported', () => {
    const plan: Plan = { warmS: 5, quietS: 20, cues: 3, gapS: 5, firstN: 0, softN: 0 };
    const { run } = simulate(plan, NORMAL);
    const r = summarize(run, { ...ENV, aecActual: false, headset: true }, false);
    expect(r.verdict).toBe('fail');
    expect(r.reasons.join()).toContain('耳机');
    expect(r.reasons.join()).toContain('回声消除实际没开');
    const r2 = summarize(run, ENV, false);
    expect(r2.verdict).toBe('incomplete');
  });

  it('dips the tutor on a suspected voice and restores it', () => {
    const plan: Plan = { warmS: 5, quietS: 0, cues: 4, gapS: 6, firstN: 0, softN: 0 };
    const { acts } = simulate(plan, NORMAL);
    const gains = acts.filter((a) => a.k === 'gain').map((a) => (a as { v: number }).v);
    expect(gains).toContain(0.2);
    expect(gains[gains.length - 1]).toBe(1);
  });

  it('abort keeps what was counted and ends with stop + done', () => {
    const run = new AecRun(DEFAULT_PLAN, { gate: () => fallbackEchoGate(memoryGateStore()), vad: () => new LevelVad(), aec: true });
    run.step({ t: 0, mic: 0.001, ref: 0, playing: false });
    run.step({ t: 32, mic: 0.001, ref: 0.05, playing: true });
    const acts = run.abort();
    expect(acts.map((a) => a.k)).toEqual(['gain', 'stop', 'done']);
    expect(run.phase).toBe('done');
    expect(run.step({ t: 64, mic: 0, ref: 0, playing: false })).toEqual([]);
    expect(run.abort()).toEqual([]);
  });

  it('replays an exported trace through another gate offline', () => {
    const plan: Plan = { warmS: 10, quietS: 60, cues: 6, gapS: 7, firstN: 0, softN: 0 };
    const { run } = simulate(plan, NORMAL);
    const r = summarize(run, ENV, true);
    const phases = r.trace!.phases;
    const same = replayTrace(r.trace!.rows, phases, fallbackEchoGate(memoryGateStore()));
    expect(same.quiet ?? 0).toBe(0);
    expect(same.talk).toBeGreaterThanOrEqual(5);
    // a far stricter gate (coupling saved × 10) lets no more through (pauses in the tutor still pass)
    const strict = replayTrace(r.trace!.rows, phases, fallbackEchoGate(memoryGateStore({ k: 4, d: 3, bump: 1 })));
    expect(strict.quiet ?? 0).toBe(0);
    expect(strict.talk ?? 0).toBeLessThanOrEqual(same.talk!);
    expect(r.trace!.rows.some((row) => (row[4]! & FLAG.halt) !== 0)).toBe(true);
  });
});

describe('simulated sweep (fallback gate; not the field test)', () => {
  it('prints miss and false-trigger counts over coupling × delay', () => {
    const plan: Plan = { warmS: 20, quietS: 120, cues: 20, gapS: 7, firstN: 3, softN: 0 };
    const lines: string[] = [];
    for (const coupling of [0.1, 0.4, 0.8])
      for (const delayFrames of [0, 3, 6]) {
        const { run } = simulate(plan, { ...NORMAL, coupling, delayFrames, voice: 0.05, seed: 11 });
        const s = run.stats;
        lines.push(`c=${coupling} d=${delayFrames * 32}ms quiet-halts=${s.quiet.halts} talk ${s.talk.hits}/${s.talk.cues} first ${s.first.hits}/${s.first.cues}`);
        expect(s.quiet.halts).toBe(0);
      }
    for (const reverb of [0.5, 0.7])
      for (const coupling of [0.1, 0.4, 0.8])
        for (const voice of [0.03, 0.05]) {
          for (const tail of [0, 0.6, 0.75]) {
            const { run } = simulate(plan, { ...NORMAL, coupling, delayFrames: 3, voice, reverb, seed: 13 }, memoryGateStore(), tail);
            const s = run.stats;
            lines.push(`reverb=${reverb} c=${coupling} voice=${voice} tail=${tail} quiet-halts=${s.quiet.halts} talk ${s.talk.hits}/${s.talk.cues} first ${s.first.hits}/${s.first.cues} k=${run.gate.k?.toFixed(3)}`);
          }
        }
    for (const reverb of [0, 0.5, 0.7])
      for (const coupling of [0.1, 0.4, 0.8])
        for (const voice of [0.03, 0.05]) {
          const { run } = simulate(plan, { ...NORMAL, coupling, delayFrames: 3, voice, reverb, seed: 13 }, memoryGateStore(), 0, memoryEchoStore());
          const s = run.stats;
          lines.push(`REAL echoGate.ts reverb=${reverb} c=${coupling} voice=${voice} quiet-halts=${s.quiet.halts} dips=${s.quiet.dips} talk ${s.talk.hits}/${s.talk.cues} first ${s.first.hits}/${s.first.cues} k=${run.gate.k?.toFixed(3)} d=${run.gate.delayMs}`);
        }
    console.log(lines.join('\n'));
  });
});

describe('page', () => {
  it('renders the setup in Chinese without touching the microphone', async () => {
    const div = document.createElement('div');
    document.body.append(div);
    const root = createRoot(div);
    await act(async () => root.render(<AecTest />));
    expect(div.textContent).toContain('外放回声实测');
    expect(div.textContent).toContain('开始测试');
    expect(div.textContent).toContain('清除本机记住的耦合系数');
    expect(div.querySelector('[data-testid="report"]')).toBe(null);
    await act(async () => root.unmount());
  });
});
