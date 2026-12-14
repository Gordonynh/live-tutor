// The search results (ResultList.tsx) and the selection (SelectionBar.tsx): highlight, paper names, keys, shift ranges,
// the next page, the estimate in the action bar.
import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { QuestionPage } from '@lt/contracts';
import { ResultList, useQuestionResults } from './ResultList';
import { SelectionBar, useSelection } from './SelectionBar';
import { byTid, click, estimate, flush, mockFetch, press, question, type Call } from './testkit';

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

const hit = (id: number, over = {}) =>
  question(id, { paper_name: '2025 新课标Ⅰ卷 数学', excerpt: '…如图，求二面角 A-BC-D 的大小。', hl: [[5, 8]], similar: 2, topics: [{ id: 'math.solid.dihedral', name: '二面角', source: 'rule' }], difficulty: 3, difficulty_set: false, ...over });
const PAGE1: QuestionPage = { items: [hit(1), hit(2), hit(3, { hl: null })], next_cursor: 'c2', total: 5, mode: 'fts', capped: false, pieces: ['二面角'] };
const PAGE2: QuestionPage = { items: [hit(4), hit(5)], next_cursor: null, total: 5, mode: 'fts', capped: true, pieces: ['二面角'] };

function Harness({ find = '二面角', onPrep = () => {} }: { find?: string; onPrep?: (id: number) => void }) {
  const r = useQuestionResults({ find }, true);
  const sel = useSelection();
  return (
    <>
      <ResultList results={r} find={find} openId={null} onOpen={() => {}} onDetail={() => {}} selected={sel.ids} onToggle={sel.toggle} onSelectAll={sel.selectAll} onPrep={(q) => onPrep(q.id)} />
      <output data-testid="picked">{[...sel.ids].join(',')}</output>
    </>
  );
}

function api(): Call[] {
  return mockFetch([['GET', /\/api\/library\/questions\?/, (_b, url) => ({ json: url.includes('cursor=c2') ? PAGE2 : PAGE1 })]]);
}
const rows = (): HTMLElement[] => [...host.querySelectorAll<HTMLElement>('[data-testid=question-row]')];
const picked = (): string => byTid(host, 'picked').textContent ?? '';

describe('ResultList', () => {
  it('asks for the query and shows the hit marked, the paper name, topics, difficulty, 相似', async () => {
    const calls = api();
    act(() => root.render(<Harness />));
    await flush();
    expect(calls[0]!.url).toBe('/api/library/questions?limit=50&find=%E4%BA%8C%E9%9D%A2%E8%A7%92');
    expect(rows()).toHaveLength(3);
    const r = rows()[0]!;
    expect([...r.querySelectorAll('mark')].map((m) => m.textContent)).toEqual(['二面角']);
    expect(r.querySelector('mark')!.parentElement!.textContent).toBe('…如图，求二面角 A-BC-D 的大小。');
    expect(byTid(r, 'q-paper').textContent).toBe('2025 新课标Ⅰ卷 数学 · 第 1 题');
    expect(byTid(r, 'q-topic').textContent).toBe('二面角');
    expect(byTid(r, 'q-diff').textContent).toBe('难（估计）');
    expect(byTid(r, 'q-similar').textContent).toBe('相似 2');
    expect(rows()[2]!.querySelector('mark')).toBeNull();
    expect(byTid(host, 'results-total').textContent).toBe('共 5 题，按相关度');
  });

  it('loads the next page by the button, appends, and says when the results are capped', async () => {
    const calls = api();
    act(() => root.render(<Harness />));
    await flush();
    click(byTid(host, 'results-more'));
    await flush();
    expect(calls[1]!.url).toContain('cursor=c2');
    expect(rows().map((r) => r.dataset.question)).toEqual(['1', '2', '3', '4', '5']);
    expect(host.querySelector('[data-testid=results-more]')).toBeNull();
    expect(byTid(host, 'results-capped').textContent).toContain('请加筛选条件');
  });

  it('says so when nothing is found, or the service has no search', async () => {
    mockFetch([['GET', /questions\?/, () => ({ json: { items: [], total: 0, mode: 'fts', pieces: ['zzz'] } })]]);
    act(() => root.render(<Harness find="zzz" />));
    await flush();
    expect(byTid(host, 'results-empty').textContent).toContain('没有找到');
    mockFetch([]);
    act(() => root.render(<Harness find="zzy" />));
    await flush();
    expect(host.querySelector('[role=alert]')!.textContent).toContain('还没有题库功能');
  });

  it('checkbox, X, Shift+X and ⌘A select; B asks to prepare; Esc is the page\'s', async () => {
    api();
    const onPrep = vi.fn();
    act(() => root.render(<Harness onPrep={onPrep} />));
    await flush();
    click(byTid(rows()[0]!, 'q-check'));
    expect(picked()).toBe('1');
    expect(rows()[0]!.classList.contains('picked')).toBe(true);
    press(rows()[1]!, 'x');
    expect(picked()).toBe('1,2');
    press(rows()[2]!, 'X'); // shift-extend from the last toggled row (2) to 3
    expect(picked()).toBe('1,2,3');
    press(rows()[0]!, 'a', { metaKey: true });
    expect(picked()).toBe('1,2,3');
    press(rows()[1]!, 'b');
    expect(onPrep).toHaveBeenCalledWith(2);
    press(rows()[1]!, 'x');
    expect(picked()).toBe('1,3');
  });

  it('a shift-click selects the run between two rows', async () => {
    api();
    act(() => root.render(<Harness />));
    await flush();
    click(byTid(rows()[0]!, 'q-check'));
    act(() => void byTid<HTMLInputElement>(rows()[2]!, 'q-check').dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, shiftKey: true })));
    expect(picked()).toBe('1,2,3');
  });
});

describe('SelectionBar', () => {
  const bar = (ids: number[], on = { prep: vi.fn(), cancel: vi.fn(), clear: vi.fn() }) => <SelectionBar ids={ids} onPrep={on.prep} onCancel={on.cancel} onClear={on.clear} />;

  it('shows the count at once and, once the server answered, 「备课 n 道（预计 ¥x，其中 k 道直接复用）」', async () => {
    vi.useFakeTimers();
    try {
      const calls = mockFetch([['POST', /prep\/estimate$/, () => ({ json: estimate() })]]);
      const on = { prep: vi.fn(), cancel: vi.fn(), clear: vi.fn() };
      act(() => root.render(bar([7, 8, 9, 10, 11], on)));
      expect(byTid(host, 'sel-count').textContent).toBe('已选 5 题');
      expect(byTid(host, 'sel-prep').textContent).toBe('备课 5 题');
      await act(async () => void (await vi.advanceTimersByTimeAsync(300)));
      expect(calls[0]!.body).toEqual({ question_ids: [7, 8, 9, 10, 11], only_missing: true });
      expect(byTid(host, 'sel-prep').textContent).toBe('备课 3 道（预计 ¥0.90，其中 1 道直接复用）');
      click(byTid(host, 'sel-prep'));
      click(byTid(host, 'sel-redo'));
      click(byTid(host, 'sel-cancel'));
      click(byTid(host, 'sel-clear'));
      expect(on.prep.mock.calls).toEqual([[false], [true]]);
      expect(on.cancel).toHaveBeenCalled();
      expect(on.clear).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('with everything ready or queued the prep button is off; without the queue API the bar still works', async () => {
    vi.useFakeTimers();
    try {
      mockFetch([['POST', /prep\/estimate$/, () => ({ json: estimate({ to_prep: 0, reused: 0, skipped: 5 }) })]]);
      act(() => root.render(bar([1, 2])));
      await act(async () => void (await vi.advanceTimersByTimeAsync(300)));
      expect(byTid<HTMLButtonElement>(host, 'sel-prep').disabled).toBe(true);
      expect(byTid(host, 'sel-prep').textContent).toContain('都已备好或在队列里');
      mockFetch([]);
      act(() => root.render(bar([1, 2, 3])));
      await act(async () => void (await vi.advanceTimersByTimeAsync(300)));
      expect(byTid<HTMLButtonElement>(host, 'sel-prep').disabled).toBe(false);
      expect(byTid(host, 'sel-prep').textContent).toBe('备课 3 题');
    } finally {
      vi.useRealTimers();
    }
  });

  it('nothing selected: no bar; more than 2000: no prep', () => {
    act(() => root.render(bar([])));
    expect(host.querySelector('[data-testid=selection-bar]')).toBeNull();
    mockFetch([]);
    act(() => root.render(bar(Array.from({ length: 2001 }, (_, i) => i + 1))));
    expect(byTid<HTMLButtonElement>(host, 'sel-prep').disabled).toBe(true);
    expect(host.textContent).toContain('一次最多备 2000 题');
  });
});

describe('useSelection', () => {
  it('prune drops the ids that left the list; clear empties', () => {
    let s!: ReturnType<typeof useSelection>;
    function T() {
      s = useSelection();
      const [, set] = useState(0);
      void set;
      return null;
    }
    act(() => root.render(<T />));
    act(() => s.selectAll([1, 2, 3]));
    act(() => s.prune([2, 3, 4]));
    expect([...s.ids]).toEqual([2, 3]);
    act(() => s.clear());
    expect(s.ids.size).toBe(0);
  });
});
