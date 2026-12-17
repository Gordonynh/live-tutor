// The session sidebar (Sidebar.tsx): groups, status marks, the row menu (rename, pin, delete with a confirmation),
// search and selection. react-dom/client + act, no testing library (as Dock.test.tsx).
import type { ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Sidebar, type SidebarProps } from './Sidebar';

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

const now = Date.now() / 1000;
const S = (id: string, over: Partial<ChatSession> = {}): ChatSession => ({ id, title: `题目 ${id}`, lesson_id: `l${id}`, pinned: false, created_at: now, updated_at: now, status: 'ready', ...over });

function props(over: Partial<SidebarProps> = {}): SidebarProps {
  return {
    sessions: [S('a', { status: 'preparing' }), S('b'), S('c', { status: 'failed' }), S('d', { pinned: true, updated_at: now - 40 * 86400 })],
    activeId: 'b',
    unread: new Set(['b']),
    sending: null,
    query: '',
    onQuery: vi.fn(),
    onSelect: vi.fn(),
    onNew: vi.fn(),
    onRename: vi.fn(),
    onPin: vi.fn(),
    onDelete: vi.fn(),
    onCollapse: vi.fn(),
    ...over,
  };
}
const row = (id: string): HTMLElement => host.querySelector<HTMLElement>(`[data-session="${id}"]`)!;
const click = (el: Element | null): void => act(() => (el as HTMLElement).click());
const menuItem = (label: string): HTMLButtonElement => [...host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find((b) => b.textContent === label)!;

describe('Sidebar', () => {
  it('shows the brand, groups (pinned first) and a status mark per session', () => {
    act(() => root.render(<Sidebar {...props()} />));
    expect(host.querySelector('.brand')?.textContent).toContain('巧课利');
    expect(host.querySelector('.brand svg.logo')).not.toBeNull();
    expect([...host.querySelectorAll('.sb-group h3')].map((h) => h.textContent)).toEqual(['置顶', '今天']);
    expect(row('a').querySelector('.sb-mark')?.textContent).toBe('备课中');
    expect(row('a').querySelector('.spin')).not.toBeNull();
    expect(row('b').querySelector('.sb-mark')?.textContent).toBe('可以听了'); // ready and unread
    expect(row('d').querySelector('.sb-mark')).toBeNull(); // ready and read: no mark
    expect(row('c').querySelector('.sb-mark')?.textContent).toBe('没讲成');
    expect(row('b').classList.contains('on')).toBe(true);
    expect(host.querySelector<HTMLAnchorElement>('a[href="/settings"]')?.textContent).toContain('模型设置');
  });

  it('selects, starts a new session, searches and collapses', () => {
    const p = props();
    act(() => root.render(<Sidebar {...p} />));
    click(row('a').querySelector('.sb-open'));
    expect(p.onSelect).toHaveBeenCalledWith('a');
    click(host.querySelector('[data-testid="new-session"]'));
    expect(p.onNew).toHaveBeenCalledTimes(1);
    const search = host.querySelector<HTMLInputElement>('input[type="search"]')!;
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(search, '导数');
      search.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(p.onQuery).toHaveBeenCalledWith('导数');
    click(host.querySelector('[aria-label="收起侧栏"]'));
    expect(p.onCollapse).toHaveBeenCalled();
  });

  it('renames inline: Enter commits, Escape cancels', () => {
    const p = props();
    act(() => root.render(<Sidebar {...p} />));
    click(row('b').querySelector('[data-testid="session-menu"]'));
    click(menuItem('重命名'));
    const input = row('b').querySelector<HTMLInputElement>('input.sb-rename')!;
    expect(input.value).toBe('题目 b');
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '二面角');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    act(() => input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
    expect(p.onRename).toHaveBeenCalledWith('b', '二面角');
    expect(row('b').querySelector('input.sb-rename')).toBeNull();

    click(row('a').querySelector('[data-testid="session-menu"]'));
    click(menuItem('重命名'));
    act(() => row('a').querySelector('input.sb-rename')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
    expect(p.onRename).toHaveBeenCalledTimes(1);
  });

  it('pins and unpins from the menu', () => {
    const p = props();
    act(() => root.render(<Sidebar {...p} />));
    click(row('b').querySelector('[data-testid="session-menu"]'));
    expect(menuItem('置顶')).toBeTruthy();
    click(menuItem('置顶'));
    expect(p.onPin).toHaveBeenCalledWith('b', true);
    expect(host.querySelector('[role="menu"]')).toBeNull();
    click(row('d').querySelector('[data-testid="session-menu"]'));
    click(menuItem('取消置顶'));
    expect(p.onPin).toHaveBeenCalledWith('d', false);
  });

  it('deletes only after the confirmation', () => {
    const p = props();
    act(() => root.render(<Sidebar {...p} />));
    click(row('c').querySelector('[data-testid="session-menu"]'));
    click(menuItem('删除'));
    const dialog = host.querySelector('[role="alertdialog"]')!;
    expect(dialog.textContent).toContain('删除这个对话？');
    expect(dialog.textContent).toContain('题目 c');
    click([...dialog.querySelectorAll('button')].find((b) => b.textContent === '取消')!);
    expect(p.onDelete).not.toHaveBeenCalled();
    expect(host.querySelector('[role="alertdialog"]')).toBeNull();

    click(row('c').querySelector('[data-testid="session-menu"]'));
    click(menuItem('删除'));
    click([...host.querySelectorAll('[role="alertdialog"] button')].find((b) => b.textContent === '删除')!);
    expect(p.onDelete).toHaveBeenCalledWith('c');
  });

  it('shows a problem being sent, loading and empty states', () => {
    act(() => root.render(<Sidebar {...props({ sessions: [], sending: '如图，在四棱锥' })} />));
    expect(host.querySelector('.sending')?.textContent).toContain('上传中');
    act(() => root.render(<Sidebar {...props({ sessions: [], query: 'x' })} />));
    expect(host.querySelector('.sb-empty')?.textContent).toBe('没有找到');
    act(() => root.render(<Sidebar {...props({ sessions: null })} />));
    expect(host.querySelector('.sb-empty')?.textContent).toBe('加载中…');
  });
});
