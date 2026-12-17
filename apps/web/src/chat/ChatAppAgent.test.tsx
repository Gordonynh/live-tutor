// The chat client with the agent (WP13-8, docs/V13-ARCH.md §1.3, §9.2): with the lesson panel closed the box under the
// thread sends to the agent, with it open the panel's own box asks the lesson; without a chat model (or without turn
// routes on the server) a typed question opens the lesson as before; 「先聊聊」 from the home makes an agent session and
// sends the first turn; an offer becomes a lesson that opens in the panel. LessonPage is a stub here.
import type { AgentEvent, ChatMessage, ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createPortal } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../LessonPage', () => ({
  LessonPage: ({ id, embed }: { id: string; embed?: { firstAsk?: string | null; composer?: HTMLElement | null } }) => (
    <div data-testid="lesson-stub" data-id={id} data-ask={embed?.firstAsk ?? ''}>
      {embed?.composer ? createPortal(<input aria-label="课堂提问" data-testid="lesson-ask" />, embed.composer) : null}
    </div>
  ),
}));

import { ChatApp } from './ChatApp';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface Call {
  method: string;
  url: string;
  body: unknown;
}

const sse = (events: readonly AgentEvent[]): Response =>
  new Response(events.map((e) => `event: ${e.t}\ndata: ${JSON.stringify(e)}\n\n`).join(''), { status: 200, headers: { 'Content-Type': 'text/event-stream' } });

const LESSON_SESSION: ChatSession = { id: 's000000000001', title: '四棱锥二面角', lesson_id: 'lA000000000', created_at: 1, updated_at: 1, status: 'ready' };
const CHAT_SESSION: ChatSession = { id: 's000000000002', title: '什么是二面角', lesson_id: null, created_at: 2, updated_at: 2, status: 'chat' };

let host: HTMLDivElement;
let root: Root;
let calls: Call[];
let answerer: boolean;
let turnRoutes: boolean;
let messages: Record<string, ChatMessage[]>;
/** overrides for single routes (method + url → answer), tried before the default ones */
let extra: Array<(method: string, url: string, body: unknown) => Response | null>;

/** An SSE response the test writes to as it goes. */
function controlled(): { res: Response; push: (events: readonly AgentEvent[]) => void; close: () => void } {
  let ctl!: ReadableStreamDefaultController<Uint8Array>;
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (ctl = c) });
  return {
    res: new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
    push: (events) => ctl.enqueue(enc.encode(events.map((e) => `event: ${e.t}\nid: ${e.seq}\ndata: ${JSON.stringify(e)}\n\n`).join(''))),
    close: () => ctl.close(),
  };
}

const TURN: AgentEvent[] = [
  { t: 'turn', seq: 0, turn_id: 't1', message_id: 3, mode: 'chat' },
  { t: 'para', seq: 1, round: 0, index: 0, text: '因为底面是正方形。' },
  { t: 'done', seq: 2, reason: 'end' },
];

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  calls = [];
  answerer = true;
  turnRoutes = true;
  sessionStorage.clear();
  extra = [];
  messages = {
    [LESSON_SESSION.id]: [
      { id: 1, role: 'user', kind: 'problem', text: '求二面角 B-PC-D 的大小', created_at: 1 },
      { id: 2, role: 'tutor', kind: 'lesson', text: '', lesson_id: 'lA000000000', created_at: 1 },
    ],
    [CHAT_SESSION.id]: [
      { id: 5, role: 'user', kind: 'chat', text: '出一道题', created_at: 1 },
      { id: 6, role: 'tutor', kind: 'offer', text: '', created_at: 2, extra: { card: { kind: 'offer', source: 'library', question_id: 9, title: '某卷 · 第 9 题', prepared: true } } },
    ],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body;
      calls.push({ method, url, body });
      for (const fn of extra) {
        const r = fn(method, url, body);
        if (r) return r;
      }
      const json = (v: unknown, status = 200): Response => new Response(JSON.stringify(v), { status, headers: { 'Content-Type': 'application/json' } });
      if (url === '/api/settings/providers') return json({ connections: [], presets: [], roles: [{ role: 'answerer', binding: answerer ? { connection: 'c', model: 'm' } : null, source: 'auto' }] });
      if (url === '/api/sessions' && method === 'GET') return json({ sessions: [LESSON_SESSION, CHAT_SESSION] });
      if (url === '/api/sessions' && method === 'POST') return json({ ...CHAT_SESSION, id: 's000000000003', title: (body as { title?: string }).title ?? '' });
      const turn = /^\/api\/sessions\/(s\w+)\/turns$/.exec(url);
      if (turn && method === 'POST') {
        if (!turnRoutes) return json({ detail: 'Not Found' }, 404);
        // the server stores the student's message and, at the end, the reply
        const list = (messages[turn[1]!] ??= []);
        list.push({ id: 3, role: 'user', kind: 'chat', text: (body as { text: string }).text, created_at: 3 }, { id: 4, role: 'tutor', kind: 'reply', text: '因为底面是正方形。', created_at: 4 });
        return sse(TURN);
      }
      const lessons = /^\/api\/sessions\/(s\w+)\/lessons$/.exec(url);
      if (lessons && method === 'POST') {
        messages[lessons[1]!]!.push({ id: 7, role: 'tutor', kind: 'lesson', text: '', lesson_id: 'lB000000000', created_at: 3, extra: { card: { kind: 'lesson', lesson_id: 'lB000000000', prepared: true } } });
        return json({ id: 7, role: 'tutor', kind: 'lesson', lesson_id: 'lB000000000', created_at: 3 });
      }
      const detail = /^\/api\/sessions\/(s\w+)$/.exec(url);
      if (detail && method === 'GET') {
        const s = [LESSON_SESSION, CHAT_SESSION].find((x) => x.id === detail[1]) ?? { ...CHAT_SESSION, id: detail[1]! };
        return json({ session: s, messages: messages[detail[1]!] ?? [] });
      }
      if (url === '/api/lessons/lB000000000') return json({ id: 'lB000000000', status: 'ready', lesson: { title: '等差数列' } });
      if (url === '/api/lessons') return json([]);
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

const settle = async (n = 6): Promise<void> => {
  for (let i = 0; i < n; i += 1) {
    await act(async () => {
      await vi.dynamicImportSettled();
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};
const tid = <T extends HTMLElement = HTMLElement>(id: string): T | null => host.querySelector<T>(`[data-testid="${id}"]`);
function typeInto(el: HTMLTextAreaElement, text: string): void {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, text);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function submit(form: HTMLFormElement): Promise<void> {
  await act(async () => void form.requestSubmit());
  await settle();
}
const turnPosts = (): Call[] => calls.filter((c) => c.method === 'POST' && c.url.endsWith('/turns'));

async function open(path: string): Promise<void> {
  history.replaceState(null, '', path);
  act(() => root.render(<ChatApp />));
  await settle();
}

describe('ChatApp with the agent', () => {
  it('panel closed: the box sends to the agent and the answer shows in the thread; panel open: the lesson box', async () => {
    await open(`/?s=${LESSON_SESSION.id}`);
    const form = tid<HTMLFormElement>('chat-composer')!;
    expect(form).not.toBeNull();
    expect(tid('ask-composer')).toBeNull();
    typeInto(form.querySelector('textarea')!, '为什么 BD⊥AC？');
    await submit(form);
    expect(turnPosts().map((c) => [c.url, c.body])).toEqual([[`/api/sessions/${LESSON_SESSION.id}/turns`, { text: '为什么 BD⊥AC？' }]]);
    expect(host.querySelector('[data-testid="agent-reply"]')?.textContent).toContain('因为底面是正方形。');
    expect(host.querySelectorAll('[data-kind="chat"]')).toHaveLength(1);
    expect(tid('lesson-stub')).toBeNull(); // the lesson did not open

    act(() => tid<HTMLButtonElement>('start-lesson')!.click());
    await settle();
    expect(tid('lesson-stub')?.dataset.id).toBe('lA000000000');
    expect(tid('chat-composer')).toBeNull();
    expect(host.querySelector('.composer-slot [data-testid="lesson-ask"]')).not.toBeNull();
    expect(turnPosts()).toHaveLength(1);
  });

  it('without a chat model: a typed question opens the lesson and is asked there (as before)', async () => {
    answerer = false;
    await open(`/?s=${LESSON_SESSION.id}`);
    expect(tid('chat-composer')).toBeNull();
    const form = tid<HTMLFormElement>('ask-composer')!;
    typeInto(form.querySelector('textarea')!, '为什么 BD⊥AC？');
    await submit(form);
    expect(tid('lesson-stub')?.dataset.ask).toBe('为什么 BD⊥AC？');
    expect(turnPosts()).toHaveLength(0);
  });

  it('a server without turn routes: the question goes to the lesson instead, and the old box comes back', async () => {
    turnRoutes = false;
    await open(`/?s=${LESSON_SESSION.id}`);
    const form = tid<HTMLFormElement>('chat-composer')!;
    typeInto(form.querySelector('textarea')!, '为什么 BD⊥AC？');
    await submit(form);
    expect(turnPosts()).toHaveLength(1);
    expect(tid('lesson-stub')?.dataset.ask).toBe('为什么 BD⊥AC？');
    act(() => tid<HTMLButtonElement>('close-lesson')!.click());
    await settle();
    expect(tid('ask-composer')).not.toBeNull();
  });

  it('home 「先聊聊」: an agent session, then the first message as its first turn', async () => {
    await open('/');
    const box = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="题目"]')!;
    typeInto(box, '什么是二面角');
    expect(tid('route-buttons')?.dataset.route).toBe('chat');
    await submit(tid<HTMLFormElement>('problem-composer')!);
    const made = calls.find((c) => c.method === 'POST' && c.url === '/api/sessions');
    expect(made?.body).toEqual({ mode: 'chat' }); // the server titles it from the first message
    expect(turnPosts().map((c) => [c.url, c.body])).toEqual([['/api/sessions/s000000000003/turns', { text: '什么是二面角' }]]);
    expect(location.search).toBe('?s=s000000000003');
    expect(calls.some((c) => c.url === '/api/lessons' && c.method === 'POST')).toBe(false);
  });

  it('an agent session: the offer becomes a lesson that opens in the panel; its card opens that lesson', async () => {
    await open(`/?s=${CHAT_SESSION.id}`);
    expect(tid('offer-card')).not.toBeNull();
    await act(async () => tid<HTMLButtonElement>('offer-start')!.click());
    await settle();
    expect(calls.find((c) => c.url.endsWith('/lessons') && c.method === 'POST')?.body).toEqual({ offer: 6 });
    expect(tid('lesson-stub')?.dataset.id).toBe('lB000000000');
    const card = host.querySelector<HTMLElement>('[data-testid="lesson-card"][data-lesson="lB000000000"]')!;
    expect(card.querySelector('[data-testid="close-lesson"]')).not.toBeNull();
  });

  it('「先不了」 closes the offer here and on the server; a refused start shows the route\'s reason in words', async () => {
    extra.push((method, url) =>
      method === 'POST' && url.endsWith('/lessons') ? new Response(JSON.stringify({ detail: 'session_cap' }), { status: 429 }) : null,
    );
    extra.push((method, url) =>
      method === 'POST' && url.endsWith('/offers/6/dismiss') ? new Response(JSON.stringify({ message_id: 6, card: { kind: 'offer', state: 'dismissed' } }), { status: 200 }) : null,
    );
    await open(`/?s=${CHAT_SESSION.id}`);
    await act(async () => tid<HTMLButtonElement>('offer-start')!.click());
    await settle();
    expect(tid('offer-card')?.querySelector('[role="alert"]')?.textContent).toBe('这个会话今天已经新备了 3 节课，先把它们听完；已经备好的课不受限制。');
    expect(tid('lesson-stub')).toBeNull();
    await act(async () => tid<HTMLButtonElement>('offer-dismiss')!.click());
    await settle();
    expect(tid('offer-card')).toBeNull();
    expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/dismiss')).map((c) => c.url)).toEqual([`/api/sessions/${CHAT_SESSION.id}/offers/6/dismiss`]);
  });

  it('a message sent while the turn runs gets 202; after done the follow-up turn (/turns/current) is read too', async () => {
    const first = controlled();
    const sid = CHAT_SESSION.id;
    let posts = 0;
    let current: Response = new Response('{"detail":"no running turn"}', { status: 404 });
    extra.push((method, url) => {
      if (method === 'POST' && url === `/api/sessions/${sid}/turns`) {
        posts += 1;
        return posts === 1 ? first.res : new Response(JSON.stringify({ turn_id: 't000000000001', queued: true }), { status: 202 });
      }
      if (method === 'GET' && url === `/api/sessions/${sid}/turns/current`) return current;
      if (method === 'GET' && url === `/api/sessions/${sid}/turns/t000000000002/events?from=0`) {
        messages[sid]!.push({ id: 10, role: 'tutor', kind: 'reply', text: '接着回答你补充的那句。', created_at: 10 });
        return sse([
          { t: 'turn', seq: 0, turn_id: 't000000000002', message_id: 9, mode: 'chat' },
          { t: 'para', seq: 1, round: 0, index: 0, text: '接着回答你补充的那句。' },
          { t: 'done', seq: 2, reason: 'end' },
        ]);
      }
      return null;
    });
    await open(`/?s=${sid}`);
    const form = tid<HTMLFormElement>('chat-composer')!;
    typeInto(form.querySelector('textarea')!, '什么是二面角');
    await submit(form);
    first.push([
      { t: 'turn', seq: 0, turn_id: 't000000000001', message_id: 8, mode: 'chat' },
      { t: 'para', seq: 1, round: 0, index: 0, text: '二面角是……' },
    ]);
    await settle();
    expect(tid('chat-composer')!.dataset.running).toBe('1');
    typeInto(tid<HTMLFormElement>('chat-composer')!.querySelector('textarea')!, '再举个例子');
    await submit(tid<HTMLFormElement>('chat-composer')!);
    expect(tid('agent-notice')?.textContent).toContain('这一回合里读到');
    // the turn ends; the server has started a follow-up for the late message
    current = new Response(JSON.stringify({ turn_id: 't000000000002', seq: 1 }));
    first.push([{ t: 'done', seq: 2, reason: 'end' }]);
    first.close();
    await settle(10);
    expect(calls.some((c) => c.url === `/api/sessions/${sid}/turns/current` && c.method === 'GET')).toBe(true);
    expect(calls.some((c) => c.url.endsWith('/turns/t000000000002/events?from=0'))).toBe(true);
    expect(host.textContent).toContain('接着回答你补充的那句。');
  });

  it('a follow-up turn that is already over when /turns/current is asked: the thread is read again and shows its answer', async () => {
    const first = controlled();
    const sid = CHAT_SESSION.id;
    let posts = 0;
    extra.push((method, url) => {
      if (method === 'POST' && url === `/api/sessions/${sid}/turns`) {
        posts += 1;
        return posts === 1 ? first.res : new Response(JSON.stringify({ turn_id: 't000000000001', queued: true }), { status: 202 });
      }
      if (method === 'GET' && url === `/api/sessions/${sid}/turns/current`) {
        // after the turn (not when the page opens): the quick follow-up finished between the page's reload and this
        if (posts > 1) messages[sid]!.push({ id: 11, role: 'tutor', kind: 'reply', text: '后续回合已经答完了。', created_at: 11 });
        return new Response('{"detail":"no running turn"}', { status: 404 });
      }
      return null;
    });
    await open(`/?s=${sid}`);
    typeInto(tid<HTMLFormElement>('chat-composer')!.querySelector('textarea')!, '慢慢想');
    await submit(tid<HTMLFormElement>('chat-composer')!);
    first.push([{ t: 'turn', seq: 0, turn_id: 't000000000001', message_id: 8, mode: 'chat' }]);
    await settle();
    typeInto(tid<HTMLFormElement>('chat-composer')!.querySelector('textarea')!, '补充一句');
    await submit(tid<HTMLFormElement>('chat-composer')!);
    expect(tid('agent-notice')?.textContent).toContain('这一回合里读到');
    first.push([
      { t: 'para', seq: 1, round: 0, index: 0, text: '想好了。' },
      { t: 'done', seq: 2, reason: 'end' },
    ]);
    first.close();
    await settle(10);
    expect(host.textContent).toContain('后续回合已经答完了。');
    expect(tid('agent-notice')).toBeNull();
  });

  it('a reload in the middle of a turn finds it through /turns/current and reads it from the start', async () => {
    const sid = CHAT_SESSION.id;
    const run = controlled();
    extra.push((method, url) => {
      if (url === `/api/sessions/${sid}/turns/current`) return new Response(JSON.stringify({ turn_id: 't000000000005', seq: 3 }));
      if (url === `/api/sessions/${sid}/turns/t000000000005/events?from=0`) return run.res;
      return null;
    });
    await open(`/?s=${sid}`);
    run.push([
      { t: 'turn', seq: 0, turn_id: 't000000000005', message_id: 5, mode: 'chat' },
      { t: 'para', seq: 1, round: 0, index: 0, text: '刷新前已经写的一段。' },
      { t: 'card', seq: 2, message_id: 40, card: { kind: 'ask', call_id: 'a9', questions: [{ id: 'q', prompt: '哪一种？', options: [{ label: '甲' }, { label: '乙' }] }] } },
      { t: 'wait', seq: 3, call_id: 'a9' },
    ]);
    await settle();
    expect(host.textContent).toContain('刷新前已经写的一段。');
    expect(tid('chat-composer')!.dataset.running).toBe('1');
    // answering the ask card closes it at once (the server stores the answers, it does not resend the card)
    extra.unshift((method, url) => (method === 'POST' && url.endsWith('/turns/t000000000005/reply') ? new Response(null, { status: 204 }) : null));
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="ask-option"]')!.click());
    await act(async () => tid<HTMLButtonElement>('ask-submit')!.click());
    await settle();
    expect(calls.find((c) => c.url.endsWith('/reply'))?.body).toEqual({ call_id: 'a9', answers: [{ question_id: 'q', text: '甲' }] });
    expect(tid('ask-card')?.dataset.state).toBe('answered');
    run.push([{ t: 'done', seq: 4, reason: 'end' }]);
    run.close();
    await settle();
  });
});
