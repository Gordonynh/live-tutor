// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/trace-selectors.test.ts. Changes: rewritten for vitest against the turn reducer over our SSE
// events; the step-collapsing and absorbed-trace cases have no counterpart (the server sends only released text and
// tool rows) and were dropped; seq dedupe, card replacement and rounds are ours.
//
// WP13-8: rounds.ts.
import type { AgentEvent, AgentQuiz } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { emptyTurn, reduceTurn, roundsOf, streamingMode, turnCards, turnOf, turnText } from './rounds';

const QUIZ: AgentQuiz = { kind: 'check', question_id: 'q1', prompt: '$1+1=$?', question_type: 'short', grader: 'judge' };

/** a chat turn: round 0 text, a tool, round 1 text, a check card, done */
export const TURN: AgentEvent[] = [
  { t: 'turn', seq: 0, turn_id: 't1', message_id: 7, mode: 'chat' },
  { t: 'stage', seq: 1, stage: 'exploring', state: 'start' },
  { t: 'para', seq: 2, round: 0, index: 0, text: '先查一下题库。' },
  { t: 'tool', seq: 3, call_id: 'c1', name: 'library_questions', label: '查题库', show: { q: '二面角' } },
  { t: 'tool_done', seq: 4, call_id: 'c1', ok: true, summary: '3 道' },
  { t: 'stage', seq: 5, stage: 'exploring', state: 'end' },
  { t: 'para', seq: 6, round: 1, index: 1, text: '**二面角**是两个半平面组成的图形。' },
  { t: 'para', seq: 7, round: 1, index: 2, text: '要不要做一道题？' },
  { t: 'marks', seq: 8, marks: [{ para: 1, tex: '1+1=2', state: 'ok' }] },
  { t: 'card', seq: 9, message_id: 9, card: QUIZ },
  { t: 'result', seq: 10, message_id: 8 },
  { t: 'done', seq: 11, reason: 'end' },
];

describe('turn reducer (upstream trace selectors)', () => {
  it('items keep arrival order: round text, its tool rows, the next round, the card', () => {
    const s = turnOf(TURN);
    expect(s.items.map((it) => (it.kind === 'text' ? `text${it.round}:${it.paras.length}` : it.kind === 'tools' ? `tools${it.round}:${it.calls.join(',')}` : `card:${it.key}`))).toEqual([
      'text0:1',
      'tools0:c1',
      'text1:2',
      'card:q:q1',
    ]);
    expect([s.turnId, s.messageId, s.mode, s.result, s.done]).toEqual(['t1', 7, 'chat', 8, 'end']);
    expect(turnText(s)).toBe('先查一下题库。\n\n**二面角**是两个半平面组成的图形。\n\n要不要做一道题？');
    expect(roundsOf(s).map((r) => [r.round, r.paras.map((p) => p.index), r.tools.map((t) => t.call_id)])).toEqual([
      [0, [0], ['c1']],
      [1, [1, 2], []],
    ]);
  });

  it('every event is applied once: a resumed stream repeating seqs changes nothing', () => {
    const once = turnOf(TURN);
    const twice = turnOf([...TURN.slice(0, 8), ...TURN]);
    expect(twice).toEqual(once);
    expect(reduceTurn(once, TURN[3]!)).toBe(once);
  });

  it('a card that comes back (graded) replaces the first one in place', () => {
    const graded: AgentQuiz = { ...QUIZ, result: { question_id: 'q1', outcome: 'right', grader: 'judge', learner_answer: '2' } };
    const s = turnOf([...TURN.slice(0, 10), { t: 'para', seq: 12, round: 2, index: 3, text: '对了。' }, { t: 'card', seq: 13, message_id: null, card: graded }]);
    const cards = turnCards(s);
    expect(cards).toHaveLength(1);
    expect((cards[0] as AgentQuiz).result?.outcome).toBe('right');
    expect(s.items.findIndex((it) => it.kind === 'card')).toBe(3);
    expect((s.items[3] as { messageId: number }).messageId).toBe(9);
  });

  it('marks are collected once per paragraph and formula', () => {
    const s = turnOf([...TURN.slice(0, 9), { t: 'marks', seq: 20, marks: [{ para: 1, tex: '1+1=2', state: 'ok' }, { para: 2, tex: '2+2=5', state: 'bad', why: '左边等于 4' }] }]);
    expect(s.marks.map((m) => `${m.para}:${m.state}`)).toEqual(['1:ok', '2:bad']);
  });

  it('streaming mode follows the latest meaningful event (upstream detectStreamingMode)', () => {
    expect(streamingMode(emptyTurn())).toBe('thinking');
    expect(streamingMode(turnOf(TURN.slice(0, 4)))).toBe('exploring');
    expect(streamingMode(turnOf(TURN.slice(0, 7)))).toBe('responding');
    expect(streamingMode(turnOf([...TURN.slice(0, 3), { t: 'card', seq: 3, card: { kind: 'ask', call_id: 'a1', questions: [{ id: 'x', prompt: '?' }] } }, { t: 'wait', seq: 4, call_id: 'a1' }]))).toBe('waiting');
    expect(streamingMode(turnOf(TURN))).toBe('done');
  });

  it('a stage end only clears its own stage; done clears the wait', () => {
    let s = turnOf([{ t: 'stage', seq: 0, stage: 'responding', state: 'start' }, { t: 'stage', seq: 1, stage: 'exploring', state: 'end' }]);
    expect(s.stage).toBe('responding');
    s = turnOf([{ t: 'wait', seq: 0, call_id: 'a' }, { t: 'error', seq: 1, code: 'model_error' }, { t: 'done', seq: 2, reason: 'error' }]);
    expect([s.waiting, s.error, s.done]).toEqual([null, 'model_error', 'error']);
  });

  it('a paragraph index already shown is never redrawn', () => {
    const s = turnOf([{ t: 'para', seq: 0, round: 0, index: 0, text: 'a' }, { t: 'para', seq: 1, round: 0, index: 0, text: 'b' }]);
    expect(turnText(s)).toBe('a');
  });
});
