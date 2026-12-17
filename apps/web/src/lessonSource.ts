// Where a lesson comes from: `golden-<name>` is read from the repo's fixtures through the dev
// server; anything else is a tutor-service lesson (GET /api/lessons/<id>).
import type { Lesson, LessonState, LessonStatus, MaterialCreated, LessonCreated, MaterialDetail } from '@lt/contracts';
import type { LoadOptions } from '@lt/board-runtime';

export interface LessonSource {
  lesson: Lesson;
  /** `Utt.audio` and (for fixtures) `Page.img` are relative to this */
  baseUrl: string;
  materialUrl?: LoadOptions['materialUrl'];
  /** the tutor service knows this lesson, so a live session can be opened for it */
  hosted: boolean;
}

export class LessonFailed extends Error {
  /** `detail`: what went wrong in the prep (the compiler's first message …), for the debug view only */
  constructor(readonly reason: string, message: string, readonly detail?: string) {
    super(message);
  }
}

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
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
  return (await res.json()) as T;
}

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

/**
 * Resolves `?lesson=<id>`. For a hosted lesson that is still being prepared it polls once a second
 * and reports each status through `onStatus`; it throws LessonFailed when preparation failed.
 */
export async function loadLesson(id: string, onStatus: (s: LessonStatus) => void, alive: () => boolean): Promise<LessonSource> {
  if (id.startsWith('golden-')) {
    const name = id.slice('golden-'.length);
    if (!/^[\w-]+$/.test(name)) throw new LessonFailed('sample_not_found', '', id);
    try {
      const lesson = await getJson<Lesson>(`/fixtures/golden/${name}.lesson.json`);
      return { lesson, baseUrl: '/fixtures/golden/', hosted: false };
    } catch {
      // a missing fixture falls through to the dev server's index.html, which is not JSON
      throw new LessonFailed('sample_not_found', '', id);
    }
  }
  for (;;) {
    let state: LessonState;
    try {
      state = await getJson<LessonState>(`/api/lessons/${encodeURIComponent(id)}`);
    } catch (e) {
      if (e instanceof LessonFailed && e.reason === 'not_found') throw e;
      // network error, or the dev proxy answering 5xx because nothing listens on 7860
      throw new LessonFailed('service_unavailable', '', e instanceof Error ? e.message : String(e));
    }
    if (state.status === 'ready' && state.lesson) {
      return {
        lesson: state.lesson,
        baseUrl: `/api/lessons/${encodeURIComponent(id)}/`,
        materialUrl: (_alias, material, page) => `/api/materials/${encodeURIComponent(material.id)}/${page.img}`,
        hosted: true,
      };
    }
    if (state.status === 'failed') throw new LessonFailed(state.reason ?? 'failed', state.message ?? '', state.progress?.detail ?? undefined);
    onStatus(state.status);
    await sleep(1000);
    if (!alive()) throw new LessonFailed('cancelled', '');
  }
}

export async function createLesson(input: { text?: string; file?: File; materialId?: string }): Promise<{ lessonId: string; materialId: string | null }> {
  let materialId: string | null = input.materialId ?? null;
  if (input.file) {
    const form = new FormData();
    form.append('file', input.file);
    materialId = (await getJson<MaterialCreated>('/api/materials', { method: 'POST', body: form })).material_id;
  }
  const body = materialId ? { material_id: materialId } : { text: input.text };
  const made = await getJson<LessonCreated>('/api/lessons', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return { lessonId: made.lesson_id, materialId };
}

/** First page image of an uploaded material, for showing the problem when its lesson failed. */
export async function materialImage(id: string): Promise<{ url: string; text: string } | null> {
  try {
    const d = await getJson<MaterialDetail>(`/api/materials/${encodeURIComponent(id)}`);
    const page = d.material.pages[0];
    return { url: page ? `/api/materials/${encodeURIComponent(id)}/${page.img}` : '', text: d.material.text };
  } catch {
    return null;
  }
}

export const STATUS_STEPS: { status: LessonStatus; label: string }[] = [
  { status: 'ocr', label: '读题' },
  { status: 'model', label: '画图' },
  { status: 'script', label: '写讲稿' },
  { status: 'tts', label: '配音' },
];

/** A server message that may go on screen as it is: Chinese, and no status line, address, path or command in it. */
export function studentText(message: string | null | undefined): boolean {
  const m = (message ?? '').trim();
  return /[\u4e00-\u9fff]/.test(m) && !/(https?:|\/api\/|127\.0\.0\.1|localhost|pnpm|HTTP\s*\d|^\d{3}\b|Error:|Traceback)/i.test(m);
}

const NEAR_SAMPLE = /^这道题和样例 \S+ 很像/;

/** Who fixes it: a failure the model settings can fix gets a 「去模型设置」 link. */
export const SETTINGS_REASONS = new Set(['model_not_configured', 'model_error', 'model_auth', 'model_unreachable']);

const NOT_PREPARED = '这道题没备成';

/**
 * What the student reads when a lesson cannot be opened (docs/COPY-STYLE.md, 「错误和空状态」): a title and one or two
 * sentences that say what happened and what to do next. Known reasons get a fixed sentence, whatever the server sent
 * (a lesson that failed before this wording still has the old compiler text in its state); the server's own text is
 * used only where it is meant for the student (a problem that only resembles a sample). The raw reason, message and
 * detail are for the debug view.
 */
export function failureText(reason: string, message: string): { title: string; body: string } {
  switch (reason) {
    case 'model_not_configured':
      // a problem that only resembles a sample is told so (and what differs): it is not given the sample's lecture
      return {
        title: '这道题暂时讲不了',
        body: `${NEAR_SAMPLE.test(message) ? message.replace(/[；;]\s*(v0\.1\s*)?(未配置大模型|还没接上大模型)。?$/, '。') : ''}还没接上大模型，现在只能听首页的样例课。这道题已经存进题库，接上模型后就能备课。`,
      };
    case 'not_found':
      return { title: '找不到这节课', body: '这节课没找到，可能已经被清理了。回首页重新发一次题。' };
    case 'sample_not_found':
      return { title: '没有这节样例课', body: '回首页从「样例课」里挑一节。' };
    case 'service_unavailable':
      return { title: '连不上后台', body: '连不上后台，课打不开。稍后刷新再试，或者先听一节样例课。' };
    case 'script_error':
      return { title: NOT_PREPARED, body: '讲稿写了几遍都没写对，这次先不讲。可以换个说法再发一次，或者先聊聊。' };
    case 'model_error':
      return { title: NOT_PREPARED, body: '调用模型没成功，去模型设置检查一下，再重新备课。' };
    case 'model_auth':
      return { title: NOT_PREPARED, body: '模型的密钥不对，去模型设置检查一下，再重新备课。' };
    case 'model_unreachable':
      return { title: NOT_PREPARED, body: '连不上模型，去模型设置检查一下，再重新备课。' };
    case 'model_timeout':
      return { title: NOT_PREPARED, body: '模型太久没回，这次没备成。稍后重新备课。' };
    case 'model_rate_limited':
      return { title: NOT_PREPARED, body: '模型那边太忙了，这次没备成。稍后重新备课。' };
    case 'model_truncated':
      return { title: NOT_PREPARED, body: '讲稿太长，模型没写完。稍后重新备课，或者把题目拆小一点再发。' };
    case 'ingest_unavailable':
    case 'ingest_error':
      return { title: NOT_PREPARED, body: '题目图片没读出来，这次没备成。稍后再试，或者换张清楚点的图。' };
    case 'material_not_found':
      return { title: NOT_PREPARED, body: '找不到这道题的原图，回首页重新发一次题。' };
    case 'cancelled':
      return { title: '这次备课取消了', body: '想听的话，回首页重新发一次题。' };
    default:
      return { title: NOT_PREPARED, body: '这次没备成，稍后重新备课。' };
  }
}
