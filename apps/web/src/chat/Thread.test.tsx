// A session's thread (Thread.tsx): the problem, the lesson card in each status, the typed Q&A, and the live slot.
import type { ChatMessage, ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CARD_TEXT, Thread } from './Thread';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

const session = (over: Partial<ChatSession> = {}): ChatSession => ({ id: 's000000000001', title: '四棱锥二面角', lesson_id: 'l0123456789', pinned: false, created_at: 1, updated_at: 1, status: 'ready', ...over });
const msgs: ChatMessage[] = [
  { id: 1, role: 'user', kind: 'problem', text: '求二面角 B-PC-D 的大小', created_at: 1 },
  { id: 2, role: 'tutor', kind: 'lesson', text: '', lesson_id: 'l0123456789', created_at: 1 },
  { id: 3, role: 'user', kind: 'ask', text: '为什么 BD⊥AC？', created_at: 2 },
  { id: 4, role: 'tutor', kind: 'answer', text: '因为底面是正方形。', created_at: 3 },
];
const flush = (): Promise<void> => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

describe('Thread', () => {
  it('a ready lesson: the problem, the card with 开始听课, the Q&A, and the slot for the live lesson', () => {
    const onOpen = vi.fn();
    const live = vi.fn();
    act(() => root.render(<Thread session={session()} messages={msgs} open={false} onOpen={onOpen} onClose={() => {}} liveRef={live} />));
    expect(host.querySelector('[data-testid="problem-msg"]')?.textContent).toBe('求二面角 B-PC-D 的大小');
    const card = host.querySelector<HTMLElement>('[data-testid="lesson-card"]')!;
    expect(card.dataset.status).toBe('ready');
    expect(card.dataset.lesson).toBe('l0123456789');
    expect(card.textContent).toContain('四棱锥二面角');
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="start-lesson"]')!.click());
    expect(onOpen).toHaveBeenCalled();
    expect([...host.querySelectorAll('.qa')].map((p) => [p.className.includes('me') ? 'me' : 'tutor', p.textContent])).toEqual([
      ['me', '为什么 BD⊥AC？'],
      ['tutor', '因为底面是正方形。'],
    ]);
    expect(live).toHaveBeenCalledWith(host.querySelector('.thread-live'));
  });

  it('a spoken question is marked 语音; its answer reads like any other', () => {
    const spoken: ChatMessage[] = [
      ...msgs.slice(0, 2),
      { id: 5, role: 'user', kind: 'ask', text: '这一步为什么要移项', spoken: true, created_at: 4 },
      { id: 6, role: 'tutor', kind: 'answer', text: '把未知数放到一边。', spoken: true, created_at: 5 },
    ];
    act(() => root.render(<Thread session={session()} messages={spoken} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    const qa = [...host.querySelectorAll<HTMLElement>('.qa')];
    expect(qa.map((p) => [p.dataset.spoken, p.textContent])).toEqual([
      ['1', '语音这一步为什么要移项'],
      ['1', '把未知数放到一边。'],
    ]);
  });

  it('an open lesson offers 收起课堂', () => {
    const onClose = vi.fn();
    act(() => root.render(<Thread session={session()} messages={msgs} open onOpen={() => {}} onClose={onClose} liveRef={() => {}} />));
    expect(host.querySelector('[data-testid="start-lesson"]')).toBeNull();
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="close-lesson"]')!.click());
    expect(onClose).toHaveBeenCalled();
  });

  it('a lesson being prepared: steps and the remark that nobody has to wait', () => {
    act(() => root.render(<Thread session={session({ status: 'preparing', title: '求二面角 B-PC-D 的大小' })} messages={msgs.slice(0, 2)} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    const card = host.querySelector<HTMLElement>('[data-testid="lesson-card"]')!;
    expect(card.textContent).toContain(CARD_TEXT.preparing);
    expect(card.textContent).toContain(CARD_TEXT.away);
    expect(card.querySelector('[data-testid="prep-steps"] li.on')?.textContent).toBe('准备中');
    expect(card.querySelector('[data-testid="start-lesson"]')).toBeNull();
  });

  it('a failed lesson says why (from the lesson state) and links to the settings', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ id: 'l0123456789', status: 'failed', reason: 'model_not_configured', message: '' }), { status: 200 }));
    act(() => root.render(<Thread session={session({ status: 'failed', reason: 'model_not_configured' })} messages={msgs.slice(0, 2)} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    await flush();
    expect(fetchMock).toHaveBeenCalledWith('/api/lessons/l0123456789');
    const failure = host.querySelector('[data-testid="failure"]')!;
    expect(host.querySelector('[data-testid="lesson-card"]')?.textContent).toContain('这道题暂时讲不了');
    expect(failure.textContent).toContain('还没有接入大模型');
    expect(failure.querySelector('a[href="/settings"]')?.textContent).toBe('去接入大模型');
  });

  it('a lesson that is gone says so', () => {
    act(() => root.render(<Thread session={session({ status: 'missing' })} messages={msgs.slice(0, 2)} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    expect(host.textContent).toContain(CARD_TEXT.missing);
  });

  it('a photo problem shows the uploaded picture', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ material: { id: 'mabc', kind: 'photo', pages: [{ n: 0, w: 10, h: 10, img: 'pages/0.png' }], text: '' }, index: {}, summary: '' }), { status: 200 }),
    );
    const photo: ChatMessage[] = [{ id: 1, role: 'user', kind: 'problem', text: '', material_id: 'mabc', created_at: 1 }];
    act(() => root.render(<Thread session={session()} messages={photo} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    expect(host.textContent).toContain('图片加载中…');
    await flush();
    const img = host.querySelector<HTMLImageElement>('img[alt="上传的题目"]')!;
    expect(img.getAttribute('src')).toBe('/api/materials/mabc/pages/0.png');
  });

  // v1.1 (docs/V11-ARCH.md §7): an answer with a board has its figure card right under it; the others are unchanged
  it('v1.1: an answer that drew figures has a figure card under it; messages without a board render as before', () => {
    act(() => root.render(<Thread session={session()} messages={msgs} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    const plain = host.innerHTML;
    expect(host.querySelector('[data-testid="fig-card"]')).toBeNull();
    const Y = {
      kind: 'plane2d', w: 300, h: 220, scale: 60, window: { x0: -0.5, x1: 4.5, y0: -0.5, y1: 3.17 }, axes: false, xticks: [], yticks: [],
      pts: { B: { x: 30, y: 30, tex: 'B', side: 'sw', xtex: '0', ytex: '0' }, C: { x: 270, y: 30, tex: 'C', side: 'se', xtex: '4', ytex: '0' } },
      items: { BC: { kind: 'seg', pts: ['B', 'C'], path: [], r: null, right: false, label: null, at: null, side: null } },
    };
    const board = { v: 1, figs: { Y: { fig: Y, base: null, ops: [{ id: 'live.1', at: 0, t: 0, dur: 400, k: 'fig.show', fig: 'Y', ents: ['all'] }] } } } as unknown as NonNullable<ChatMessage['board']>;
    const drew: ChatMessage[] = [...msgs, { id: 5, role: 'tutor', kind: 'answer', text: '把 BC 摊平来看。', created_at: 4, board }];
    act(() => root.render(<Thread session={session()} messages={drew} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    const kids = [...host.querySelector('[data-testid="thread"]')!.children].map((el) => (el as HTMLElement).dataset.testid ?? (el as HTMLElement).dataset.kind ?? el.className);
    expect(kids).toEqual(['problem-msg', 'lesson-card', 'ask', 'answer', 'answer', 'fig-card', 'thread-live']);
    // the old messages are byte for byte what they were
    act(() => root.render(<Thread session={session()} messages={msgs} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} />));
    expect(host.innerHTML).toBe(plain);
  });
});
