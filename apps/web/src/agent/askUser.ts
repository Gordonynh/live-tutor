// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/ask-user-state.ts. Changes: reads our `ask` cards and `wait` / `done` events (contracts.agent)
// instead of upstream `tool_result` / `progress` metadata; a card is answered when it comes back with `answers`
// (no separate resolved event); the legacy mastery-card branch is gone (our quiz cards never travel as `ask`); the
// draft helpers (picked options, free text → `AskReply`) are ours; the two sentences in Chinese.
//
// WP13-8 (docs/V13-ARCH.md §4.4, §7.1): `ask_user` pauses the turn until the student answers (or 10 minutes). The
// pause question — is the turn parked, waiting for a reply that belongs to it? — decides where the composer's next
// message goes: into the waiting card (`reply`) or a new turn.
import type { AgentAsk, AgentCard, AskQuestion, AskReply } from '@lt/contracts';

/** The card's own Submit found nothing waiting (the turn that asked is gone, e.g. a restart since). */
export const REPLY_NOT_DELIVERED = '这个问题已经不在等你回答了，答案没有发出去。直接发一条新消息接着聊。';
/** A composer reply was refused and sent as a new message instead (nothing the student typed is lost). */
export const REPLY_SENT_AS_NEW_MESSAGE = '那个问题已经不在等回答了，这句话作为新消息发出去了。';

export const isAsk = (card: AgentCard | null | undefined): card is AgentAsk => !!card && card.kind === 'ask';

/** What a turn knows about its ask cards: the cards in order, the call it waits on, whether it ended. */
export interface AskView {
  cards: readonly AgentCard[];
  waiting: string | null;
  done: boolean;
}

/** The ask card the turn is parked on, or null. Answered cards (they come back with `answers`) never are; once the
 * turn is done nothing is waiting any more. */
export function pendingAsk(v: AskView): AgentAsk | null {
  if (v.done) return null;
  for (let i = v.cards.length - 1; i >= 0; i -= 1) {
    const c = v.cards[i];
    if (!isAsk(c) || c.answers?.length) continue;
    if (!v.waiting || v.waiting === c.call_id) return c;
  }
  return null;
}

export const hasPendingAsk = (v: AskView): boolean => pendingAsk(v) !== null;

// ---------------------------------------------------------------- the card's draft

export interface AskDraft {
  /** question id -> picked option labels */
  picked: Readonly<Record<string, readonly string[]>>;
  /** question id -> typed text */
  free: Readonly<Record<string, string>>;
}

export const emptyDraft = (): AskDraft => ({ picked: {}, free: {} });

/** Picks or unpicks an option: one at a time unless the question is multi-select. */
export function toggleOption(d: AskDraft, q: AskQuestion, label: string): AskDraft {
  const was = d.picked[q.id] ?? [];
  const on = was.includes(label);
  const next = q.multi_select ? (on ? was.filter((x) => x !== label) : [...was, label]) : on ? [] : [label];
  return { ...d, picked: { ...d.picked, [q.id]: next } };
}

export const setFree = (d: AskDraft, q: AskQuestion, text: string): AskDraft => ({ ...d, free: { ...d.free, [q.id]: text } });

/** The answer to one question as text: the picked labels (in the card's order), then what was typed. */
export function answerText(q: AskQuestion, d: AskDraft): string {
  const picked = d.picked[q.id] ?? [];
  const labels = (q.options ?? []).map((o) => o.label).filter((l) => picked.includes(l));
  const free = q.allow_free_text === false ? '' : (d.free[q.id] ?? '').trim();
  return [labels.join('、'), free].filter(Boolean).join('；').slice(0, 2000);
}

/** Every question has an answer. */
export const canSubmitAsk = (card: AgentAsk, d: AskDraft): boolean => card.questions.every((q) => answerText(q, d).length > 0);

export function askReplyOf(card: AgentAsk, d: AskDraft): AskReply {
  return { call_id: card.call_id, answers: card.questions.map((q) => ({ question_id: q.id, text: answerText(q, d) })) };
}

/** A composer message sent to the waiting card (upstream: what is typed while a question waits answers it). */
export const askReplyText = (card: AgentAsk, text: string): AskReply => ({ call_id: card.call_id, text: text.slice(0, 4000) });
