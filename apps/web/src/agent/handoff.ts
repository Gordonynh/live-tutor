// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/mastery-handoff.ts. Changes: reads our `AgentHandoff` card (contracts.agent) instead of the
// `mastery_handoff` tool metadata; fewer fields (no emoji, session title / counts / running flags); our routes
// (`/?s=<session>` for an open mastery session, `/learn?path=<path>` for a new one); Chinese headline.
//
// WP13-8 (docs/V13-ARCH.md §1.3, §7.1): chat can point at guided learning but never teaches a path itself; the hand-off
// is a card, never an automatic redirect (a page that changes underneath the student reads as a malfunction).
import type { AgentCard, AgentHandoff } from '@lt/contracts';

const count = (v: unknown): number => {
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
};

/** A usable hand-off, cleaned, or null: it needs a path, and resuming needs the session it resumes (a card that
 * resumes nothing in particular would quietly start a new conversation, the opposite of what was asked). */
export function handoffOf(card: AgentCard | null | undefined): AgentHandoff | null {
  if (!card || card.kind !== 'handoff') return null;
  if (card.handoff !== 'open' && card.handoff !== 'new') return null;
  const pathId = String(card.path_id ?? '').trim();
  if (!pathId) return null;
  const sessionId = String(card.session_id ?? '').trim();
  if (card.handoff === 'open' && !sessionId) return null;
  return {
    kind: 'handoff',
    handoff: card.handoff,
    path_id: pathId,
    path_name: String(card.path_name ?? '').trim(),
    session_id: sessionId || null,
    module_name: String(card.module_name ?? '').trim() || null,
    opening_message: String(card.opening_message ?? '').trim() || null,
    reason: String(card.reason ?? '').trim() || null,
    due_reviews: count(card.due_reviews),
    mastered: count(card.mastered),
    objectives: count(card.objectives),
  };
}

/** One card per destination (a model that calls the tool twice for the same place still makes one card). */
export const handoffKey = (h: AgentHandoff): string => `${h.handoff}:${h.path_id}:${h.session_id ?? ''}:${h.module_name ?? ''}`;

export function dedupeHandoffs(cards: readonly (AgentCard | null | undefined)[]): AgentHandoff[] {
  const seen = new Set<string>();
  const out: AgentHandoff[] = [];
  for (const c of cards) {
    const h = handoffOf(c);
    if (!h || seen.has(handoffKey(h))) continue;
    seen.add(handoffKey(h));
    out.push(h);
  }
  return out;
}

/** Where the card leads. Ids reached us through a model: percent-encoded, never trusted as path segments. */
export function handoffHref(h: AgentHandoff): string {
  return h.handoff === 'open' && h.session_id ? `/?s=${encodeURIComponent(h.session_id)}` : `/learn?path=${encodeURIComponent(h.path_id ?? '')}`;
}

/** The card's headline and its one-line progress. */
export function handoffText(h: AgentHandoff): { title: string; line: string; action: string } {
  const name = h.path_name || '这个考点';
  const title = h.reason || (h.handoff === 'open' ? `接着学「${name}」` : `系统地学「${name}」`);
  const bits = [
    h.module_name ? `从「${h.module_name}」开始` : '',
    h.objectives ? `已掌握 ${h.mastered ?? 0} / ${h.objectives}` : '',
    h.due_reviews ? `${h.due_reviews} 个到期复习` : '',
  ].filter(Boolean);
  return { title, line: bits.join(' · '), action: h.handoff === 'open' ? '去导学' : '开始导学' };
}
