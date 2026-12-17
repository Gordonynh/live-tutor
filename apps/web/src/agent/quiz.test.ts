// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/mastery-question.test.ts. Changes: rewritten for vitest against our cards (contracts.agent) instead of upstream tool
// metadata; the legacy ask_user-envelope and nested-metadata cases dropped (our server unwraps them).
//
// WP13-8: quiz.ts.
import type { AgentAsk, AgentCard, AgentQuiz, ChatMessage } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { collectQuizResults, quizBadge, quizOfMessage, quizOpen, quizReplyOf, quizTitle, withResult } from './quiz';

const QUIZ: AgentQuiz = {
  kind: 'quiz',
  question_id: 'q1',
  prompt: '正方体中 $A_1C$ 与底面所成角的正切是？',
  question_type: 'choice',
  objective: '线面角',
  difficulty: '中等',
  attempt: 2,
  options: [
    { label: 'A', body: '$1$' },
    { label: 'B', body: '$\\frac{\\sqrt2}{2}$' },
  ],
  grader: 'choice',
  verified: true,
};
const msg = (id: number, card: AgentCard, kind: ChatMessage['kind'] = card.kind === 'ask' ? 'asku' : (card.kind as ChatMessage['kind'])): ChatMessage => ({
  id,
  role: 'tutor',
  kind,
  text: '',
  created_at: id,
  extra: { card },
});

describe('quiz cards (upstream mastery-question)', () => {
  it('a posed question is read with the context that makes it graded work', () => {
    const q = quizOfMessage(msg(1, QUIZ));
    expect(q?.question_id).toBe('q1');
    expect(quizTitle(q!)).toBe('第 2 次 · 中等');
    expect(quizTitle({ ...QUIZ, kind: 'check' })).toBe('检查题');
    // COPY-2: the engine's easy / medium / hard is shown in Chinese
    expect(quizTitle({ ...q!, difficulty: 'medium' })).toBe('第 2 次 · 中等');
    expect(quizTitle({ ...q!, attempt: undefined, difficulty: 'hard' })).toBe('较难');
    expect(q!.options?.map((o) => o.label)).toEqual(['A', 'B']);
  });

  it('a generic ask card is not mistaken for a question card', () => {
    const ask: AgentAsk = { kind: 'ask', call_id: 'c1', questions: [{ id: 'q1', prompt: '哪一种？' }] };
    expect(quizOfMessage(msg(1, ask))).toBeNull();
    expect(quizOfMessage({ kind: 'quiz', extra: null })).toBeNull();
  });

  it('a verdict reaches the card even when it is graded a turn later', () => {
    const graded: AgentQuiz = { ...QUIZ, result: { question_id: 'q1', outcome: 'right', grader: 'choice', learner_answer: 'B', correct_label: 'B' } };
    const results = collectQuizResults([msg(1, QUIZ), { id: 2, role: 'user', kind: 'chat', text: 'B', created_at: 2 } as ChatMessage, msg(3, graded)]);
    expect(results.get('q1')?.outcome).toBe('right');
    const card = withResult(QUIZ, results);
    expect(card.result?.correct_label).toBe('B');
    expect(quizOpen(card)).toBe(false);
  });

  it('a live grade wins over the stored card; a result for another question is ignored', () => {
    const stored: AgentQuiz = { ...QUIZ, result: { question_id: 'q1', outcome: 'unclear', grader: 'judge' } };
    const live: AgentQuiz = { ...QUIZ, result: { question_id: 'q1', outcome: 'wrong', grader: 'judge', learner_answer: 'A' } };
    const stray: AgentQuiz = { ...QUIZ, question_id: 'q2', result: { question_id: 'q9', outcome: 'right', grader: 'judge' } };
    const results = collectQuizResults([msg(1, stored), msg(2, stray)], [live]);
    expect(results.get('q1')?.outcome).toBe('wrong');
    expect(results.has('q2')).toBe(false);
    expect(results.has('q9')).toBe(false);
  });

  it('an ungraded conversation yields no verdicts; an unclear grade keeps the card open', () => {
    expect(collectQuizResults([msg(1, QUIZ)]).size).toBe(0);
    expect(quizOpen({ ...QUIZ, result: { question_id: 'q1', outcome: 'unclear', grader: 'judge' } })).toBe(true);
  });

  it('badges: model grading says so; a checked answer says 答案已核对', () => {
    expect(quizBadge({ grader: 'model', verified: true })).toBe('老师判分（仅供参考）');
    expect(quizBadge({ grader: 'judge', verified: true })).toBe('答案已核对');
    expect(quizBadge({ grader: 'choice', verified: false })).toBeNull();
  });

  it('the answer request trims and refuses empty answers', () => {
    expect(quizReplyOf(QUIZ, '  B ')).toEqual({ question_id: 'q1', answer: 'B' });
    expect(quizReplyOf(QUIZ, '   ')).toBeNull();
    expect(quizReplyOf(QUIZ, 'x'.repeat(3000))!.answer).toHaveLength(2000);
  });
});

