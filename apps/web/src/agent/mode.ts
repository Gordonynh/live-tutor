// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/mastery-mode.ts. Changes: the page's stage names (plan / learn / review, `TurnCreate.stage`) next to
// the engine's (outline / study / review); Chinese labels instead of i18n keys; our routes (`/learn?path=…`); the
// opening messages are fixed Chinese sentences naming the library topic or the due items; the admission rule of the
// server's mode switch (learning needs an outline) mirrored for the buttons.
//
// WP13-9 (docs/V13-ARCH.md §1.3, §7.1): what a guided-learning conversation is doing right now. Three modes, and the
// conversation moves between them: plan designs the outline, learn works it forward objective by objective, review
// re-tests what is due. The server refuses a tool that does not belong to the current mode, so the mode is what the
// conversation can actually do: the page shows all three and marks the live one.
import type { MasteryStage } from '@lt/contracts';

export const STAGES = ['plan', 'learn', 'review'] as const satisfies readonly MasteryStage[];

/** The engine's mode names (`capabilities/mastery/mode.py`), as `PUT …/sessions/{sid}/mode` answers them. */
export type EngineMode = 'outline' | 'study' | 'review';

const TO_STAGE: Readonly<Record<string, MasteryStage>> = { outline: 'plan', plan: 'plan', study: 'learn', learn: 'learn', review: 'review' };

/** Mirrors the server: an unknown mode is shown as the ordinary learning mode. */
export const DEFAULT_STAGE: MasteryStage = 'learn';

/** A stage from either naming (`plan` / `outline`, `learn` / `study`, `review`); unknown → learn. */
export function normalizeStage(value: unknown): MasteryStage {
  const v = String(value ?? '')
    .trim()
    .toLowerCase();
  return TO_STAGE[v] ?? DEFAULT_STAGE;
}

export const STAGE_TEXT: Readonly<Record<MasteryStage, { label: string; hint: string }>> = {
  plan: { label: '规划', hint: '和老师一起定大纲：要学哪些知识点、先后顺序' },
  learn: { label: '学习', hint: '按大纲一个知识点一个知识点地学，答对了才往下走' },
  review: { label: '复习', hint: '只做到期该复习的知识点' },
};

/** Why a mode cannot be entered now, or null (the server's admission rule: learning needs an outline). */
export function stageRefusal(stage: MasteryStage, hasOutline: boolean): string | null {
  if (stage === 'learn' && !hasOutline) return '先和老师把大纲定下来，才能开始学习。';
  return null;
}

/** The stage a conversation opens in when nothing else is known: plan until there is an outline. */
export const initialStage = (hasOutline: boolean): MasteryStage => (hasOutline ? 'learn' : 'plan');

/**
 * The page of a path. One function so the entry points cannot disagree: the atlas, a new path, the chat hand-off card
 * (`/learn?path=<id>`). `session` picks the conversation; `stage` only sets the mode a *new* conversation starts in.
 */
export function learnHref(pathId: string, opts: { session?: string | null; stage?: MasteryStage } = {}): string {
  const q = new URLSearchParams({ path: pathId });
  if (opts.session) q.set('s', opts.session);
  if (opts.stage && opts.stage !== DEFAULT_STAGE) q.set('mode', opts.stage);
  return `/learn?${q.toString()}`;
}

/**
 * The message the page sends on the student's behalf when a conversation opens in this mode, or '' for a mode that
 * opens with nothing. Pressing 「开始导学」 *is* the request: a plan conversation starts by asking for the outline, a
 * review opened from the due list starts by naming the items. Learning opens with nothing: the page offers the next
 * step instead of putting words in the student's mouth. A mode switched to by hand sends nothing either.
 */
export function openingMessage(stage: MasteryStage, opts: { topic?: string; dueTitles?: readonly string[] } = {}): string {
  if (stage === 'plan') return opts.topic ? `帮我把「${opts.topic}」排成一份学习大纲。` : '帮我把这个目标排成一份学习大纲。';
  if (stage === 'review') {
    const due = (opts.dueTitles ?? []).filter(Boolean);
    return due.length ? `我们来复习今天到期的：${due.join('、')}。` : '我们来复习学过的内容。';
  }
  return '';
}
