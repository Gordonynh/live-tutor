import { describe, expect, it } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { openness, withOpened } from './opened';

const poll = (opts: { letter: string; tex: string; spoken: string }[]) => ({
  id: 'k2', after: 'b3', kind: 'choice', wait_ms: 1000, hint: [],
  ask: [{ id: 'poll.k2.ask.u1', say: '哪一段？', dur: 1000, timing: 'interp', times: [], audio: null,
    ops: [{ id: 'k2c', k: 'poll', t: 0, dur: 1000, poll: 'k2', stem: [], opts }] }],
  opts,
});

const lesson = (tex: string, opt: string): Lesson =>
  ({
    v: 1, id: 'p03-poll', title: 't', column_w: 560, warnings: [], materials: {}, stanzas: [], qas: [],
    figs: { G: { kind: 'plot2d', pts: { A: { xtex: tex } } } },
    polls: [poll([{ letter: 'A', tex: opt, spoken: opt ? '负一到一' : '' }])],
  }) as unknown as Lesson;

describe('withOpened (FIX6 #4)', () => {
  it('takes figure labels and options from the opened copy, card op included', () => {
    const trimmed = lesson('', '');
    const open = lesson('-1', '(-1,1)');
    const got = withOpened(trimmed, open);
    expect((got.figs["G"] as unknown as { pts: { A: { xtex: string } } }).pts.A.xtex).toBe('-1');
    expect(got.polls![0]!.opts![0]!.tex).toBe('(-1,1)');
    const card = got.polls![0]!.ask[0]!.ops[0] as unknown as { opts: { tex: string }[] };
    expect(card.opts[0]!.tex).toBe('(-1,1)');
    expect(openness(open)).toBeGreaterThan(openness(trimmed));
  });
  it('returns the lesson itself when there is nothing to take', () => {
    const l = lesson('-1', '(-1,1)');
    expect(withOpened(l, null)).toBe(l);
    expect(withOpened(l, lesson('-1', '(-1,1)'))).toBe(l);
    expect(withOpened(l, { ...l, id: 'other' })).toBe(l);
  });
});
