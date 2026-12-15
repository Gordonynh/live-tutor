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
  constructor(readonly reason: string, message: string) {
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
    if (!/^[\w-]+$/.test(name)) throw new LessonFailed('not_found', `没有这个样例：${id}`);
    try {
      const lesson = await getJson<Lesson>(`/fixtures/golden/${name}.lesson.json`);
      return { lesson, baseUrl: '/fixtures/golden/', hosted: false };
    } catch {
      // a missing fixture falls through to the dev server's index.html, which is not JSON
      throw new LessonFailed('not_found', `没有这个样例：${id}。可用的样例是 golden-p01 到 golden-p06、golden-p08 到 golden-p11。`);
    }
  }
  for (;;) {
    let state: LessonState;
    try {
      state = await getJson<LessonState>(`/api/lessons/${encodeURIComponent(id)}`);
    } catch (e) {
      if (e instanceof LessonFailed && e.reason === 'not_found') throw e;
      // network error, or the dev proxy answering 5xx because nothing listens on 7860
      throw new LessonFailed('service_unavailable', '连不上讲题服务（127.0.0.1:7860）。先运行 pnpm dev，或打开样例 ?lesson=golden-p01。');
    }
    if (state.status === 'ready' && state.lesson) {
      return {
        lesson: state.lesson,
        baseUrl: `/api/lessons/${encodeURIComponent(id)}/`,
        materialUrl: (_alias, material, page) => `/api/materials/${encodeURIComponent(material.id)}/${page.img}`,
        hosted: true,
      };
    }
    if (state.status === 'failed') throw new LessonFailed(state.reason ?? 'failed', state.message ?? '');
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
  { status: 'ocr', label: '识别题目' },
  { status: 'model', label: '建立图形' },
  { status: 'script', label: '写讲稿' },
  { status: 'tts', label: '配音' },
];

const NEAR_SAMPLE = /^这道题和样例 \S+ 很像/;

export function failureText(reason: string, message: string): { title: string; body: string } {
  switch (reason) {
    case 'model_not_configured':
      // a problem that only resembles a sample is told so (and what differs): it is not given the sample's lecture
      return {
        title: '这道题暂时讲不了',
        body: `${NEAR_SAMPLE.test(message) ? message.replace(/[；;]\s*(v0\.1\s*)?未配置大模型。?$/, '。') : ''}还没有接入大模型，只能讲解已经备好脚本的样例题（首页输入框下方的十节样例课）。题目已经入库，接入模型后可以直接备课。`,
      };
    case 'not_found':
      return { title: '没有找到这节课', body: message || '课程不存在，可能是服务重启后备课任务丢失了。' };
    case 'service_unavailable':
      return { title: '讲题服务没有启动', body: message };
    case 'script_error':
      return { title: '讲稿没有通过检查', body: message };
    default:
      return { title: '备课失败', body: message || reason };
  }
}
