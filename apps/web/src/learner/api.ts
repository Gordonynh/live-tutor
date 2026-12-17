// The learner profile and memory of the tutor service (`/api/learners`, docs/V10-ARCH.md §8.1; contracts in
// docs/handoff/V10-0.md). Plain fetch calls; errors are LessonFailed like the rest of the page (`not_found` for a 404,
// `http_<status>` otherwise, `service_unavailable` when nothing answers).
//
// Who the learner is (§3.3): the page keeps the current learner's id in `lt.learner`; REST requests carry it in the
// `X-Learner` header and the lesson socket's `greet` in `learner`. A missing or unknown id is the default learner on
// the server, so a page without it works as before. `installLearnerHeader` adds the header to every same-origin
// `/api/…` request (the library's `/open`, `POST /api/lessons`, …) that does not set one itself.
import type {
  CheckOutcome,
  ConsolidateEstimate,
  ConsolidateRun,
  EntrySection,
  EntrySource,
  Evidence,
  EvidenceDelete,
  EvidenceDeleted,
  EvidenceKind,
  EvidencePage,
  EntryCreate,
  EntryPatch,
  Learner,
  LearnerExport,
  LearnerStyle,
  LearnerOverview,
  LearnerPatch,
  LessonMastery,
  MemoryEntry,
  Primer,
  QuestionOpen,
  Recommendation,
  SchemeKind,
  SelfReport,
  SelfValue,
  Subject,
  TopicStat,
  TopicState,
} from '@lt/contracts';
import { LessonFailed, studentText } from '../lessonSource';

export const LEARNER_KEY = 'lt.learner';
export const LEARNER_HEADER = 'X-Learner';
const BASE = '/api/learners';
const DOWN = '连不上后台，稍后刷新再试。';

/** The part of Storage used here (tests pass a Map-backed stub). */
export type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

export function pageStore(): Store | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // storage blocked (privacy mode, sandboxed frame)
  }
}

const ID = /^lr[0-9a-f]{12}$/;

/** The current learner's id (`lt.learner`); null when none or malformed (the server then uses the default learner). */
export function readLearnerId(store: Store | null = pageStore()): string | null {
  try {
    const v = store?.getItem(LEARNER_KEY) ?? null;
    return v && ID.test(v) ? v : null;
  } catch {
    return null;
  }
}

export function writeLearnerId(id: string | null, store: Store | null = pageStore()): void {
  try {
    if (id) store?.setItem(LEARNER_KEY, id);
    else store?.removeItem(LEARNER_KEY);
  } catch {
    /* blocked storage: this page only */
  }
}

/** `{ 'X-Learner': id }`, or nothing without a current learner. */
export function learnerHeaders(store: Store | null = pageStore()): Record<string, string> {
  const id = readLearnerId(store);
  return id ? { [LEARNER_HEADER]: id } : {};
}

/** A same-origin `/api/…` URL (relative, or absolute on this page's origin). */
export function isApiUrl(url: string, origin: string = typeof location === 'undefined' ? 'http://localhost' : location.origin): boolean {
  if (url.startsWith('/api/')) return true;
  try {
    const u = new URL(url, origin);
    return u.origin === origin && u.pathname.startsWith('/api/');
  } catch {
    return false;
  }
}

const WRAPPED = Symbol.for('lt.learnerFetch');

/** Wraps `fetch` once: same-origin `/api/…` requests get `X-Learner` unless they set it. Idempotent. */
export function installLearnerHeader(target: { fetch: typeof fetch } = globalThis): void {
  const orig = target.fetch as typeof fetch & { [WRAPPED]?: true };
  if (typeof orig !== 'function' || orig[WRAPPED]) return;
  const wrapped = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const id = readLearnerId();
    if (!id || !isApiUrl(url)) return orig(input, init);
    const headers = new Headers(init?.headers ?? (typeof Request !== 'undefined' && input instanceof Request ? input.headers : undefined));
    if (!headers.has(LEARNER_HEADER)) headers.set(LEARNER_HEADER, id);
    return orig(input, { ...init, headers });
  }) as typeof fetch & { [WRAPPED]?: true };
  wrapped[WRAPPED] = true;
  target.fetch = wrapped;
}

async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, headers: { ...learnerHeaders(), ...(init.headers as Record<string, string> | undefined) } });
  } catch {
    throw new LessonFailed('service_unavailable', DOWN);
  }
  if (!res.ok) {
    let detail = '';
    let reason = '';
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') detail = body.detail;
      else {
        const d = body.detail as { message?: string; reason?: string } | undefined;
        detail = d?.message ?? '';
        reason = d?.reason ?? '';
      }
    } catch {
      /* not JSON */
    }
    if (res.status >= 500 && !detail) throw new LessonFailed('service_unavailable', DOWN);
    throw new LessonFailed(reason || (res.status === 404 ? 'not_found' : `http_${res.status}`), detail || `${res.status} ${res.statusText}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const at = (lid: string, rest = ''): string => `${BASE}/${encodeURIComponent(lid)}${rest}`;

function qs(params: Record<string, string | number | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}

export interface EvidenceQuery {
  kind?: EvidenceKind | null;
  topic?: string | null;
  question?: number | null;
  cursor?: string | null;
  limit?: number;
}

export const learnersApi = {
  list: (): Promise<Learner[]> => call<Learner[]>(BASE),
  create: (name: string): Promise<Learner> => call<Learner>(BASE, json('POST', { name })),
  patch: (lid: string, body: LearnerPatch): Promise<Learner> => call<Learner>(at(lid), json('PATCH', body)),
  /** the learner's sessions move to the default learner, or are deleted with it */
  remove: (lid: string, sessions: 'move' | 'delete'): Promise<void> => call<void>(at(lid, `?sessions=${sessions}`), { method: 'DELETE' }),

  overview: (lid: string): Promise<LearnerOverview> => call<LearnerOverview>(at(lid, '/overview')),
  topics: (lid: string, subject?: Subject | null): Promise<TopicStat[]> => call<TopicStat[]>(at(lid, `/topics${qs({ subject })}`)),
  evidence: (lid: string, q: EvidenceQuery = {}): Promise<EvidencePage> =>
    call<EvidencePage>(at(lid, `/evidence${qs({ kind: q.kind, topic: q.topic, question: q.question, cursor: q.cursor, limit: q.limit })}`)),
  selfReport: (lid: string, body: SelfReport): Promise<Evidence> => call<Evidence>(at(lid, '/evidence'), json('POST', body)),
  removeEvidence: (lid: string, eid: string): Promise<void> => call<void>(at(lid, `/evidence/${encodeURIComponent(eid)}`), { method: 'DELETE' }),
  removeEvidenceWhere: (lid: string, body: EvidenceDelete): Promise<EvidenceDeleted> => call<EvidenceDeleted>(at(lid, '/evidence/delete'), json('POST', body)),

  entries: (lid: string): Promise<MemoryEntry[]> => call<MemoryEntry[]>(at(lid, '/entries')),
  addEntry: (lid: string, body: EntryCreate): Promise<MemoryEntry> => call<MemoryEntry>(at(lid, '/entries'), json('POST', body)),
  patchEntry: (lid: string, mid: string, body: EntryPatch): Promise<MemoryEntry> => call<MemoryEntry>(at(lid, `/entries/${encodeURIComponent(mid)}`), json('PATCH', body)),
  removeEntry: (lid: string, mid: string): Promise<void> => call<void>(at(lid, `/entries/${encodeURIComponent(mid)}`), { method: 'DELETE' }),
  /** 「现在整理」 (§6, docs/handoff/V10-C.md §2): the estimate first (allowed, or the reason it is not) … */
  estimate: (lid: string): Promise<ConsolidateEstimate> => call<ConsolidateEstimate>(at(lid, '/consolidate/estimate'), { method: 'POST' }),
  /** … then the run, returned at once as `running` (409 `{reason, message}` when it cannot run) … */
  consolidate: (lid: string): Promise<ConsolidateRun> => call<ConsolidateRun>(at(lid, '/consolidate'), { method: 'POST' }),
  /** … polled here (newest first, ≤ 50) until it is done, failed or cancelled */
  runs: (lid: string): Promise<ConsolidateRun[]> => call<ConsolidateRun[]>(at(lid, '/runs')),
  cancelRun: (lid: string, rid: string): Promise<ConsolidateRun> => call<ConsolidateRun>(at(lid, `/runs/${encodeURIComponent(rid)}/cancel`), { method: 'POST' }),

  recommend: (lid: string, limit = 3): Promise<Recommendation[]> => call<Recommendation[]>(at(lid, `/recommend?limit=${limit}`)),
  /** the pre-lesson card; null when there is nothing to say (204) */
  primer: (lid: string, q: { lesson_id?: string | null; question_id?: number | null }): Promise<Primer | null> =>
    call<Primer | undefined>(at(lid, `/primer${qs({ lesson_id: q.lesson_id, question_id: q.question_id })}`)).then((p) => (p && p.lines?.length ? p : null)),
  /** v1.0 fix (§5.3): are all the lesson's topics mastered? (the scheme rail's 「已掌握，可跳过」 on the recap stanzas) */
  lessonMastery: (lid: string, q: { lesson_id?: string | null; question_id?: number | null }): Promise<LessonMastery> =>
    call<LessonMastery>(at(lid, `/lesson-mastery${qs({ lesson_id: q.lesson_id, question_id: q.question_id })}`)),

  exportUrl: (lid: string, format: 'json' | 'md' = 'json'): string => at(lid, format === 'md' ? '/export?format=md' : '/export'),
  importInto: (lid: string, data: LearnerExport): Promise<Learner> => call<Learner>(at(lid, '/import'), json('POST', data)),
  reset: (lid: string, keepProfile: boolean): Promise<Learner> => call<Learner>(at(lid, '/reset'), json('POST', { keep_profile: keepProfile })),
};

/** Opening a library question (the home card's recommendations): its chat session, made on the first open. */
export const openQuestion = (id: number): Promise<QuestionOpen> => call<QuestionOpen>(`/api/library/questions/${id}/open`, { method: 'POST' });

/** The learner the page uses: `lt.learner` when it is in the list, else the default one (or the first). */
export function resolveLearner(list: readonly Learner[], wanted: string | null): Learner | null {
  return list.find((l) => l.id === wanted) ?? list.find((l) => l.default) ?? list[0] ?? null;
}

/** The text of an error for the page. */
export function errorText(err: unknown): string {
  if (err instanceof LessonFailed) return studentText(err.message) ? err.message : '没成功，再试一次。';
  return err instanceof Error && studentText(err.message) ? err.message : '没成功，再试一次。';
}

/** The route is not there (a tutor without the learner API): the learner parts of the page stay hidden. */
export const missing = (err: unknown): boolean => err instanceof LessonFailed && (err.reason === 'not_found' || err.reason === 'service_unavailable');

// ---------------------------------------------------------------- display texts (Chinese; the contracts' values are English)

export const STATE_TEXT: Record<TopicState, string> = { weak: '薄弱', maybe_weak: '可能薄弱', due: '该复习', ok: '学过', mastered: '掌握' };
export const KIND_TEXT: Record<EvidenceKind, string> = { study: '学题', play: '听课', ask: '提问', check: '检查题', self: '自评' };
export const SECTION_TEXT: Record<EntrySection, string> = { goals: '目标与背景', style: '讲法偏好', habits: '学习习惯', stuck: '常见卡点' };
export const SECTIONS: EntrySection[] = ['goals', 'style', 'habits', 'stuck'];
export const SOURCE_TEXT: Record<EntrySource, string> = { user: '我写的', rule: '统计', model: '整理' };
export const STANZA_KIND_TEXT: Record<SchemeKind, string> = { read: '读题', idea: '思路', solve: '求解', verify: '检验', recap: '小结' };
export const OUTCOME_TEXT: Record<CheckOutcome, string> = { right: '答对', reveal: '两次没答对，揭晓', timeout: '超时揭晓', skipped: '跳过' };
export const SELF_TEXT: Record<SelfValue, string> = { understood: '听懂了', unsure: '还不太懂', known: '我会了' };
export const STYLE_TEXT: Record<LearnerStyle, string> = { idea_first: '先讲思路', step_by_step: '一步一步来', brief: '简短直接' };
export const GRADES = ['初一', '初二', '初三', '高一', '高二', '高三', '大学', '其他'];
/** fewer graded evidence than this: 「还说不准」 (§4.2) */
export const SURE_MIN = 3;

const pad = (n: number): string => String(n).padStart(2, '0');

/** "12-14 09:05" (this year) or "2025-12-14"; seconds since the epoch. */
export function timeText(ts: number, now: number = Date.now() / 1000): string {
  const d = new Date(ts * 1000);
  const n = new Date(now * 1000);
  return d.getFullYear() === n.getFullYear() ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}` : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "今天" / "3 天后" / "2 天前"; null → "—". */
export function dueText(ts: number | null | undefined, now: number = Date.now() / 1000): string {
  if (ts == null) return '—';
  const days = Math.round((ts - now) / 86400);
  if (days === 0) return '今天';
  return days > 0 ? `${days} 天后` : `${-days} 天前`;
}

/** 「根据 n 次记录」, with 「还说不准」 below SURE_MIN. */
export function basisText(graded: number | undefined): string {
  const n = graded ?? 0;
  return n < SURE_MIN ? `根据 ${n} 次记录，还说不准` : `根据 ${n} 次记录`;
}

/** One line about an evidence row (no question text: only ids, stanza kinds, results and the learner's own words). */
export function evidenceText(e: Evidence): string {
  const where = 'stanza_kind' in e && e.stanza_kind ? `在${STANZA_KIND_TEXT[e.stanza_kind]}段` : '';
  switch (e.kind) {
    case 'study':
      return e.loose ? '开始学一道零散题目' : '开始学这道题';
    case 'play': {
      const parts = [e.finished ? '听完了' : '没听完'];
      if (e.replays) parts.push(`回放 ${e.replays} 次`);
      if (e.skipped?.length) parts.push(`跳过 ${e.skipped.length} 段`);
      if (e.read_skipped) parts.push('跳过读题');
      if (e.rate && e.rate !== 1) parts.push(`${e.rate} 倍速`);
      if (e.listen_ms) parts.push(`听了 ${Math.max(1, Math.round(e.listen_ms / 60000))} 分钟`);
      return parts.join('，');
    }
    case 'ask':
      return `${where}${e.in_poll ? '等检查题时' : ''}${e.mode === 'typed' ? '打字' : ''}提问${e.words ? `：「${e.words}」` : ''}`;
    case 'check':
      return `${where}检查题：${OUTCOME_TEXT[e.outcome]}${e.outcome === 'right' && e.tries > 1 ? `（第 ${e.tries} 次）` : ''}`;
    case 'self':
      return `自评：${SELF_TEXT[e.value]}`;
  }
}
