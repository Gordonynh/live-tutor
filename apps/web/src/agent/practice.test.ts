// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/quiz-question-type.test.ts. Changes: vitest instead of node:test; the true/false type is
// `true_false` and coding reads as `written`; the answer-key resolver cases are dropped (no answer on the page before
// the grade) and so are the `extractQuizQuestions` cases (our cards come typed from the server); the card, set,
// request and status helpers of practice.ts are ours.
//
// WP14-4: practice.ts.
import type { AgentCard, AgentPracticeSet, AgentQuiz, ChatMessage } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import {
  PRACTICE_ERROR_TEXT,
  cardQuestionType,
  collectPracticeResults,
  difficultyText,
  emptyForm,
  followupLabel,
  isChoiceQuizQuestion,
  isFillInBlankQuizQuestion,
  isFreeTextQuizQuestion,
  isPracticeCard,
  isQuestionCard,
  isTrueFalseQuizQuestion,
  normalizeQuizQuestionType,
  practiceIndex,
  practiceNumber,
  practiceOfMessage,
  practiceSessionTitle,
  practiceSetLines,
  practiceStatus,
  practiceTitle,
  requestOfForm,
  requestSummary,
} from './practice';

describe('question types (upstream quiz-question-type)', () => {
  it('normalizeQuizQuestionType maps legacy choice aliases to choice', () => {
    expect(normalizeQuizQuestionType('choice')).toBe('choice');
    expect(normalizeQuizQuestionType('multiple_choice')).toBe('choice');
    expect(normalizeQuizQuestionType('multiple choice')).toBe('choice');
    expect(normalizeQuizQuestionType('mcq')).toBe('choice');
    expect(isChoiceQuizQuestion('multiple_choice')).toBe(true);
  });

  it('normalizeQuizQuestionType preserves every canonical type', () => {
    expect(normalizeQuizQuestionType('written')).toBe('written');
    expect(normalizeQuizQuestionType('essay')).toBe('written');
    expect(normalizeQuizQuestionType('short_answer')).toBe('short_answer');
    expect(normalizeQuizQuestionType('true_false')).toBe('true_false');
    expect(normalizeQuizQuestionType('tf')).toBe('true_false');
    expect(normalizeQuizQuestionType('fill_in_blank')).toBe('fill_in_blank');
    expect(normalizeQuizQuestionType('fill-in-the-blank')).toBe('fill_in_blank');
    // coding is cut in this port: it reads as an open question
    expect(normalizeQuizQuestionType('coding')).toBe('written');
    expect(normalizeQuizQuestionType('programming')).toBe('written');
    expect(isTrueFalseQuizQuestion('true_false')).toBe(true);
    expect(isFillInBlankQuizQuestion('fill-in-the-blank')).toBe(true);
  });

  it('anything unknown is a short answer (upstream default); free text = short or written', () => {
    expect(normalizeQuizQuestionType('')).toBe('short_answer');
    expect(normalizeQuizQuestionType(null)).toBe('short_answer');
    expect(normalizeQuizQuestionType('riddle')).toBe('short_answer');
    expect(isFreeTextQuizQuestion('essay')).toBe(true);
    expect(isFreeTextQuizQuestion('short_answer')).toBe(true);
    expect(isFreeTextQuizQuestion('choice')).toBe(false);
  });
});

const CARD: AgentQuiz = {
  kind: 'practice',
  question_id: 'pq1',
  prompt: '已知等差数列 $a_3=5$，$a_7=13$，则 $S_9=$？',
  question_type: 'choice',
  options: [
    { label: 'A', body: '$72$' },
    { label: 'B', body: '$81$' },
  ],
  difficulty: 'medium',
  grader: 'choice',
  set_id: 'gb0123456789ab',
  index: 1,
  total: 5,
  library_question_id: 301,
};
const msg = (id: number, card: AgentCard, kind: ChatMessage['kind']): ChatMessage => ({ id, role: 'tutor', kind, text: '', created_at: id, extra: { card } });

describe('practice cards', () => {
  it('reads the upstream type a card stands for: true/false, fill-in, short, written', () => {
    expect(cardQuestionType(CARD)).toBe('choice');
    expect(cardQuestionType({ question_type: 'choice', prompt: 'x', options: [{ label: 'A', body: '对' }, { label: 'B', body: '错' }] })).toBe('true_false');
    expect(cardQuestionType({ question_type: 'short', prompt: '公差 $d=$ ____。' })).toBe('fill_in_blank');
    expect(cardQuestionType({ question_type: 'short', prompt: '求公差。' })).toBe('short_answer');
    expect(cardQuestionType({ question_type: 'open', prompt: '证明。' })).toBe('written');
  });

  it('heading, number badge, difficulty words', () => {
    expect(practiceTitle(CARD)).toBe('选择 · 中等');
    expect(practiceNumber(CARD)).toBe('第 1/5 题');
    expect(practiceNumber({ index: 2, total: null })).toBe('第 2 题');
    expect(practiceNumber({ index: null, total: 5 })).toBe('');
    expect(['easy', 'hard', '2', '难', '', 'tricky'].map(difficultyText)).toEqual(['简单', '较难', '中等', '较难', '', 'tricky']);
  });

  it('a practice card is a question card; the thread finds it, its grade and its number', () => {
    expect(isPracticeCard(CARD)).toBe(true);
    expect(isQuestionCard(CARD)).toBe(true);
    expect(isPracticeCard({ ...CARD, kind: 'check' })).toBe(false);
    const graded: AgentQuiz = { ...CARD, result: { question_id: 'pq1', outcome: 'right', grader: 'choice', correct_label: 'B' } };
    const second: AgentQuiz = { ...CARD, question_id: 'pq2', index: 2 };
    const messages = [msg(1, CARD, 'practice'), msg(2, second, 'practice'), msg(3, { ...CARD, kind: 'check' }, 'check')];
    expect(practiceOfMessage(messages[0]!)?.question_id).toBe('pq1');
    expect(practiceOfMessage(messages[2]!)).toBeNull();
    expect(collectPracticeResults(messages).size).toBe(0);
    expect(collectPracticeResults(messages, [graded]).get('pq1')?.outcome).toBe('right');
    const idx = practiceIndex(messages);
    expect(followupLabel(idx.get('pq2'))).toBe('问第 2 题');
    expect(followupLabel(idx.get('nope'))).toBe('问一道题');
  });
});

describe('the set card', () => {
  const SET: AgentPracticeSet = { kind: 'practice_set', set_id: 'gb0123456789ab', mode: 'custom', topic: '等差数列', requested: 5, completed: 5, paper_id: 'pgen1', paper_title: '练习 · 等差数列 · 12-17' };
  it('all came out: the topic, the count, where it was stored', () => {
    expect(practiceSetLines(SET)).toEqual({ title: '等差数列 · 5 题', stored: '已存进题库「练习 · 等差数列 · 12-17」', counts: '', skipped: '' });
  });
  it('fewer came out; mimic skipped figures; nothing stored', () => {
    expect(practiceSetLines({ ...SET, completed: 2, requested: 3, failed: 1 }).counts).toBe('出成 2 / 3');
    expect(practiceSetLines({ ...SET, mode: 'mimic', topic: '', skipped: 1 })).toMatchObject({ title: '仿题 · 5 题', skipped: '跳过 1 道有图的题' });
    expect(practiceSetLines({ ...SET, paper_id: null, completed: 0 }).stored).toBe('');
  });
});

describe('the running turn', () => {
  it('stage words; 「出题中 · 第 i/n 题」 from the progress label, else from done / total', () => {
    expect(practiceStatus('exploring', null)).toBe('看你的情况…');
    expect(practiceStatus('planning', null)).toBe('定题型…');
    expect(practiceStatus('quizzing', null)).toBe('出题中…');
    expect(practiceStatus('quizzing', { t: 'progress', seq: 5, label: '第 2/5 题', done: 1, total: 5 })).toBe('出题中 · 第 2/5 题');
    expect(practiceStatus('quizzing', { t: 'progress', seq: 5, label: '出题中 · 第 3/5 题' })).toBe('出题中 · 第 3/5 题');
    expect(practiceStatus(null, { t: 'progress', seq: 5, label: '', done: 3, total: 5 })).toBe('出题中 · 第 4/5 题');
    expect(practiceStatus('responding', null)).toBeNull();
    expect(practiceStatus(null, null)).toBeNull();
  });
  it('every pipeline error code has a sentence', () => {
    for (const code of ['plan_unusable', 'quiz_failed', 'topic_required', 'mimic_empty'] as const) expect(PRACTICE_ERROR_TEXT[code]).toMatch(/。$/);
    expect(PRACTICE_ERROR_TEXT.internal).toBeUndefined();
  });
});

describe('the request', () => {
  it('topic: the topic, the count clamped to 1–10, types in canonical order, difficulty', () => {
    const r = requestOfForm(emptyForm({ topic: ' 等差数列 ', count: 40, types: ['fill_in_blank', 'choice'], difficulty: 'medium' }));
    expect(r).toEqual({ request: { mode: 'custom', topic: '等差数列', count: 10, question_types: ['choice', 'fill_in_blank'], difficulty: 'medium' } });
    expect(requestOfForm(emptyForm({ topic: '  ' }))).toEqual({ error: expect.stringContaining('主题') });
    expect(requestOfForm(emptyForm({ topic: 'x', count: 0 }))).toMatchObject({ request: { count: 5 } });
  });
  it('point: the topic id and its name; mimic: questions (one per reference) or a paper', () => {
    expect(requestOfForm(emptyForm({ source: 'point', topicId: 'math.seq.arith', topicName: '等差数列', count: 3 }))).toEqual({
      request: { mode: 'custom', topic: '等差数列', topic_ids: ['math.seq.arith'], count: 3 },
    });
    expect(requestOfForm(emptyForm({ source: 'point' }))).toEqual({ error: '选一个考点。' });
    expect(requestOfForm(emptyForm({ source: 'mimic', questionIds: [7, 7, 9] }))).toEqual({ request: { mode: 'mimic', question_ids: [7, 9], count: 2 } });
    expect(requestOfForm(emptyForm({ source: 'mimic', paperId: 'p1' }))).toEqual({ request: { mode: 'mimic', paper_id: 'p1', count: 10 } });
    expect(requestOfForm(emptyForm({ source: 'mimic' }))).toMatchObject({ error: expect.stringContaining('仿') });
  });
  it('the request card and the session title', () => {
    expect(requestSummary({ mode: 'custom', topic: '等差数列', count: 5, question_types: ['choice', 'fill_in_blank'], difficulty: 'medium' })).toBe('等差数列 · 5 题 · 选择 / 填空 · 中等');
    expect(requestSummary({ mode: 'mimic', question_ids: [1, 2, 3] })).toBe('仿 3 道题');
    expect(requestSummary({ mode: 'mimic', paper_id: 'p1' })).toBe('仿一份卷');
    expect(requestSummary(null)).toBe('');
    expect(practiceSessionTitle({ mode: 'custom', topic: '等差数列' })).toBe('等差数列 · 练习');
    expect(practiceSessionTitle({ mode: 'mimic', paper_id: 'p1' })).toBe('仿题 · 练习');
    expect(practiceSessionTitle({ mode: 'custom', topic: '一二三四五六七八九十一二三四五六七八' })).toBe('一二三四五六七八九十一二三四五六 · 练习');
  });
});
