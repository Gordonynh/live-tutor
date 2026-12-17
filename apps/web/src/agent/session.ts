// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/mastery-session.ts. Changes: reads our `ChatSession` (`status` mastery, `path_id`) instead of
// upstream's session preferences (`workspace_mode`, `mastery_path_id`); no reading, book, notebook-page or watching surfaces;
// our routes (`/learn?path=…&s=…` for a guided-learning conversation, `/?s=…` otherwise); picking the conversation a
// path page opens (the asked one, else the newest of the path's, else none: the page makes one).
//
// WP13-9 (docs/V13-ARCH.md §1.3, §7.1): which surface a conversation belongs to, decided in one place. A guided-learning
// conversation is an agent session with mode `mastery` and its path; anything that lists sessions and anything that
// opens one must agree, or a conversation would show under a topic and then open somewhere else.
import type { ChatSession } from '@lt/contracts';
import { learnHref } from './mode';

/** The mastery path a session belongs to, or '' (both signals are needed: the mode and the path). */
export function masteryPathIdOf(session: Pick<ChatSession, 'status' | 'path_id'>): string {
  if (session.status !== 'mastery') return '';
  return String(session.path_id ?? '').trim();
}

/** Where opening this session should land. */
export function sessionRoute(session: Pick<ChatSession, 'id' | 'status' | 'path_id'>): string {
  const pathId = masteryPathIdOf(session);
  return pathId ? learnHref(pathId, { session: session.id }) : `/?s=${encodeURIComponent(session.id)}`;
}

/** One row of `GET /api/mastery/topics/{pid}/sessions` (the fields the page reads). */
export interface PathSessionRow {
  session_id: string;
  title?: string;
  updated_at?: number;
  archived?: boolean;
  has_pending_question?: boolean;
}

/**
 * The conversation a path page opens: the one the address asked for (`?s=`) when it is one of the path's or the
 * path has none listed yet (a conversation is bound to its path on its first turn); else the one holding the open
 * question; else the newest that is not archived; else null (the page makes one).
 */
export function pickPathSession(rows: readonly PathSessionRow[], asked?: string | null): string | null {
  const live = rows.filter((r) => r.session_id && !r.archived);
  if (asked && (rows.length === 0 || rows.some((r) => r.session_id === asked))) return asked;
  const pending = live.find((r) => r.has_pending_question);
  if (pending) return pending.session_id;
  const newest = [...live].sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0))[0];
  return newest?.session_id ?? (asked || null);
}

/** What the page reads from the address: `/learn` (the atlas), `/learn?new=1` (a new path, `topic` preselects a
 * library topic), `/learn?path=<id>[&s=<session>][&mode=<stage>]` (a path). */
export type LearnRoute = { view: 'atlas' } | { view: 'new'; topic: string | null } | { view: 'path'; pathId: string; session: string | null; mode: string | null };

const ID = /^[A-Za-z0-9_.-]{1,120}$/;

export function learnRouteOf(search: string): LearnRoute {
  const q = new URLSearchParams(search);
  const path = q.get('path');
  if (path && ID.test(path)) {
    const s = q.get('s');
    return { view: 'path', pathId: path, session: s && ID.test(s) ? s : null, mode: q.get('mode') };
  }
  const topic = q.get('topic');
  if (q.has('new') || topic) return { view: 'new', topic: topic && ID.test(topic) ? topic : null };
  return { view: 'atlas' };
}
