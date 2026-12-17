// V13-UX1 (docs/handoff/V13-UX1.md): the answering tools of guided learning. The quick replies under the tutor's
// latest message (each a short visible message plus a structured `TurnCreate.intent`), the answer form's draft (one
// short input per question, a one-tap 「不会」 / 「不确定」 per item, sent as one message: `TurnCreate.form`), and
// whether a point was already started (its 「开始学」 button must not send the start message twice).
//
// Every string the student sees is in ANSWER_TEXT / QUICK_REPLIES, for the copy pass.
import type { AgentAsk, AskMark, AskReply, ChatMessage, TurnIntent } from '@lt/contracts';

export const ANSWER_TEXT = {
  formIntro: '用自己的话答一答',
  formHint: '写几个字就行，不会就点「不会」',
  formPlaceholder: '你的想法',
  formSubmit: '交上去',
  formSending: '正在交…',
  formDone: '你答的',
  formBusy: '老师还在说，等一下再交。',
  marks: { dont_know: '不会', unsure: '不确定' } as Readonly<Record<AskMark, string>>,
  quickLabel: '点一下就能回',
} as const;

export interface QuickReply {
  intent: TurnIntent;
  text: string;
}

/** The quick replies of a learn / review conversation, in order. `text` is what the thread shows as the student's. */
export const QUICK_REPLIES: readonly QuickReply[] = [
  { intent: 'teach', text: '不会，先讲给我听' },
  { intent: 'hint', text: '给个提示' },
  { intent: 'example', text: '举个例子' },
  { intent: 'next', text: '懂了，下一个' },
];

export const MARKS: readonly AskMark[] = ['dont_know', 'unsure'];

// ---------------------------------------------------------------- the form's draft

export interface FormDraft {
  /** question id -> typed text */
  text: Readonly<Record<string, string>>;
  /** question id -> the one-tap answer */
  mark: Readonly<Record<string, AskMark | undefined>>;
}

export const emptyForm = (): FormDraft => ({ text: {}, mark: {} });

/** Typing clears the item's tap; the tap is kept while nothing is typed. */
export const typeItem = (d: FormDraft, qid: string, value: string): FormDraft => ({
  text: { ...d.text, [qid]: value },
  mark: value.trim() ? { ...d.mark, [qid]: undefined } : d.mark,
});

/** Taps 「不会」 / 「不确定」 on an item (again: untaps); a tap clears what was typed there. */
export const tapItem = (d: FormDraft, qid: string, mark: AskMark): FormDraft => {
  const on = d.mark[qid] === mark;
  return { text: on ? d.text : { ...d.text, [qid]: '' }, mark: { ...d.mark, [qid]: on ? undefined : mark } };
};

const itemFilled = (d: FormDraft, qid: string): boolean => !!d.mark[qid] || !!(d.text[qid] ?? '').trim();

/** Something was answered (an item left empty counts as 「不会」 on the server). */
export const canSubmitForm = (card: AgentAsk, d: FormDraft): boolean => card.questions.some((q) => itemFilled(d, q.id));

export function formReplyOf(card: AgentAsk, d: FormDraft): AskReply {
  return {
    call_id: card.call_id,
    answers: card.questions.map((q) => {
      const mark = d.mark[q.id];
      if (mark) return { question_id: q.id, text: ANSWER_TEXT.marks[mark], mark };
      const text = (d.text[q.id] ?? '').trim().slice(0, 2000);
      return text ? { question_id: q.id, text } : { question_id: q.id, text: '', mark: 'dont_know' as const };
    }),
  };
}

/** The structured intent of a form reply: any 「不会」 / 「不确定」 (or an empty item) asks to be taught. */
export const formIntent = (reply: AskReply): TurnIntent | undefined => ((reply.answers ?? []).some((a) => a.mark) ? 'teach' : undefined);

// ---------------------------------------------------------------- the conversation

/** The message the next-step button sends to start a point (agent/outline.ts `nextStepCopy`). */
export const startMessage = (name: string): string => `开始学「${name}」。`;

/** The student already sent the start message of this point in this conversation. */
export function pointStarted(messages: readonly ChatMessage[] | null, name: string | null | undefined): boolean {
  const n = name?.trim();
  if (!n || !messages) return false;
  const start = startMessage(n);
  return messages.some((m) => m.role === 'user' && (m.text ?? '').trim() === start);
}

/** Quick replies go under the tutor's latest message: the last message is the tutor's. */
export function quickRepliesDue(messages: readonly ChatMessage[] | null): boolean {
  if (!messages?.length) return false;
  return messages[messages.length - 1]!.role === 'tutor';
}
