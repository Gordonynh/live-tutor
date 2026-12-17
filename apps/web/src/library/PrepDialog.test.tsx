// The batch prep confirmation (PrepDialog.tsx), the queue bar (QueueBar.tsx) and the details drawer (QuestionDrawer.tsx),
// against mocked /api/library routes shaped like the contract examples of docs/handoff/V09-E0.md.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { QuestionDetail, QueueState } from '@lt/contracts';
import { PrepDialog } from './PrepDialog';
import { QuestionDrawer } from './QuestionDrawer';
import { QueueBar, pauseText, queueVisible } from './QueueBar';
import { byTid, click, estimate, flush, mockFetch, press, question, queueState, setValue } from './testkit';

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
  vi.unstubAllGlobals();
});

describe('PrepDialog', () => {
  it('shows the estimate (selected, new lessons, reused, price, cap, today) and sends the cap the user saw', async () => {
    const calls = mockFetch([
      ['POST', /prep\/estimate$/, () => ({ json: estimate() })],
      ['POST', /\/prep$/, () => ({ json: { batch_id: 'pb0123456789ab', queued: 3, reused: 1, skipped: 1, cap: { amount: 1.35, unit: 'cny' } } })],
    ]);
    const onQueued = vi.fn();
    act(() => root.render(<PrepDialog request={{ question_ids: [7, 8, 9, 10, 11] }} title="5 道题" onClose={() => {}} onQueued={onQueued} />));
    expect(byTid(host, 'prep-confirm').hasAttribute('disabled')).toBe(true);
    await flush();
    expect(calls[0]!.body).toEqual({ question_ids: [7, 8, 9, 10, 11], only_missing: true, force: false });
    expect(byTid(host, 'est-selected').textContent).toBe('5 道');
    expect(byTid(host, 'est-to-prep').textContent).toBe('3 节');
    expect(byTid(host, 'est-reused').textContent).toBe('其中 1 道与已备好的题相同，直接复用');
    expect(byTid(host, 'est-total').textContent).toContain('¥0.90');
    expect(byTid(host, 'est-total').textContent).toContain('还没有历史，按缺省值');
    expect(byTid(host, 'est-cap').textContent).toContain('¥1.35');
    expect(byTid(host, 'est-today').textContent).toBe('已花 ¥2.10 / 每天上限 30 元');
    expect(host.querySelector('[data-testid=est-over-daily]')).toBeNull();
    click(byTid(host, 'prep-confirm'));
    await flush();
    expect(calls[1]!.body).toEqual({ question_ids: [7, 8, 9, 10, 11], only_missing: true, force: false, cap: { amount: 1.35, unit: 'cny' } });
    expect(onQueued).toHaveBeenCalledWith({ batch_id: 'pb0123456789ab', queued: 3, reused: 1, skipped: 1, cap: { amount: 1.35, unit: 'cny' } });
  });

  it('warns about the daily cap, the missing price, nothing to prepare, and a failed request', async () => {
    mockFetch([
      ['POST', /prep\/estimate$/, () => ({ json: estimate({ over_daily: true, priced: false, history: 12, total: { amount: 300_000, unit: 'wtok' }, cap: { amount: 450_000, unit: 'wtok' }, today: { amount: 4_000_000, unit: 'wtok' }, daily_cap: { amount: 5_000_000, unit: 'wtok' } }) })],
      ['POST', /\/prep$/, () => ({ status: 422, json: { detail: { reason: 'bad', message: '一次最多 2000 题' } } })],
    ]);
    act(() => root.render(<PrepDialog request={{ paper_id: 'pp1', force: true }} title="2025 期中" onClose={() => {}} onQueued={() => {}} />));
    await flush();
    expect(host.querySelector('h2')!.textContent).toBe('重新备课：2025 期中');
    expect(byTid(host, 'est-over-daily').textContent).toContain('队列会暂停');
    expect(byTid(host, 'est-unpriced').textContent).toContain('不是人民币');
    expect(byTid(host, 'est-total').textContent).toContain('30.0 万 token');
    expect(byTid(host, 'est-total').textContent).toContain('最近 12 节课的中位数');
    expect(byTid(host, 'est-today').textContent).toBe('已花 400 万 token / 每天上限 500 万 token');
    click(byTid(host, 'prep-confirm'));
    await flush();
    expect(host.querySelector('.lib-error')!.textContent).toBe('一次最多 2000 题');
    expect(byTid(host, 'prep-confirm').hasAttribute('disabled')).toBe(false);
  });

  it('nothing to prepare: confirm is off; the estimate failing says why; Esc closes', async () => {
    mockFetch([['POST', /prep\/estimate$/, () => ({ json: estimate({ to_prep: 0, reused: 0, skipped: 5 }) })]]);
    const onClose = vi.fn();
    act(() => root.render(<PrepDialog request={{ question_ids: [1] }} title="1 道题" onClose={onClose} onQueued={() => {}} />));
    await flush();
    expect(byTid(host, 'prep-confirm').hasAttribute('disabled')).toBe(true);
    expect(host.textContent).toContain('没有需要新备的课');
    act(() => void host.querySelector('.modal-scrim')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
    expect(onClose).toHaveBeenCalled();
    mockFetch([]);
    act(() => root.render(<PrepDialog key="again" request={{ question_ids: [2] }} title="x" onClose={() => {}} onQueued={() => {}} />));
    await flush();
    expect(host.querySelector('[role=alert]')!.textContent).toContain('还用不了题库');
  });
});

describe('QueueBar', () => {
  it('shows counts and spending, pauses and resumes through PATCH, and takes the answer as the new state', async () => {
    const calls = mockFetch([['PATCH', /\/queue$/, (b) => ({ json: queueState({ paused: (b as { paused?: boolean }).paused ?? false, pause_reason: 'user' }) })]]);
    let state: QueueState = queueState();
    const onState = vi.fn((s: QueueState) => {
      state = s;
      act(() => root.render(<QueueBar state={state} onState={onState} />));
    });
    act(() => root.render(<QueueBar state={state} onState={onState} />));
    expect(byTid(host, 'queue-counts').textContent).toBe('备课中 1 · 排队 12');
    expect(byTid(host, 'queue-spend').textContent).toBe('今天 ¥6.20 / 30 元');
    expect(byTid(host, 'queue-toggle').textContent).toBe('暂停');
    click(byTid(host, 'queue-toggle'));
    await flush();
    expect(calls[0]!.body).toEqual({ paused: true });
    expect(byTid(host, 'queue-bar').dataset.paused).toBe('1');
    expect(byTid(host, 'queue-counts').textContent).toBe('已暂停 · 备课中 1 · 排队 12');
    click(byTid(host, 'queue-toggle'));
    await flush();
    expect(calls[1]!.body).toEqual({ paused: false });
    expect(byTid(host, 'queue-toggle').textContent).toBe('暂停');
  });

  it('details: concurrency, the daily cap in yuan or 万 token, batches (cancel one), the jobs', async () => {
    const calls = mockFetch([
      ['PATCH', /\/queue$/, () => ({ json: queueState() })],
      ['POST', /queue\/cancel$/, () => ({ json: queueState({ batches: [], queued: 0 }) })],
    ]);
    const onState = vi.fn();
    act(() => root.render(<QueueBar state={queueState()} onState={onState} />));
    expect(host.querySelector('[data-testid=queue-more]')).toBeNull();
    click(byTid(host, 'queue-details'));
    setValue(byTid<HTMLSelectElement>(host, 'queue-concurrency'), '3');
    await flush();
    expect(calls[0]!.body).toEqual({ concurrency: 3 });
    setValue(byTid<HTMLInputElement>(host, 'queue-cap'), '50');
    click(byTid(host, 'queue-cap-save'));
    await flush();
    expect(calls[1]!.body).toEqual({ daily_cap: 50 });
    expect(byTid(host, 'queue-batch').textContent).toContain('一批 13 题：完成 1 · 已花 ¥0.40 / 上限 ¥4.50');
    expect(byTid(host, 'queue-job').textContent).toContain('2025 新课标Ⅰ卷 · 第 17 题 · 备课中');
    click(byTid(host, 'queue-cancel-batch'));
    await flush();
    expect(calls[2]).toMatchObject({ url: '/api/library/queue/cancel', body: { batch_id: 'pb0123456789ab' } });
    expect(onState).toHaveBeenLastCalledWith(expect.objectContaining({ queued: 0 }));
    // without prices the cap is in 万 token and goes out in tokens
    const unpriced = queueState({ priced: false, today: { amount: 1_200_000, unit: 'wtok' }, daily_cap: { amount: 5_000_000, unit: 'wtok' } });
    act(() => root.render(<QueueBar state={unpriced} onState={onState} />));
    expect(byTid(host, 'queue-spend').textContent).toBe('今天 120 万 token / 500 万 token');
    setValue(byTid<HTMLInputElement>(host, 'queue-cap'), '300');
    click(byTid(host, 'queue-cap-save'));
    await flush();
    expect(calls[3]!.body).toEqual({ daily_cap: 3_000_000 });
  });

  it('says why it is paused; a model problem links to the settings', () => {
    expect(pauseText('budget')).toBe('今天的花费上限已到');
    expect(pauseText('model_auth')).toBe('连不上模型，去模型设置看看');
    expect(pauseText('user')).toBe('已暂停');
    expect(pauseText('rate_limited', null)).toBe('模型那边太忙，稍后自动继续');
    expect(pauseText('rate_limited', 1765700000)).toMatch(/^模型那边太忙，\d\d:\d\d 自动继续$/);
    act(() => root.render(<QueueBar state={queueState({ paused: true, pause_reason: 'model_not_configured' })} onState={() => {}} />));
    expect(host.querySelector<HTMLAnchorElement>('a.settings-link')!.getAttribute('href')).toBe('/settings');
  });

  it('is shown whenever the service has a queue, idle too', () => {
    expect(queueVisible(null)).toBe(false);
    expect(queueVisible(queueState({ running: 0, queued: 0 }))).toBe(true);
  });
});

describe('QuestionDrawer', () => {
  const base: QuestionDetail = {
    ...question(7, { qtype: 'answer', label: '17', answer_known: true, prep: 'ready' }),
    paper_title: '2025 新课标Ⅰ卷',
    text: '如图，求二面角 A-BC-D 的大小。',
    topics: [{ id: 'math.solid.dihedral', name: '二面角', source: 'rule' }],
    difficulty: 2,
    difficulty_set: false,
    same: [],
    near: [
      { id: 8, paper_id: 'pp2', paper_title: '2024 全国甲卷', label: '18', kind: 'near', score: 0.86, diff: ['『Aa』→『aa』'], prep: 'none', excerpt: '如图，求二面角…' },
    ],
  };
  const TREE = [{ id: 'math.solid', name: '立体几何', children: [{ id: 'math.solid.dihedral', name: '二面角' }, { id: 'math.solid.angle', name: '线面角' }] }];

  function setup(over: Partial<QuestionDetail> = {}) {
    let cur: QuestionDetail = { ...base, ...over };
    const calls = mockFetch([
      ['GET', /\/questions\/7$/, () => ({ json: cur })],
      ['GET', /\/questions\/7\?answer=1$/, () => ({ json: { ...cur, answer: { text: '12/5', source: 'printed' } } })],
      [
        'PATCH',
        /\/questions\/7$/,
        (b) => {
          const p = b as { tags_add?: string[]; tags_remove?: string[]; difficulty?: number | null };
          let topics = cur.topics ?? [];
          if (p.tags_remove) topics = topics.filter((t) => !p.tags_remove!.includes(t.id));
          if (p.tags_add) topics = [...topics, ...p.tags_add.map((id) => ({ id, name: id === 'math.solid.angle' ? '线面角' : id, source: 'user' as const }))];
          cur = { ...cur, topics, ...('difficulty' in p ? { difficulty: p.difficulty ?? 2, difficulty_set: p.difficulty != null } : {}) };
          return { json: cur };
        },
      ],
    ]);
    return calls;
  }
  let mounts = 0;
  const mount = async (props: Partial<Parameters<typeof QuestionDrawer>[0]> = {}) => {
    const onClose = vi.fn();
    const onOpenQuestion = vi.fn();
    const onChanged = vi.fn();
    act(() => root.render(<QuestionDrawer key={++mounts} id={7} topics={TREE} onClose={onClose} onOpenQuestion={onOpenQuestion} onChanged={onChanged} {...props} />));
    await flush();
    return { onClose, onOpenQuestion, onChanged };
  };

  it('shows the text, topics, the estimated difficulty and the similar questions with what differs', async () => {
    setup();
    await mount();
    expect(host.querySelector('h2')!.textContent).toBe('2025 新课标Ⅰ卷 · 第 17 题');
    expect(byTid(host, 'drawer-text').textContent).toBe('如图，求二面角 A-BC-D 的大小。');
    expect(byTid(host, 'topic-tag').textContent).toBe('二面角×');
    expect(byTid(host, 'diff-text').textContent).toBe('中（估计）');
    expect(byTid(host, 'drawer-near').textContent).toContain('86% 相似');
    expect(byTid(host, 'drawer-near').textContent).toContain('不同：『Aa』→『aa』');
    // the topic pick lists what the question does not have yet
    expect([...byTid<HTMLSelectElement>(host, 'topic-pick').options].map((o) => o.textContent)).toEqual(['加一个考点…', '立体几何', '　线面角']);
  });

  it('adds and removes a topic, sets the difficulty and gives it back to the estimate', async () => {
    const calls = setup();
    const { onChanged } = await mount();
    setValue(byTid<HTMLSelectElement>(host, 'topic-pick'), 'math.solid.angle');
    click(byTid(host, 'topic-add'));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ tags_add: ['math.solid.angle'] });
    expect([...host.querySelectorAll('[data-testid=topic-tag]')].map((t) => t.getAttribute('data-topic'))).toEqual(['math.solid.dihedral', 'math.solid.angle']);
    expect(onChanged).toHaveBeenLastCalledWith(7, expect.objectContaining({ topics: expect.arrayContaining([expect.objectContaining({ id: 'math.solid.angle' })]) }));
    click(host.querySelector<HTMLElement>('[data-topic="math.solid.dihedral"] [data-testid=topic-remove]')!);
    await flush();
    expect(calls.filter((c) => c.method === 'PATCH')[1]!.body).toEqual({ tags_remove: ['math.solid.dihedral'] });
    expect(host.querySelectorAll('[data-testid=topic-tag]')).toHaveLength(1);
    click(byTid(host, 'diff-3'));
    await flush();
    expect(calls.filter((c) => c.method === 'PATCH')[2]!.body).toEqual({ difficulty: 3 });
    expect(byTid(host, 'diff-text').textContent).toBe('难（手动设的）');
    expect(byTid(host, 'diff-3').getAttribute('aria-pressed')).toBe('true');
    click(byTid(host, 'diff-clear'));
    await flush();
    expect(calls.filter((c) => c.method === 'PATCH')[3]!.body).toEqual({ difficulty: null });
    expect(byTid(host, 'diff-text').textContent).toBe('中（估计）');
  });

  it('opens a similar question, folds the printed answer, closes on Esc and on the button', async () => {
    const calls = setup();
    const { onClose, onOpenQuestion } = await mount();
    click(byTid(host, 'similar-row'));
    expect(onOpenQuestion).toHaveBeenCalledWith(8);
    expect(host.querySelector('[data-testid=answer-text]')).toBeNull();
    click(byTid(host, 'answer-toggle'));
    await flush();
    expect(calls.some((c) => c.url.endsWith('?answer=1'))).toBe(true);
    expect(byTid(host, 'answer-text').textContent).toContain('12/5');
    expect(byTid(host, 'answer-text').textContent).toContain('也可能印错');
    click(byTid(host, 'answer-toggle'));
    expect(host.querySelector('[data-testid=answer-text]')).toBeNull();
    press(document.body, 'Escape');
    expect(onClose).toHaveBeenCalledTimes(1);
    click(byTid(host, 'drawer-close'));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('when the detail has no same / near it asks /similar (any of the plausible shapes), and says so when that is not there', async () => {
    mockFetch([
      ['GET', /\/questions\/7$/, () => ({ json: { ...base, same: undefined, near: undefined } })],
      ['GET', /\/questions\/7\/similar$/, () => ({ json: [{ ...base.near![0]!, kind: 'same', score: 1 }, base.near![0]!] })],
    ]);
    await mount({ topics: null });
    expect(byTid(host, 'drawer-same').textContent).toContain('共用一节课');
    expect(byTid(host, 'drawer-near')).toBeTruthy();
    mockFetch([['GET', /\/questions\/7$/, () => ({ json: { ...base, same: undefined, near: undefined } })]]);
    await mount({ topics: null });
    expect(host.textContent).toContain('相似题还没有算出来');
  });
});
