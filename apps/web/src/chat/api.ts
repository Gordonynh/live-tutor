// The chat sessions of the tutor service (`/api/sessions`, docs/handoff/CHAT.md). A new problem is two calls: the
// lesson's prep starts (`POST /api/lessons`, a server task that runs whether or not a page watches), then the session
// that shows it (`POST /api/sessions`).
import type { AnswerBoard, ChatMessage, ChatSession, ChatSessionDetail, ChatSessionList } from '@lt/contracts';
import { LessonFailed, createLesson } from '../lessonSource';
import { learnerHeaders } from '../learner/api';

// v1.0 (docs/V10-ARCH.md §8.1): the list is the current learner's (`X-Learner`), and a new session is recorded under it
async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(url, { ...init, headers: { ...learnerHeaders(), ...(init.headers as Record<string, string> | undefined) } });
  if (!res.ok) {
    let detail = '';
    try {
      const body = (await res.json()) as { detail?: unknown };
      detail = typeof body.detail === 'string' ? body.detail : ((body.detail as { message?: string })?.message ?? '');
    } catch {
      /* not JSON */
    }
    throw new LessonFailed(res.status === 404 ? 'not_found' : `http_${res.status}`, detail || `${res.status} ${res.statusText}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const at = (id: string): string => `/api/sessions/${encodeURIComponent(id)}`;

export const sessionsApi = {
  list: (q = ''): Promise<ChatSession[]> => call<ChatSessionList>(`/api/sessions${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''}`).then((r) => r.sessions),
  get: (id: string): Promise<ChatSessionDetail> => call<ChatSessionDetail>(at(id)),
  create: (body: { lesson_id: string; text?: string | null; material_id?: string | null; title?: string | null }): Promise<ChatSession> =>
    call<ChatSession>('/api/sessions', json('POST', body)),
  patch: (id: string, body: { title?: string; pinned?: boolean }): Promise<ChatSession> => call<ChatSession>(at(id), json('PATCH', body)),
  remove: (id: string): Promise<void> => call<void>(at(id), { method: 'DELETE' }),
  /** v1.1: `board`, an answer's static board (docs/V11-ARCH.md §7); the server drops it when over 64 KB */
  append: (id: string, body: { role: 'user' | 'tutor'; kind: 'ask' | 'answer'; text: string; spoken?: boolean; board?: AnswerBoard }): Promise<ChatMessage> =>
    call<ChatMessage>(`${at(id)}/messages`, json('POST', body)),
};

/** A new problem: upload (photo / PDF), start its prep, open a session for it. */
export async function sendProblem(input: { text?: string; file?: File; materialId?: string }): Promise<ChatSession> {
  if (input.materialId) {
    // a material the server already holds (one question the photo probe cropped): prep it, then the session
    const { lessonId } = await createLesson({ materialId: input.materialId });
    return sessionsApi.create({ lesson_id: lessonId, text: null, material_id: input.materialId });
  }
  const text = input.file ? undefined : input.text?.trim();
  const { lessonId, materialId } = await createLesson(input.file ? { file: input.file } : { text });
  return sessionsApi.create({ lesson_id: lessonId, text: text ?? null, material_id: materialId });
}

export type { ChatMessage, ChatSession, ChatSessionDetail };
