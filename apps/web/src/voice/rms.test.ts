import { describe, expect, it } from 'vitest';
import { RmsGate } from './rms';

/** Feed 20 ms frames: [level, how many ms] segments. */
function feed(gate: RmsGate, t0: number, ...segments: [number, number][]): number {
  let t = t0;
  for (const [level, ms] of segments) for (let end = t + ms; t < end; t += 20) gate.push(level, t);
  return t;
}

describe('RmsGate', () => {
  it('reports onset and end with hangover, and ignores clicks', () => {
    const log: string[] = [];
    const gate = new RmsGate({ onOnset: () => log.push('on'), onEnd: () => log.push('off') });
    let t = feed(gate, 0, [0.004, 1000], [0.3, 40], [0.004, 400]); // room noise, a click
    expect(log).toEqual([]);
    t = feed(gate, t, [0.1, 600]); // speech
    expect(log).toEqual(['on']);
    expect(gate.voiced(t)).toBe(true);
    t = feed(gate, t, [0.004, 300], [0.1, 200], [0.004, 300]); // a short pause inside the sentence
    expect(log).toEqual(['on']);
    t = feed(gate, t, [0.004, 400]);
    expect(log).toEqual(['on', 'off']);
    expect(gate.voiced(t)).toBe(false);
  });

  it('adapts to a noisy room', () => {
    const log: string[] = [];
    const gate = new RmsGate({ onOnset: () => log.push('on'), onEnd: () => log.push('off') });
    let t = feed(gate, 0, [0.03, 100]); // louder than the absolute threshold at first
    t = feed(gate, t, [0.004, 1000], [0.03, 3000]); // steady playback leakage: the floor catches up
    const before = log.length;
    t = feed(gate, t, [0.03, 2000]);
    expect(log.length).toBe(before);
    expect(gate.speaking).toBe(false);
    feed(gate, t, [0.2, 300]);
    expect(log.at(-1)).toBe('on');
  });
});
