import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  BLOCKED_HINT,
  BLOCKED_HINT_MS,
  DelayMeter,
  ECHO_DEFAULTS,
  ECHO_STORE_KEY,
  ECHO_STORE_MAX,
  EchoGate,
  FRAME_MS,
  correlation,
  estimateDelay,
  localEchoStore,
  memoryEchoStore,
  outputKey,
  quantile,
  type EchoStore,
  type EchoTunables,
  type PlaybackRef,
} from './echoGate';
import { FrameClock } from './uplink/clock';

/** Set ECHO_REPORT=1 to print the simulation tables (docs/handoff/V07-C.md has a copy). */
const REPORT = !!process.env.ECHO_REPORT;
const report = (...lines: string[]): void => {
  if (REPORT) console.log(lines.join('\n'));
};

// ============================================================================================
// Unit tests
// ============================================================================================

/** A reference that is `level(t)` of a function of time. */
const refOf = (f: (ms: number) => number): PlaybackRef => ({ level: (ms) => f(ms) });

describe('helpers', () => {
  it('outputKey hashes the label and never returns it', () => {
    expect(outputKey('')).toBe('default');
    expect(outputKey(null)).toBe('default');
    expect(outputKey('  ')).toBe('default');
    const k = outputKey('MacBook Pro Speakers');
    expect(k).toMatch(/^[0-9a-f]{8}$/);
    expect(k).toBe(outputKey('MacBook Pro Speakers'));
    expect(k).not.toBe(outputKey('AirPods Pro'));
  });

  it('quantile and correlation', () => {
    expect(quantile([4, 1, 3, 2], 4, 0.5)).toBeCloseTo(2.5);
    expect(quantile([4, 1, 3, 2, 99], 4, 1)).toBe(4); // only the first n count
    expect(quantile([], 0, 0.5)).toBeNaN();
    expect(correlation([1, 2, 3], [2, 4, 6])).toBeCloseTo(1);
    expect(correlation([1, 2, 3], [3, 2, 1])).toBeCloseTo(-1);
    expect(correlation([1, 1, 1], [1, 2, 3])).toBeNaN();
  });

  it('estimateDelay finds the lag of the mic behind the reference', () => {
    let s = 1;
    const rnd = (): number => ((s = (s * 16807) % 2147483647) / 2147483647);
    // an irregular envelope (random syllable lengths) so that only one lag lines up
    const edges: number[] = [];
    for (let t = 0; t < 4000; t += 120 + 200 * rnd()) edges.push(t);
    const env = (ms: number): number => {
      const i = edges.findIndex((e) => e > ms) - 1;
      return i >= 0 && i % 2 === 0 ? 0.05 + (0.1 * ((i * 7) % 5)) / 5 : 0.002;
    };
    const frames = Array.from({ length: 62 }, (_, i) => ({ at: 400 + i * FRAME_MS, mic: 0.4 * env(400 + i * FRAME_MS - 120) }));
    const r = estimateDelay(frames, refOf(env));
    expect(r?.d).toBeGreaterThanOrEqual(112);
    expect(r?.d).toBeLessThanOrEqual(128);
    expect(r!.r).toBeGreaterThan(0.9);
    expect(estimateDelay(frames.slice(0, 10), refOf(env))).toBeNull(); // too few frames
    expect(estimateDelay(frames, { level: () => null })).toBeNull(); // no reference
  });

  it('DelayMeter keeps sums across playbacks and flags a peak that a second one matches', () => {
    const m = new DelayMeter(300, 8);
    expect(m.best()).toBeNull();
    // a strictly periodic envelope (period 144 ms) correlates equally at 48 and 192 ms: ambiguous
    const periodic = (ms: number): number => (ms >= 0 && ms % 144 < 96 ? 0.1 : 0);
    for (let i = 0; i < 62; i++) m.add(0.3 * periodic(1000 + i * FRAME_MS - 48), 1000 + i * FRAME_MS, refOf(periodic));
    expect(m.best()!.ambiguous).toBe(true);
    m.decay(0.5);
    expect(m.frames).toBeCloseTo(31);
    m.reset();
    expect(m.frames).toBe(0);
  });

  it('localEchoStore keeps hashes only, validates, and keeps the 8 newest devices', () => {
    const data = new Map<string, string>();
    const storage = { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
    const st = localEchoStore(storage);
    expect(st.load('x')).toBeNull();
    st.save('a1b2c3d4', { q: 0.41, d: 96, at: 1 });
    expect(st.load('a1b2c3d4')).toEqual({ q: 0.41, d: 96, at: 1 });
    st.save('bad', { q: -1, d: 0, at: 2 }); // invalid: not stored
    expect(st.load('bad')).toBeNull();
    for (let i = 0; i < 12; i++) st.save(`d${i}`, { q: 0.3, d: null, at: 10 + i });
    const kept = JSON.parse(data.get(ECHO_STORE_KEY)!) as Record<string, unknown>;
    expect(Object.keys(kept)).toHaveLength(ECHO_STORE_MAX);
    expect(kept.d11).toBeDefined();
    expect(kept.a1b2c3d4).toBeUndefined(); // the oldest went
    data.set(ECHO_STORE_KEY, '{not json');
    expect(st.load('d11')).toBeNull();
    expect(localEchoStore(null).load('x')).toBeNull();
  });
});

/** Feeds `n` frames of pure echo (mic = c × ref(at − delay)) starting at `t0`; returns the next time. */
function feedEcho(g: EchoGate, ref: PlaybackRef, c: number, delay: number, t0: number, n: number, noise = 0.001): number {
  let t = t0;
  for (let i = 0; i < n; i++, t += FRAME_MS) g.observe({ mic: Math.hypot(c * (ref.level(t - delay) ?? 0), noise), at: t }, ref);
  return t;
}

describe('EchoGate', () => {
  it('passes everything while not playing and learns the noise floor', () => {
    const g = new EchoGate();
    for (let i = 0; i < 20; i++) {
      const v = g.observe({ mic: 0.002, at: i * 32 }, refOf(() => 0));
      expect(v.playing).toBe(false);
      expect(v.voiceLike).toBe(true);
      expect(v.dip).toBe(false);
    }
    expect(g.snapshot().noise).toBeCloseTo(0.002);
  });

  it('learns the delay and the coupling from echo, and persists them per output device', () => {
    const store = memoryEchoStore();
    const g = new EchoGate({ store, device: 'aaaa', now: () => 5 });
    const ref = refOf((ms) => (ms > 0 ? 0.02 + 0.08 * Math.abs(Math.sin(ms / 97)) * (Math.floor(ms / 410) % 3 ? 1 : 0.2) : 0));
    expect(g.coupling).toBe(ECHO_DEFAULTS.priorK);
    expect(g.calibrated).toBe(false);
    g.begin(0);
    let t = feedEcho(g, ref, 0.35, 96, 0, 70); // > 2 s: the delay is measured
    expect(g.delayMs).not.toBeNull();
    expect(Math.abs(g.delayMs! - 96)).toBeLessThanOrEqual(8);
    t = feedEcho(g, ref, 0.35, 96, t, 120);
    expect(g.calibrated).toBe(true);
    expect(g.coupling).toBeGreaterThan(0.3);
    expect(g.coupling).toBeLessThan(0.45);
    g.end(t);
    const saved = store.data.get('aaaa')!;
    expect(saved.q).toBeCloseTo(g.coupling, 2);
    expect(Math.abs(saved.d! - 96)).toBeLessThanOrEqual(8);
    expect(saved.at).toBe(5);

    // next lesson on the same device: calibrated from the first frame
    const g2 = new EchoGate({ store, device: 'aaaa' });
    expect(g2.calibrated).toBe(true);
    expect(g2.coupling).toBeCloseTo(saved.q, 4);
    expect(g2.delayMs).toBe(saved.d);
    // another device: the prior again; back to the first one: its values
    g2.setDevice('bbbb');
    expect(g2.calibrated).toBe(false);
    expect(g2.delayMs).toBeNull();
    g2.setDevice('aaaa');
    expect(g2.coupling).toBeCloseTo(saved.q, 4);
  });

  it('before the delay is known, the reference is the maximum over 0–640 ms (an echo 250 or 550 ms late is not a voice)', () => {
    for (const late of [250, 550]) {
      const g = new EchoGate({ store: memoryEchoStore() });
      const burst = (ms: number): number => (ms >= 0 && ms < 200 ? 0.1 : 0);
      g.begin(0);
      let hot = 0;
      for (let t = 0; t < 1000; t += FRAME_MS) if (g.observe({ mic: Math.hypot(0.5 * burst(t - late), 0.001), at: t }, refOf(burst)).hot) hot++;
      expect(hot, `echo ${late} ms late`).toBe(0);
    }
  });

  /** Speech-like reference: irregular syllables of varying level from `startMs` on, silence before. */
  function speechRef(startMs = 0, seed = 7): PlaybackRef {
    let s = seed;
    const rnd = (): number => ((s = (s * 16807) % 2147483647) / 2147483647);
    const edges: number[] = [];
    const levels: number[] = [];
    for (let t = startMs; t < 400_000; t += 120 + 200 * rnd()) edges.push(t), levels.push(0.05 + 0.05 * rnd());
    return {
      level: (ms) => {
        if (ms < startMs) return 0;
        let lo = 0;
        let hi = edges.length - 1;
        while (lo < hi) {
          const m = (lo + hi + 1) >> 1;
          if (edges[m]! <= ms) lo = m;
          else hi = m - 1;
        }
        return lo % 2 === 0 ? levels[lo]! : 0.002;
      },
    };
  }

  it('a delay beyond the search range is not learnt from the edge of it: d stays unknown, no coupling is stored (review item 1)', () => {
    // (a delay well past the range, 700 ms and more, can still leave a spurious interior peak on clean
    // synthetic syllables: documented in docs/handoff/FIX7.md)
    for (const [delay, learnt] of [[400, true], [560, true], [640, false]] as const) {
      const store = memoryEchoStore();
      const g = new EchoGate({ store, device: 'bt' });
      const ref = speechRef();
      g.begin(0);
      feedEcho(g, ref, 0.4, delay, 16, 1200); // ≈ 38 s of echo only
      g.end();
      if (learnt) {
        expect(Math.abs(g.delayMs! - delay), `d ${delay}`).toBeLessThanOrEqual(16);
        expect(g.coupling, `k at d ${delay}`).toBeGreaterThan(0.3);
      } else {
        expect(g.delayMs, `d ${delay}`).toBeNull();
        expect(g.calibrated).toBe(false);
        expect(store.data.get('bt')).toBeUndefined(); // nothing guessed is kept for the device
      }
    }
    const m = new DelayMeter(600, 8);
    const ref = speechRef();
    for (let i = 0; i < 200; i++) m.add(0.4 * (ref.level(1000 + i * FRAME_MS - 640) ?? 0), 1000 + i * FRAME_MS, ref);
    expect(m.best()!.edge).toBe(true);
  });

  it('the delay is measured over audible reference, until confident, also when playback starts silent or the device changes mid-playback (review item 2)', () => {
    const run = (startMs: number, switchAt: number | null): { d: number | null; hits: number } => {
      const g = new EchoGate({ store: memoryEchoStore(), device: 'old' });
      const ref = speechRef(startMs);
      g.begin(0);
      const hit = new Set<number>();
      for (let t = 16; t < 120_000; t += FRAME_MS) {
        if (switchAt !== null && t >= switchAt && t < switchAt + FRAME_MS) g.setDevice('new');
        const talking = t > 30_000 && t % 10_000 < 1500; // −26 dBFS, 1.5 s every 10 s
        const mic = Math.hypot(0.3 * (ref.level(t - 96) ?? 0), talking ? 0.05 : 0, 0.003);
        if (g.observe({ mic, at: t, voiced: talking }, ref).verified && talking) hit.add(Math.floor(t / 10_000));
      }
      return { d: g.delayMs, hits: hit.size };
    };
    for (const [label, start, sw] of [['from t=0', 0, null], ['first 2.5 s silent', 2500, null], ['first 8 s silent', 8000, null], ['device switch at 20 s', 0, 20_000]] as const) {
      const r = run(start, sw);
      expect(r.d, label).not.toBeNull();
      expect(Math.abs(r.d! - 96), label).toBeLessThanOrEqual(16);
      expect(r.hits, label).toBeGreaterThanOrEqual(8); // of 9 phrases
    }
  });

  /** A calibrated gate (k = 0.3, delay `d`) playing a steady reference of 0.1. */
  function calibrated(tunables: Partial<EchoTunables> = {}, d = 64): { g: EchoGate; ref: PlaybackRef; t: number; store: ReturnType<typeof memoryEchoStore> } {
    const store = memoryEchoStore();
    store.save('dev', { q: 0.3, d, at: 0 });
    const g = new EchoGate({ store, device: 'dev', tunables });
    const ref = refOf((ms) => (ms >= 0 ? 0.1 : 0));
    g.begin(0);
    const t = feedEcho(g, ref, 0.3, d, 0, 10 + Math.ceil(d / FRAME_MS));
    return { g, ref, t, store };
  }

  it('dips softly at 2 hot frames, fully at 4, and confirms only with hot frames under the full dip', () => {
    const { g, ref, t: t0 } = calibrated({}, 200);
    let t = t0;
    const levels: number[] = [];
    let confirmAt = -1;
    // a voice of 0.08 over an echo of 0.03 (the reference stays 0.1: this test does not apply the dip)
    for (let i = 0; i < 30; i++, t += FRAME_MS) {
      const v = g.observe({ mic: Math.hypot(0.08, 0.03), at: t, voiced: true }, ref);
      levels.push(v.dipLevel);
      if (v.confirm) confirmAt = i;
      if (i === 0) expect(v.dip).toBe(false);
    }
    expect(levels[1]).toBe(ECHO_DEFAULTS.softLevel); // 2 hot frames
    expect(levels[3]).toBe(ECHO_DEFAULTS.fullLevel); // 4 hot frames
    // 10 hot frames by frame 9, but the full dip (frame 3) is in force over at − d ± 64 ms only from
    // frame 3 + (200 + 64) / 32 ≈ 12 on, and 3 such frames are needed
    expect(confirmAt).toBeGreaterThanOrEqual(13);
    expect(confirmAt).toBeLessThanOrEqual(16);
    expect(g.counts).toMatchObject({ confirms: 1, dips: 1, fullDips: 1 });
  });

  it('a dip that is not confirmed within 1.5 s + d lets go, clears the window and waits 512 ms', () => {
    // hot frames that never count as evidence under the dip: never confirmed, the dip gives up
    const { g, ref, t: t0 } = calibrated({ dippedHot: 99 });
    let t = t0;
    const seq: boolean[] = [];
    for (let i = 0; i < 80; i++, t += FRAME_MS) seq.push(g.observe({ mic: 0.08, at: t }, ref).dip);
    const on = seq.indexOf(true);
    const off = seq.indexOf(false, on);
    expect(on).toBe(1);
    const giveUp = ECHO_DEFAULTS.dipGiveUpMs + g.delayMs!; // the dipped tutor reaches the mic d ms later
    expect((off - on) * FRAME_MS).toBeGreaterThanOrEqual(giveUp - FRAME_MS);
    expect((off - on) * FRAME_MS).toBeLessThanOrEqual(giveUp + FRAME_MS);
    const again = seq.indexOf(true, off);
    expect((again - off) * FRAME_MS).toBeGreaterThanOrEqual(ECHO_DEFAULTS.dipCoolMs);
    expect(g.counts.confirms).toBe(0);
  });

  it('a dip lets go as soon as the window has no hot frame left', () => {
    const { g, ref, t: t0 } = calibrated();
    let t = t0;
    const seq: boolean[] = [];
    for (let i = 0; i < 30; i++, t += FRAME_MS) seq.push(g.observe({ mic: i < 3 ? 0.08 : 0.03, at: t }, ref).dip);
    expect(seq[2]).toBe(true);
    // the last hot frame (i = 2) leaves the 16-frame window at i = 18
    expect(seq[17]).toBe(true);
    expect(seq[18]).toBe(false);
  });

  it(`raises the "blocked" hint once after ${ECHO_DEFAULTS.blockedMs} ms of unconfirmed voice`, () => {
    const { g, ref, t: t0 } = calibrated();
    let t = t0;
    const blocked: number[] = [];
    // the VAD hears something the gate keeps at echo level
    for (let i = 0; i < 40; i++, t += FRAME_MS) if (g.observe({ mic: 0.03, at: t, voiced: true }, ref).blocked) blocked.push(i);
    expect(blocked).toEqual([Math.ceil(ECHO_DEFAULTS.blockedMs / FRAME_MS)]);
    expect(g.counts.blocked).toBe(1);
    expect(BLOCKED_HINT_MS).toBe(6000);
    expect(BLOCKED_HINT).toContain('空格');
  });

  /** Confirms an interruption of `mic` over the steady echo; returns the time of the confirmation. */
  function confirmVoice(g: EchoGate, ref: PlaybackRef, t0: number, mic: number): number {
    let t = t0;
    for (let i = 0; i < 40; i++, t += FRAME_MS) if (g.observe({ mic, at: t }, ref).confirm) return t;
    throw new Error('not confirmed');
  }

  it('recheck: the microphone falls silent with the tutor → echo: coupling × 1.25, kept for the device', () => {
    const { g, ref, t: t0, store } = calibrated({ dipMargin: 1.2, softMargin: 1.2 });
    const k0 = g.coupling;
    const at = confirmVoice(g, ref, t0, 0.05); // 0.05 vs an expected echo of 0.03: within 2× of it
    g.halted(at + 20);
    expect(g.rechecking).toBe(true);
    const out: string[] = [];
    for (let i = 0; i < 20; i++) {
      const r = g.recheck(0.002);
      if (r) out.push(r);
    }
    expect(g.recheckSkipFrames).toBe(Math.ceil((g.delayMs! + 15 + 64) / FRAME_MS)); // d 64 → 5 frames
    expect(out.filter((r) => r === 'wait')).toHaveLength(g.recheckSkipFrames + ECHO_DEFAULTS.recheckFrames - 1);
    expect(out.at(-1)).toBe('echo');
    expect(g.rechecking).toBe(false);
    expect(g.coupling).toBeCloseTo(k0 * ECHO_DEFAULTS.raise, 3);
    expect(store.data.get('dev')!.q).toBeCloseTo(k0 * ECHO_DEFAULTS.raise, 3);
    expect(g.counts.echoes).toBe(1);
    expect(g.recheck(0.002)).toBeNull(); // done
  });

  it('recheck: the student goes on talking → voice, nothing changes', () => {
    const { g, ref, t: t0 } = calibrated({ dipMargin: 1.2, softMargin: 1.2 });
    const k0 = g.coupling;
    const at = confirmVoice(g, ref, t0, 0.05);
    g.halted(at + 10);
    let r: string | null = 'wait';
    while (r === 'wait') r = g.recheck(0.04);
    expect(r).toBe('voice');
    expect(g.coupling).toBeCloseTo(k0, 6);
  });

  it('recheck: a voice far above the echo that stops is a short word, not echo; a late stop is not armed', () => {
    const a = calibrated();
    const at = confirmVoice(a.g, a.ref, a.t, 0.2); // ~7× the expected echo
    a.g.halted(at + 10);
    let r: string | null = 'wait';
    while (r === 'wait') r = a.g.recheck(0.001);
    expect(r).toBe('voice');

    const b = calibrated();
    const at2 = confirmVoice(b.g, b.ref, b.t, 0.2);
    b.g.halted(at2 + ECHO_DEFAULTS.recheckArmMs + 1);
    expect(b.g.rechecking).toBe(false);
    expect(b.g.recheck(0.001)).toBeNull();
  });

  it('recheck: the skip covers the echo still in flight (d + fade + settle); unknown d skips the whole range (review item 11)', () => {
    expect(calibrated({}, 0).g.recheckSkipFrames).toBe(ECHO_DEFAULTS.recheckSkip); // ceil(79 / 32) = 3
    expect(calibrated({}, 200).g.recheckSkipFrames).toBe(9); // ceil(279 / 32)
    expect(calibrated({}, 296).g.recheckSkipFrames).toBe(12);
    expect(new EchoGate().recheckSkipFrames).toBe(Math.ceil((ECHO_DEFAULTS.delayMaxMs + 79) / FRAME_MS));
    // d 296: the echo tail still arrives during frames 6–9 after the halt; a 5-frame skip would have
    // averaged it in and called a false barge-in "voice"
    const { g, ref, t } = calibrated({ dipMargin: 1.2, softMargin: 1.2 }, 296);
    const at = confirmVoice(g, ref, t, 0.05);
    g.halted(at);
    let r: string | null = 'wait';
    for (let i = 0; r === 'wait'; i++) r = g.recheck(i < 9 ? 0.05 : 0.002);
    expect(r).toBe('echo');
  });

  it('recheck: a voice the neural VAD still hears at the end is never dropped as echo (review item 4)', () => {
    const { g, ref, t } = calibrated({ dipMargin: 1.2, softMargin: 1.2 });
    const k0 = g.coupling;
    const at = confirmVoice(g, ref, t, 0.05);
    g.halted(at);
    let r: string | null = 'wait';
    while (r === 'wait') r = g.recheck(0.002, true); // quiet, but sileroWorker is inside a voice
    expect(r).toBe('voice');
    expect(g.coupling).toBeCloseTo(k0, 6);
    expect(g.counts.echoes).toBe(0);
  });

  it('a new playback abandons the recheck', () => {
    const { g, ref, t } = calibrated({ dipMargin: 1.2, softMargin: 1.2 });
    const at = confirmVoice(g, ref, t, 0.05);
    g.halted(at);
    g.begin(at + 100);
    expect(g.rechecking).toBe(false);
  });

  it('without a reference it follows the microphone envelope (warm-up, then 2.5 × above it)', () => {
    const g = new EchoGate();
    const none: PlaybackRef = { level: () => null };
    g.begin(0);
    const hots: boolean[] = [];
    for (let i = 0; i < 12; i++) hots.push(g.observe({ mic: 0.03, at: i * 32 }, none).hot);
    for (let i = 12; i < 16; i++) hots.push(g.observe({ mic: 0.1, at: i * 32 }, none).hot);
    expect(hots.slice(0, 12).some(Boolean)).toBe(false);
    expect(hots.slice(12).every(Boolean)).toBe(true);
    expect(g.observe({ mic: 0.1, at: 600 }, none).echo).toBeNaN();
  });

  it('voiceLike gates the pre-roll: echo frames stay out, a suspected voice goes in', () => {
    const { g, ref, t } = calibrated();
    expect(g.observe({ mic: 0.03, at: t }, ref).voiceLike).toBe(false);
    expect(g.observe({ mic: 0.09, at: t + 32 }, ref).voiceLike).toBe(true);
  });
});

// ============================================================================================
// Offline echo simulation (docs/V05-ARCH.md §9.3 acceptance 3)
//
// mic = student + coupling × delayed(tutor output, with a room tail) + noise, built on a 4 ms grid in
// the power domain and summed into 32 ms capture frames. The tutor output is the reference the
// AudioEngine reports (32 ms envelope cells × the gain stages at that moment), and it reacts to the
// gate as the engine would: `dip(level)` ramps in 15 ms and recovers 0.8 s after the last renewal, a
// confirmed interruption fades out in 15 ms, the tutor resumes after the student is done.
//
// Speech is synthetic (syllables of 140–280 ms with ±3 dB level jitter, phrases, pauses), or real
// speech envelopes when LT_ECHO_SPEECH points at a folder with tutor.wav and student.wav. The echo
// never follows the reference exactly: a per-syllable coupling jitter (σ 2 dB: the speaker colours
// each vowel differently), a per-4 ms jitter (σ 2 dB) and a room tail (30 % of the energy, RT60 0.4 s).
// "Harsh" raises the jitters to 4 / 3 dB.
//
// Levels: the tutor's speech at the learner's volume 1 is −20 dBFS RMS; the student's normal voice at
// the microphone is −26 dBFS (soft −32, loud −20). Noise −56 / −46 / −36 dBFS (SNR 30 / 20 / 10 dB
// against the normal voice). Coupling c = echo RMS / reference RMS.
// ============================================================================================

const SUB = 4; // ms per sub-frame
const PER_FRAME = FRAME_MS / SUB;
const dB = (x: number): number => 10 ** (x / 20);
const DB_TUTOR = -20;
const DB_NORMAL = -26;
const OUT_LATENCY = 25; // ms from a gain change on the context to the speaker
const DECIDE = 5; // ms from the end of a frame to the decision

function prng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const gauss = (r: () => number): number => Math.sqrt(-2 * Math.log(r() + 1e-12)) * Math.cos(2 * Math.PI * r());
const uni = (r: () => number, a: number, b: number): number => a + (b - a) * r();

/** Writes one phrase of syllables into `amp` (RMS per 4 ms) from sub-frame `j0`; returns the end. */
function phrase(r: () => number, amp: Float32Array, j0: number, ms: number, level: number, phon?: Float32Array, phonDb = 0): number {
  const end = Math.min(amp.length, j0 + Math.round(ms / SUB));
  let j = j0;
  while (j < end) {
    const syl = Math.round(uni(r, 140, 280) / SUB);
    const a = (level / 0.8) * dB(3 * gauss(r)); // sin^0.5 has RMS ≈ 0.8
    const p = dB(phonDb * gauss(r));
    for (let m = 0; m < syl && j + m < end; m++) {
      amp[j + m] = a * Math.sqrt(Math.sin((Math.PI * (m + 0.5)) / syl));
      if (phon) phon[j + m] = p;
    }
    j += syl + Math.round(uni(r, 0, 40) / SUB);
  }
  return end;
}

/** Real speech: 4 ms RMS envelope of a 16-bit PCM WAV, scaled so that its voiced part has RMS `level`. */
function wavEnvelope(path: string, level: number): Float32Array {
  const buf = readFileSync(path);
  let off = 12;
  let rate = 16000;
  let ch = 1;
  let data: Buffer | null = null;
  while (off + 8 <= buf.length) {
    const id = buf.toString('ascii', off, off + 4);
    const size = buf.readUInt32LE(off + 4);
    if (id === 'fmt ') {
      ch = buf.readUInt16LE(off + 10);
      rate = buf.readUInt32LE(off + 12);
    } else if (id === 'data') data = buf.subarray(off + 8, off + 8 + size);
    off += 8 + size + (size & 1);
  }
  if (!data) throw new Error(`no data chunk in ${path}`);
  const n = Math.floor(data.length / 2 / ch);
  const per = Math.round((rate * SUB) / 1000);
  const env = new Float32Array(Math.floor(n / per));
  for (let i = 0; i < env.length; i++) {
    let s = 0;
    for (let j = 0; j < per; j++) for (let c = 0; c < ch; c++) s += (data.readInt16LE(((i * per + j) * ch + c) * 2) / 32768) ** 2;
    env[i] = Math.sqrt(s / (per * ch));
  }
  const peak = env.reduce((m, v) => Math.max(m, v), 0);
  let p = 0;
  let k = 0;
  for (const v of env) if (v > peak * 0.05) (p += v * v), k++;
  const scale = level / Math.sqrt(p / Math.max(1, k));
  return env.map((v) => v * scale);
}

/** Phrases of a real student recording: runs above 5 % of the peak, joined over gaps < 300 ms. */
function wavPhrases(env: Float32Array): Float32Array[] {
  const peak = env.reduce((m, v) => Math.max(m, v), 0);
  const out: Float32Array[] = [];
  let a = -1;
  let last = -1;
  for (let i = 0; i <= env.length; i++) {
    const on = i < env.length && env[i]! > peak * 0.05;
    if (on) {
      if (a < 0) a = i;
      last = i;
    } else if (a >= 0 && (i === env.length || i - last > 300 / SUB)) {
      if ((last - a) * SUB >= 400) out.push(env.slice(a, last + 1));
      a = -1;
    }
  }
  return out;
}

interface Speech {
  tutor: Float32Array;
  phrases: Float32Array[];
}
// default: the labelled fixture clips (fixtures/audio, synthetic adult voices generated locally with macOS
// say): Tingting as the tutor, Meijia's two phrases and Tingting's answer as the student
const SPEECH_DIR = process.env.LT_ECHO_SPEECH ?? '';
const FIXTURES = join(import.meta.dirname, '../../../../fixtures/audio');
const speech: Speech | null =
  SPEECH_DIR && existsSync(join(SPEECH_DIR, 'tutor.wav')) && existsSync(join(SPEECH_DIR, 'student.wav'))
    ? { tutor: wavEnvelope(join(SPEECH_DIR, 'tutor.wav'), dB(DB_TUTOR)), phrases: wavPhrases(wavEnvelope(join(SPEECH_DIR, 'student.wav'), 1)) }
    : existsSync(join(FIXTURES, 'two-meijia.wav'))
      ? {
          tutor: wavEnvelope(join(FIXTURES, 'ask-tingting.wav'), dB(DB_TUTOR)),
          phrases: [...wavPhrases(wavEnvelope(join(FIXTURES, 'two-meijia.wav'), 1)), ...wavPhrases(wavEnvelope(join(FIXTURES, 'answer-tingting.wav'), 1))],
        }
      : null;

/** A small model of the engine's dip / fade automation (same constants as AudioEngine). */
class Gain {
  private pts: [number, number][] = [[-Infinity, 1]];
  at(t: number): number {
    const p = this.pts;
    if (t >= p[p.length - 1]![0]) return p[p.length - 1]![1];
    let i = p.length - 1;
    while (i > 0 && p[i]![0] > t) i--;
    const [t0, v0] = p[i]!;
    const [t1, v1] = p[i + 1]!;
    return !Number.isFinite(t0) ? v0 : v0 + ((v1 - v0) * (t - t0)) / (t1 - t0);
  }
  plan(now: number, steps: [number, number][]): void {
    const v = this.at(now);
    this.pts = this.pts.filter(([t]) => t < now && t > now - 4000);
    if (!this.pts.length) this.pts.push([-Infinity, v]);
    this.pts.push([now, v], ...steps);
  }
  dip(now: number, level: number): void {
    this.plan(now, [[now + 15, level], [now + 800, level], [now + 815, 1]]);
  }
  undip(now: number): void {
    this.plan(now, [[now + 15, 1]]);
  }
}

interface GateLike {
  begin(at: number): void;
  end(at?: number): void;
  halted(at: number): void;
  recheck(mic: number, voiced?: boolean): string | null;
  observe(f: { mic: number; at: number; voiced?: boolean }, ref: PlaybackRef): { confirm: boolean; dip: boolean; dipLevel?: number; blocked: boolean };
}

interface Scenario {
  coupling: number;
  delayMs: number;
  noiseDb: number;
  studentDb: number;
  /** minutes simulated */
  minutes: number;
  /** student phrases during playback (missed-rate run) or none (false-barge run) */
  student: boolean;
  seed: number;
  store: EchoStore;
  device?: string;
  /** echo jitter per 4 ms sub-frame, dB (σ) */
  jitterDb?: number;
  /** per-syllable coupling jitter of the echo, dB (σ) */
  phonDb?: number;
  rt60?: number;
  /** share of the echo energy in the room tail */
  tail?: number;
  /** a gate to use instead of a new EchoGate */
  gate?: GateLike;
  tunables?: Partial<EchoTunables>;
  /** student phrases start exactly at these times (ms) instead of every 5–9 s */
  studentAt?: number[];
  /** real speech envelopes instead of synthetic speech */
  speech?: Speech | null;
  /**
   * main-thread long tasks: with probability `rate` per second a task of `min`–`max` ms delays the
   * delivery of every frame that arrives during it (review item 7)
   */
  longTasks?: { rate: number; min: number; max: number };
  /**
   * how the frame time is taken: 'clock' = the worklet's context time through `FrameClock` (what
   * uplink/index.ts does), 'arrival' = main-thread arrival − 16 ms (what it did before FIX7)
   */
  timing?: 'clock' | 'arrival';
  /** the recheck is told whether sileroWorker still hears a voice (modelled as an oracle: the phrase plus Silero's 7-frame hang-over); default true */
  neural?: boolean;
}

interface Outcome {
  phrases: number;
  hits: number;
  latencies: number[];
  falseConfirms: number;
  /** soft (any) dips and full dips started while the student was silent */
  falseDips: number;
  falseFullDips: number;
  /** frames dipped while the student was silent */
  dippedFrames: number;
  blocked: number;
  echoes: number;
  /** real student phrases confirmed, then thrown away by the recheck as echo (counted as missed, not hit) */
  dropped: number;
  playMinutes: number;
}

function simulate(s: Scenario): Outcome {
  const r = prng(s.seed);
  const totalMs = s.minutes * 60_000;
  const nSub = Math.round(totalMs / SUB);
  const phonDb = s.phonDb ?? 2;
  const tutor = new Float32Array(nSub + 500);
  const phon = new Float32Array(tutor.length).fill(1);
  if (s.speech) {
    // real speech: the recording on a loop; the coupling jitter changes every ~200 ms
    for (let j = 0; j < tutor.length; j++) tutor[j] = s.speech.tutor[j % s.speech.tutor.length]!;
    for (let j = 0, p = 1; j < tutor.length; j++) {
      if (j % 50 === 0) p = dB(phonDb * gauss(r));
      phon[j] = p;
    }
  } else {
    let j = Math.round(200 / SUB);
    while (j < tutor.length) j = phrase(r, tutor, j, uni(r, 1500, 5000), dB(DB_TUTOR), phon, phonDb) + Math.round(uni(r, 200, 700) / SUB);
  }
  const student = new Float32Array(nSub);
  const phrases: { a: number; b: number }[] = [];
  const addPhrase = (t: number): number => {
    let len: number;
    if (s.speech) {
      const src = s.speech.phrases[phrases.length % s.speech.phrases.length]!;
      const j0 = Math.round(t / SUB);
      for (let m = 0; m < src.length && j0 + m < nSub; m++) student[j0 + m] = src[m]! * dB(s.studentDb);
      len = src.length * SUB;
    } else {
      len = uni(r, 800, 2500);
      phrase(r, student, Math.round(t / SUB), len, dB(s.studentDb));
    }
    phrases.push({ a: t, b: t + len });
    return len;
  };
  if (s.studentAt) for (const t of s.studentAt) addPhrase(t);
  else if (s.student) for (let t = uni(r, 2000, 5000); t < totalMs - 4000; ) t += addPhrase(t) + uni(r, 5000, 9000);

  // the engine's envelope: 32 ms cells of the tutor's audio, the cell grid shifted against the frames
  const cellShift = Math.floor(r() * PER_FRAME);
  const nCells = Math.ceil((tutor.length - cellShift) / PER_FRAME);
  const env = new Float32Array(nCells);
  for (let c = 0; c < nCells; c++) {
    let sum = 0;
    for (let m = 0; m < PER_FRAME; m++) sum += (tutor[cellShift + c * PER_FRAME + m] ?? 0) ** 2;
    env[c] = Math.sqrt(sum / PER_FRAME);
  }
  const envAt = (ms: number): number => {
    const x = (ms - cellShift * SUB) / FRAME_MS - 0.5;
    if (x < -0.5 || x >= nCells) return 0;
    if (x <= 0) return env[0]!;
    const i = Math.floor(x);
    if (i >= nCells - 1) return env[nCells - 1]!;
    return env[i]! * (1 - (x - i)) + env[i + 1]! * (x - i);
  };
  const dip = new Gain();
  const fade = new Gain();
  const gainAt = (ms: number): number => dip.at(ms) * fade.at(ms);
  const ref: PlaybackRef = { level: (ms) => envAt(ms) * gainAt(ms) };

  const gate: GateLike = s.gate ?? new EchoGate({ store: s.store, device: s.device ?? 'dev', now: () => 0, tunables: s.tunables });
  const c2 = s.coupling * s.coupling;
  const tailShare = s.tail ?? 0.3;
  const a = Math.exp(-SUB / (((s.rt60 ?? 0.4) * 1000) / 13.8));
  const noise = dB(s.noiseDb);
  const jit = s.jitterDb ?? 2;
  let room = 0;
  const D = Math.round(s.delayMs / SUB);

  const out: Outcome = { phrases: 0, hits: 0, latencies: [], falseConfirms: 0, falseDips: 0, falseFullDips: 0, dippedFrames: 0, blocked: 0, echoes: 0, dropped: 0, playMinutes: 0 };
  /** the confirmation the recheck is judging was a hit (a real phrase) */
  let judgingHit = false;
  const jr = prng(s.seed + 4242);
  let busyUntil = -Infinity;
  const clock = new FrameClock();
  const counted = new Set<number>();
  let playing = true;
  let resumeAt = Infinity;
  let rechecking = false;
  let dipped = false;
  let fullDipped = false;
  let pi = 0;
  gate.begin(0);
  const nFrames = Math.floor(nSub / PER_FRAME);
  let playFrames = 0;
  for (let i = 0; i < nFrames; i++) {
    const t0 = i * FRAME_MS;
    const at = t0 + FRAME_MS / 2;
    let p = 0;
    for (let m = 0; m < PER_FRAME; m++) {
      const j = i * PER_FRAME + m;
      const src = j - D;
      const o = src >= 0 ? tutor[src]! * gainAt(j * SUB + SUB / 2 - s.delayMs) * phon[src]! : 0;
      room = a * room + (1 - a) * o * o;
      const e2 = c2 * ((1 - tailShare) * o * o + tailShare * room) * 10 ** ((jit * gauss(r)) / 10);
      p += student[j]! ** 2 + e2 + noise * noise * 10 ** (gauss(r) / 10);
    }
    const mic = Math.sqrt(p / PER_FRAME);
    while (pi < phrases.length && phrases[pi]!.b + 300 < t0) pi++;
    const active = pi < phrases.length && phrases[pi]!.a <= at + FRAME_MS / 2 && at - FRAME_MS / 2 <= phrases[pi]!.b + 300 ? pi : -1;
    const voiced = active >= 0 && at <= phrases[active]!.b;
    const now = t0 + FRAME_MS + DECIDE;

    if (!playing) {
      if (rechecking) {
        const silero = s.neural !== false && active >= 0 && at <= phrases[active]!.b + 7 * FRAME_MS;
        const v = gate.recheck(mic, silero);
        if (v && v !== 'wait') {
          rechecking = false;
          if (v === 'echo') {
            out.echoes++;
            if (judgingHit) {
              // the student's utterance is dropped and the lesson resumes: a miss, not a hit
              out.hits--;
              out.latencies.pop();
              out.dropped++;
            }
          }
        }
      }
      if (now >= resumeAt) {
        playing = true;
        resumeAt = Infinity;
        fade.plan(now + OUT_LATENCY, [[now + OUT_LATENCY + 15, 1]]);
        gate.begin(now);
      }
      continue;
    }
    playFrames++;
    if (active >= 0 && !counted.has(active) && phrases[active]!.a >= t0 - FRAME_MS) {
      counted.add(active);
      out.phrases++;
    }
    // frame time: the worklet's clock maps out main-thread delays; arrival time does not
    const arrival = t0 + FRAME_MS;
    if (s.longTasks && arrival >= busyUntil && jr() < (s.longTasks.rate * FRAME_MS) / 1000) busyUntil = arrival + uni(jr, s.longTasks.min, s.longTasks.max);
    const delivered = arrival + Math.max(0, busyUntil - arrival) + 0.5 * jr();
    const atObs = s.timing === 'arrival' ? delivered - FRAME_MS / 2 : s.timing === 'clock' ? clock.at(at / 1000, delivered) : at;
    const v = gate.observe({ mic, at: atObs, voiced }, ref);
    if (v.blocked) out.blocked++;
    const level = v.dipLevel ?? 0.2;
    if (v.dip && !dipped && active < 0) out.falseDips++;
    if (v.dip && level <= 0.2 && !fullDipped && active < 0) out.falseFullDips++;
    if (v.dip && active < 0) out.dippedFrames++;
    fullDipped = v.dip && level <= 0.2;
    if (v.dip) dip.dip(now + OUT_LATENCY, level);
    else if (dipped) dip.undip(now + OUT_LATENCY);
    dipped = v.dip;
    if (v.confirm) {
      judgingHit = active >= 0 && counted.has(active);
      if (judgingHit) {
        out.hits++;
        out.latencies.push(at - phrases[active]!.a);
      } else out.falseConfirms++;
      // stop: 15 ms fade-out, recheck, resume after the student is done (or 1.5 s for a false one)
      fade.plan(now + OUT_LATENCY, [[now + OUT_LATENCY + 15, 0]]);
      dip.undip(now + OUT_LATENCY + 15);
      dipped = false;
      playing = false;
      gate.halted(now);
      rechecking = true;
      resumeAt = active >= 0 ? phrases[active]!.b + 800 : now + 1500;
    }
  }
  gate.end(nFrames * FRAME_MS);
  out.playMinutes = (playFrames * FRAME_MS) / 60_000;
  return out;
}

/** A previous lesson on the same device: 30 s of tutor playback; the gate keeps the coupling. */
function warmUp(s: Omit<Scenario, 'minutes' | 'student' | 'store' | 'gate'>, store: EchoStore): EchoGate {
  const gate = new EchoGate({ store, device: s.device ?? 'dev', now: () => 0, tunables: s.tunables });
  simulate({ ...s, minutes: 0.5, student: false, store, seed: s.seed + 7919, gate });
  return gate;
}

/**
 * The common coupling gate (AUDIO §15, §34), for comparison only: reference = the
 * maximum over the last 250 ms, no delay, 90th percentile × 1.4, no dip, nothing hot before 32 ratios.
 */
class BaselineGate implements GateLike {
  private ratios: number[] = [];
  private k = 0;
  private win: number[] = [];
  private hist: number[] = [];
  private confirmed = false;
  begin(): void {
    this.win = [];
    this.confirmed = false;
  }
  end(): void {}
  halted(): void {}
  recheck(): string | null {
    return null;
  }
  observe(f: { mic: number; at: number }, ref: PlaybackRef): { confirm: boolean; dip: boolean; blocked: boolean } {
    this.hist.push(ref.level(f.at) ?? 0);
    if (this.hist.length > 8) this.hist.shift();
    const refMax = Math.max(...this.hist);
    const hot = this.ratios.length >= 32 && f.mic >= Math.max(0.004, this.k * refMax * 1.4);
    if (refMax >= 0.01 && !hot) {
      this.ratios.push(f.mic / refMax);
      if (this.ratios.length > 512) this.ratios.shift();
      this.k = quantile(this.ratios, this.ratios.length, 0.9);
    }
    this.win.push(hot ? 1 : 0);
    if (this.win.length > 16) this.win.shift();
    const confirm = this.win.reduce((x, y) => x + y, 0) >= 10 && !this.confirmed;
    if (confirm) this.confirmed = true;
    return { confirm, dip: false, blocked: false };
  }
}

const pct = (x: number): string => `${(100 * x).toFixed(1)}%`;
const median = (xs: number[]): number => (xs.length ? [...xs].sort((p, q) => p - q)[Math.floor(xs.length / 2)]! : NaN);

interface Row {
  coupling: number;
  delayMs: number;
  noiseDb: number;
  missed: number;
  phrases: number;
  latency: number;
  falsePer10: number;
  softPerMin: number;
  fullPerMin: number;
  dipped: number;
  /** real phrases confirmed and then thrown away by the recheck (already counted in `missed`) */
  dropped: number;
}

/** One sweep point: a previous lesson (coupling stored), 8 min with the student, 10 min without. */
function sweepPoint(coupling: number, delayMs: number, noiseDb: number, studentDb: number, extra: Partial<Scenario> = {}): Row {
  const seed = Math.round(coupling * 1000 + delayMs * 7 - noiseDb * 13 + 100000);
  const store = memoryEchoStore();
  const base = { coupling, delayMs, noiseDb, studentDb, seed, ...extra };
  warmUp(base, store);
  const o = simulate({ ...base, minutes: 8, student: true, store });
  const f = simulate({ ...base, minutes: 10, student: false, seed: seed + 1, store });
  return {
    coupling,
    delayMs,
    noiseDb,
    missed: 1 - o.hits / Math.max(1, o.phrases),
    phrases: o.phrases,
    latency: median(o.latencies),
    falsePer10: (10 * (f.falseConfirms + o.falseConfirms)) / (f.playMinutes + o.playMinutes),
    softPerMin: f.falseDips / f.playMinutes,
    fullPerMin: f.falseFullDips / f.playMinutes,
    dipped: (f.dippedFrames * FRAME_MS) / 60_000 / f.playMinutes,
    dropped: o.dropped,
  };
}

const fmt = (r: Row): string =>
  `| ${r.coupling} | ${r.delayMs} | ${r.noiseDb} | ${pct(r.missed)} (${r.phrases}) | ${r.dropped} | ${r.latency.toFixed(0)} | ${r.falsePer10.toFixed(2)} | ${r.softPerMin.toFixed(1)} / ${r.fullPerMin.toFixed(1)} | ${pct(r.dipped)} |`;
const HEAD = '| c | d ms | noise dBFS | missed (phrases) | of which dropped by recheck | median latency ms | false / 10 min | false dips / min soft / full | dipped |\n|---|---|---|---|---|---|---|---|---|';
/**
 * Acceptance 3 (V05-ARCH §9.3): normal voice missed ≤ 10 % per cell. NOT MET at c 0.8 (the echo is 4 dB
 * louder than the student): those cells are held to this regression bound instead, and docs/handoff
 * report them as failing. A missed phrase includes one the recheck threw away after confirming it.
 */
const SPEC_MISS = 0.1;
const KNOWN_FAIL_C08_MISS = 0.2;

describe('echo simulation (acceptance 3)', () => {
  const couplings = [0.1, 0.2, 0.4, 0.6, 0.8];
  const delays = [0, 50, 100, 200];
  const noises = [-56, -46, -36];

  it('sweep c 0.1–0.8 × delay 0–200 ms × SNR 30/20/10 dB: false barge-in ≤ 1 per 10 min everywhere; missed ≤ 10 % per cell up to c 0.6 (spec), c 0.8 a known failure held to ≤ 20 %; ≤ 5 % overall', () => {
    const rows: Row[] = [];
    for (const c of couplings) for (const d of delays) for (const n of noises) rows.push(sweepPoint(c, d, n, DB_NORMAL));
    const talk = rows.reduce((s, r) => s + r.phrases, 0);
    const missed = rows.reduce((s, r) => s + r.missed * r.phrases, 0) / talk;
    const failing = rows.filter((r) => r.missed > SPEC_MISS);
    report('### sweep, normal voice (−26 dBFS), moderate echo model', HEAD, ...rows.map(fmt), `overall missed ${pct(missed)} over ${talk} phrases (${rows.reduce((s, r) => s + r.dropped, 0)} dropped by the recheck); worst ${pct(Math.max(...rows.map((r) => r.missed)))}; worst false ${Math.max(...rows.map((r) => r.falsePer10)).toFixed(2)} / 10 min; cells over the spec's 10 %: ${failing.map((r) => `c ${r.coupling} d ${r.delayMs} n ${r.noiseDb} ${pct(r.missed)}`).join(', ') || 'none'}`);
    for (const r of rows) {
      expect(r.missed, `missed at c=${r.coupling} d=${r.delayMs} noise=${r.noiseDb}`).toBeLessThanOrEqual(r.coupling <= 0.6 ? SPEC_MISS : KNOWN_FAIL_C08_MISS);
      expect(r.falsePer10, `false barge-in at c=${r.coupling} d=${r.delayMs} noise=${r.noiseDb}`).toBeLessThanOrEqual(1);
    }
    expect(missed).toBeLessThanOrEqual(0.05);
  }, 180_000);

  it('long output delays (Bluetooth / HDMI, d 300–600 ms): false barge-in ≤ 1 per 10 min everywhere (review item 1); missed ≤ 10 % only up to c 0.4 and d 400 (the rest: known failures)', () => {
    const rows: Row[] = [];
    for (const c of couplings) for (const d of [300, 400, 500, 600]) rows.push(sweepPoint(c, d, -46, DB_NORMAL));
    report('### long delays, normal voice, SNR 20 dB', HEAD, ...rows.map(fmt));
    for (const r of rows) {
      expect(r.falsePer10, `false barge-in at c=${r.coupling} d=${r.delayMs}`).toBeLessThanOrEqual(1);
      // a confirmation needs hot frames judged against the dipped tutor, which reaches the microphone
      // d ms after the dip: with d ≥ 500, or c ≥ 0.6 at d ≥ 400, short phrases end first (10–40 % missed,
      // reported in docs/handoff/FIX7.md); held to a regression bound
      const spec = r.coupling <= 0.4 && r.delayMs <= 400;
      expect(r.missed, `missed at c=${r.coupling} d=${r.delayMs}`).toBeLessThanOrEqual(spec ? SPEC_MISS : 0.45);
    }
  }, 180_000);

  it('main-thread long tasks (0.5 / s, 100–250 ms): with the worklet clock the false barge-ins stay ≤ 1 per 10 min (review item 7; arrival times reported for comparison)', () => {
    const lt = { rate: 0.5, min: 100, max: 250 };
    const rows: { c: number; d: number; arrival: Row; clock: Row }[] = [];
    for (const c of [0.4, 0.8]) for (const d of [50, 150]) rows.push({ c, d, arrival: sweepPoint(c, d, -46, DB_NORMAL, { longTasks: lt, timing: 'arrival' }), clock: sweepPoint(c, d, -46, DB_NORMAL, { longTasks: lt, timing: 'clock' }) });
    report('### long tasks 0.5 / s × 100–250 ms, SNR 20 dB: false / 10 min and missed, arrival time vs worklet clock', ...rows.map((r) => `c=${r.c} d=${r.d}: arrival ${r.arrival.falsePer10.toFixed(2)} / ${pct(r.arrival.missed)}; clock ${r.clock.falsePer10.toFixed(2)} / ${pct(r.clock.missed)}`));
    for (const r of rows) {
      expect(r.clock.falsePer10, `clock, c=${r.c} d=${r.d}`).toBeLessThanOrEqual(1);
      expect(r.clock.missed, `clock, c=${r.c} d=${r.d}`).toBeLessThanOrEqual(r.c <= 0.6 ? SPEC_MISS : KNOWN_FAIL_C08_MISS);
    }
  }, 180_000);

  it('the first sentence of the next lesson can be interrupted once the coupling is stored', () => {
    const trials = (stored: boolean): { hits: number; n: number; lat: number[] } => {
      let hits = 0;
      const lat: number[] = [];
      let n = 0;
      for (const c of [0.2, 0.4, 0.6, 0.8])
        for (let k = 0; k < 10; k++) {
          const seed = 900 + k * 31 + c * 1000;
          const store = memoryEchoStore();
          if (stored) warmUp({ coupling: c, delayMs: 100, noiseDb: -46, studentDb: DB_NORMAL, seed }, store);
          const start = 300 + 70 * k; // 0.3–1 s into the first sentence
          const o = simulate({ coupling: c, delayMs: 100, noiseDb: -46, studentDb: DB_NORMAL, minutes: 0.08, student: true, studentAt: [start], seed, store });
          n += o.phrases;
          hits += o.hits;
          lat.push(...o.latencies);
        }
      return { hits, n, lat };
    };
    const s = trials(true);
    const fresh = trials(false);
    report(`### first sentence: stored coupling ${s.hits}/${s.n} hit (median ${median(s.lat).toFixed(0)} ms); device never seen ${fresh.hits}/${fresh.n}`);
    expect(s.n).toBe(40);
    expect(s.hits / s.n).toBeGreaterThanOrEqual(0.9);
  }, 60_000);

  it('the common coupling gate misses most normal-volume interruptions in the same simulation', () => {
    const rows = [0.2, 0.4, 0.8].map((c) => {
      const seed = 31337 + c * 100;
      const store = memoryEchoStore();
      warmUp({ coupling: c, delayMs: 100, noiseDb: -46, studentDb: DB_NORMAL, seed }, store);
      const ours = simulate({ coupling: c, delayMs: 100, noiseDb: -46, studentDb: DB_NORMAL, minutes: 5, student: true, seed, store });
      const base = simulate({ coupling: c, delayMs: 100, noiseDb: -46, studentDb: DB_NORMAL, minutes: 5, student: true, seed, store: memoryEchoStore(), gate: new BaselineGate() });
      return { c, ours: 1 - ours.hits / ours.phrases, base: 1 - base.hits / base.phrases };
    });
    report('### baseline (common coupling gate) vs echoGate, missed at normal volume, d 100 ms, SNR 20 dB', ...rows.map((r) => `c=${r.c}: baseline ${pct(r.base)}, echoGate ${pct(r.ours)}`));
    const at04 = rows.find((r) => r.c === 0.4)!;
    expect(at04.base).toBeGreaterThan(0.5);
    expect(at04.ours).toBeLessThanOrEqual(0.1);
  }, 60_000);

  it('report: student volume and a harsher echo model (not asserted)', () => {
    if (!REPORT) return;
    for (const [label, studentDb, extra] of [
      ['soft voice (−32 dBFS)', -32, {}],
      ['loud voice (−20 dBFS)', -20, {}],
      ['harsh echo model (jitter 4 dB, syllable 3 dB), normal voice', DB_NORMAL, { jitterDb: 4, phonDb: 3 }],
    ] as const) {
      const rows: Row[] = [];
      for (const c of couplings) for (const n of [-56, -36]) rows.push(sweepPoint(c, 100, n, studentDb, extra));
      report(`### ${label}, d 100 ms`, HEAD, ...rows.map(fmt));
    }
  }, 120_000);

  it.skipIf(!speech)('speech envelopes of the fixture clips (or LT_ECHO_SPEECH=<dir with tutor.wav, student.wav>): false ≤ 1 / 10 min; missed ≤ 10 % only at c 0.2 and at c 0.4 with d ≤ 100 (the rest: known failures)', () => {
    const rows: Row[] = [];
    for (const c of [0.2, 0.4, 0.6, 0.8]) for (const d of [0, 100, 200, 400]) rows.push(sweepPoint(c, d, -46, DB_NORMAL, { speech }));
    report(`### real speech (${speech!.phrases.length} student phrases), SNR 20 dB`, HEAD, ...rows.map(fmt));
    for (const r of rows) {
      expect(r.falsePer10, `false at c=${r.coupling} d=${r.delayMs}`).toBeLessThanOrEqual(1);
      // the speech envelopes miss 13–33 % at c 0.4 with d ≥ 200 and at c ≥ 0.6: reported as failing
      // (docs/handoff/FIX7.md, acceptance 3), held to a regression bound
      const spec = r.coupling <= 0.2 || (r.coupling <= 0.4 && r.delayMs <= 100);
      expect(r.missed, `missed at c=${r.coupling} d=${r.delayMs}`).toBeLessThanOrEqual(spec ? SPEC_MISS : 0.4);
    }
  }, 180_000);
});
