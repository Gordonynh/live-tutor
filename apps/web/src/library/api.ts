// The question library of the tutor service (`/api/library`, docs/V09-ARCH.md §9.1, v0.9a part; contracts in
// docs/handoff/V09-0.md). Plain fetch calls; errors are LessonFailed like the rest of the page (`not_found` for a 404,
// `http_<status>` otherwise, `service_unavailable` when nothing answers).
//
// Opening a question (v0.9b, §9.1) is one call: `POST …/questions/{id}/open` makes the question's chat session (on the
// first open) and, when it has no lesson, queues its prep first in line; the session follows the lesson when the job
// starts. (v0.9a had the page start the lesson itself and `/link` it; `startLesson` and `link` stay for the chat's
// photo picker and for servers without the queue.)
import type {
  ImportBatch,
  ImportItem,
  ImportOptions,
  LessonCreated,
  LessonState,
  PaperDetail,
  PaperList,
  PaperPatch,
  PaperSummary,
  PrepEstimate,
  PrepQueued,
  PrepRequest,
  ProbeResult,
  QType,
  QuestionDetail,
  QuestionOpen,
  QuestionPage,
  QuestionPatch,
  QuestionPrep,
  QuestionQuery,
  QuestionState,
  QuestionSummary,
  QueueCancel,
  QueuePatch,
  QueueState,
  SimilarQuestion,
  Subject,
  TopicNode,
} from '@lt/contracts';
import { PAPER_MAX_BYTES } from '@lt/contracts';
import { LessonFailed, studentText } from '../lessonSource';
import { readFind, queryString, writeFind, type FindState } from './search';

const BASE = '/api/library';

/** The library's own error sentences (docs/COPY-STYLE.md: what happened, then what to do). */
export const OFFLINE_TEXT = '连不上后台，稍后刷新再试。';
export const TOO_OLD_TEXT = '后台版本太旧，还用不了题库。更新后重启再试。';
export const RETRY_TEXT = '没成功，再试一次。';

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new LessonFailed('service_unavailable', OFFLINE_TEXT);
  }
  if (!res.ok) {
    let detail = '';
    try {
      const body = (await res.json()) as { detail?: unknown };
      detail = typeof body.detail === 'string' ? body.detail : ((body.detail as { message?: string })?.message ?? '');
    } catch {
      /* not JSON */
    }
    // the dev proxy answers 5xx when nothing listens on 7860
    if (res.status >= 500 && !detail) throw new LessonFailed('service_unavailable', OFFLINE_TEXT);
    throw new LessonFailed(res.status === 404 ? 'not_found' : `http_${res.status}`, detail || `${res.status} ${res.statusText}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const paperAt = (pid: string): string => `${BASE}/papers/${encodeURIComponent(pid)}`;
const questionAt = (id: number): string => `${BASE}/questions/${id}`;
const importAt = (bid: string): string => `${BASE}/imports/${encodeURIComponent(bid)}`;

export const libraryApi = {
  papers: (cursor?: string | null, limit = 50): Promise<PaperList> =>
    call<PaperList>(`${BASE}/papers?limit=${limit}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`),
  paper: (pid: string): Promise<PaperDetail> => call<PaperDetail>(paperAt(pid)),
  patchPaper: (pid: string, body: PaperPatch): Promise<PaperSummary> => call<PaperSummary>(paperAt(pid), json('PATCH', body)),
  removePaper: (pid: string): Promise<void> => call<void>(paperAt(pid), { method: 'DELETE' }),
  question: (id: number): Promise<QuestionDetail> => call<QuestionDetail>(questionAt(id)),
  /** v0.9b: how one photo splits, without a paper being stored (`POST /probe`). */
  probe: (file: File): Promise<ProbeResult> => {
    const form = new FormData();
    form.append('file', file, file.name);
    return call<ProbeResult>(`${BASE}/probe`, { method: 'POST', body: form });
  },
  open: (id: number): Promise<QuestionOpen> => call<QuestionOpen>(`${questionAt(id)}/open`, { method: 'POST' }),
  /** v0.9b: search and filters (`find`, …), one page (WP9-E). */
  questions: (q: QuestionQuery): Promise<QuestionPage> => call<QuestionPage>(`${BASE}/questions?${queryString(q)}`),
  /** v0.9b: the topic tree of a subject, the roots (WP9-F). */
  topics: (subject?: Subject | null): Promise<TopicNode[]> => call<TopicNode[]>(`${BASE}/topics${subject ? `?subject=${encodeURIComponent(subject)}` : ''}`),
  patchQuestion: (id: number, body: QuestionPatch): Promise<QuestionDetail> => call<QuestionDetail>(questionAt(id), json('PATCH', body)),
  answer: (id: number): Promise<QuestionDetail> => call<QuestionDetail>(`${questionAt(id)}?answer=1`),
  /** v0.9b: same and near questions (WP9-F); the answer's shape is read leniently (see `similarOf`). */
  similar: async (id: number): Promise<{ same: SimilarQuestion[]; near: SimilarQuestion[] }> => similarOf(await call<unknown>(`${questionAt(id)}/similar`)),

  /** v0.9b: what a batch would cost (WP9-G). */
  estimate: (req: PrepRequest): Promise<PrepEstimate> => call<PrepEstimate>(`${BASE}/prep/estimate`, json('POST', req)),
  prep: (req: PrepRequest): Promise<PrepQueued> => call<PrepQueued>(`${BASE}/prep`, json('POST', req)),
  queue: (): Promise<QueueState> => call<QueueState>(`${BASE}/queue`),
  patchQueue: (body: QueuePatch): Promise<QueueState> => call<QueueState>(`${BASE}/queue`, json('PATCH', body)),
  cancelQueue: (body: QueueCancel): Promise<QueueState> => call<QueueState>(`${BASE}/queue/cancel`, json('POST', body)),

  link: (id: number, lessonId: string): Promise<QuestionState> => call<QuestionState>(`${questionAt(id)}/link`, json('POST', { lesson_id: lessonId })),

  createImport: (options: ImportOptions): Promise<ImportBatch> => call<ImportBatch>(`${BASE}/imports`, json('POST', { options })),
  uploadFile: (bid: string, file: File, group?: string | null): Promise<ImportItem> => {
    const form = new FormData();
    form.append('file', file, file.name);
    if (group) form.append('group', group);
    return call<ImportItem>(`${importAt(bid)}/files`, { method: 'POST', body: form });
  },
  uploadText: (bid: string, text: string, title?: string | null): Promise<ImportItem> =>
    call<ImportItem>(`${importAt(bid)}/text`, json('POST', { text, title: title?.trim() || null })),
  startImport: (bid: string): Promise<ImportBatch> => call<ImportBatch>(`${importAt(bid)}/start`, { method: 'POST' }),
  getImport: (bid: string): Promise<ImportBatch> => call<ImportBatch>(importAt(bid)),
  cancelImport: (bid: string): Promise<ImportBatch> => call<ImportBatch>(`${importAt(bid)}/cancel`, { method: 'POST' }),
};

/**
 * `GET …/questions/{id}/similar` (WP9-F) is not in the contracts: its answer is taken as `{same, near}` (the
 * `QuestionDetail` fields), `{items}` (split by `kind`) or a bare array of `SimilarQuestion`.
 */
export function similarOf(raw: unknown): { same: SimilarQuestion[]; near: SimilarQuestion[] } {
  const r = raw as { same?: SimilarQuestion[] | null; near?: SimilarQuestion[] | null; items?: SimilarQuestion[] } | SimilarQuestion[] | null;
  const all = Array.isArray(r) ? r : (r?.items ?? null);
  if (all) return { same: all.filter((x) => x.kind === 'same'), near: all.filter((x) => x.kind !== 'same') };
  return { same: (r as { same?: SimilarQuestion[] | null } | null)?.same ?? [], near: (r as { near?: SimilarQuestion[] | null } | null)?.near ?? [] };
}

/** `GET /api/lessons/{id}` without the polling of `loadLesson`: one look at the status. */
export async function lessonStatus(id: string): Promise<LessonState | null> {
  try {
    return await call<LessonState>(`/api/lessons/${encodeURIComponent(id)}`);
  } catch {
    return null;
  }
}

/** Starts (or joins, or finds in the lesson cache) the lesson of a question: its material, or its text for a pasted paper. */
export async function startLesson(q: Pick<QuestionSummary, 'id' | 'material_id'>): Promise<string> {
  let body: { material_id: string } | { text: string };
  if (q.material_id) body = { material_id: q.material_id };
  else body = { text: (await libraryApi.question(q.id)).text };
  return (await call<LessonCreated>('/api/lessons', json('POST', body))).lesson_id;
}

export interface Opened {
  session_id: string;
  /** null while the queue holds the lesson back (paused, or the daily cap): the question says 排队中 / 已暂停 */
  lesson_id: string | null;
  /** the lesson's status right after opening (null: no lesson yet, or it could not be read) */
  lesson: LessonState | null;
}

/**
 * Opens a question (§9.1, v0.9b): one call. `POST …/open` makes the question's chat session and, when it has no
 * lesson, puts its prep first in the queue (priority 0) and starts it; the session follows the lesson once the job
 * starts. A failed lesson is not started again by opening: 「重新备课」 (`retry`) asks the queue to redo it first
 * (`POST /prep {force}`; the open that follows moves it to the front). Returns the session, the
 * lesson (null while the queue holds it back) and its status.
 */
export async function openQuestion(q: Pick<QuestionSummary, 'id' | 'material_id' | 'lesson_id' | 'prep'>, retry = false): Promise<Opened> {
  if (retry) await libraryApi.prep({ question_ids: [q.id], only_missing: false, force: true });
  const opened = await libraryApi.open(q.id);
  const id = opened.lesson_id ?? q.lesson_id ?? null;
  return { session_id: opened.session_id, lesson_id: id, lesson: id ? await lessonStatus(id) : null };
}

export function errorText(e: unknown): string {
  if (e instanceof LessonFailed) {
    if (e.reason === 'not_found') return TOO_OLD_TEXT;
    if (e.reason === 'service_unavailable') return OFFLINE_TEXT;
    return studentText(e.message) ? e.message : RETRY_TEXT;
  }
  return RETRY_TEXT;
}

// ---------------------------------------------------------------- labels shared by the views

export const QTYPE_TEXT: Record<QType, string> = { choice: '选择', multi: '多选', blank: '填空', answer: '解答', judge: '判断', other: '其他' };

export const SUBJECT_TEXT: Record<Subject, string> = {
  math: '数学',
  physics: '物理',
  chem: '化学',
  bio: '生物',
  chinese: '语文',
  english: '英语',
  history: '历史',
  geo: '地理',
  politics: '政治',
  other: '其他',
};

/** The badge of a question (§6.1): its text and the mark class (`.sb-mark` shapes). */
export const PREP_TEXT: Record<QuestionPrep, string> = { none: '未备', queued: '排队中', paused: '已暂停', running: '备课中', ready: '可以听', failed: '失败' };

/** A lesson status as a question badge (the page's own view while it watches a lesson). */
export function prepOf(status: LessonState['status'] | undefined | null): QuestionPrep {
  if (status === 'ready') return 'ready';
  if (status === 'failed') return 'failed';
  if (!status) return 'none';
  return 'running';
}

// ---------------------------------------------------------------- import files

/** Upload caps (§3.2, Q14): a PDF up to PAPER_MAX_BYTES (100 MB); a photo as in the chat, 40 MB. */
export const PHOTO_MAX_BYTES = 40 * 1024 * 1024;
export { PAPER_MAX_BYTES };

export type FileKind = 'pdf' | 'photo';

/** What an added file is, or why it cannot be imported. */
export function classify(f: Pick<File, 'name' | 'type' | 'size'>): { kind: FileKind } | { error: string } {
  const name = f.name.toLowerCase();
  if (f.type === 'application/pdf' || name.endsWith('.pdf')) return f.size > PAPER_MAX_BYTES ? { error: '超过 100 MB' } : { kind: 'pdf' };
  if (f.type.startsWith('image/') || /\.(png|jpe?g|webp|heic|heif|bmp|gif|tiff?)$/.test(name)) return f.size > PHOTO_MAX_BYTES ? { error: '超过 40 MB' } : { kind: 'photo' };
  if (/\.(docx?|wps)$/.test(name)) return { error: 'Word 试卷请另存为 PDF 再导入' };
  return { error: '只能导入 PDF 和照片' };
}

const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
/** File names in natural order (「第2页」 before 「第10页」), the page order of a photo group (§3.2). */
export const naturalCompare = (a: string, b: string): number => collator.compare(a, b);

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

// ---------------------------------------------------------------- library URLs (§7.1)

export interface LibraryRoute {
  /** null: the library home (the paper list) */
  paper: string | null;
  /** `?q=<question id>`: the question open in the lesson panel */
  question: number | null;
  /** `?find=…&subject=…` (§7.1): the search and filters of the home; absent = none */
  find?: FindState;
}

export function readRoute(loc: Pick<Location, 'pathname' | 'search'> = location): LibraryRoute {
  const m = /^\/library\/([\w-]+)\/?$/.exec(loc.pathname);
  const q = Number(new URLSearchParams(loc.search).get('q'));
  const find = m ? null : readFind(loc.search);
  const searching = find && (find.find || Object.keys(find).length > 1);
  return { paper: m ? decodeURIComponent(m[1]!) : null, question: Number.isInteger(q) && q > 0 ? q : null, ...(searching ? { find } : {}) };
}

/** The URL of a library route; the page's other query parameters (mic=0, voice=local, …) are kept. */
export function routeUrl(r: LibraryRoute, search: string = location.search): string {
  const p = new URLSearchParams(search);
  p.delete('s');
  p.delete('lesson');
  if (r.question) p.set('q', String(r.question));
  else p.delete('q');
  writeFind(p, r.paper ? undefined : r.find);
  const q = p.toString();
  return `/library${r.paper ? `/${encodeURIComponent(r.paper)}` : ''}${q ? `?${q}` : ''}`;
}

export const isLibraryPath = (path: string): boolean => path === '/library' || path === '/library/' || path.startsWith('/library/');
