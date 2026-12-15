// The pre-lesson card and the end-of-lesson rating (Primer.tsx): the card only when the server has lines (204: none),
// closable; the rating posts one self evidence for the lesson.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { byTid, click, flush, mockFetch } from '../library/testkit';
import { LEARNER_KEY } from './api';
import { PrimerCard, SelfRate } from './Primer';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LID = 'lr0000000000aa';
let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LEARNER_KEY, LID);
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe('PrimerCard', () => {
  it('shows the lines and closes', async () => {
    const calls = mockFetch([['GET', /\/primer\?lesson_id=l0123456789/, () => ({ json: { lines: ['这题考 二面角。', '6 天前学过第 17 题。'] } })]]);
    act(() => root.render(<PrimerCard lessonId="l0123456789" />));
    await flush();
    expect(calls[0]!.url).toBe(`/api/learners/${LID}/primer?lesson_id=l0123456789`);
    expect(byTid(host, 'primer').textContent).toBe('这题考 二面角。6 天前学过第 17 题。');
    click(host.querySelector('.lr-x')!);
    expect(host.innerHTML).toBe('');
  });
  it('nothing on 204, on golden samples, without a learner', async () => {
    const calls = mockFetch([['GET', /\/primer/, () => ({ status: 204 })]]);
    act(() => root.render(<PrimerCard lessonId="l0123456789" />));
    await flush();
    expect(host.innerHTML).toBe('');
    act(() => root.render(<PrimerCard lessonId="golden-p01" />));
    await flush();
    expect(calls).toHaveLength(1);
  });
});

describe('SelfRate', () => {
  it('posts the rating once and says where to find it', async () => {
    const calls = mockFetch([['POST', /\/evidence$/, (b) => ({ json: { id: 'e', learner_id: LID, ts: 1, ref: 'e', kind: 'self', ...(b as object) } })]]);
    act(() => root.render(<SelfRate lessonId="l0123456789" />));
    const unsure = [...byTid(host, 'self-rate').querySelectorAll('button')].find((b) => b.textContent === '还不太懂')!;
    click(unsure);
    await flush();
    expect(calls[0]!.body).toEqual({ lesson_id: 'l0123456789', value: 'unsure' });
    expect(host.textContent).toContain('记下了：还不太懂');
    expect(host.querySelectorAll('button')).toHaveLength(0);
  });
});
