// The search box (SearchBar.tsx) and the filter strip (Filters.tsx).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TopicNode } from '@lt/contracts';
import { Filters, topicOptions } from './Filters';
import { SEARCH_DELAY_MS, SearchBar } from './SearchBar';
import { byTid, click, press, setValue } from './testkit';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.useFakeTimers();
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
});

const input = (): HTMLInputElement => byTid<HTMLInputElement>(host, 'search-input');

describe('SearchBar', () => {
  it('searches after a pause, at once on Enter, not on the IME Enter', () => {
    const onSearch = vi.fn();
    act(() => root.render(<SearchBar value="" onSearch={onSearch} />));
    setValue(input(), '二面角');
    act(() => void vi.advanceTimersByTime(SEARCH_DELAY_MS - 10));
    expect(onSearch).not.toHaveBeenCalled();
    act(() => void vi.advanceTimersByTime(20));
    expect(onSearch).toHaveBeenCalledExactlyOnceWith('二面角');
    setValue(input(), '二面角 单调');
    press(input(), 'Enter', { isComposing: true, keyCode: 229 });
    expect(onSearch).toHaveBeenCalledTimes(1);
    press(input(), 'Enter');
    expect(onSearch).toHaveBeenLastCalledWith('二面角 单调');
    act(() => void vi.advanceTimersByTime(1000));
    expect(onSearch).toHaveBeenCalledTimes(2); // the pause after Enter does not send it again
  });

  it('follows the URL, Esc empties, the pieces searched are shown', () => {
    const onSearch = vi.fn();
    act(() => root.render(<SearchBar value="二面角" onSearch={onSearch} pieces={['二面角']} mode="fts" />));
    expect(input().value).toBe('二面角');
    expect(byTid(host, 'search-pieces').textContent).toBe('已搜：二面角');
    act(() => root.render(<SearchBar value="x²" onSearch={onSearch} pieces={['x²']} mode="scan" />));
    expect(input().value).toBe('x²');
    expect(byTid(host, 'search-pieces').textContent).toContain('逐题扫描');
    press(input(), 'Escape');
    expect(input().value).toBe('');
    act(() => void vi.advanceTimersByTime(SEARCH_DELAY_MS + 5));
    expect(onSearch).toHaveBeenLastCalledWith('');
  });
});

const TREE: TopicNode[] = [
  { id: 'math.solid', name: '立体几何', count: 12, children: [{ id: 'math.solid.dihedral', name: '二面角', count: 4 }] },
  { id: 'math.func', name: '函数', children: [] },
];

describe('Filters', () => {
  it('the topic tree is flattened with indents and counts', () => {
    expect(topicOptions(TREE).map((o) => [o.id, o.label])).toEqual([
      ['math.solid', '立体几何（12）'],
      ['math.solid.dihedral', '　二面角（4）'],
      ['math.func', '函数'],
    ]);
    expect(topicOptions(null)).toEqual([]);
  });

  it('each control writes into the state; clearing keeps the search text', () => {
    const onChange = vi.fn();
    const state = { find: '二面角' };
    act(() => root.render(<Filters state={state} onChange={onChange} topics={TREE} exams={['新课标Ⅰ卷']} questionView onView={() => {}} />));
    setValue(byTid<HTMLSelectElement>(host, 'f-subject'), 'math');
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', subject: 'math', topic: null });
    setValue(byTid<HTMLSelectElement>(host, 'f-qtype'), 'answer');
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', qtype: 'answer' });
    setValue(byTid<HTMLSelectElement>(host, 'f-year-from'), '2020');
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', year_from: 2020 });
    setValue(byTid<HTMLSelectElement>(host, 'f-topic'), 'math.solid.dihedral');
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', topic: 'math.solid.dihedral' });
    setValue(byTid<HTMLSelectElement>(host, 'f-exam'), '新课标Ⅰ卷');
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', exam: '新课标Ⅰ卷' });
    click(byTid(host, 'f-figure'));
    expect(onChange).toHaveBeenLastCalledWith({ find: '二面角', has_figure: true });
    expect(host.querySelector('[data-testid=f-clear]')).toBeNull();
  });

  it('shows the filters set, 清除筛选, the sort only with a search, and the view switch', () => {
    const onChange = vi.fn();
    const onView = vi.fn();
    act(() => root.render(<Filters state={{ find: 'a', subject: 'math', has_figure: true }} onChange={onChange} topics={null} exams={[]} questionView={false} onView={onView} />));
    expect(byTid(host, 'filter-toggle').textContent).toBe('筛选（2）');
    expect(byTid(host, 'f-sort')).toBeTruthy();
    expect(byTid<HTMLSelectElement>(host, 'f-topic').disabled).toBe(true);
    click(byTid(host, 'f-clear'));
    expect(onChange).toHaveBeenLastCalledWith({ find: 'a', sort: null, by: null });
    expect(byTid(host, 'view-papers').getAttribute('aria-pressed')).toBe('true');
    click(byTid(host, 'view-questions'));
    expect(onView).toHaveBeenCalledWith(true);
    // the narrow screen's sheet opens by its button
    expect(host.querySelector('.lib-filter-sheet')!.classList.contains('open')).toBe(false);
    click(byTid(host, 'filter-toggle'));
    expect(host.querySelector('.lib-filter-sheet')!.classList.contains('open')).toBe(true);
  });
});
