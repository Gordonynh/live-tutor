import { describe, expect, it } from 'vitest';
import { AEC_SETTLE_MS, BARGE_ROWS, bargeVerdict, type BargeFacts } from './bargeVerdict';

const base: BargeFacts = { playing: true, vadKind: 'silero', aec: true, sinceUttStartMs: 1000, echoGate: true };

describe('bargeVerdict (table)', () => {
  const rows: Array<[string, Partial<BargeFacts>, string, string]> = [
    ['nothing plays', { playing: false }, 'allow', 'quiet'],
    ['nothing plays, even at a sentence start with AEC + silero', { playing: false, sinceUttStartMs: 0 }, 'allow', 'quiet'],
    ['AEC + silero, 0 ms into the sentence', { sinceUttStartMs: 0 }, 'reject', 'aec_settling'],
    ['AEC + silero, 399 ms', { sinceUttStartMs: AEC_SETTLE_MS - 1 }, 'reject', 'aec_settling'],
    ['AEC + silero, 400 ms: settled', { sinceUttStartMs: AEC_SETTLE_MS }, 'echo', 'echo_gate'],
    ['AEC + levelVad at the sentence start: no settling rule', { vadKind: 'rms', sinceUttStartMs: 0 }, 'echo', 'echo_gate'],
    ['no AEC + silero at the sentence start: no settling rule', { aec: false, sinceUttStartMs: 0 }, 'echo', 'echo_gate'],
    ['no detector reported', { vadKind: 'none', sinceUttStartMs: 0 }, 'echo', 'echo_gate'],
    ['headphones', { echoGate: false }, 'allow', 'no_gate'],
    ['headphones, but AEC still settling', { echoGate: false, sinceUttStartMs: 100 }, 'reject', 'aec_settling'],
    ['loudspeakers', {}, 'echo', 'echo_gate'],
    ['loudspeakers, levelVad, no AEC', { vadKind: 'rms', aec: false }, 'echo', 'echo_gate'],
  ];
  for (const [name, over, act, why] of rows) {
    it(`${name} → ${act} (${why})`, () => {
      expect(bargeVerdict({ ...base, ...over })).toEqual({ act, why });
    });
  }

  it('every row of the table is reached by some input', () => {
    const hit = new Set<number>();
    for (const playing of [true, false])
      for (const vadKind of ['silero', 'rms', 'none'] as const)
        for (const aec of [true, false])
          for (const sinceUttStartMs of [0, 399, 400, 5000])
            for (const echoGate of [true, false]) {
              const f = { playing, vadKind, aec, sinceUttStartMs, echoGate };
              hit.add(BARGE_ROWS.findIndex((r) => r.test(f)));
            }
    expect([...hit].sort()).toEqual(BARGE_ROWS.map((_, i) => i));
  });
});
