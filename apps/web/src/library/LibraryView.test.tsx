// The library view (LibraryView.tsx) against a mocked /api/library and SSE stream: the paper list and its live import
// progress, the paper view, opening a question (createLesson + /link + /open → the lesson panel), the lesson card while
// it prepares, a failed lesson and 重新备课, `?q=` routing, keyboard, and the sidebar's 「题库」 entry. LessonPage is a stub
// here (it has its own tests; the e2e runs the real one).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LessonEmbed } from '../LessonPage';
import type { PaperList as PaperListT } from '@lt/contracts';
import { Sidebar } from '../chat/Sidebar';
import { LibraryView, pendingItems, questionTitle } from './LibraryView';
import { FakeES, batch, detail, flush, mockFetch, paper, type Call } from './testkit';

vi.mock('../LessonPage', () => ({
  LessonPage: ({ id, embed }: { id: string; embed?: LessonEmbed }) => (
    <div data-testid="lesson-stub" data-id={id} data-autoplay={embed?.autoplay ? '1' : '0'}>
      <button type="button" onClick={embed?.onClose}>
        stub-close
      </button>
    </div>
  ),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  FakeES.all = [];
  vi.stubGlobal('EventSource', FakeES);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  history.replaceState(null, '', '/');
});

const PID = 'pp000000000001';
const LIST: PaperListT = { items: [paper(PID, { title: '2025 期中数学' }), paper('pp000000000002', { status: 'importing', page_count: 6, pages_done: 1, question_count: 0, counts: {} })], next_cursor: null };

function api(over: { lesson?: (id: string) => unknown; papers?: () => PaperListT } = {}): Call[] {
  return mockFetch([
    ['GET', /\/api\/library\/papers\?/, () => ({ json: (over.papers ?? (() => LIST))() })],
    ['GET', new RegExp(`/api/library/papers/${PID}$`), () => ({ json: detail() })],
    ['POST', /\/api\/lessons$/, () => ({ json: { lesson_id: 'l0000000001' } })],
    ['POST', /\/api\/library\/questions\/\d+\/link$/, (b) => ({ json: { id: 1, prep: 'running', lesson_id: (b as { lesson_id: string }).lesson_id } })],
    ['POST', /\/api\/library\/questions\/(\d+)\/open$/, (_b, url) => ({ json: { session_id: 's000000000001', lesson_id: url.includes('/3/') ? 'l0000000003' : url.includes('/2/') ? 'l0000000002' : 'l0000000001' } })],
    ['GET', /\/api\/lessons\/(l\w+)$/, (_b, url) => ({ json: (over.lesson ?? ((id: string) => ({ id, status: 'ready' })))(url.split('/').pop()!) })],
    ['POST', /\/api\/sessions\/s\w+\/messages$/, () => ({ json: {} })],
  ]);
}

const q = (label: string): HTMLElement => host.querySelector<HTMLElement>(`[data-testid=question-row][data-label="${label}"]`)!;

async function mount(path: string, props: Parameters<typeof LibraryView>[0] = {}): Promise<void> {
  history.replaceState(null, '', path);
  act(() => root.render(<LibraryView {...props} />));
  await flush();
  await flush();
}

describe('the library home', () => {
  it('lists the papers, reports the count, follows the import events', async () => {
    const calls = api();
    const onCount = vi.fn();
    await mount('/library', { onCount });
    const cards = host.querySelectorAll('[data-testid=paper-card]');
    expect(cards).toHaveLength(2);
    expect(onCount).toHaveBeenCalledWith(2, false);
    expect(cards[1]!.textContent).toContain('导入中 1/6 页');
    expect(FakeES.all.map((e) => e.url)).toEqual(['/api/library/events']);
    act(() => FakeES.emit('/api/library/events', 'import', { batch_id: 'ib1', ord: 0, paper_id: 'pp000000000002', state: 'running', step: 'split', pages_done: 6, pages_total: 6, questions: 9 }));
    expect(host.querySelectorAll('[data-testid=paper-card]')[1]!.textContent).toContain('导入中 6/6 页 · 切题 · 已切出 9 题');
    // a burst of events reloads the list once
    const before = calls.filter((c) => c.url.startsWith('/api/library/papers?')).length;
    await flush(350);
    expect(calls.filter((c) => c.url.startsWith('/api/library/papers?')).length).toBe(before + 1);
  });

  it('a card opens its paper (/library/<id>), ← 题库 goes back', async () => {
    api();
    await mount('/library?mic=0');
    act(() => host.querySelector<HTMLElement>(`[data-paper="${PID}"]`)!.click());
    await flush();
    expect(location.pathname + location.search).toBe(`/library/${PID}?mic=0`);
    expect(host.querySelector('[data-testid=paper-title]')!.textContent).toBe('2025 期中数学');
    act(() => [...host.querySelectorAll('button')].find((b) => b.textContent === '← 题库')!.click());
    expect(location.pathname).toBe('/library');
  });

  it('without a library API it says so', async () => {
    mockFetch([]);
    await mount('/library');
    expect(host.querySelector('[role=alert]')!.textContent).toBe('这个讲题服务还没有题库功能（/api/library）。');
  });
});

describe('the paper view', () => {
  it('questions by section, each with its badge', async () => {
    api();
    await mount(`/library/${PID}`);
    expect([...host.querySelectorAll('[data-testid=section-heading]')].map((h) => h.textContent)).toEqual(['一、选择题每题 5 分', '三、解答题']);
    expect([...host.querySelectorAll('[data-testid=question-row]')].map((r) => [r.getAttribute('data-label'), r.querySelector('.sb-mark')!.textContent])).toEqual([
      ['1', '未备'],
      ['2', '可以听'],
      ['17', '失败'],
    ]);
    expect(host.querySelector('[role=listbox]')!.getAttribute('aria-label')).toBe('题目');
  });

  it('opening a question without a lesson: createLesson → link → open → the panel plays', async () => {
    const calls = api();
    const onPanel = vi.fn();
    const onSessions = vi.fn();
    await mount(`/library/${PID}?voice=local`, { onPanel, onSessions });
    act(() => q('1').click());
    await flush();
    await flush();
    const writes = calls.filter((c) => c.method === 'POST').map((c) => [c.url, c.body]);
    expect(writes).toEqual([
      ['/api/lessons', { material_id: 'm000000000001' }],
      ['/api/library/questions/1/link', { lesson_id: 'l0000000001' }],
      ['/api/library/questions/1/open', undefined],
    ]);
    expect(location.search).toBe('?voice=local&q=1');
    const stub = host.querySelector('[data-testid=lesson-stub]')!;
    expect(stub.getAttribute('data-id')).toBe('l0000000001');
    expect(stub.getAttribute('data-autoplay')).toBe('1');
    expect(host.querySelector('.lib')!.classList.contains('with-panel')).toBe(true);
    expect(q('1').getAttribute('aria-selected')).toBe('true');
    expect(q('1').querySelector('.sb-mark')!.textContent).toBe('可以听');
    expect(onPanel).toHaveBeenCalledWith(true);
    expect(onSessions).toHaveBeenCalled();
    // ✕ in the lesson closes the panel and the ?q=
    act(() => [...host.querySelectorAll('button')].find((b) => b.textContent === 'stub-close')!.click());
    expect(host.querySelector('[data-testid=library-panel]')).toBeNull();
    expect(location.search).toBe('?voice=local');
    expect(onPanel).toHaveBeenLastCalledWith(false);
  });

  it('a ready question is not prepared again; Esc and 「← 题目」 close the panel', async () => {
    const calls = api();
    await mount(`/library/${PID}`);
    act(() => q('2').click());
    await flush();
    await flush();
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.url)).toEqual(['/api/library/questions/2/open']);
    expect(host.querySelector('[data-testid=lesson-stub]')).not.toBeNull();
    act(() => q('1').focus());
    act(() => document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
    expect(host.querySelector('[data-testid=library-panel]')).toBeNull();
    act(() => q('2').click());
    await flush();
    await flush();
    act(() => host.querySelector<HTMLButtonElement>('[data-testid=panel-back]')!.click());
    expect(host.querySelector('[data-testid=library-panel]')).toBeNull();
  });

  it('a lesson still being prepared shows the lesson card, and plays once it turns ready soon after the click', async () => {
    let status = 'model';
    api({ lesson: (id) => ({ id, status }) });
    await mount(`/library/${PID}`);
    act(() => q('1').click());
    await flush();
    await flush();
    const panel = host.querySelector('[data-testid=library-panel]')!;
    expect(panel.getAttribute('data-phase')).toBe('card');
    expect(panel.querySelector('[data-testid=lesson-card]')!.getAttribute('data-status')).toBe('preparing');
    expect(panel.querySelector('.lib-panel-title')!.textContent).toBe('2025 期中数学 · 第 1 题');
    expect(q('1').querySelector('.sb-mark')!.textContent).toBe('备课中');
    status = 'ready';
    act(() => FakeES.emit('/api/library/events', 'question', { id: 1, prep: 'ready', lesson_id: 'l0000000001' }));
    await flush();
    await flush();
    expect(host.querySelector('[data-testid=lesson-stub]')!.getAttribute('data-autoplay')).toBe('1');
  });

  it('a failed lesson: the reason and 重新备课 (opening alone does not start it again)', async () => {
    let status = 'failed';
    const calls = api({ lesson: (id) => ({ id, status, reason: status === 'failed' ? 'script_error' : null, message: '讲稿第 3 行' }) });
    await mount(`/library/${PID}`);
    act(() => q('17').click());
    await flush();
    await flush();
    await flush();
    expect(calls.some((c) => c.method === 'POST' && c.url === '/api/lessons')).toBe(false);
    const card = host.querySelector('[data-testid=lesson-card]')!;
    expect(card.getAttribute('data-status')).toBe('failed');
    expect(card.textContent).toContain('讲稿没有通过检查');
    status = 'model';
    act(() => host.querySelector<HTMLButtonElement>('[data-testid=prep-again]')!.click());
    await flush();
    await flush();
    expect(calls.filter((c) => c.method === 'POST' && c.url === '/api/lessons').map((c) => c.body)).toEqual([{ material_id: 'm000000000003' }]);
    expect(host.querySelector('[data-testid=lesson-card]')!.getAttribute('data-status')).toBe('preparing');
  });

  it('?q= in the address opens that question without playing by itself', async () => {
    api();
    await mount(`/library/${PID}?q=2`);
    await flush();
    expect(host.querySelector('[data-testid=lesson-stub]')!.getAttribute('data-autoplay')).toBe('0');
  });

  it('keyboard: ↓ / K move between questions across sections, Enter opens, Space does nothing', async () => {
    api();
    await mount(`/library/${PID}`);
    const key = (k: string): void => void act(() => document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true })));
    act(() => q('1').focus());
    key('ArrowDown');
    key('j');
    expect(document.activeElement).toBe(q('17'));
    key('k');
    expect(document.activeElement).toBe(q('2'));
    key(' ');
    expect(host.querySelector('[data-testid=library-panel]')).toBeNull();
    key('Enter');
    await flush();
    await flush();
    expect(host.querySelector('[data-testid=library-panel]')!.getAttribute('data-question')).toBe('2');
  });
});

describe('helpers', () => {
  it('pendingItems: a photo group once, papers left to their cards, duplicates and failures kept', () => {
    const it = (ord: number, o: object) => ({ batch_id: 'ib1', ord, kind: 'photo' as const, name: `p${ord}.png`, bytes: 1, file_sha: `${ord}`, state: 'queued' as const, ...o });
    const out = pendingItems([
      batch({
        id: 'ib1',
        items: [it(0, { group: 'g' }), it(1, { group: 'g' }), it(2, { group: 'g' }), it(3, { kind: 'pdf', paper_id: 'pp1', state: 'running' }), it(4, { state: 'duplicate', paper_id: null, duplicate_of: 'pp9' }), it(5, { state: 'failed', reason: 'x' })],
      }),
    ]);
    expect(out.map((x) => [x.ord, x.name, x.state])).toEqual([
      [0, 'p0.png 等 3 张照片', 'queued'],
      [4, 'p4.png', 'duplicate'],
      [5, 'p5.png', 'failed'],
    ]);
  });
  it('questionTitle', () => {
    expect(questionTitle('2025 期中数学', '17')).toBe('2025 期中数学 · 第 17 题');
    expect(questionTitle(null, '3')).toBe('第 3 题');
  });
});

describe('the sidebar entry', () => {
  it('「题库」 under 新建 with the paper count, highlighted in the library', () => {
    const onOpen = vi.fn();
    const props = { sessions: [], activeId: null, unread: new Set<string>(), sending: null, query: '', onQuery: vi.fn(), onSelect: vi.fn(), onNew: vi.fn(), onRename: vi.fn(), onPin: vi.fn(), onDelete: vi.fn(), onCollapse: vi.fn() };
    act(() => root.render(<Sidebar {...props} library={{ active: true, count: 12, onOpen }} />));
    const entry = host.querySelector<HTMLAnchorElement>('[data-testid=library-entry]')!;
    expect(entry.previousElementSibling!.getAttribute('data-testid')).toBe('new-session');
    expect(entry.textContent).toBe('题库12');
    expect(entry.getAttribute('aria-current')).toBe('page');
    expect(entry.getAttribute('href')).toBe('/library');
    act(() => entry.click());
    expect(onOpen).toHaveBeenCalled();
    act(() => root.render(<Sidebar {...props} library={{ active: false, count: 100, more: true, onOpen }} />));
    expect(host.querySelector('[data-testid=library-entry]')!.textContent).toBe('题库100+');
    expect(host.querySelector('[data-testid=library-entry]')!.hasAttribute('aria-current')).toBe(false);
    act(() => root.render(<Sidebar {...props} />));
    expect(host.querySelector('[data-testid=library-entry]')).toBeNull();
  });
});
