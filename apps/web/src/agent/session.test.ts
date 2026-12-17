// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/mastery-session.test.ts. Changes: rewritten for vitest against our `ChatSession` (mode in `status`,
// `path_id`); the reading / workspace-action cases dropped (no such surfaces); picking a path's conversation and reading
// the /learn address added.
//
// WP13-9: session.ts.
import type { ChatSession } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { learnRouteOf, masteryPathIdOf, pickPathSession, sessionRoute } from './session';

const S = (o: Partial<ChatSession>): ChatSession => ({ id: 's000000000001', title: '导学', lesson_id: null, created_at: 1, updated_at: 1, status: 'mastery', ...o });

describe('which surface a conversation belongs to (upstream mastery-session)', () => {
  it('a mastery session with its path belongs to the path', () => {
    expect(masteryPathIdOf(S({ path_id: 'topic_42' }))).toBe('topic_42');
    expect(sessionRoute(S({ path_id: 'topic_42' }))).toBe('/learn?path=topic_42&s=s000000000001');
  });

  it('both signals are needed: a chat session with a stale path id, or a mastery session without one, does not', () => {
    expect(masteryPathIdOf(S({ status: 'chat', path_id: 'stale' }))).toBe('');
    expect(masteryPathIdOf(S({ path_id: '  ' }))).toBe('');
    expect(sessionRoute(S({ status: 'ready', path_id: 'stale' }))).toBe('/?s=s000000000001');
  });
});

describe('the conversation a path page opens', () => {
  const rows = [
    { session_id: 'a', updated_at: 5 },
    { session_id: 'b', updated_at: 9 },
    { session_id: 'c', updated_at: 20, archived: true },
  ];
  it('the asked one when it is the path’s, or when the path lists none yet', () => {
    expect(pickPathSession(rows, 'a')).toBe('a');
    expect(pickPathSession([], 'x')).toBe('x');
  });
  it('else the one holding the open question, else the newest not archived, else none', () => {
    expect(pickPathSession([...rows, { session_id: 'q', updated_at: 1, has_pending_question: true }], 'zzz')).toBe('q');
    expect(pickPathSession(rows)).toBe('b');
    expect(pickPathSession([])).toBeNull();
  });
});

describe('the /learn address', () => {
  it('atlas, new path (with a preselected topic) and a path page', () => {
    expect(learnRouteOf('')).toEqual({ view: 'atlas' });
    expect(learnRouteOf('?new=1')).toEqual({ view: 'new', topic: null });
    expect(learnRouteOf('?topic=math.solid.angle')).toEqual({ view: 'new', topic: 'math.solid.angle' });
    expect(learnRouteOf('?path=topic_1&s=s1&mode=review')).toEqual({ view: 'path', pathId: 'topic_1', session: 's1', mode: 'review' });
  });
  it('ids that came through a link are checked', () => {
    expect(learnRouteOf('?path=../x')).toEqual({ view: 'atlas' });
    expect(learnRouteOf('?path=p1&s=<b>')).toMatchObject({ view: 'path', session: null });
  });
});
