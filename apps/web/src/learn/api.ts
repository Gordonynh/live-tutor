// Guided learning's REST routes (`/api/mastery`, WP13-7 `services/tutor/tutor/agentic/api/mastery.py`; docs/V13-ARCH.md
// §3.2) and the library topic tree they start from. Plain fetch with `X-Learner`; a refusal is `LearnFailed` with the
// route's short code (`detail`) and a Chinese sentence for the known ones.
import type { ChatSession, ChatSessionDetail, Subject, TopicNode } from '@lt/contracts';
import { learnerHeaders } from '../learner/api';
import type { NextStep, Outline, ReviewItem } from '../agent/outline';
import type { PathSessionRow } from '../agent/session';

/** `map_summary(...)` inside a topic payload. */
export interface MapSummary {
  name: string;
  counts: { mastered: number; learning: number; new: number; total: number };
  due_reviews: number;
  complete: boolean;
}

/** `GET /api/mastery/topics/{pid}` and each row of `GET /api/mastery/topics`. */
export interface TopicPayload {
  path_id: string;
  name: string;
  metadata: { goal?: string; description?: string; emoji?: string; topic_id?: string | null; [k: string]: unknown };
  path_revision: number;
  next: NextStep;
  map: MapSummary;
  reviews: ReviewItem[];
  session_count: number;
  updated_at: number;
}

export interface ObjectiveReport {
  id: string;
  name: string;
  type: string;
  module_name: string;
  status: string;
  mastered: boolean;
  mastery_source?: string;
  override_remark?: string;
  mastery: number;
  threshold: number;
  correct_count: number;
  attempts: { question_id: string; is_correct: boolean | null; answer: string; at: number; prompt?: string }[];
  review?: { due_at?: number | null; retrievability?: number } | null;
}

/** Without a chat model (docs/COPY-STYLE.md): the sentence; the page puts a 「去模型设置」 link beside it. */
export const NO_MODEL_TEXT = '先去模型设置接上一个模型，才能开始导学';
/** A path that cannot be opened (gone, or unreadable). */
export const NO_PATH_TEXT = '这个导学打不开了，回「我的导学」重新选一个。';
/** No connection to the back end / any other refusal: what happened and the next step, never a status code. */
export const OFFLINE_TEXT = '连不上后台，稍后刷新再试。';
export const FAILED_TEXT = '没成功，再试一次。';

/** What the student reads for a refusal (`detail` codes of the mastery routes). */
export const LEARN_FAIL_TEXT: Readonly<Record<string, string>> = {
  no_outline: '先和老师把大纲定下来，才能开始学习。',
  path_busy: '老师正在讲，等这段说完再改。',
  no_path: NO_PATH_TEXT,
  no_topic: '题库里找不到这个考点了，换一个试试。',
  no_goal: '写一句想学什么，或者挑一个考点。',
  no_model: NO_MODEL_TEXT + '。',
  draft_failed: '老师这次没排出大纲，再试一次。',
  no_session: '这个对话已经不在了，回「我的导学」重新打开。',
  not_mastery: '这个对话不是导学，回「我的导学」重新打开。',
  no_objective: '这个知识点已经不在大纲里了。',
};

export class LearnFailed extends Error {
  constructor(
    readonly status: number,
    readonly detail: string | null,
  ) {
    super((detail && LEARN_FAIL_TEXT[detail]) || (status === 0 ? OFFLINE_TEXT : FAILED_TEXT));
    this.name = 'LearnFailed';
  }
}

async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, headers: { ...learnerHeaders(), ...((init.headers as Record<string, string> | undefined) ?? {}) } });
  } catch {
    throw new LearnFailed(0, null);
  }
  if (!res.ok) {
    const b = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    throw new LearnFailed(res.status, typeof b?.detail === 'string' ? b.detail : null);
  }
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

const send = (method: string, body?: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
const BASE = '/api/mastery/topics';
const at = (pid: string): string => `${BASE}/${encodeURIComponent(pid)}`;

export const learnApi = {
  topics: (): Promise<TopicPayload[]> => call<{ topics: TopicPayload[] }>(BASE).then((r) => r.topics ?? []),
  topic: (pid: string): Promise<TopicPayload> => call<TopicPayload>(at(pid)),
  outline: (pid: string): Promise<Outline> => call<Outline>(`${at(pid)}/outline`),
  reviews: (pid: string): Promise<{ due: ReviewItem[]; upcoming: ReviewItem[] }> => call(`${at(pid)}/reviews`),
  sessions: (pid: string): Promise<PathSessionRow[]> => call<{ sessions: PathSessionRow[] }>(`${at(pid)}/sessions`).then((r) => r.sessions ?? []),
  objective: (pid: string, kp: string): Promise<ObjectiveReport> => call<{ objective: ObjectiveReport }>(`${at(pid)}/objectives/${encodeURIComponent(kp)}`).then((r) => r.objective),
  override: (pid: string, kp: string, mastered: boolean): Promise<unknown> => call(`${at(pid)}/objectives/${encodeURIComponent(kp)}/override`, send('POST', { mastered, remark: '' })),
  /** `{mode: plan | learn | review}` → `{session_id, mode, stage}`; 409 `no_outline` / `path_busy`. */
  setMode: (pid: string, sid: string, mode: string): Promise<{ session_id: string; mode: string; stage: string }> =>
    call(`${at(pid)}/sessions/${encodeURIComponent(sid)}/mode`, send('PUT', { mode })),
  editMap: (pid: string, modules: unknown): Promise<TopicPayload> => call<TopicPayload>(`${at(pid)}/map`, send('PUT', { modules })),
  remove: (pid: string): Promise<unknown> => call(at(pid), { method: 'DELETE' }),
  /** 「带我学这个考点」: the learner's path for the library topic (reused unless `fresh`) and a mastery session on it. */
  fromLibrary: (topicId: string, goal = ''): Promise<{ topic: TopicPayload; session_id: string; created: boolean }> =>
    call(`${BASE}/from-library`, send('POST', { topic_id: topicId, ...(goal ? { goal } : {}) })),
  /** A path from a written goal (no outline yet: it is designed with the tutor in the first conversation). */
  create: (goal: string): Promise<TopicPayload> => call<TopicPayload>(BASE, send('POST', { goal })),
  /** The library topic tree of a subject (its roots). */
  libraryTopics: (subject: Subject = 'math'): Promise<TopicNode[]> => call<TopicNode[]>(`/api/library/topics?subject=${encodeURIComponent(subject)}`),
  session: (sid: string): Promise<ChatSessionDetail> => call<ChatSessionDetail>(`/api/sessions/${encodeURIComponent(sid)}`),
  /** A new guided-learning conversation on a path (bound to it on its first turn). */
  newSession: (pathId: string, title?: string): Promise<ChatSession> => call<ChatSession>('/api/sessions', send('POST', { mode: 'mastery', path_id: pathId, ...(title ? { title } : {}) })),
};
