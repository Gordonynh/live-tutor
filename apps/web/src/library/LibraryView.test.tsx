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
import { FakeES, batch, byTid, click, detail, estimate, flush, mockFetch, paper, press, question, queueState, setValue, type Call } from './testkit';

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
    ['POST', /\/api\/library\/prep$/, () => ({ json: { batch_id: 'pb0123456789ab', queued: 1, reused: 0, skipped: 0, cap: null } })],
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
    expect(host.querySelector('[role=alert]')!.textContent).toBe('后台版本太旧，还用不了题库。更新后重启再试。');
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

  it('v0.9c: the printed-answer mark follows the question events (a snapshot) and never shows in the lesson panel', async () => {
    api();
    await mount(`/library/${PID}`);
    const mark = (label: string): Element | null => q(label).querySelector('[data-testid=answer-check]');
    expect(mark('2')).toBeNull();
    act(() => FakeES.emit('/api/library/events', 'question', { id: 2, prep: 'ready', lesson_id: 'l0000000002', answer_check: 'differ' }));
    expect(mark('2')!.textContent).toBe('与卷面答案不一致');
    act(() => FakeES.emit('/api/library/events', 'question', { id: 2, prep: 'ready', lesson_id: 'l0000000002', answer_check: 'agree' }));
    expect(mark('2')!.textContent).toBe('✓');
    expect(mark('2')!.getAttribute('aria-label')).toBe('与卷面答案一致');
    act(() => FakeES.emit('/api/library/events', 'question', { id: 2, prep: 'ready', lesson_id: 'l0000000002', answer_check: 'differ' }));
    act(() => q('2').click());
    await flush();
    await flush();
    const panel = host.querySelector('[data-testid=library-panel]')!;
    expect(panel.querySelector('[data-testid=lesson-stub]')).not.toBeNull();
    expect(panel.querySelector('[data-testid=answer-check]')).toBeNull();
    expect(panel.textContent).not.toContain('卷面答案');
    act(() => FakeES.emit('/api/library/events', 'question', { id: 2, prep: 'running', lesson_id: 'l0000000002' }));
    expect(host.querySelector('[data-testid=answer-check]')).toBeNull(); // a redo started: not compared any more
  });

  it('opening a question without a lesson: one /open call (the queue prepares it) → the panel plays', async () => {
    const calls = api();
    const onPanel = vi.fn();
    const onSessions = vi.fn();
    await mount(`/library/${PID}?voice=local`, { onPanel, onSessions });
    act(() => q('1').click());
    await flush();
    await flush();
    const writes = calls.filter((c) => c.method === 'POST').map((c) => [c.url, c.body]);
    expect(writes).toEqual([['/api/library/questions/1/open', undefined]]); // v0.9b: no /api/lessons, no /link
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

  it('a paused queue holds the lesson back: the panel waits on the question, then follows the lesson once its job starts', async () => {
    let lessonId: string | null = null;
    mockFetch([
      ['GET', /\/api\/library\/papers\?/, () => ({ json: LIST })],
      ['GET', new RegExp(`/api/library/papers/${PID}$`), () => ({ json: detail() })],
      ['POST', /\/api\/library\/questions\/1\/open$/, () => ({ json: { session_id: 's000000000001', lesson_id: null } })],
      ['GET', /\/api\/library\/questions\/1$/, () => ({ json: { ...detail().questions[0]!, paper_title: '2025 期中数学', text: 't', lesson_id: lessonId, prep: lessonId ? 'running' : 'paused', same: [], near: [], topics: [] } })],
      ['GET', /\/api\/lessons\/(l\w+)$/, (_b, url) => ({ json: { id: url.split('/').pop(), status: 'model' } })],
    ]);
    await mount(`/library/${PID}`);
    act(() => q('1').click());
    await flush();
    await flush();
    const panel = host.querySelector('[data-testid=library-panel]')!;
    expect(panel.getAttribute('data-phase')).toBe('card');
    expect(q('1').querySelector('.sb-mark')!.textContent).toBe('排队中');
    lessonId = 'l0000000001'; // the queue resumed and started the job: the session switched to the lesson
    await flush(1600);
    await flush();
    expect(q('1').querySelector('.sb-mark')!.textContent).toBe('备课中');
    expect(host.querySelector('[data-testid=lesson-card]')!.getAttribute('data-status')).toBe('preparing');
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
    expect(card.textContent).toContain('这道题没备成');
    expect(card.textContent).toContain('讲稿写了几遍都没写对');
    expect(card.textContent).not.toContain('讲稿第 3 行'); // the server's diagnostic is for the debug view
    status = 'model';
    act(() => host.querySelector<HTMLButtonElement>('[data-testid=prep-again]')!.click());
    await flush();
    await flush();
    // 重新备课: the queue is asked to redo it (force), then the open jumps it to the front
    expect(calls.filter((c) => c.method === 'POST' && /\/library\/(prep|questions\/\d+\/open)$/.test(c.url)).map((c) => [c.url, c.body])).toEqual([
      ['/api/library/questions/3/open', undefined],
      ['/api/library/prep', { question_ids: [3], only_missing: false, force: true }],
      ['/api/library/questions/3/open', undefined],
    ]);
    expect(calls.some((c) => c.url === '/api/lessons')).toBe(false);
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

describe('search, selection, queue (v0.9b)', () => {
  const HITS = {
    items: [1, 2, 3, 4, 5].map((n) =>
      question(n, { paper_name: '2025 期中数学', excerpt: '…求二面角 A-BC-D 的大小', hl: [[2, 5]], label: String(n + 16), prep: n === 2 ? 'ready' : 'none', lesson_id: n === 2 ? 'l0000000002' : null }),
    ),
    next_cursor: null,
    total: 5,
    mode: 'fts',
    pieces: ['二面角'],
  };
  function api2(over: { queue?: () => unknown } = {}): Call[] {
    return mockFetch([
      ['GET', /\/api\/library\/papers\?/, () => ({ json: LIST })],
      ['GET', new RegExp(`/api/library/papers/${PID}$`), () => ({ json: detail() })],
      ['GET', /\/api\/library\/questions\?/, () => ({ json: HITS })],
      ['GET', /\/api\/library\/topics/, () => ({ json: [{ id: 'math.solid', name: '立体几何', children: [{ id: 'math.solid.dihedral', name: '二面角' }] }] })],
      ['GET', /\/api\/library\/queue$/, () => ({ json: over.queue ? over.queue() : queueState({ running: 0, queued: 0, today: { amount: 0, unit: 'cny' }, failed_today: 0 }) })],
      ['POST', /prep\/estimate$/, () => ({ json: estimate() })],
      ['POST', /\/library\/prep$/, () => ({ json: { batch_id: 'pb0123456789ab', queued: 3, reused: 1, skipped: 1, cap: { amount: 1.35, unit: 'cny' } } })],
      ['PATCH', /\/library\/queue$/, (b) => ({ json: queueState({ paused: (b as { paused: boolean }).paused, pause_reason: 'user' }) })],
      ['GET', /\/api\/library\/questions\/\d+$/, (_b, url) => ({ json: { ...HITS.items[Number(url.split('/').pop()) - 1], paper_title: '2025 期中数学', text: '求二面角 A-BC-D 的大小', topics: [], same: [], near: [] } })],
      ['POST', /\/api\/lessons$/, () => ({ json: { lesson_id: 'l0000000001' } })],
      ['POST', /\/api\/library\/questions\/\d+\/link$/, () => ({ json: { id: 1, prep: 'running' } })],
      ['POST', /\/api\/library\/questions\/\d+\/open$/, () => ({ json: { session_id: 's000000000001', lesson_id: 'l0000000002' } })],
      ['GET', /\/api\/lessons\/(l\w+)$/, (_b, url) => ({ json: { id: url.split('/').pop(), status: 'ready' } })],
    ]);
  }
  const rows = (): HTMLElement[] => [...host.querySelectorAll<HTMLElement>('[data-testid=question-row]')];

  it('?find= lists the matching questions instead of the papers, marked, with the search box and filters filled', async () => {
    const calls = api2();
    await mount('/library?find=二面角&subject=math&has_figure=1&mic=0');
    expect(host.querySelector('[data-testid=paper-list]')).toBeNull();
    expect(rows()).toHaveLength(5);
    expect(rows()[0]!.querySelector('mark')!.textContent).toBe('二面角');
    expect(byTid<HTMLInputElement>(host, 'search-input').value).toBe('二面角');
    expect(byTid<HTMLSelectElement>(host, 'f-subject').value).toBe('math');
    expect((byTid(host, 'f-figure') as HTMLInputElement).checked).toBe(true);
    expect(byTid(host, 'search-pieces').textContent).toBe('已搜：二面角');
    expect(calls.find((c) => c.url.startsWith('/api/library/questions?'))!.url).toBe('/api/library/questions?limit=50&find=%E4%BA%8C%E9%9D%A2%E8%A7%92&subject=math&has_figure=true');
    expect(calls.some((c) => c.url.startsWith('/api/library/topics?subject=math'))).toBe(true);
    // the paper view of the same page still works without the search
    expect(byTid(host, 'view-questions').getAttribute('aria-pressed')).toBe('true');
  });

  it('typing writes the search into the address (replacing while searching), a filter too; 按卷 clears it', async () => {
    {
      const calls = api2();
      await mount('/library?mic=0');
      expect(host.querySelector('[data-testid=paper-list]')).not.toBeNull();
      expect(calls.some((c) => c.url.startsWith('/api/library/questions'))).toBe(false);
      setValue(byTid<HTMLInputElement>(host, 'search-input'), '二面角');
      await flush(400);
      expect(location.search).toBe('?mic=0&find=%E4%BA%8C%E9%9D%A2%E8%A7%92');
      expect(rows()).toHaveLength(5);
      setValue(byTid<HTMLSelectElement>(host, 'f-qtype'), 'answer');
      await flush();
      expect(location.search).toBe('?mic=0&find=%E4%BA%8C%E9%9D%A2%E8%A7%92&qtype=answer');
      expect(calls.filter((c) => c.url.startsWith('/api/library/questions?')).at(-1)!.url).toContain('qtype=answer');
      click(byTid(host, 'view-papers'));
      await flush();
      expect(location.search).toBe('?mic=0');
      expect(host.querySelector('[data-testid=paper-list]')).not.toBeNull();
    }
  });

  it('opening a result keeps the search in the address and closing the panel brings the list back', async () => {
    api2();
    await mount('/library?find=二面角');
    act(() => rows()[1]!.click());
    await flush();
    await flush();
    expect(location.search).toBe('?q=2&find=%E4%BA%8C%E9%9D%A2%E8%A7%92');
    expect(host.querySelector('[data-testid=lesson-stub]')).not.toBeNull();
    expect(rows()).toHaveLength(5);
    act(() => [...host.querySelectorAll('button')].find((b) => b.textContent === 'stub-close')!.click());
    expect(location.search).toBe('?find=%E4%BA%8C%E9%9D%A2%E8%A7%92');
  });

  it('select → bar with the estimate → B → the dialog → confirm → a remark, the bar goes, the queue bar shows', async () => {
    {
      const calls = api2();
      await mount('/library?find=二面角');
      for (const i of [0, 2, 3]) click(byTid(rows()[i]!, 'q-check'));
      await flush(320);
      expect(byTid(host, 'sel-count').textContent).toBe('已选 3 题');
      expect(byTid(host, 'sel-prep').textContent).toContain('备课 3 道（预计 ¥0.90，其中 1 道直接复用）');
      press(rows()[0]!, 'b'); // B on a row prepares the selection, not the row
      await flush();
      expect(byTid(host, 'prep-dialog')).toBeTruthy();
      click(byTid(host, 'prep-confirm'));
      await flush();
      const prep = calls.find((c) => c.method === 'POST' && c.url === '/api/library/prep')!;
      expect(prep.body).toEqual({ question_ids: [1, 3, 4], only_missing: true, force: false, cap: { amount: 1.35, unit: 'cny' } });
      expect(host.querySelector('[data-testid=prep-dialog]')).toBeNull();
      expect(host.querySelector('[data-testid=selection-bar]')).toBeNull();
      expect(byTid(host, 'lib-notice').textContent).toBe('已加入队列：新备 3 节，复用 1 道，跳过 1 道。');
      // the queue event brings the bar
      act(() => FakeES.emit('/api/library/events', 'queue', queueState()));
      expect(byTid(host, 'queue-counts').textContent).toBe('备课中 1 · 排队 12');
      click(byTid(host, 'queue-toggle'));
      await flush();
      expect(byTid(host, 'queue-bar').dataset.paused).toBe('1');
      // the badge of a question follows the question event
      act(() => FakeES.emit('/api/library/events', 'question', { id: 1, prep: 'queued' }));
      expect(rows()[0]!.querySelector('.sb-mark')!.textContent).toBe('排队中');
    }
  });

  it('Esc clears the selection; 详情 opens the drawer (Esc closes that first); / focuses the search', async () => {
    api2();
    await mount('/library?find=二面角');
    click(byTid(rows()[0]!, 'q-check'));
    expect(host.querySelector('[data-testid=selection-bar]')).not.toBeNull();
    click(byTid(rows()[1]!, 'q-detail'));
    await flush();
    expect(byTid(host, 'question-drawer').dataset.question).toBe('2');
    press(document.body, 'Escape');
    expect(host.querySelector('[data-testid=question-drawer]')).toBeNull();
    expect(host.querySelector('[data-testid=selection-bar]')).not.toBeNull();
    press(document.body, 'Escape');
    expect(host.querySelector('[data-testid=selection-bar]')).toBeNull();
    press(document.body, '/');
    expect(document.activeElement).toBe(byTid(host, 'search-input'));
  });

  it('the paper view has the checkboxes and 「把没备的题都备上」, which asks about the whole paper', async () => {
    const calls = api2();
    await mount(`/library/${PID}`);
    expect(host.querySelectorAll('[data-testid=q-check]')).toHaveLength(3);
    click(byTid(host, 'prep-paper'));
    await flush();
    expect(calls.find((c) => c.url.endsWith('/prep/estimate'))!.body).toEqual({ paper_id: PID, only_missing: true, force: false });
    expect(host.querySelector('h2')!.textContent).toContain('2025 期中数学');
    // the search box belongs to the home
    expect(host.querySelector('[data-testid=search-input]')).toBeNull();
  });

  it('without the queue or search API the library still lists its papers', async () => {
    mockFetch([['GET', /\/api\/library\/papers\?/, () => ({ json: LIST })]]);
    await mount('/library');
    expect(host.querySelectorAll('[data-testid=paper-card]')).toHaveLength(2);
    expect(host.querySelector('[data-testid=queue-bar]')).toBeNull();
    expect(host.querySelector('[data-testid=search-input]')).not.toBeNull();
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
