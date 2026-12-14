// Test helpers of the library views (not shipped: only *.test.tsx import it): a routed fetch mock, a fake EventSource
// and sample contract objects.
import type { ImportBatch, PaperDetail, PaperSummary, PrepEstimate, QuestionSummary, QueueState } from '@lt/contracts';
import { act } from 'react';
import { vi } from 'vitest';

export interface Call {
  method: string;
  url: string;
  body: unknown;
}
type Answer = { status?: number; json?: unknown } | undefined;
type Route = [method: string, url: RegExp, answer: (body: unknown, url: string) => Answer];

/** Replaces `fetch`: the first matching route answers (200 JSON by default), anything else is a 404. */
export function mockFetch(routes: Route[]): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      let body: unknown = init?.body;
      if (typeof body === 'string') body = JSON.parse(body);
      calls.push({ method, url, body });
      for (const [m, re, fn] of routes) {
        if (m !== method || !re.test(url)) continue;
        const a = fn(body, url) ?? {};
        const status = a.status ?? 200;
        return new Response(status === 204 ? null : JSON.stringify(a.json ?? {}), { status, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
    }),
  );
  return calls;
}

/** A fake EventSource: `FakeES.emit(name, data)` delivers to every open stream with that URL prefix. */
export class FakeES {
  static all: FakeES[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: ((e: MessageEvent<string>) => void) | null = null;
  private named = new Map<string, ((e: MessageEvent<string>) => void)[]>();
  constructor(readonly url: string) {
    FakeES.all.push(this);
  }
  addEventListener(name: string, fn: (e: MessageEvent<string>) => void): void {
    this.named.set(name, [...(this.named.get(name) ?? []), fn]);
  }
  close(): void {
    this.readyState = 2;
  }
  static emit(prefix: string, name: string, data: unknown): void {
    for (const es of FakeES.all.filter((e) => e.url.startsWith(prefix) && e.readyState !== 2))
      for (const fn of es.named.get(name) ?? []) fn(new MessageEvent(name, { data: JSON.stringify(data) }));
  }
  static open(prefix: string): void {
    for (const es of FakeES.all.filter((e) => e.url.startsWith(prefix) && e.readyState !== 2)) {
      es.readyState = 1;
      es.onopen?.();
    }
  }
}

export const flush = (ms = 0): Promise<void> => act(async () => void (await new Promise((r) => setTimeout(r, ms))));

export const paper = (id: string, over: Partial<PaperSummary> = {}): PaperSummary => ({
  id,
  title: `试卷 ${id}`,
  source: 'upload',
  meta: { subject: 'math', year: 2025 },
  status: 'ready',
  page_count: 4,
  pages_done: 4,
  question_count: 3,
  counts: { none: 2, ready: 1 },
  created_at: 1,
  updated_at: 1,
  ...over,
});

export const question = (id: number, over: Partial<QuestionSummary> = {}): QuestionSummary => ({
  id,
  paper_id: 'pp000000000001',
  ord: id - 1,
  label: String(id),
  section_ord: 0,
  qtype: 'choice',
  excerpt: `第 ${id} 题的题目文字`,
  material_id: `m00000000000${id}`,
  thumb: `/api/materials/m00000000000${id}/pages/0.png`,
  prep: 'none',
  ...over,
});

export const detail = (over: Partial<PaperDetail> = {}): PaperDetail => ({
  paper: paper('pp000000000001', { title: '2025 期中数学' }),
  sections: [
    { ord: 0, label: '一、选择题', qtype: 'choice', score_each: 5 },
    { ord: 1, label: '三、解答题', qtype: 'answer' },
  ],
  pages: [
    { n: 0, w: 1240, h: 1754, status: 'done' },
    { n: 1, w: 1240, h: 1754, status: 'done' },
  ],
  questions: [
    question(1, { options: [{ label: 'A', text: '(1,2)' }, { label: 'B', text: '(0,2)' }], has_figure: true }),
    question(2, { prep: 'ready', lesson_id: 'l0000000002' }),
    question(3, { section_ord: 1, label: '17', qtype: 'answer', score: 12, prep: 'failed', prep_reason: 'model_not_configured', lesson_id: 'l0000000003' }),
  ],
  ...over,
});

export const batch = (over: Partial<ImportBatch> = {}): ImportBatch => ({
  id: 'ib000000000001',
  status: 'running',
  options: { redact_names: true, photos: 'one' },
  items: [],
  created_at: 1,
  updated_at: 1,
  ...over,
});

// ---------------------------------------------------------------- v0.9b

/** Types into an input / select / textarea the way React hears it. */
export function setValue(el: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement, value: string): void {
  const proto = Object.getPrototypeOf(el) as object;
  act(() => {
    Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, value);
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }));
  });
}
export const click = (el: Element): void => act(() => void (el as HTMLElement).click());
export const press = (el: Element, key: string, init: KeyboardEventInit = {}): void =>
  act(() => void el.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })));
export const byTid = <T extends HTMLElement = HTMLElement>(host: ParentNode, id: string): T => {
  const el = host.querySelector<T>(`[data-testid="${id}"]`);
  if (!el) throw new Error(`no [data-testid=${id}]`);
  return el;
};

export const estimate = (over: Partial<PrepEstimate> = {}): PrepEstimate => ({
  selected: 5,
  skipped: 1,
  reused: 1,
  to_prep: 3,
  per_lesson: { amount: 0.3, unit: 'cny' },
  history: 0,
  total: { amount: 0.9, unit: 'cny' },
  cap: { amount: 1.35, unit: 'cny' },
  today: { amount: 2.1, unit: 'cny' },
  daily_cap: { amount: 30, unit: 'cny' },
  over_daily: false,
  priced: true,
  ...over,
});

export const queueState = (over: Partial<QueueState> = {}): QueueState => ({
  paused: false,
  concurrency: 2,
  running: 1,
  queued: 12,
  done_today: 20,
  failed_today: 1,
  today: { amount: 6.2, unit: 'cny' },
  daily_cap: { amount: 30, unit: 'cny' },
  priced: true,
  jobs: [{ id: 41, question_id: 7, lesson_id: 'l41', state: 'running', priority: 2, batch_id: 'pb0123456789ab', attempts: 0, label: '2025 新课标Ⅰ卷 · 第 17 题' }],
  batches: [{ id: 'pb0123456789ab', total: 13, done: 1, failed: 0, cancelled: 0, cap: { amount: 4.5, unit: 'cny' }, spent: { amount: 0.4, unit: 'cny' }, created_at: 1765700000 }],
  ...over,
});
