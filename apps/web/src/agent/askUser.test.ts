// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/ask-user-state.test.ts. Changes: rewritten for vitest against our cards (contracts.agent) instead of upstream tool
// metadata; the legacy ask_user-envelope and nested-metadata cases dropped (our server unwraps them).
//
// WP13-8: askUser.ts (the draft helpers are ours).
import type { AgentAsk, AgentQuiz } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { REPLY_NOT_DELIVERED, answerText, askReplyOf, canSubmitAsk, emptyDraft, hasPendingAsk, pendingAsk, setFree, toggleOption } from './askUser';

const QUIZ = { kind: 'check', question_id: 'q1', prompt: '?', question_type: 'short', grader: 'judge' } as AgentQuiz;
const ASK: AgentAsk = {
  kind: 'ask',
  call_id: 'call-1',
  intro: '先确认一下',
  questions: [
    { id: 'scope', prompt: '想弄懂哪一部分？', options: [{ label: '定义' }, { label: '求法' }] },
    { id: 'level', prompt: '学到哪了？', options: [{ label: '刚学' }, { label: '复习' }], multi_select: true, allow_free_text: false },
  ],
};

describe('ask cards (upstream ask-user-state)', () => {
  it('an unanswered ask card in a running turn is a pending pause', () => {
    expect(hasPendingAsk({ cards: [ASK], waiting: 'call-1', done: false })).toBe(true);
    expect(pendingAsk({ cards: [ASK], waiting: null, done: false })?.call_id).toBe('call-1');
  });

  it('the card comes back answered: nothing is pending', () => {
    expect(hasPendingAsk({ cards: [{ ...ASK, answers: [{ question_id: 'scope', text: '定义' }] }], waiting: null, done: false })).toBe(false);
  });

  it('a finished turn waits for nothing; a wait on another call does not count', () => {
    expect(hasPendingAsk({ cards: [ASK], waiting: 'call-1', done: true })).toBe(false);
    expect(hasPendingAsk({ cards: [ASK], waiting: 'call-9', done: false })).toBe(false);
  });

  it('a question card never masks or counts as a pause', () => {
    expect(hasPendingAsk({ cards: [QUIZ], waiting: null, done: false })).toBe(false);
    expect(pendingAsk({ cards: [ASK, QUIZ], waiting: 'call-1', done: false })?.call_id).toBe('call-1');
  });

  it('the draft: single-select replaces, multi-select toggles, free text joins; every question needs an answer', () => {
    let d = emptyDraft();
    d = toggleOption(d, ASK.questions[0]!, '定义');
    d = toggleOption(d, ASK.questions[0]!, '求法');
    expect(d.picked.scope).toEqual(['求法']);
    expect(canSubmitAsk(ASK, d)).toBe(false);
    d = toggleOption(d, ASK.questions[1]!, '复习');
    d = toggleOption(d, ASK.questions[1]!, '刚学');
    d = setFree(d, ASK.questions[0]!, ' 和线面角的区别 ');
    d = setFree(d, ASK.questions[1]!, '不收自由文字');
    expect(answerText(ASK.questions[1]!, d)).toBe('刚学、复习');
    expect(canSubmitAsk(ASK, d)).toBe(true);
    expect(askReplyOf(ASK, d)).toEqual({
      call_id: 'call-1',
      answers: [
        { question_id: 'scope', text: '求法；和线面角的区别' },
        { question_id: 'level', text: '刚学、复习' },
      ],
    });
  });

  it('the not-delivered sentence is Chinese and tells the student what to do', () => {
    expect(REPLY_NOT_DELIVERED).toContain('直接发消息');
  });
});

