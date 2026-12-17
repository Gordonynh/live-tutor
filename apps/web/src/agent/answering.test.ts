// V13-UX1: the answering helpers of guided learning (agent/answering.ts) and the next step once a point started.
import type { AgentAsk, ChatMessage } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { QUICK_REPLIES, canSubmitForm, emptyForm, formIntent, formReplyOf, pointStarted, quickRepliesDue, startMessage, tapItem, typeItem } from './answering';
import { nextStepCopy } from './outline';

const FORM: AgentAsk = { kind: 'ask', call_id: 'c1', form: true, questions: [{ id: 'a', prompt: '定义？' }, { id: 'b', prompt: '范围？' }, { id: 'c', prompt: '例子？' }] };
const msg = (id: number, role: 'user' | 'tutor', text: string): ChatMessage => ({ id, role, kind: role === 'user' ? 'chat' : 'reply', text, created_at: id });

describe('quick replies', () => {
  it('four short visible messages, each with its intent', () => {
    expect(QUICK_REPLIES.map((q) => [q.intent, q.text])).toEqual([
      ['teach', '不会，先讲给我听'],
      ['hint', '给个提示'],
      ['example', '举个例子'],
      ['next', '懂了，下一个'],
    ]);
  });
  it('show under the tutor’s latest message only', () => {
    expect(quickRepliesDue(null)).toBe(false);
    expect(quickRepliesDue([])).toBe(false);
    expect(quickRepliesDue([msg(1, 'user', 'hi')])).toBe(false);
    expect(quickRepliesDue([msg(1, 'user', 'hi'), msg(2, 'tutor', '好')])).toBe(true);
  });
});

describe('the answer form draft', () => {
  it('typing and the one-tap marks replace each other', () => {
    let d = typeItem(emptyForm(), 'a', '射影所成的角');
    d = tapItem(d, 'a', 'dont_know');
    expect(d).toEqual({ text: { a: '' }, mark: { a: 'dont_know' } });
    d = tapItem(d, 'a', 'dont_know'); // again: off
    expect(d.mark.a).toBeUndefined();
    d = tapItem(d, 'b', 'unsure');
    d = typeItem(d, 'b', '0 到 90');
    expect(d.mark.b).toBeUndefined();
  });

  it('one message: typed answers, taps as words with their mark, empty items as 不会; any tap asks to be taught', () => {
    expect(canSubmitForm(FORM, emptyForm())).toBe(false);
    let d = typeItem(emptyForm(), 'b', ' 0 到 90 度 ');
    expect(canSubmitForm(FORM, d)).toBe(true);
    const plain = formReplyOf(FORM, { text: { a: 'x', b: 'y', c: 'z' }, mark: {} });
    expect(formIntent(plain)).toBeUndefined();
    d = tapItem(d, 'a', 'unsure');
    const reply = formReplyOf(FORM, d);
    expect(reply).toEqual({
      call_id: 'c1',
      answers: [
        { question_id: 'a', text: '不确定', mark: 'unsure' },
        { question_id: 'b', text: '0 到 90 度' },
        { question_id: 'c', text: '', mark: 'dont_know' },
      ],
    });
    expect(formIntent(reply)).toBe('teach');
  });
});

describe('a started point', () => {
  const next = { action: 'probe', knowledge_point_id: 'kp1', knowledge_point_name: '线面角' };
  it('is known from its start message in the thread', () => {
    expect(startMessage('线面角')).toBe('开始学「线面角」。');
    expect(pointStarted([msg(1, 'user', '开始学「二面角」。')], '线面角')).toBe(false);
    expect(pointStarted([msg(1, 'user', '开始学「线面角」。'), msg(2, 'tutor', '…')], '线面角')).toBe(true);
    expect(pointStarted([msg(1, 'tutor', '开始学「线面角」。')], '线面角')).toBe(false);
    expect(pointStarted(null, '线面角')).toBe(false);
  });
  it('has no 开始学 button any more (probe / teach); other steps keep theirs', () => {
    expect(nextStepCopy(next)).toMatchObject({ cta: '开始学习这个知识点', message: '开始学「线面角」。' });
    expect(nextStepCopy(next, { started: true })).toEqual({ line: '线面角：先用一道探查题看看你是否已经掌握', cta: null, message: '' });
    expect(nextStepCopy({ ...next, action: 'teach' }, { started: true })?.cta).toBeNull();
    expect(nextStepCopy({ ...next, action: 'practice' }, { started: true })).toMatchObject({ cta: '继续练习', message: '再练一道「线面角」。' });
  });
});
