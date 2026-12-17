// 「我的学习」 (MeView.tsx and its tabs) against mocked /api/learners routes shaped like the contracts of
// docs/handoff/V10-0.md: every tab works without a model, 「现在整理」 is disabled with its reason (the v1.0b run,
// orphans and the consolidation settings are in MemoryTab.test.tsx).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Evidence, Learner, MemoryEntry, TopicStat } from '@lt/contracts';
import { byTid, click, flush, mockFetch, setValue } from '../library/testkit';
import type { UseLearners } from './LearnerSwitch';
import { MeView, meUrl, readTab } from './MeView';
import { consolidateReason } from './MemoryTab';
import { sortTopics } from './TopicsTab';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LID = 'lr0000000000aa';
const me: Learner = { id: LID, name: '我', default: true, created_at: 1, updated_at: 1, profile: {}, prefs: {}, settings: { keep_words: true, paused: false } };
const topic = (over: Partial<TopicStat> = {}): TopicStat => ({ topic_id: 'math.solid.dihedral', name: '二面角', subject: 'math', graded: 1, mastery: 0.2, state: 'ok', ...over });
const selfEv: Evidence = { id: '01J000000000000000000000AA', learner_id: LID, ts: Date.now() / 1000, ref: 'x', kind: 'self', value: 'unsure', question_id: 7 };
const entry = (over: Partial<MemoryEntry> = {}): MemoryEntry => ({ id: 'm_1', section: 'stuck', text: '「二面角」：检查题 2 次对 0 次', source: 'rule', rule_key: 'topic:x', refs: [{ kind: 'ev', id: selfEv.id, label: '12-14 自评：还不太懂', days_ago: 0 }], status: 'active', created_at: 1, updated_at: 1, ...over });

function learners(over: Partial<UseLearners> = {}): UseLearners {
  return { list: [me], current: me, available: true, reload: vi.fn(async () => {}), update: vi.fn(), switchTo: vi.fn(), ...over };
}

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  history.replaceState(null, '', '/me');
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const tab = (k: string): Element => host.querySelector(`[data-tab="${k}"]`)!;
const button = (text: string, scope: ParentNode = host): HTMLButtonElement => {
  const b = [...scope.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
  if (!b) throw new Error(`no button ${text}`);
  return b;
};

describe('routes', () => {
  it('?tab= and the URL', () => {
    expect(readTab('?tab=memory')).toBe('memory');
    expect(readTab('?tab=x')).toBe('overview');
    expect(meUrl('topics', '?s=s1&voice=local&tab=memory')).toBe('/me?voice=local&tab=topics');
    expect(meUrl('overview', '')).toBe('/me');
  });
});

describe('MeView', () => {
  it('without the learner API: says so', async () => {
    act(() => root.render(<MeView learners={learners({ list: null, current: null, available: false })} />));
    expect(host.textContent).toContain('还看不了学习记录');
  });

  it('overview → topics: 「依据 1 条，还说不准」; a topic opens its evidence; deleting it empties the list', async () => {
    let evidence = [selfEv];
    const calls = mockFetch([
      ['GET', /\/overview$/, () => ({ json: { counts: { evidence: 2, questions: 1, lessons: 1, graded: 1, entries: 0 }, weak: [], due: [], recent: [] } })],
      ['GET', /\/topics/, () => ({ json: evidence.length ? [topic()] : [] })],
      ['GET', /\/evidence\?/, () => ({ json: { items: evidence, next: null } })],
      ['GET', /\/entries$/, () => ({ json: [entry()] })],
      ['DELETE', /\/evidence\/01J/, () => ((evidence = []), { status: 204 })],
    ]);
    act(() => root.render(<MeView learners={learners()} />));
    await flush();
    expect(byTid(host, 'tab-overview').textContent).toContain('学过的题');
    click(tab('topics'));
    await flush();
    expect(location.search).toBe('?tab=topics');
    const row = host.querySelector('[data-topic="math.solid.dihedral"]')!;
    expect(row.textContent).toContain('二面角');
    expect(row.textContent).toContain('根据 1 次记录，还说不准');
    expect(row.textContent).toContain('20%');
    // §1.3 「带我学这个考点」: a new guided-learning path on this library topic
    expect(row.querySelector('[data-testid=topic-learn]')!.getAttribute('href')).toBe('/learn?topic=math.solid.dihedral');

    click(row.querySelector('.lr-topic')!);
    await flush();
    expect(location.search).toBe('?tab=evidence');
    expect(calls.some((c) => c.url.includes('/evidence?') && c.url.includes('topic=math.solid.dihedral'))).toBe(true);
    expect(host.querySelector('.lr-chip')!.textContent).toContain('考点：二面角');
    const ev = host.querySelector(`[data-evidence="${selfEv.id}"]`)!;
    expect(ev.textContent).toContain('自评：还不太懂');
    expect(ev.textContent).toContain('被 1 条记忆引用');

    click(byTid(host, 'evidence-delete'));
    click(button('确定删除'));
    await flush();
    expect(calls.some((c) => c.method === 'DELETE' && c.url === `/api/learners/${LID}/evidence/${selfEv.id}`)).toBe(true);
    expect(host.querySelector('[data-evidence]')).toBeNull();

    click(tab('topics'));
    await flush();
    expect(host.textContent).toContain('还没有考点');
  });

  it('memory: sections, citations, add / hide; 「现在整理」 disabled with its reason', async () => {
    const calls = mockFetch([
      ['GET', /\/entries$/, () => ({ json: [entry(), entry({ id: 'm_2', section: 'style', source: 'user', text: '我想先听思路', refs: [{ kind: 'user', label: '' }] })] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: { new_evidence: 3, cost: null, allowed: false, reason: 'no_model' } })],
      ['POST', /\/entries$/, (b) => ({ json: entry({ id: 'm_3', source: 'user', ...(b as object), refs: [{ kind: 'user' }] }) })],
      ['PATCH', /\/entries\/m_1$/, (b) => ({ json: entry(b as Partial<MemoryEntry>) })],
    ]);
    history.replaceState(null, '', '/me?tab=memory');
    act(() => root.render(<MeView learners={learners()} />));
    await flush();
    const cons = byTid<HTMLButtonElement>(host, 'consolidate');
    expect(cons.disabled).toBe(true);
    expect(host.querySelector('#lr-cons-why')!.textContent).toBe('先去模型设置接上一个模型。');
    const stuck = host.querySelector('[data-section="stuck"]')!;
    expect(stuck.querySelector('h3')!.textContent).toBe('常见卡点');
    expect(stuck.querySelector('.lr-source')!.textContent).toBe('统计');
    click(stuck.querySelector('.lr-ref')!);
    expect(stuck.querySelector('.lr-refs')!.textContent).toContain('自评：还不太懂');

    setValue(host.querySelector<HTMLInputElement>('input[aria-label="新的记忆"]')!, '我常把符号写错');
    click(button('添加'));
    await flush();
    expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/entries'))!.body).toEqual({ section: 'style', text: '我常把符号写错' });
    expect(host.querySelector('[data-entry="m_3"]')).not.toBeNull();

    click(button('隐藏', stuck));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ status: 'hidden' });
    expect(host.querySelector('[data-section="stuck"] .lr-hidden summary')!.textContent).toBe('已隐藏 1 条');
  });

  it('settings: recording switches and adding a learner', async () => {
    const calls = mockFetch([
      ['GET', /\/overview$/, () => ({ json: { adjustments: [{ key: 'poll_wait', text: '检查题等待时间 ×1.5', because: '近 10 次检查题里 5 次超时', on: false }] } })],
      ['PATCH', new RegExp(`/api/learners/${LID}$`), (b) => ({ json: { ...me, ...(b as object) } })],
      ['POST', /\/api\/learners$/, (b) => ({ json: { ...me, id: 'lr0000000000bb', default: false, ...(b as object) } })],
    ]);
    const l = learners();
    history.replaceState(null, '', '/me?tab=settings');
    act(() => root.render(<MeView learners={l} />));
    await flush();
    expect(byTid(host, 'adjustments').textContent).toContain('因为近 10 次检查题里 5 次超时');
    click(byTid(host, 'pause-recording'));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ settings: { keep_words: true, paused: true } });
    expect(l.update).toHaveBeenCalled();

    setValue(host.querySelector<HTMLInputElement>('input[aria-label="新学习者的名字"]')!, '小明');
    click(byTid(host, 'add-learner'));
    await flush();
    expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/api/learners'))!.body).toEqual({ name: '小明' });
    expect(l.reload).toHaveBeenCalled();
    expect(host.textContent).toContain('切换不设密码');
  });

  it('the paused bar shows on the other tabs', async () => {
    mockFetch([['GET', /\/overview$/, () => ({ json: {} })]]);
    act(() => root.render(<MeView learners={learners({ current: { ...me, settings: { paused: true } } })} />));
    await flush();
    expect(byTid(host, 'paused-bar').textContent).toContain('已暂停记录');
  });
});

describe('pure parts', () => {
  it('consolidateReason: the estimate’s reason, else not available yet', () => {
    expect(consolidateReason(null)).toContain('还没开放');
    expect(consolidateReason({ new_evidence: 0, allowed: false, reason: 'no_new_evidence' })).toBe('上次整理以后没有新的记录。');
  });
  it('sortTopics: weak and due first', () => {
    const l = sortTopics([topic({ topic_id: 'a', name: 'b', state: 'ok' }), topic({ topic_id: 'b', name: 'a', state: 'mastered' }), topic({ topic_id: 'c', name: 'c', state: 'weak' })]);
    expect(l.map((t) => t.topic_id)).toEqual(['c', 'a', 'b']);
  });
});
