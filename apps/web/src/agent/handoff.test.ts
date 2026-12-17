// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/mastery-handoff.test.ts. Changes: rewritten for vitest against our cards (contracts.agent) instead of upstream tool
// metadata; the legacy ask_user-envelope and nested-metadata cases dropped (our server unwraps them).
//
// WP13-8: handoff.ts.
import type { AgentHandoff, AgentQuiz } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { dedupeHandoffs, handoffHref, handoffOf, handoffText } from './handoff';

const QUIZ = { kind: 'check', question_id: 'q1', prompt: '?', question_type: 'short', grader: 'judge' } as AgentQuiz;
const HANDOFF: AgentHandoff = { kind: 'handoff', handoff: 'open', path_id: 'p1', path_name: '空间角', session_id: 's1', module_name: '二面角', reason: '', mastered: 2, objectives: 5, due_reviews: 1 };

describe('hand-off cards (upstream mastery-handoff)', () => {
  it('a hand-off is read and cleaned', () => {
    const h = handoffOf({ ...HANDOFF, path_name: '  空间角 ' });
    expect(h).toMatchObject({ handoff: 'open', path_id: 'p1', path_name: '空间角', session_id: 's1', reason: null });
  });

  it('a new-session hand-off needs no session id; an open one without it is dropped', () => {
    expect(handoffOf({ ...HANDOFF, handoff: 'new', session_id: null })?.handoff).toBe('new');
    expect(handoffOf({ ...HANDOFF, session_id: null })).toBeNull();
    expect(handoffOf({ ...HANDOFF, session_id: '  ' })).toBeNull();
  });

  it('other cards, unknown kinds and missing paths are ignored', () => {
    expect(handoffOf(QUIZ)).toBeNull();
    expect(handoffOf({ ...HANDOFF, handoff: 'jump' as 'open' })).toBeNull();
    expect(handoffOf({ ...HANDOFF, path_id: '' })).toBeNull();
  });

  it('counts are floored at zero and non-numbers ignored', () => {
    const h = handoffOf({ ...HANDOFF, mastered: -3, objectives: 4.7, due_reviews: Number.NaN });
    expect([h?.mastered, h?.objectives, h?.due_reviews]).toEqual([0, 4, 0]);
  });

  it('one card per destination, but two destinations both survive', () => {
    const other = { ...HANDOFF, handoff: 'new' as const, session_id: null, path_id: 'p2' };
    expect(dedupeHandoffs([HANDOFF, { ...HANDOFF }, other, QUIZ]).map((h) => h.path_id)).toEqual(['p1', 'p2']);
  });

  it('routes: open resumes a session, new lands on the guided-learning page; ids are percent-encoded', () => {
    expect(handoffHref(handoffOf(HANDOFF)!)).toBe('/?s=s1');
    expect(handoffHref(handoffOf({ ...HANDOFF, handoff: 'new', session_id: null })!)).toBe('/learn?path=p1');
    expect(handoffHref(handoffOf({ ...HANDOFF, session_id: '../x?y' })!)).toBe('/?s=..%2Fx%3Fy');
  });

  it('the headline and progress line', () => {
    expect(handoffText(handoffOf(HANDOFF)!)).toEqual({ title: '接着学「空间角」', line: '从「二面角」开始 · 已掌握 2 / 5 · 1 个到期复习', action: '去导学' });
  });
});

