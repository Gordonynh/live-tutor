// v1.0b of the memory tab (docs/handoff/V10-C.md §2) against mocked routes: 「现在整理」 (estimate → run → poll → reload,
// disabled with the server's reason, 409, cancel, a run already going), 「依据已删」 保留 / 删除, hiding a model entry,
// and the consolidation settings (automatic, daily cap).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { ConsolidateEstimate, ConsolidateRun, MemoryEntry } from '@lt/contracts';
import { byTid, click, flush, mockFetch, setValue } from '../library/testkit';
import { MemoryTab, consolidateReason, estimateText, runText } from './MemoryTab';
import { Consolidation } from './SettingsTab';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LID = 'lr0000000000aa';
const entry = (over: Partial<MemoryEntry> = {}): MemoryEntry => ({ id: 'm_1', section: 'stuck', text: '近 3 节课在思路段提问', source: 'model', refs: [{ kind: 'ev', id: 'e1', label: '12-03 · 第 5 题', days_ago: 2 }], status: 'active', created_at: 1, updated_at: 1, ...over });
const est = (over: Partial<ConsolidateEstimate> = {}): ConsolidateEstimate => ({ new_evidence: 12, cost: { amount: 0.02, unit: 'cny' }, allowed: true, reason: null, ...over });
const run = (over: Partial<ConsolidateRun> = {}): ConsolidateRun => ({ id: 'run_1', status: 'running', started_at: 1, ops: [], ...over });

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
});

const button = (text: string, scope: ParentNode = host): HTMLButtonElement => {
  const b = [...scope.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
  if (!b) throw new Error(`no button ${text}`);
  return b;
};
const why = (): string => byTid(host, 'consolidate-why').textContent ?? '';

describe('现在整理', () => {
  it('estimate → run → poll → reload the entries and the estimate', async () => {
    let polls = 0;
    let estimates = 0;
    let lists = 0;
    const calls = mockFetch([
      ['GET', /\/entries$/, () => ({ json: lists++ === 0 ? [entry()] : [entry(), entry({ id: 'm_2', text: '最近都用 1.25 倍速' })] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: estimates++ === 0 ? est() : est({ allowed: false, reason: 'no_new_evidence', new_evidence: 0 }) })],
      ['POST', /\/consolidate$/, () => ({ json: run() })],
      ['GET', /\/runs$/, () => ({ json: [polls++ < 1 ? run() : run({ status: 'done', ops: [{ op: 'add', section: 'habits', text: 'x', refs: [] }] })] })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    const go = byTid<HTMLButtonElement>(host, 'consolidate');
    expect(go.disabled).toBe(false);
    expect(why()).toBe('有 12 条新记录，约 ¥0.02');
    click(go);
    await flush();
    expect(byTid(host, 'consolidate-running').textContent).toContain('正在整理');
    await flush(30);
    await flush(30);
    expect(polls).toBeGreaterThanOrEqual(2);
    expect(why()).toBe('整理好了：1 处改动。');
    expect(host.querySelector('[data-entry="m_2"]')).not.toBeNull();
    expect(byTid<HTMLButtonElement>(host, 'consolidate').disabled).toBe(true);
    expect(calls.filter((c) => c.url.endsWith('/consolidate')).length).toBe(1);
    expect(calls.filter((c) => c.url.endsWith(`/api/learners/${LID}/entries`)).length).toBe(2);
  });

  it('disabled with the server’s reason; a 409 shows its message', async () => {
    mockFetch([
      ['GET', /\/entries$/, () => ({ json: [] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: est({ allowed: false, reason: 'lesson_open' }) })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    expect(byTid<HTMLButtonElement>(host, 'consolidate').disabled).toBe(true);
    expect(why()).toBe('正在上课，下课后再整理。');
    act(() => root.unmount());
    root = createRoot(host);

    let n = 0;
    mockFetch([
      ['GET', /\/entries$/, () => ({ json: [] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: n++ === 0 ? est() : est({ allowed: false, reason: 'budget' }) })],
      ['POST', /\/consolidate$/, () => ({ status: 409, json: { detail: { reason: 'budget', message: '今天的整理花费已到上限' } } })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    click(byTid(host, 'consolidate'));
    await flush();
    expect(host.querySelector('.lib-error')!.textContent).toBe('今天的整理花费已到上限');
    expect(why()).toBe('今天的整理花费到上限了。');
  });

  it('cancel while it runs; a failed run says nothing changed', async () => {
    const calls = mockFetch([
      ['GET', /\/entries$/, () => ({ json: [] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: est() })],
      ['POST', /\/consolidate$/, () => ({ json: run() })],
      ['GET', /\/runs$/, () => ({ json: [run()] })],
      ['POST', /\/runs\/run_1\/cancel$/, () => ({ json: run({ status: 'cancelled', reason: 'cancelled' }) })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    click(byTid(host, 'consolidate'));
    await flush(20);
    click(byTid(host, 'consolidate-cancel'));
    await flush();
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/runs/run_1/cancel'))).toBe(true);
    expect(why()).toBe('已取消，记忆没有改动。');
    expect(host.querySelector('[data-testid="consolidate-running"]')).toBeNull();
    expect(runText(run({ status: 'failed', reason: 'rejected:refs' }))).toBe('这次整理没有成功，记忆没有改动。');
  });

  it('follows a run already going (the automatic one)', async () => {
    let polls = 0;
    mockFetch([
      ['GET', /\/entries$/, () => ({ json: [] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: est({ allowed: false, reason: 'running' }) })],
      ['GET', /\/runs$/, () => ({ json: polls++ < 2 ? [run({ id: 'run_9' }), run({ id: 'run_0', status: 'done' })] : [run({ id: 'run_9', status: 'done' })] })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    await flush();
    expect(byTid(host, 'consolidate-running')).not.toBeNull();
    await flush(30);
    await flush(30);
    expect(why()).toBe('整理好了：这次没有要改的。');
  });
});

describe('entries', () => {
  it('依据已删: 保留 makes it active, 删除 removes it; a model entry can be hidden', async () => {
    const calls = mockFetch([
      ['GET', /\/entries$/, () => ({ json: [entry({ id: 'm_o', status: 'orphan', refs: [{ kind: 'ev', id: 'gone', label: '已删除' }] }), entry({ id: 'm_p', status: 'orphan', section: 'habits' }), entry({ id: 'm_m', section: 'style' })] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: est({ allowed: false, reason: 'no_model', cost: null }) })],
      ['PATCH', /\/entries\/m_o$/, () => ({ json: entry({ id: 'm_o', status: 'active', source: 'user', refs: [{ kind: 'user' }] }) })],
      ['PATCH', /\/entries\/m_m$/, () => ({ json: entry({ id: 'm_m', section: 'style', status: 'hidden' }) })],
      ['DELETE', /\/entries\/m_p$/, () => ({ status: 204 })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    expect(why()).toBe('先去模型设置接上一个模型。');
    const orphan = host.querySelector('[data-entry="m_o"]')!;
    expect(orphan.classList.contains('orphan')).toBe(true);
    expect(orphan.textContent).toContain('来源记录已删');
    click(button('保留', orphan));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH' && c.url.endsWith('/m_o'))!.body).toEqual({ status: 'active' });
    const kept = host.querySelector('[data-entry="m_o"]')!;
    expect(kept.classList.contains('orphan')).toBe(false);
    expect(kept.querySelector('.lr-source')!.textContent).toBe('我写的');

    click(button('删除', host.querySelector('[data-entry="m_p"]')!));
    await flush();
    expect(host.querySelector('[data-entry="m_p"]')).toBeNull();

    const model = host.querySelector('[data-entry="m_m"]')!;
    expect(button('删除', model)).toBeTruthy();
    click(button('隐藏', model));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH' && c.url.endsWith('/m_m'))!.body).toEqual({ status: 'hidden' });
    expect(host.querySelector('[data-section="style"] .lr-hidden summary')!.textContent).toBe('已隐藏 1 条');
  });

  it('edit: text and section', async () => {
    const calls = mockFetch([
      ['GET', /\/entries$/, () => ({ json: [entry()] })],
      ['POST', /\/consolidate\/estimate$/, () => ({ json: est() })],
      ['PATCH', /\/entries\/m_1$/, (b) => ({ json: entry({ ...(b as object), source: 'user' }) })],
    ]);
    act(() => root.render(<MemoryTab learner={LID} pollMs={5} />));
    await flush();
    click(button('改'));
    setValue(host.querySelector<HTMLInputElement>('input[aria-label="记忆内容"]')!, '我在思路段常问为什么');
    setValue(host.querySelector<HTMLSelectElement>('.lr-entry.editing select')!, 'habits');
    click(button('保存'));
    await flush();
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ text: '我在思路段常问为什么', section: 'habits' });
    expect(host.querySelector('[data-section="habits"] [data-entry="m_1"]')!.textContent).toContain('我在思路段常问为什么');
  });
});

describe('settings: consolidation', () => {
  it('automatic follows the model; the cap is saved in the model’s unit, empty = default', async () => {
    const patches: unknown[] = [];
    const onPatch = async (s: unknown): Promise<void> => void patches.push(s);
    act(() => root.render(<Consolidation settings={{}} est={est({ cost: { amount: 900, unit: 'wtok' } })} onPatch={onPatch} />));
    const auto = byTid<HTMLInputElement>(host, 'auto-consolidate');
    expect(auto.checked && !auto.disabled).toBe(true);
    click(auto);
    expect(patches[0]).toEqual({ auto_consolidate: false });
    const cap = byTid<HTMLInputElement>(host, 'daily-cap');
    expect(cap.placeholder).toBe('10');
    expect(host.textContent).toContain('万 token');
    setValue(cap, '20');
    click(button('保存'));
    expect(patches[1]).toEqual({ daily_cap: { amount: 200_000, unit: 'wtok' } });
    setValue(cap, '');
    click(button('保存'));
    expect(patches[2]).toEqual({ daily_cap: null });

    act(() => root.render(<Consolidation settings={{ auto_consolidate: true, daily_cap: { amount: 0.3, unit: 'cny' } }} est={est({ allowed: false, reason: 'no_model', cost: null })} onPatch={onPatch} />));
    expect(byTid<HTMLInputElement>(host, 'auto-consolidate').checked).toBe(false);
    expect(byTid<HTMLInputElement>(host, 'auto-consolidate').disabled).toBe(true);
    expect(host.textContent).toContain('先去模型设置接上一个模型');
    expect(byTid<HTMLInputElement>(host, 'daily-cap').value).toBe('0.3');
  });
});

describe('pure parts', () => {
  it('texts', () => {
    expect(consolidateReason(null)).toContain('还没开放');
    expect(consolidateReason(est({ allowed: false, reason: 'paused' }))).toBe('正在暂停记录，不整理。');
    expect(estimateText(est({ cost: null, new_evidence: 3 }))).toBe('有 3 条新记录');
  });
});
