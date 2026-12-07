// Local stand-in for the tutor service's qa matcher (MVP-ARCH §9.2, docs/handoff/WP6.md §6), so a
// lesson can answer questions with no server: golden fixtures, or the session socket is down.
import type { Lesson, Qa } from '@lt/contracts';

export const QA_THRESHOLD = 0.35;

/** NFKC, lower case, letters and digits only. */
export function normalizeText(s: string): string {
  return s.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
}

function bigrams(s: string): Set<string> {
  const out = new Set<string>();
  for (let i = 0; i + 1 < s.length; i++) out.add(s.slice(i, i + 2));
  return out;
}

/** Score of one trigger phrase against the (normalized) question, 0..1. */
export function triggerScore(question: string, trigger: string): number {
  const [q, t] = [normalizeText(question), normalizeText(trigger)];
  if (!q || !t) return 0;
  if (q.includes(t)) return 0.6 + (0.4 * t.length) / q.length;
  if (t.includes(q)) return q.length / t.length;
  const [a, b] = [bigrams(q), bigrams(t)];
  let common = 0;
  for (const g of a) if (b.has(g)) common++;
  const union = a.size + b.size - common;
  return union ? common / union : 0;
}

export interface QaMatch {
  /** the branch to play: the best match, `_fallback` when nothing matches, null when the lesson has neither */
  qa: Qa | null;
  score: number;
  hit: boolean;
}

export function matchQa(lesson: Pick<Lesson, 'qas'>, text: string): QaMatch {
  let best: Qa | null = null;
  let score = 0;
  for (const qa of lesson.qas) {
    if (qa.id.startsWith('_') || !qa.utts.length) continue;
    for (const trigger of qa.triggers) {
      const s = triggerScore(text, trigger);
      if (s > score) [best, score] = [qa, s];
    }
  }
  if (best && score >= QA_THRESHOLD) return { qa: best, score, hit: true };
  const fallback = lesson.qas.find((q) => q.id === '_fallback' && q.utts.length) ?? null;
  return { qa: fallback, score, hit: false };
}
