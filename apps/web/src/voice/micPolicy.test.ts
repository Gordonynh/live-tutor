import { describe, expect, it } from 'vitest';
import { MIC_ROWS, micPolicy, policyLine, type MicFacts } from './micPolicy';

const base: MicFacts = { link: 'ready', paused: false, micReady: true, muted: false, play: 'playing', vad: true };

describe('micPolicy (table)', () => {
  const rows: Array<[string, Partial<MicFacts>, boolean, string]> = [
    ['link dialing', { link: 'dialing' }, false, 'link'],
    ['link greeted (no ready yet)', { link: 'greeted' }, false, 'link'],
    ['link waiting to retry', { link: 'waiting' }, false, 'link'],
    ['link idle', { link: 'idle' }, false, 'link'],
    ['link stopped', { link: 'stopped' }, false, 'link'],
    ['link down wins over listening', { link: 'waiting', play: 'listening' }, false, 'link'],
    ['microphone not ready', { micReady: false }, false, 'mic'],
    ['microphone not ready wins over polling', { micReady: false, play: 'polling' }, false, 'mic'],
    ['muted', { muted: true }, false, 'muted'],
    ['muted wins over listening', { muted: true, play: 'listening' }, false, 'muted'],
    ['listening (button pressed, lesson paused by it)', { play: 'listening', paused: true, vad: false }, true, 'listening'],
    ['listening after a barge-in', { play: 'listening' }, true, 'listening'],
    ['paused by the student', { paused: true, play: 'idle' }, false, 'paused'],
    ['paused wins over polling', { paused: true, play: 'polling' }, false, 'paused'],
    ['polling with vad on', { play: 'polling' }, true, 'polling'],
    ['polling with vad off: still up, nothing plays', { play: 'polling', vad: false }, true, 'polling'],
    ['playing, vad off: only the button opens the microphone', { vad: false }, false, 'vad_off'],
    ['idle, vad off', { play: 'idle', vad: false }, false, 'vad_off'],
    ['playing, vad on: a voice may interrupt', {}, true, 'barge'],
    ['idle, vad on: a voice is a question', { play: 'idle' }, true, 'open'],
  ];
  for (const [name, over, uplink, why] of rows) {
    it(`${name} → ${uplink ? 'on' : 'off'} (${why})`, () => {
      expect(micPolicy({ ...base, ...over })).toEqual({ uplink, why });
    });
  }

  it('every row of the table is reached by some input', () => {
    const hit = new Set<number>();
    for (const link of ['idle', 'dialing', 'greeted', 'ready', 'waiting', 'stopped'] as const)
      for (const paused of [true, false])
        for (const micReady of [true, false])
          for (const muted of [true, false])
            for (const play of ['listening', 'polling', 'playing', 'idle'] as const)
              for (const vad of [true, false]) {
                const f = { link, paused, micReady, muted, play, vad };
                hit.add(MIC_ROWS.findIndex((r) => r.test(f)));
              }
    expect([...hit].sort((a, b) => a - b)).toEqual(MIC_ROWS.map((_, i) => i));
  });
});

describe('policyLine', () => {
  it('one line per change, nothing when the decision stays', () => {
    const a = micPolicy(base);
    expect(policyLine(null, a)).toBe('uplink on (barge)');
    expect(policyLine(a, micPolicy(base))).toBeNull();
    const b = micPolicy({ ...base, muted: true });
    expect(policyLine(a, b)).toBe('uplink off (muted)');
    // same on/off, other reason: still a change worth a line
    expect(policyLine(b, micPolicy({ ...base, link: 'waiting' }))).toBe('uplink off (link)');
  });
});
