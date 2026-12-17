// The knowledge point's detail (Objective.tsx), v1.4 (WP14-4, docs/V14-ARCH.md §1.3, §5.3): 「给这个知识点出几道题」
// makes a practice session on the point (`point_ref`, the point's name as the topic) and opens it.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Objective } from './Objective';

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
  vi.restoreAllMocks();
});

const REPORT = { id: 'kp1', name: '等差数列求和', type: 'procedure', module_name: '数列', status: 'learning', mastered: false, mastery: 0.4, threshold: 0.8, correct_count: 1, attempts: [] };
const flush = (): Promise<void> => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

describe('Objective: practice on this point', () => {
  it('「给这个知识点出几道题」 → a practice session with point_ref, then it opens', async () => {
    const posts: [string, unknown][] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
      const u = String(url);
      if (init?.method === 'POST') posts.push([u, JSON.parse(String(init.body))]);
      if (u.includes('/objectives/')) return new Response(JSON.stringify({ objective: REPORT }));
      if (u === '/api/sessions') return new Response(JSON.stringify({ id: 'sp7', title: '', status: 'practice', created_at: 1, updated_at: 1 }));
      return new Response('', { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
    });
    const open = vi.fn();
    act(() => root.render(<Objective pathId="mp1" kpId="kp1" revision={0} busy={false} onClose={() => {}} onChanged={() => {}} openSession={open} />));
    await flush();
    const btn = host.querySelector<HTMLButtonElement>('[data-testid="objective-practice"]')!;
    expect(btn.textContent).toBe('给这个知识点出几道题');
    await act(async () => btn.click());
    await flush();
    expect(posts).toEqual([
      ['/api/sessions', { mode: 'practice', title: '等差数列求和 · 练习' }],
      ['/api/sessions/sp7/turns', { practice: { mode: 'custom', topic: '等差数列求和', point_ref: { path_id: 'mp1', point_id: 'kp1' }, count: 5 } }],
    ]);
    expect(open).toHaveBeenCalledWith('sp7');
  });
});
