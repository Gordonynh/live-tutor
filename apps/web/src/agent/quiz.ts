// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/mastery-question.ts. Changes: reads our cards (contracts.agent `AgentQuiz`, `QuizResult`) instead of
// upstream tool metadata; the grade arrives as the same card again with `result` (by question id) rather than on a
// separate `mastery_grade` payload; no grouped / visual questions, no skip or rejection payloads; the grader badge
// (「答案已核对」 / 「模型判分」) and the answer request are ours.
//
// WP13-8 (docs/V13-ARCH.md §6.3, §7.1): a question card (`quiz` from guided learning, `check` from chat) and its
// grade arrive apart, often a turn later; indexing by question id lets the card that asked show the result. The
// expected answer is never on the page before `result`.
import type { AgentCard, AgentQuiz, ChatMessage, Grader, QuizOutcome, QuizReply, QuizResult } from '@lt/contracts';
import { difficultyText } from './practice';

export const isQuiz = (card: AgentCard | null | undefined): card is AgentQuiz => !!card && (card.kind === 'quiz' || card.kind === 'check');

/** The question card a thread message holds, or null. */
export function quizOfMessage(m: Pick<ChatMessage, 'kind' | 'extra'>): AgentQuiz | null {
  const card = m.extra?.card;
  return (m.kind === 'quiz' || m.kind === 'check') && isQuiz(card) && card.question_id ? card : null;
}

/**
 * Every grade in the conversation, by question id: from the stored cards and from cards seen live since, the later
 * one winning (upstream collectMasteryGrades: built across all messages, because the answer may be graded a turn
 * after the question was posed).
 */
export function collectQuizResults(messages: readonly Pick<ChatMessage, 'kind' | 'extra'>[], live: readonly AgentCard[] = []): Map<string, QuizResult> {
  const out = new Map<string, QuizResult>();
  const take = (card: AgentCard | null | undefined): void => {
    if (isQuiz(card) && card.result && card.result.question_id === card.question_id) out.set(card.question_id, card.result);
  };
  for (const m of messages) take(m.extra?.card);
  for (const c of live) take(c);
  return out;
}

/** The card with the newest known result folded in. */
export function withResult(card: AgentQuiz, results: ReadonlyMap<string, QuizResult>): AgentQuiz {
  const r = results.get(card.question_id);
  return r && r !== card.result ? { ...card, result: r } : card;
}

/** Still waiting for the student's answer (no grade, or a grade that could not read an answer). */
export const quizOpen = (card: AgentQuiz): boolean => !card.result || card.result.outcome === 'unclear';

/** The corner badge: who grades and whether the expected answer was checked (§6.3). */
export function quizBadge(card: Pick<AgentQuiz, 'grader' | 'verified'>): string | null {
  if (card.grader === 'model') return '老师判分（仅供参考）';
  return card.verified ? '答案已核对' : null;
}

export const GRADER_TEXT: Readonly<Record<Grader, string>> = {
  choice: '按选项判分',
  judge: '按算式判分',
  model: '老师判分（仅供参考）',
};

export const OUTCOME_TEXT: Readonly<Record<QuizOutcome, string>> = {
  right: '答对了',
  wrong: '不对',
  partial: '对了一部分',
  unclear: '没看懂你的答案，再写一遍？',
};

/** The heading of a card: 「检查题」, or 「第 2 次 · 中等」 for a guided-learning question. */
export function quizTitle(card: AgentQuiz): string {
  if (card.kind === 'check') return '检查题';
  // the engine sends easy / medium / hard: shown in Chinese (COPY-2), never the raw value
  const bits = [card.attempt ? `第 ${card.attempt} 次` : '', difficultyText(card.difficulty)].filter(Boolean);
  return bits.length ? bits.join(' · ') : '练习题';
}

/** The answer request (`TurnCreate.quiz`); null when there is nothing to send. Option labels are sent as written. */
export function quizReplyOf(card: AgentQuiz, answer: string): QuizReply | null {
  const a = answer.trim().slice(0, 2000);
  if (!a) return null;
  return { question_id: card.question_id, answer: a };
}
