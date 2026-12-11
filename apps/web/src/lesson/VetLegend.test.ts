// FIX5 #4: the legend says the answer was read twice only when the two readings agreed.
import { describe, expect, it } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { VET_TEXT, answerConfirmed, answerUnconfirmed } from './VetLegend';

const lesson = (dual: string | null | undefined, kind = 'calc'): Lesson =>
  ({ tier: 'general', stanzas: [], figs: { W: { kind, dual } } }) as unknown as Lesson;

describe('VetLegend dual wording', () => {
  it('claims the second reading only for dual = agree', () => {
    expect(answerConfirmed(lesson('agree'))).toBe(true);
    for (const d of [null, undefined, 'differ', 'skipped']) expect(answerConfirmed(lesson(d))).toBe(false);
    expect(answerConfirmed(lesson('agree', 'line1d'))).toBe(false);
    expect(answerUnconfirmed(lesson('differ'))).toBe(true);
    expect(answerUnconfirmed(lesson(null))).toBe(false);
  });

  it('keeps the parenthetical out of the base text', () => {
    expect(VET_TEXT.ok).not.toContain('两次独立理解');
    expect(VET_TEXT.okDual).toContain('两次独立理解');
  });
});
