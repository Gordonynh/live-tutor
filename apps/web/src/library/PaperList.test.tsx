// The paper list of the library home (PaperList.tsx): the cards, import progress, the stacked badge bar in words,
// pending import rows, keyboard moves.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ImportProgress } from '@lt/contracts';
import { PaperList, countsText, importText, type PaperListProps } from './PaperList';
import { paper } from './testkit';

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
});

function props(over: Partial<PaperListProps> = {}): PaperListProps {
  return {
    papers: [
      paper('pp1', { title: '2025 新课标Ⅰ卷 数学', meta: { subject: 'math', year: 2025, exam: '新课标Ⅰ卷' }, question_count: 19, counts: { ready: 8, failed: 1, none: 10 }, review_pages: 1 }),
      paper('pp2', { title: '2024 全国甲卷 理综', status: 'importing', page_count: 12, pages_done: 3, question_count: 0, counts: {} }),
      paper('pp3', { title: '零散题目', source: 'chat', meta: {}, question_count: 7, counts: { ready: 7 }, status: 'partial' }),
    ],
    pending: [],
    progress: new Map(),
    error: '',
    more: false,
    onMore: vi.fn(),
    onOpen: vi.fn(),
    onImport: vi.fn(),
    onDismissPending: vi.fn(),
    ...over,
  };
}
const cards = (): HTMLElement[] => [...host.querySelectorAll<HTMLElement>('[data-testid=paper-card]')];

describe('PaperList', () => {
  it('one card per paper: title, metadata, counts in words, review pages, partial', () => {
    act(() => root.render(<PaperList {...props()} />));
    const [a, b, c] = cards();
    expect(a!.querySelector('.lib-card-title')!.textContent).toBe('2025 新课标Ⅰ卷 数学');
    expect(a!.querySelector('.lib-card-meta')!.textContent).toBe('数学 · 2025 · 新课标Ⅰ卷');
    expect(a!.querySelector('.lib-card-n')!.textContent).toBe('19 题');
    expect(a!.querySelector('[data-testid=paper-status]')!.textContent).toBe('可以听 8 · 失败 1 · 未备 10 · 待校对 1 页');
    expect(a!.querySelectorAll('.lib-seg')).toHaveLength(3);
    expect(b!.getAttribute('data-status')).toBe('importing');
    expect(b!.textContent).toContain('导入中 3/12 页');
    expect(b!.querySelector('[role=progressbar]')!.getAttribute('aria-valuenow')).toBe('3');
    expect(c!.querySelector('[data-testid=paper-status]')!.textContent).toBe('可以听 7 · 部分完成');
    expect(host.querySelector('[role=listbox]')!.getAttribute('aria-label')).toBe('试卷');
  });

  it('an import event newer than the list moves the progress on', () => {
    const ev: ImportProgress = { batch_id: 'ib1', ord: 0, paper_id: 'pp2', state: 'running', step: 'layout', pages_done: 7, pages_total: 12, questions: 4 };
    act(() => root.render(<PaperList {...props({ progress: new Map([['pp2', ev]]) })} />));
    expect(cards()[1]!.textContent).toContain('导入中 7/12 页 · 识别版面 · 已切出 4 题');
  });

  it('pending rows: queued, failed and duplicates (with a way to the paper); 知道了 once all are settled', () => {
    const onOpen = vi.fn();
    const onDismissPending = vi.fn();
    const base = { batch_id: 'ib1', kind: 'pdf' as const, bytes: 1, file_sha: 'aa' };
    act(() =>
      root.render(
        <PaperList
          {...props({
            onOpen,
            onDismissPending,
            pending: [
              { ...base, ord: 0, name: '期中.pdf', state: 'duplicate', duplicate_of: 'pp1' },
              { ...base, ord: 1, name: '坏的.pdf', state: 'failed', reason: 'pdf_unreadable' },
            ],
          })}
        />,
      ),
    );
    const rows = [...host.querySelectorAll('[data-testid=import-row]')];
    expect(rows.map((r) => r.getAttribute('data-state'))).toEqual(['duplicate', 'failed']);
    expect(rows[0]!.textContent).toContain('已在题库');
    expect(rows[1]!.textContent).toContain('没有导入（pdf_unreadable）');
    act(() => rows[0]!.querySelector('button')!.click());
    expect(onOpen).toHaveBeenCalledWith('pp1');
    act(() => [...host.querySelectorAll('button')].find((b) => b.textContent === '知道了')!.click());
    expect(onDismissPending).toHaveBeenCalled();
  });

  it('keyboard: ↓ / J / K move the focus, Enter opens; the focused card holds the tab stop', () => {
    const onOpen = vi.fn();
    act(() => root.render(<PaperList {...props({ onOpen })} />));
    expect(cards().map((c) => c.tabIndex)).toEqual([0, -1, -1]);
    const key = (el: HTMLElement, k: string): void => void act(() => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true })));
    act(() => cards()[0]!.focus());
    key(cards()[0]!, 'ArrowDown');
    expect(document.activeElement).toBe(cards()[1]);
    expect(cards().map((c) => c.tabIndex)).toEqual([-1, 0, -1]);
    key(cards()[1]!, 'j');
    expect(document.activeElement).toBe(cards()[2]);
    key(cards()[2]!, 'k');
    expect(document.activeElement).toBe(cards()[1]);
    key(cards()[1]!, ' ');
    expect(onOpen).not.toHaveBeenCalled(); // no Space shortcut
    key(cards()[1]!, 'Enter');
    expect(onOpen).toHaveBeenCalledWith('pp2');
  });

  it('empty library: an import button; loading; an error', () => {
    const onImport = vi.fn();
    act(() => root.render(<PaperList {...props({ papers: [], onImport })} />));
    act(() => host.querySelector<HTMLButtonElement>('[data-testid=library-empty] button')!.click());
    expect(onImport).toHaveBeenCalled();
    act(() => root.render(<PaperList {...props({ papers: null })} />));
    expect(host.textContent).toContain('加载中…');
    act(() => root.render(<PaperList {...props({ papers: [], error: '这个讲题服务还没有题库功能（/api/library）。' })} />));
    expect(host.querySelector('[role=alert]')!.textContent).toContain('/api/library');
  });
});

describe('texts', () => {
  it('countsText skips zeros and keeps the badge order', () => {
    expect(countsText({ none: 2, failed: 0, ready: 3, running: 1, queued: 4 })).toBe('可以听 3 · 备课中 1 · 排队中 4 · 未备 2');
    expect(countsText({})).toBe('');
  });
  it('importText without a page count yet', () => {
    expect(importText(paper('p', { status: 'importing', page_count: 0, pages_done: 0 })).text).toBe('导入中');
  });
});
