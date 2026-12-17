// Practice in the library (WP14-4, docs/V14-ARCH.md §1.3, §7.2, §9.2): the 「出一组题」 dialog sends the right request
// for each source (topic, topic-tree point, mimic of questions / a paper) and cannot start without a chat model; the
// library's entries (「出一组题」, 「仿这份卷出题」, the drawer's 「出几道类似的题」 / 「做这道题」), the 「生成」 filter
// (URL and query), the 「生成」 / 「答案已核对」 tags, a generated question's answer only once done (「做过以后显示」),
// the 「生成」 badge of a gen paper.
import type { PaperList as PaperListT, PracticeRequest, QuestionDetail, TopicNode } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LessonEmbed } from '../LessonPage';
import type { PracticeStarted } from '../agent/api';
import { Filters } from './Filters';
import { LibraryView } from './LibraryView';
import { PaperCard } from './PaperList';
import { PracticeDialog, topicName } from './PracticeDialog';
import { QuestionRow } from './QuestionRow';
import { readFind, toQuery, writeFind, type FindState } from './search';
import { FakeES, byTid, click, detail, flush, mockFetch, paper, question, setValue, type Call } from './testkit';

vi.mock('../LessonPage', () => ({ LessonPage: () => <div data-testid="lesson-stub" /> }));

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
  vi.restoreAllMocks();
  history.replaceState(null, '', '/');
});

const TREE: TopicNode[] = [{ id: 'math.seq', name: '数列', count: 4, children: [{ id: 'math.seq.arith', name: '等差数列', count: 3 }] }] as TopicNode[];
const STARTED: PracticeStarted = { session: { id: 'sp1', title: '', status: 'practice', created_at: 1, updated_at: 1 }, turnId: 'tp1' };

function dialog(props: Partial<Parameters<typeof PracticeDialog>[0]> = {}): { start: ReturnType<typeof vi.fn>; onStarted: ReturnType<typeof vi.fn> } {
  const start = vi.fn(async (_req: PracticeRequest, _title: string) => STARTED);
  const onStarted = vi.fn();
  act(() => root.render(<PracticeDialog topics={TREE} ready onClose={() => {}} onStarted={onStarted} start={start} {...props} />));
  return { start, onStarted };
}
const submit = async (): Promise<void> => act(async () => byTid<HTMLButtonElement>(host, 'pd-start').click());

describe('the practice dialog', () => {
  it('topic: the student\'s words, count, types, difficulty → a custom request and a session title', async () => {
    const { start, onStarted } = dialog();
    expect(byTid<HTMLButtonElement>(host, 'pd-source-mimic').disabled).toBe(true); // nothing to mimic from the toolbar
    setValue(byTid(host, 'pd-topic'), '等差数列');
    setValue(byTid(host, 'pd-count'), '3');
    click(byTid(host, 'pd-type-fill_in_blank'));
    click(byTid(host, 'pd-type-choice'));
    setValue(byTid(host, 'pd-difficulty'), 'medium');
    await submit();
    expect(start).toHaveBeenCalledWith({ mode: 'custom', topic: '等差数列', count: 3, question_types: ['choice', 'fill_in_blank'], difficulty: 'medium' }, '等差数列 · 练习');
    expect(onStarted).toHaveBeenCalledWith(STARTED);
  });

  it('topic left empty: says what is missing, sends nothing', async () => {
    const { start } = dialog();
    await submit();
    expect(start).not.toHaveBeenCalled();
    expect(byTid(host, 'pd-error').textContent).toContain('主题');
  });

  it('point: a topic of the tree → its name as the topic and its id', async () => {
    const { start } = dialog();
    click(byTid(host, 'pd-source-point'));
    setValue(byTid(host, 'pd-point'), 'math.seq.arith');
    await submit();
    expect(start).toHaveBeenCalledWith({ mode: 'custom', topic: '等差数列', topic_ids: ['math.seq.arith'], count: 5 }, '等差数列 · 练习');
    expect(topicName(TREE, 'math.seq')).toBe('数列');
    expect(topicName(TREE, 'nope')).toBe('');
  });

  it('mimic: questions (one each) or a paper (its first 10 without figures); no count to choose', async () => {
    let d = dialog({ initial: { source: 'mimic', questionIds: [42] }, mimicLabel: '某卷 · 第 9 题' });
    expect(byTid(host, 'pd-mimic').textContent).toContain('某卷 · 第 9 题');
    expect(host.querySelector('[data-testid="pd-count"]')).toBeNull();
    await submit();
    expect(d.start).toHaveBeenCalledWith({ mode: 'mimic', question_ids: [42], count: 1 }, '仿题 · 练习');
    act(() => root.unmount());
    root = createRoot(host);
    d = dialog({ initial: { source: 'mimic', paperId: 'pp000000000001' } });
    await submit();
    expect(d.start).toHaveBeenCalledWith({ mode: 'mimic', paper_id: 'pp000000000001', count: 10 }, '仿题 · 练习');
  });

  it('without a chat model: says so and cannot start; a refused start shows the server\'s reason', async () => {
    let d = dialog({ ready: false });
    expect(byTid(host, 'pd-not-ready').textContent).toContain('先去模型设置接上一个模型');
    expect(byTid<HTMLButtonElement>(host, 'pd-start').disabled).toBe(true);
    act(() => root.unmount());
    root = createRoot(host);
    d = dialog({ start: vi.fn(async () => Promise.reject(new Error('今天的辅导额度用完了'))) });
    setValue(byTid(host, 'pd-topic'), '复数');
    await submit();
    expect(byTid(host, 'pd-error').textContent).toBe('今天的辅导额度用完了');
    expect(d.onStarted).not.toHaveBeenCalled();
  });
});

describe('the 「生成」 filter and tags', () => {
  it('来源 writes `gen=1` / `gen=0` into the URL and `generated` into the query; counts as a filter', () => {
    let state: FindState = { find: '' };
    act(() => root.render(<Filters state={state} onChange={(s) => (state = s)} topics={null} exams={[]} questionView={false} onView={() => {}} />));
    setValue(byTid(host, 'f-source'), 'gen');
    expect(state.generated).toBe(true);
    expect(toQuery(state)).toMatchObject({ generated: true });
    const p = new URLSearchParams();
    writeFind(p, state);
    expect(p.toString()).toBe('gen=1');
    expect(readFind('?gen=1').generated).toBe(true);
    expect(readFind('?gen=0').generated).toBe(false);
    expect(readFind('?gen=x').generated).toBeUndefined();
    expect(toQuery({ find: '', generated: false })).toMatchObject({ generated: false });
    expect(toQuery({ find: '' }).generated).toBeUndefined();
  });

  it('a generated question row says 生成 and 答案已核对 (only when checked); others say neither', () => {
    const row = (q: ReturnType<typeof question>): void =>
      act(() => root.render(<QuestionRow q={q} active open={false} onOpen={() => {}} onFocusRow={() => {}} />));
    row(question(1, { generated: true, key_status: 'ok' }));
    expect(byTid(host, 'q-generated').textContent).toBe('练习题');
    expect(byTid(host, 'q-key-ok').textContent).toBe('答案已核对');
    row(question(1, { generated: true, key_status: 'open' }));
    expect(host.querySelector('[data-testid="q-key-ok"]')).toBeNull();
    row(question(1));
    expect(host.querySelector('[data-testid="q-generated"]')).toBeNull();
  });

  it('a gen paper says 生成', () => {
    act(() => root.render(<PaperCard paper={paper('pg1', { source: 'gen', title: '练习 · 等差数列 · 12-17' })} active onOpen={() => {}} onFocusCard={() => {}} onKeyDown={() => {}} />));
    expect(byTid(host, 'paper-generated').textContent).toBe('练习题');
    expect(byTid(host, 'paper-card').dataset.source).toBe('gen');
  });
});

// ---------------------------------------------------------------- the library's entries

const PID = 'pp000000000001';
const GEN_ID = 301;
const LIST: PaperListT = { items: [paper(PID, { title: '2025 期中数学' })], next_cursor: null };
const genDetail = (over: Partial<QuestionDetail> = {}): QuestionDetail => ({
  ...question(GEN_ID, { paper_id: 'pg1', generated: true, key_status: 'ok', material_id: null, thumb: null, excerpt: '等差数列中 $a_1=1$，$a_3=2$，则公差 $d=$ ____。' }),
  paper_title: '练习 · 等差数列 · 12-17',
  text: '等差数列中 $a_1=1$，$a_3=2$，则公差 $d=$ ____。',
  answer: null,
  ...over,
});

function api(opts: { ready?: boolean; done?: boolean } = {}): Call[] {
  return mockFetch([
    ['GET', /\/api\/settings\/providers$/, () => ({ json: { roles: opts.ready === false ? [] : [{ role: 'answerer', binding: { provider: 'p', model: 'm' } }] } })],
    ['GET', /\/api\/library\/papers\?/, () => ({ json: LIST })],
    ['GET', new RegExp(`/api/library/papers/${PID}$`), () => ({ json: detail() })],
    ['GET', new RegExp(`/api/library/questions/${GEN_ID}\\?answer=1$`), () => ({ json: genDetail(opts.done ? { answer: { text: '\\frac12', source: 'gen', explanation: '两式相减得公差的二倍等于一。' } } : {}) })],
    ['GET', new RegExp(`/api/library/questions/${GEN_ID}$`), () => ({ json: genDetail() })],
    ['GET', /\/api\/library\/questions\/1$/, () => ({ json: { ...question(1, { has_figure: false }), paper_title: '2025 期中数学', text: '第 1 题的题目文字' } })],
    ['GET', /\/api\/library\/questions\/\d+\/similar$/, () => ({ json: { same: [], near: [] } })],
    ['POST', /\/api\/sessions$/, () => ({ json: { id: 'sp1', title: '', status: 'practice', created_at: 1, updated_at: 1 } })],
    ['POST', /\/api\/sessions\/sp1\/turns$/, () => ({ json: {} })],
  ]);
}

async function mount(path: string, props: Parameters<typeof LibraryView>[0] = {}): Promise<void> {
  history.replaceState(null, '', path);
  act(() => root.render(<LibraryView {...props} />));
  await flush();
  await flush();
}

describe('practice from the library', () => {
  it('「出一组题」 → the dialog → a practice session and its first turn, then the session opens', async () => {
    const calls = api();
    const opened = vi.fn();
    const onSessions = vi.fn();
    await mount('/library', { onPracticeSession: opened, onSessions });
    expect(byTid<HTMLButtonElement>(host, 'practice-open').disabled).toBe(false);
    click(byTid(host, 'practice-open'));
    setValue(byTid(host, 'pd-topic'), '等差数列');
    await act(async () => byTid<HTMLButtonElement>(host, 'pd-start').click());
    await flush();
    const posts = calls.filter((c) => c.method === 'POST');
    expect(posts.map((c) => [c.url, c.body])).toEqual([
      ['/api/sessions', { mode: 'practice', title: '等差数列 · 练习' }],
      ['/api/sessions/sp1/turns', { practice: { mode: 'custom', topic: '等差数列', count: 5 } }],
    ]);
    expect(opened).toHaveBeenCalledWith('sp1');
    expect(onSessions).toHaveBeenCalled();
    expect(host.querySelector('[data-testid="practice-dialog"]')).toBeNull();
  });

  it('a paper: 「仿这份卷出题」 opens the dialog on that paper', async () => {
    const calls = api();
    await mount(`/library/${PID}`, { onPracticeSession: () => {} });
    click(byTid(host, 'practice-paper'));
    expect(byTid(host, 'pd-mimic').textContent).toContain('2025 期中数学');
    await act(async () => byTid<HTMLButtonElement>(host, 'pd-start').click());
    await flush();
    expect(calls.find((c) => c.url === '/api/sessions/sp1/turns')?.body).toEqual({ practice: { mode: 'mimic', paper_id: PID, count: 10 } });
  });

  it('without a chat model the two set buttons are greyed out with the reason', async () => {
    api({ ready: false });
    await mount('/library');
    const b = byTid<HTMLButtonElement>(host, 'practice-open');
    expect(b.disabled).toBe(true);
    expect(b.title).toBe('先去模型设置接上一个模型，才能出题。');
  });

  it('the drawer of a generated question not done yet: 「做过以后显示」 (no answer in the page) and 「做这道题」 opens it without a model', async () => {
    const calls = api({ ready: false });
    const { QuestionDrawer } = await import('./QuestionDrawer');
    const onPractice = vi.fn();
    act(() => root.render(<QuestionDrawer id={GEN_ID} onClose={() => {}} onOpenQuestion={() => {}} onChanged={() => {}} topics={[]} onPractice={onPractice} practiceReady={false} />));
    await flush();
    await flush();
    expect(byTid(host, 'gen-answer-later').textContent).toBe('做过以后显示');
    expect(host.innerHTML).not.toContain('frac12');
    expect(host.innerHTML).not.toContain('两式相减');
    expect(byTid<HTMLButtonElement>(host, 'drawer-similar-practice').disabled).toBe(true); // needs a model
    expect(byTid<HTMLButtonElement>(host, 'gen-do').disabled).toBe(false); // does not
    click(byTid(host, 'gen-do'));
    expect(onPractice).toHaveBeenCalledWith('do', expect.objectContaining({ id: GEN_ID }));
    expect(calls.some((c) => c.url.endsWith(`/questions/${GEN_ID}?answer=1`))).toBe(true);
  });

  it('the drawer of a generated question done: its answer and explanation (maths typeset)', async () => {
    api({ done: true });
    const { QuestionDrawer } = await import('./QuestionDrawer');
    act(() => root.render(<QuestionDrawer id={GEN_ID} onClose={() => {}} onOpenQuestion={() => {}} onChanged={() => {}} topics={[]} onPractice={() => {}} practiceReady />));
    for (let i = 0; i < 4; i += 1) {
      await flush();
      await act(async () => vi.dynamicImportSettled());
    }
    const shown = byTid(host, 'drawer-gen-answer');
    expect(shown.dataset.state).toBe('shown');
    expect(shown.textContent).toContain('两式相减得公差的二倍等于一。');
    expect(shown.querySelector('svg')).not.toBeNull();
    expect(host.querySelector('[data-testid="gen-do"]')).toBeNull();
  });

  it('「做这道题」 from the library view: a practice session mimicking the generated question as one card', async () => {
    const opened = vi.fn();
    // the 「生成」 filter lists the generated question; its 「详情」 opens the drawer
    const calls = mockFetch([
      ['GET', /\/api\/settings\/providers$/, () => ({ json: { roles: [] } })],
      ['GET', /\/api\/library\/papers\?/, () => ({ json: LIST })],
      ['GET', /\/api\/library\/questions\?/, () => ({ json: { items: [question(GEN_ID, { generated: true, key_status: 'ok' })], next_cursor: null } })],
      ['GET', new RegExp(`/api/library/questions/${GEN_ID}\\?answer=1$`), () => ({ json: genDetail() })],
      ['GET', new RegExp(`/api/library/questions/${GEN_ID}$`), () => ({ json: genDetail() })],
      ['GET', /\/api\/library\/questions\/\d+\/similar$/, () => ({ json: { same: [], near: [] } })],
      ['POST', /\/api\/sessions$/, () => ({ json: { id: 'sp1', title: '', status: 'practice', created_at: 1, updated_at: 1 } })],
      ['POST', /\/api\/sessions\/sp1\/turns$/, () => ({ json: {} })],
    ]);
    await mount('/library?gen=1', { onPracticeSession: opened });
    await flush();
    expect(calls.find((c) => c.url.startsWith('/api/library/questions?'))?.url).toContain('generated=true');
    expect(byTid(host, 'q-generated').textContent).toBe('练习题');
    click(byTid(host, 'q-detail'));
    await flush();
    await flush();
    await act(async () => byTid<HTMLButtonElement>(host, 'gen-do').click());
    await flush();
    expect(calls.filter((c) => c.method === 'POST').map((c) => [c.url, c.body])).toEqual([
      ['/api/sessions', { mode: 'practice', title: '练习 · 等差数列 · 12-17 · 第 301 题' }],
      ['/api/sessions/sp1/turns', { practice: { mode: 'mimic', question_ids: [GEN_ID], count: 1 } }],
    ]);
    expect(opened).toHaveBeenCalledWith('sp1');
  });
});
