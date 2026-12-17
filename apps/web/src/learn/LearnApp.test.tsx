// Guided learning end to end in the page with a mocked fetch (WP13-9, docs/V13-ARCH.md §9.2): a new path from the
// library topic tree → plan mode sends the opening message and shows the outline the tutor built → switch to learning
// → the next step's button → a question card → the answer is graded → that knowledge point turns mastered in the
// outline (colour = data-status). Review mode lists only the due knowledge points. Plus: the atlas, a path opened from
// the hand-off link (`/learn?path=`), learning refused without an outline, no chat model.
import type { AgentEvent, ChatMessage, ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Sidebar } from '../chat/Sidebar';
import { LearnApp } from './LearnApp';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface Call {
  method: string;
  url: string;
  body: unknown;
}

const PID = 'topic_1';
const SID = 's000000000009';
const sse = (events: readonly AgentEvent[]): Response =>
  new Response(events.map((e) => `event: ${e.t}\nid: ${e.seq}\ndata: ${JSON.stringify(e)}\n\n`).join(''), { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
const json = (v: unknown, status = 200): Response => new Response(JSON.stringify(v), { status, headers: { 'Content-Type': 'application/json' } });

const TREE = [
  {
    id: 'math.solid',
    name: '立体几何',
    children: [
      { id: 'math.solid.angle', name: '空间角', aliases: ['二面角'], count: 12, children: [] },
      { id: 'math.solid.dist', name: '空间距离', count: 4, children: [] },
    ],
  },
];

type Phase = 'empty' | 'built' | 'mastered';
let host: HTMLDivElement;
let root: Root;
let calls: Call[];
let phase: Phase;
let answerer: boolean;
let messages: ChatMessage[];
let due: string[];
let nextId: number;

const QUIZ = { kind: 'quiz', question_id: 'q1', prompt: '正方体中 $A_1C$ 与底面所成角的正切是？', question_type: 'short', objective: '线面角', attempt: 1, difficulty: '中等', grader: 'judge', verified: true } as const;

function cards() {
  const kp1 = { id: 'kp1', name: '线面角', type: 'notion', module_id: 'm1', module_name: '线面角', status: phase === 'mastered' ? 'mastered' : phase === 'built' ? 'learning' : 'new', mastery_level: phase === 'mastered' ? 0.9 : 0.2, next_review_at: null };
  const kp2 = { id: 'kp2', name: '二面角', type: 'procedure', module_id: 'm2', module_name: '二面角', status: 'new', mastery_level: 0, next_review_at: null };
  return { kp1, kp2 };
}
function outline() {
  if (phase === 'empty') return { path_id: PID, name: '空间角', path_revision: 1, next: { action: 'complete' }, cards: [], modules: [] };
  const { kp1, kp2 } = cards();
  const next = phase === 'mastered' ? { action: 'probe', knowledge_point_id: 'kp2', knowledge_point_name: '二面角' } : { action: 'probe', knowledge_point_id: 'kp1', knowledge_point_name: '线面角' };
  return {
    path_id: PID,
    name: '空间角',
    path_revision: 2,
    next,
    cards: [kp1, kp2],
    modules: [
      { id: 'm1', name: '线面角', order: 0, mastered: kp1.status === 'mastered' ? 1 : 0, total: 1, cards: [kp1] },
      { id: 'm2', name: '二面角', order: 1, mastered: 0, total: 1, cards: [kp2] },
    ],
  };
}
function topic() {
  const o = outline();
  const mastered = o.cards.filter((c) => c.status === 'mastered').length;
  return { path_id: PID, name: '空间角', metadata: { topic_id: 'math.solid.angle' }, path_revision: o.path_revision, next: o.next, map: { name: '空间角', counts: { mastered, learning: 0, new: 0, total: o.cards.length }, due_reviews: due.length, complete: false }, reviews: [], session_count: 1, updated_at: 1 };
}
const review = (kp: string, isDue: boolean) => ({ id: `r-${kp}`, knowledge_point_id: kp, knowledge_point_name: kp === 'kp1' ? '线面角' : '二面角', due_at: isDue ? 1 : 9e12, due: isDue });
const SESSION: ChatSession = { id: SID, title: '空间角', lesson_id: null, created_at: 1, updated_at: 1, status: 'mastery', path_id: PID };

/** What the scripted tutor does with a turn (the server stores the messages, the SSE carries the events). */
function turnOf(body: { text?: string; stage?: string; quiz?: { question_id: string; answer: string } }): AgentEvent[] {
  const me = nextId++;
  const reply = nextId++;
  if (body.quiz) {
    messages.push({ id: me, role: 'user', kind: 'chat', text: body.quiz.answer, created_at: me });
    phase = 'mastered';
    const graded = { ...QUIZ, result: { question_id: 'q1', outcome: 'right', grader: 'judge', learner_answer: body.quiz.answer, correct_body: '\\frac{\\sqrt2}{2}' } } as const;
    messages.push({ id: reply, role: 'tutor', kind: 'quiz', text: '', created_at: reply, extra: { card: graded } });
    return [
      { t: 'turn', seq: 0, turn_id: `t${me}`, message_id: me, mode: 'mastery' },
      { t: 'tool', seq: 1, call_id: 'c1', name: 'mastery_grade', label: '判分' },
      { t: 'tool_done', seq: 2, call_id: 'c1', ok: true, summary: '答对了' },
      { t: 'card', seq: 3, message_id: reply, card: graded },
      { t: 'done', seq: 4, reason: 'end' },
    ];
  }
  messages.push({ id: me, role: 'user', kind: 'chat', text: body.text ?? '', created_at: me });
  if (body.stage === 'plan') {
    phase = 'built';
    messages.push({ id: reply, role: 'tutor', kind: 'reply', text: '大纲排好了：先线面角，再二面角。', created_at: reply, extra: { tools: [{ call_id: 'c1', name: 'mastery_build', label: '排大纲', ok: true, summary: '2 个模块' }] } });
    return [
      { t: 'turn', seq: 0, turn_id: `t${me}`, message_id: me, mode: 'mastery' },
      { t: 'tool', seq: 1, call_id: 'c1', name: 'mastery_build', label: '排大纲' },
      { t: 'tool_done', seq: 2, call_id: 'c1', ok: true, summary: '2 个模块' },
      { t: 'para', seq: 3, round: 1, index: 0, text: '大纲排好了：先线面角，再二面角。' },
      { t: 'done', seq: 4, reason: 'end' },
    ];
  }
  messages.push({ id: reply, role: 'tutor', kind: 'quiz', text: '', created_at: reply, extra: { card: QUIZ } });
  return [
    { t: 'turn', seq: 0, turn_id: `t${me}`, message_id: me, mode: 'mastery' },
    { t: 'para', seq: 1, round: 0, index: 0, text: '先看一道题。' },
    { t: 'card', seq: 2, message_id: reply, card: QUIZ },
    { t: 'done', seq: 3, reason: 'end' },
  ];
}

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  calls = [];
  phase = 'empty';
  answerer = true;
  messages = [];
  due = [];
  nextId = 1;
  sessionStorage.clear();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body;
      calls.push({ method, url, body });
      if (url === '/api/settings/providers') return json({ connections: [], presets: [], roles: [{ role: 'answerer', binding: answerer ? { connection: 'c', model: 'm' } : null, source: 'auto' }] });
      if (url === '/api/library/topics?subject=math') return json(TREE);
      if (url === '/api/mastery/topics' && method === 'GET') return json({ topics: [topic()] });
      if (url === '/api/mastery/topics/from-library' && method === 'POST') return json({ topic: topic(), session_id: SID, created: true });
      if (url === `/api/mastery/topics/${PID}`) return json(topic());
      if (url === `/api/mastery/topics/${PID}/outline`) return json(outline());
      if (url === `/api/mastery/topics/${PID}/reviews`) return json({ path_id: PID, due: due.map((k) => review(k, true)), upcoming: ['kp1', 'kp2'].filter((k) => !due.includes(k)).map((k) => review(k, false)) });
      if (url === `/api/mastery/topics/${PID}/sessions`) return json({ path_id: PID, sessions: [{ session_id: SID, updated_at: 1 }] });
      const mode = /\/sessions\/(s\w+)\/mode$/.exec(url);
      if (mode && method === 'PUT') {
        const m = (body as { mode: string }).mode;
        if (m === 'learn' && phase === 'empty') return json({ detail: 'no_outline' }, 409);
        return json({ session_id: mode[1], mode: { plan: 'outline', learn: 'study', review: 'review' }[m], stage: m });
      }
      if (url === `/api/sessions/${SID}`) return json({ session: SESSION, messages: [...messages] });
      if (url === `/api/sessions/${SID}/turns` && method === 'POST') return sse(turnOf(body as never));
      if (url === `/api/sessions/${SID}/turns/current`) return json({ detail: 'no turn' }, 404);
      return json({ detail: 'Not Found' }, 404);
    }),
  );
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  history.replaceState(null, '', '/');
});

const settle = async (n = 8): Promise<void> => {
  for (let i = 0; i < n; i += 1) {
    await act(async () => {
      await vi.dynamicImportSettled();
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};
const tid = <T extends HTMLElement = HTMLElement>(id: string): T | null => host.querySelector<T>(`[data-testid="${id}"]`);
const all = (id: string): HTMLElement[] => [...host.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`)];
const point = (kp: string): HTMLElement | null => host.querySelector<HTMLElement>(`[data-testid="outline-point"][data-kp="${kp}"]`);
const turnPosts = (): unknown[] => calls.filter((c) => c.method === 'POST' && c.url.endsWith('/turns')).map((c) => c.body);
const click = async (el: HTMLElement | null): Promise<void> => {
  expect(el).not.toBeNull();
  await act(async () => el!.click());
  await settle();
};
const modeButton = (stage: string): HTMLButtonElement => host.querySelector<HTMLButtonElement>(`[data-testid="mode-switch"] [data-stage="${stage}"]`)!;

async function open(path: string): Promise<void> {
  history.replaceState(null, '', path);
  act(() => root.render(<LearnApp />));
  await settle();
}

describe('guided learning (§9.2 WP13-9)', () => {
  it('new path from the topic tree → plan shows the outline → learn → question card → mastered point changes colour', async () => {
    await open('/learn');
    expect(tid('atlas')).not.toBeNull();
    await click(tid('new-path'));
    expect(location.search).toBe('?new=1');

    // pick 空间角 in the library's topic tree and start
    const node = all('topic-node').find((b) => b.textContent?.startsWith('空间角'))!;
    await click(node);
    expect(tid('topic-picked')?.textContent).toBe('要学：立体几何 › 空间角');
    await click(tid('start-path'));
    expect(calls.find((c) => c.url === '/api/mastery/topics/from-library')?.body).toEqual({ topic_id: 'math.solid.angle' });

    // the path page in plan mode: the opening message went out by itself, the tutor built the outline
    expect(tid('path-page')?.dataset.stage).toBe('plan');
    expect(location.search).toBe(`?path=${PID}&s=${SID}`);
    expect(turnPosts()).toEqual([{ text: '帮我把「空间角」排成一份学习大纲。', stage: 'plan' }]);
    expect(host.querySelector('[data-testid="agent-reply"]')?.textContent).toContain('大纲排好了');
    expect(all('outline-point').map((p) => [p.dataset.kp, p.dataset.status])).toEqual([
      ['kp1', 'learning'],
      ['kp2', 'new'],
    ]);

    // switch to learning: the server is asked, the next step offers the first point
    await click(modeButton('learn'));
    expect(calls.find((c) => c.method === 'PUT')).toMatchObject({ url: `/api/mastery/topics/${PID}/sessions/${SID}/mode`, body: { mode: 'learn' } });
    expect(tid('path-page')?.dataset.stage).toBe('learn');
    expect(tid('next-step')?.textContent).toContain('线面角');
    await click(tid('next-step-go'));
    expect(turnPosts()[1]).toEqual({ text: '开始学「线面角」。', stage: 'learn' });

    // the question card, without the answer before grading
    const card = tid('quiz-card')!;
    expect(card.dataset.question).toBe('q1');
    expect(tid('quiz-badge')?.textContent).toBe('答案已核对');
    expect(host.textContent).not.toContain('\\frac{\\sqrt2}{2}');
    const input = card.querySelector<HTMLInputElement>('input[aria-label="你的答案"]')!;
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '二分之根号二');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await click(tid('quiz-submit'));
    expect(turnPosts()[2]).toEqual({ text: '', quiz: { question_id: 'q1', answer: '二分之根号二' }, stage: 'learn' });

    // graded right; the outline read again: 线面角 is mastered (its colour), and it flashes once
    expect(tid('quiz-card')?.dataset.outcome).toBe('right');
    expect(point('kp1')?.dataset.status).toBe('mastered');
    expect(point('kp1')?.className).toContain('fresh');
    expect(point('kp2')?.dataset.status).toBe('new');
    expect(tid('next-step')?.textContent).toContain('二面角');
  });

  it('review mode shows only the due knowledge points', async () => {
    phase = 'built';
    due = ['kp2'];
    messages = [{ id: 1, role: 'user', kind: 'chat', text: '你好', created_at: 1 }];
    nextId = 10;
    await open(`/learn?path=${PID}&s=${SID}`);
    expect(tid('path-page')?.dataset.stage).toBe('learn');
    expect(all('outline-point').map((p) => p.dataset.kp)).toEqual(['kp1', 'kp2']);

    await click(modeButton('review'));
    expect(tid('path-page')?.dataset.stage).toBe('review');
    expect(all('outline-point').map((p) => p.dataset.kp)).toEqual(['kp2']);
    expect(host.querySelector('.ln-side-h')?.textContent).toContain('到期复习 · 1');
    expect(turnPosts()).toEqual([]); // a mode switched to by hand sends nothing

    // nothing due: an empty list with the reason, not the whole outline
    due = [];
    await click(modeButton('learn'));
    await click(modeButton('review'));
    expect(all('outline-point')).toEqual([]);
    expect(tid('outline-empty')?.textContent).toContain('没有到期');
  });

  it('a due review opened from the atlas sends the review opening, naming the due items', async () => {
    phase = 'built';
    due = ['kp1'];
    messages = [{ id: 1, role: 'user', kind: 'chat', text: '你好', created_at: 1 }];
    nextId = 10;
    await open('/learn');
    expect(all('path-card')).toHaveLength(1);
    await click(tid('path-due'));
    expect(tid('path-page')?.dataset.stage).toBe('review');
    expect(turnPosts()).toEqual([{ text: '我们来复习今天到期的：线面角。', stage: 'review' }]);
  });

  it('the hand-off link opens the path\u2019s conversation; learning without an outline is refused', async () => {
    answerer = false; // no opening turn: the outline stays empty
    await open(`/learn?path=${PID}`);
    expect(calls.some((c) => c.url === `/api/mastery/topics/${PID}/sessions`)).toBe(true);
    expect(location.search).toBe(`?path=${PID}&s=${SID}`);
    expect(tid('path-page')?.dataset.stage).toBe('plan');
    expect(tid('outline-empty')).not.toBeNull();
    expect(modeButton('learn').disabled).toBe(true);
    expect(modeButton('learn').title).toContain('大纲');
    // the server refuses it too (another tab may still think there is an outline): the reason shows
    await click(modeButton('review'));
    expect(tid('path-page')?.dataset.stage).toBe('review');
  });

  it('without a chat model: no new path, no box, no opening message', async () => {
    answerer = false;
    await open('/learn');
    expect(tid<HTMLButtonElement>('new-path')!.disabled).toBe(true);
    act(() => root.unmount());
    root = createRoot(host);
    await open(`/learn?path=${PID}&s=${SID}`);
    expect(host.querySelector<HTMLTextAreaElement>('[data-testid="chat-composer"] textarea')!.disabled).toBe(true);
    expect(turnPosts()).toEqual([]);
    // COPY-2: the reason and a 「去模型设置」 link, never 「设置」 alone
    const why = tid('learn-no-model')!;
    expect(why.textContent).toBe('先去模型设置接上一个模型，才能开始导学。去模型设置');
    expect(why.querySelector('a')!.getAttribute('href')).toBe('/settings');
  });
});

describe('the header (COPY-2)', () => {
  it('has the way back and the same entries as the sidebar', async () => {
    await open('/learn');
    expect(tid<HTMLAnchorElement>('back-link')!.textContent).toBe('← 返回');
    const links = [...tid('learn-nav')!.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')]);
    expect(links).toEqual([
      ['首页', '/'],
      ['题库', '/library'],
      ['导学', '/learn'],
      ['我的学习', '/me'],
      ['模型设置', '/settings'],
    ]);
    expect(host.textContent).not.toContain('会话');
  });
});

describe('the way in', () => {
  it('the chat sidebar has a 「导学」 entry to /learn', () => {
    const noop = (): void => {};
    act(() =>
      root.render(
        <Sidebar sessions={[]} activeId={null} unread={new Set()} sending={null} query="" onQuery={noop} onSelect={noop} onNew={noop} onRename={noop} onPin={noop} onDelete={noop} onCollapse={noop} />,
      ),
    );
    const a = tid<HTMLAnchorElement>('learn-entry')!;
    expect(a.getAttribute('href')).toBe('/learn');
    expect(a.textContent).toBe('导学');
  });
});
