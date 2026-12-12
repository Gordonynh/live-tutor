// levelVad on synthetic levels and signals (acceptance 1: onset / end frame numbers).
import { describe, expect, it } from 'vitest';
import { LEVEL_DEFAULTS, LevelVad, frameRms, type VadEdge } from './levelVad';
import { quietFrames, toneFrames } from '../tools/replay';

/** Runs levels through a fresh LevelVad; returns [frame, edge] pairs. */
function edges(levels: number[], vad = new LevelVad()): Array<[number, VadEdge]> {
  const out: Array<[number, VadEdge]> = [];
  levels.forEach((l, i) => {
    const e = vad.push(l);
    if (e) out.push([i, e]);
  });
  return out;
}

const rep = (v: number, n: number) => Array<number>(n).fill(v);

describe('levelVad', () => {
  it('uses the V05 §6.2 constants', () => {
    expect(LEVEL_DEFAULTS).toMatchObject({
      ring: 64, pct: 0.2, base: 3e-4, openIdle: 3.5, openPlaying: 3.8, close: 2, riseFrames: 2, fallFrames: 13,
    });
  });

  it('frameRms is full-scale-1 RMS', () => {
    expect(frameRms(new Int16Array(512))).toBe(0);
    expect(frameRms(new Int16Array(512).fill(16384))).toBeCloseTo(0.5, 6);
    const tone = toneFrames(1, 1000, 0.5)[0]!;
    expect(frameRms(tone)).toBeCloseTo(0.5 / Math.SQRT2, 2);
  });

  it('detects nothing before 8 levels are learnt', () => {
    expect(edges([...rep(0.1, 7)])).toEqual([]);
    const vad = new LevelVad();
    edges(rep(0.001, 7), vad);
    expect(vad.ready).toBe(false);
    vad.push(0.001);
    expect(vad.ready).toBe(true);
  });

  it('silence → speech → silence: onset at the first loud frame, voiced at the second, quiet 13 frames after the last', () => {
    // floor 1e-3 → open at 3.5e-3, close at 2e-3
    const levels = [...rep(1e-3, 40), ...rep(0.05, 30), ...rep(1e-3, 30)];
    expect(edges(levels)).toEqual([[40, 'onset'], [41, 'voiced'], [70 + 12, 'quiet']]);
  });

  it('a single loud frame is an onset only; the floor is not learnt from runs above the threshold', () => {
    const vad = new LevelVad();
    const out = edges([...rep(1e-3, 20), 0.05, ...rep(1e-3, 5)], vad);
    expect(out).toEqual([[20, 'onset']]);
    expect(vad.talking).toBe(false);
    expect(vad.floor).toBeCloseTo(1e-3, 6);
  });

  it('hysteresis: levels between the close and the open threshold keep a voice going but do not start one', () => {
    // floor 1e-3: open 3.5e-3, close 2e-3; 2.5e-3 is in between
    expect(edges([...rep(1e-3, 20), ...rep(2.5e-3, 20)])).toEqual([]);
    expect(edges([...rep(1e-3, 20), ...rep(0.05, 3), ...rep(2.5e-3, 40), ...rep(1e-3, 13)])).toEqual([
      [20, 'onset'], [21, 'voiced'], [20 + 3 + 40 + 12, 'quiet'],
    ]);
  });

  it('a pause shorter than 13 frames does not end the voice', () => {
    const out = edges([...rep(1e-3, 20), ...rep(0.05, 10), ...rep(1e-3, 12), ...rep(0.05, 10), ...rep(1e-3, 20)]);
    expect(out.map(([, e]) => e)).toEqual(['onset', 'voiced', 'quiet']);
  });

  it('20th percentile floor ignores a few loud frames and a few dead-silent ones', () => {
    const vad = new LevelVad();
    const ring = [...rep(2e-3, 50), ...rep(0, 6), ...rep(0.5, 8)];
    // feed as isolated frames (each loud frame alone is only an onset, never learnt)
    for (const l of ring) vad.push(l);
    expect(vad.floor).toBeCloseTo(2e-3, 6);
  });

  it('opens at 3.8 × floor while the tutor plays, 3.5 × when idle; never below 3e-4', () => {
    const vad = new LevelVad();
    edges(rep(1e-3, 20), vad);
    expect(vad.threshold).toBeCloseTo(3.5e-3, 9);
    vad.setPlaying(true);
    expect(vad.threshold).toBeCloseTo(3.8e-3, 9);
    expect(vad.push(3.6e-3)).toBe(null); // above 3.5×, below 3.8×
    const quiet = new LevelVad();
    edges(rep(1e-6, 20), quiet);
    expect(quiet.threshold).toBe(3e-4);
  });

  it('a steady noise that comes up mid-talk cannot hold the voice open: maxRun ends it and the floor is learnt again', () => {
    // default maxRun is 625 frames (20 s); 30 here to keep the test short
    const v2 = new LevelVad({ maxRun: 30 });
    const out = edges([...rep(1e-3, 20), ...rep(8e-3, 100)], v2);
    expect(out.map(([, e]) => e)).toEqual(['onset', 'voiced', 'quiet']);
    expect(out[2]![0]).toBe(21 + 29);
    expect(v2.floor).toBeCloseTo(8e-3, 6);
    expect(v2.talking).toBe(false);
  });

  it('reset(keepNoise) keeps the floor; reset(false) forgets it', () => {
    const vad = new LevelVad();
    edges([...rep(1e-3, 20), ...rep(0.05, 5)], vad);
    expect(vad.talking).toBe(true);
    vad.reset(true);
    expect(vad.talking).toBe(false);
    expect(vad.floor).toBeCloseTo(1e-3, 6);
    vad.reset(false);
    expect(vad.ready).toBe(false);
    expect(vad.floor).toBe(0);
  });

  it('signal: noise at −60 dBFS, a 300 Hz tone at −20 dBFS for 1 s, noise again', () => {
    const frames = [...quietFrames(30, -60), ...toneFrames(31, 300, 0.1), ...quietFrames(30, -60, 9)];
    const out = edges(frames.map(frameRms));
    expect(out).toEqual([[30, 'onset'], [31, 'voiced'], [61 + 12, 'quiet']]);
  });
});
