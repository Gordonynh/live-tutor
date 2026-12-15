// The learner switch (LearnerSwitch.tsx): invisible with only the default learner; with two it names the current one,
// lists both, says that switching has no password, and switching writes lt.learner and the other learner's preferences.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Learner } from '@lt/contracts';
import { byTid, click, flush, mockFetch } from '../library/testkit';
import { LEARNER_KEY } from './api';
import { LearnerSwitch, initial, useLearners, type UseLearners } from './LearnerSwitch';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const A: Learner = { id: 'lr0000000000aa', name: '我', default: true, created_at: 1, updated_at: 1, prefs: { speed: 1.25 } };
const B: Learner = { id: 'lr0000000000bb', name: '小明', created_at: 2, updated_at: 2, prefs: {} };

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  localStorage.clear();
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

function Harness({ onSwitched, out }: { onSwitched: () => void; out: { l?: UseLearners } }) {
  const l = useLearners(onSwitched);
  out.l = l;
  return l.list && l.current ? <LearnerSwitch list={l.list} current={l.current} onSwitch={l.switchTo} onManage={() => {}} /> : null;
}

describe('LearnerSwitch', () => {
  it('hidden with one learner', async () => {
    mockFetch([['GET', /\/api\/learners$/, () => ({ json: [A] })]]);
    const out: { l?: UseLearners } = {};
    act(() => root.render(<Harness onSwitched={() => {}} out={out} />));
    await flush();
    expect(out.l!.current!.id).toBe(A.id);
    expect(localStorage.getItem(LEARNER_KEY)).toBe(A.id);
    expect(localStorage.getItem('lt.pref.speed')).toBe('1.25');
    expect(host.innerHTML).toBe('');
  });
  it('with two: switch writes lt.learner and the preferences, then reloads', async () => {
    mockFetch([['GET', /\/api\/learners$/, () => ({ json: [A, B] })]]);
    const onSwitched = vi.fn();
    act(() => root.render(<Harness onSwitched={onSwitched} out={{}} />));
    await flush();
    const sw = byTid(host, 'learner-switch');
    expect(sw.textContent).toContain('我');
    click(sw);
    expect(host.querySelector('.lr-remark')!.textContent).toContain('切换不设密码');
    const item = [...host.querySelectorAll('[role=menuitemradio]')].find((b) => b.textContent?.includes('小明'))!;
    click(item);
    expect(localStorage.getItem(LEARNER_KEY)).toBe(B.id);
    expect(localStorage.getItem('lt.pref.speed')).toBeNull();
    expect(onSwitched).toHaveBeenCalledOnce();
  });
  it('a tutor without the learner API: nothing, and no error', async () => {
    mockFetch([]);
    const out: { l?: UseLearners } = {};
    act(() => root.render(<Harness onSwitched={() => {}} out={out} />));
    await flush();
    expect(out.l!.available).toBe(false);
    expect(out.l!.list).toBeNull();
  });
  it('initial', () => {
    expect(initial(' 小明')).toBe('小');
    expect(initial('')).toBe('?');
  });
});
