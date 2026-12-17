// The learner id, the X-Learner header and the per-learner preferences (api.ts, prefs.ts; docs/V10-ARCH.md §3.3,
// §5.3): the v0.9 `lt.pref.*` keys move to the default learner once, the server copy wins at start unless a change
// could not be saved, switching writes the other learner's copy (absent fields: the page defaults).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Learner, LearnerPrefs } from '@lt/contracts';
import { LEARNER_HEADER, LEARNER_KEY, basisText, dueText, evidenceText, installLearnerHeader, isApiUrl, learnerHeaders, readLearnerId, resolveLearner, type Store } from './api';
import { DIRTY_KEY, MIGRATED_KEY, POLL_WAIT_KEY, adjustmentOn, adjustmentToAsk, autoAdjustments, declined, pushPrefs, setDeclined, withAdjustment, readLocalPrefs, scaledWait, settleLearner, switchLearner, writeLocalPrefs } from './prefs';

const A = 'lr0000000000aa';
const B = 'lr0000000000bb';
const learner = (id: string, over: Partial<Learner> = {}): Learner => ({ id, name: id === A ? '我' : '小明', default: id === A, created_at: 1, updated_at: 1, prefs: {}, ...over });

function memStore(init: Record<string, string> = {}): Store & { map: Map<string, string> } {
  const map = new Map(Object.entries(init));
  return { map, getItem: (k) => map.get(k) ?? null, setItem: (k, v) => void map.set(k, String(v)), removeItem: (k) => void map.delete(k) };
}

function fakeApi(fail = false) {
  const calls: { lid: string; prefs: LearnerPrefs }[] = [];
  return {
    calls,
    patch: async (lid: string, body: { prefs: LearnerPrefs }): Promise<Learner> => {
      calls.push({ lid, prefs: body.prefs });
      if (fail) throw new Error('offline');
      return learner(lid, { prefs: body.prefs });
    },
  };
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('learner id and header', () => {
  it('reads only well-formed ids; the header only with one', () => {
    const s = memStore({ [LEARNER_KEY]: 'nope' });
    expect(readLearnerId(s)).toBeNull();
    expect(learnerHeaders(s)).toEqual({});
    s.setItem(LEARNER_KEY, B);
    expect(learnerHeaders(s)).toEqual({ [LEARNER_HEADER]: B });
  });
  it('same-origin /api URLs only', () => {
    expect(isApiUrl('/api/sessions', 'http://x')).toBe(true);
    expect(isApiUrl('http://x/api/library/questions/1/open', 'http://x')).toBe(true);
    expect(isApiUrl('http://y/api/sessions', 'http://x')).toBe(false);
    expect(isApiUrl('/lessons/p01/lesson.json', 'http://x')).toBe(false);
  });
  it('installLearnerHeader adds the header to /api requests that lack it, once', async () => {
    const seen: (string | null)[] = [];
    const target = { fetch: (async (_u: RequestInfo | URL, init?: RequestInit) => (seen.push(new Headers(init?.headers).get(LEARNER_HEADER)), new Response('{}'))) as typeof fetch };
    installLearnerHeader(target);
    installLearnerHeader(target); // idempotent
    await target.fetch('/api/sessions');
    localStorage.setItem(LEARNER_KEY, B);
    await target.fetch('/api/sessions');
    await target.fetch('/api/sessions', { headers: { [LEARNER_HEADER]: A } });
    await target.fetch('/fixtures/x.json');
    expect(seen).toEqual([null, B, A, null]);
  });
  it('resolveLearner: lt.learner when listed, else the default', () => {
    const list = [learner(B), learner(A)];
    expect(resolveLearner(list, B)!.id).toBe(B);
    expect(resolveLearner(list, 'lr000000000099')!.id).toBe(A);
    expect(resolveLearner([], null)).toBeNull();
  });
});

describe('local keys', () => {
  it('reads and writes the four fields; null removes the key', () => {
    const s = memStore({ 'lt.pref.speed': '1.25', 'lt.pref.readFirst': '1', 'lt.pref.volume': '0.42', [POLL_WAIT_KEY]: 'x' });
    expect(readLocalPrefs(s)).toEqual({ speed: 1.25, read_first: true, volume: 0.4, poll_wait_scale: null });
    writeLocalPrefs({ speed: null, read_first: false, volume: 0.5, poll_wait_scale: 1.5 }, s);
    expect(Object.fromEntries(s.map)).toEqual({ 'lt.pref.readFirst': '0', 'lt.pref.volume': '0.5', [POLL_WAIT_KEY]: '1.5' });
    writeLocalPrefs(null, s);
    expect(s.map.size).toBe(0);
  });
  it('scaledWait: only longer, capped at 90 s', () => {
    expect(scaledWait(20_000, 1)).toBe(20_000);
    expect(scaledWait(20_000, 1.5)).toBe(30_000);
    expect(scaledWait(80_000, 1.5)).toBe(90_000);
    expect(scaledWait(120_000, 2)).toBe(120_000);
    expect(scaledWait(20_000, 0.5)).toBe(20_000);
  });
});

describe('settleLearner', () => {
  it('first start: the v0.9 keys become the default learner’s, once', async () => {
    const s = memStore({ 'lt.pref.speed': '1.5', 'lt.pref.readFirst': '1' });
    const api = fakeApi();
    const r = await settleLearner([learner(A)], s, api);
    expect(r.current!.id).toBe(A);
    expect(s.getItem(LEARNER_KEY)).toBe(A);
    expect(api.calls).toEqual([{ lid: A, prefs: { speed: 1.5, read_first: true, volume: null, poll_wait_scale: null } }]);
    expect(r.list[0]!.prefs!.speed).toBe(1.5);
    expect(s.getItem(MIGRATED_KEY)).toBe('1');
    // the next start does not migrate again; the server copy is the keys' copy
    await settleLearner(r.list, s, api);
    expect(api.calls).toHaveLength(1);
  });
  it('does not overwrite preferences the server already has; the server copy wins', async () => {
    const s = memStore({ 'lt.pref.speed': '1.5' });
    const api = fakeApi();
    await settleLearner([learner(A, { prefs: { volume: 0.3 } })], s, api);
    expect(api.calls).toEqual([]);
    expect(readLocalPrefs(s)).toEqual({ speed: null, read_first: null, volume: 0.3, poll_wait_scale: null });
  });
  it('a change that could not be saved goes up at the next start', async () => {
    const s = memStore({ [LEARNER_KEY]: B, [MIGRATED_KEY]: '1', [DIRTY_KEY]: B, 'lt.pref.volume': '0.6' });
    const api = fakeApi();
    const r = await settleLearner([learner(A), learner(B, { prefs: { volume: 1 } })], s, api);
    expect(r.current!.id).toBe(B);
    expect(api.calls).toEqual([{ lid: B, prefs: { speed: null, read_first: null, volume: 0.6, poll_wait_scale: null } }]);
    expect(s.getItem(DIRTY_KEY)).toBeNull();
  });
  it('a stale lt.learner falls back to the default learner', async () => {
    const s = memStore({ [LEARNER_KEY]: 'lr000000000099', [MIGRATED_KEY]: '1' });
    const r = await settleLearner([learner(A), learner(B)], s, fakeApi());
    expect(r.current!.id).toBe(A);
    expect(s.getItem(LEARNER_KEY)).toBe(A);
  });
});

describe('switching and saving', () => {
  it('switchLearner writes the other learner’s copy (defaults where it has none)', () => {
    const s = memStore({ [LEARNER_KEY]: A, 'lt.pref.speed': '1.25', 'lt.pref.readFirst': '1', 'lt.pref.syncMs': '40' });
    switchLearner(learner(B, { prefs: {} }), s);
    expect(s.getItem(LEARNER_KEY)).toBe(B);
    expect(readLocalPrefs(s)).toEqual({ speed: null, read_first: null, volume: null, poll_wait_scale: null });
    expect(s.getItem('lt.pref.syncMs')).toBe('40'); // per browser, not per person
  });
  it('pushPrefs sends the whole set, debounced; a failure marks the learner dirty', async () => {
    vi.useFakeTimers();
    const s = memStore({ [LEARNER_KEY]: B, 'lt.pref.speed': '1.25' });
    const api = fakeApi();
    void pushPrefs(s, api, 100);
    s.setItem('lt.pref.volume', '0.5');
    const p = pushPrefs(s, api, 100);
    await vi.advanceTimersByTimeAsync(150);
    await p;
    expect(api.calls).toEqual([{ lid: B, prefs: { speed: 1.25, read_first: null, volume: 0.5, poll_wait_scale: null } }]);
    const bad = fakeApi(true);
    const q = pushPrefs(s, bad, 10);
    await vi.advanceTimersByTimeAsync(20);
    await q;
    expect(s.getItem(DIRTY_KEY)).toBe(B);
  });
});

describe('texts', () => {
  it('basis, due and evidence lines', () => {
    expect(basisText(1)).toBe('根据 1 次记录，还说不准');
    expect(basisText(4)).toBe('根据 4 次记录');
    expect(dueText(1000, 1000)).toBe('今天');
    expect(dueText(1000 + 3 * 86400, 1000)).toBe('3 天后');
    expect(dueText(null)).toBe('—');
    const base = { id: 'e', learner_id: A, ts: 1, ref: 'x' };
    expect(evidenceText({ ...base, kind: 'self', value: 'unsure' })).toBe('自评：还不太懂');
    expect(evidenceText({ ...base, kind: 'check', poll_id: 'p', poll_kind: 'choice', outcome: 'right', tries: 2, stanza_kind: 'solve' })).toBe('在求解段检查题：答对（第 2 次）');
    expect(evidenceText({ ...base, kind: 'ask', turn: 1, mode: 'typed', stanza_kind: 'idea', words: '为什么' })).toBe('在思路段打字提问：「为什么」');
    expect(evidenceText({ ...base, kind: 'play', finished: false, replays: 1, read_skipped: true, rate: 1.25 })).toBe('没听完，回放 1 次，跳过读题，1.25 倍速');
  });
});

describe('adjustments (§5.3)', () => {
  const adj = (key: string) => ({ key, text: '', because: '', on: false });
  it('in effect from the preferences; switching sets the field', () => {
    expect(adjustmentOn('read_first', {})).toBe(true); // the page default skips the read stanza
    expect(adjustmentOn('read_first', { read_first: true })).toBe(false);
    expect(adjustmentOn('poll_wait', { poll_wait_scale: 1.5 })).toBe(true);
    expect(withAdjustment('read_first', true, { speed: 1.25 })).toEqual({ speed: 1.25, read_first: false });
    expect(withAdjustment('poll_wait', false, { poll_wait_scale: 1.5 })).toEqual({ poll_wait_scale: null });
    expect(withAdjustment('other', true, {})).toBeNull();
  });
  it('poll_wait applies by itself unless turned off; read_first is asked while the read stanza is read', () => {
    const s = memStore();
    const me = learner(A, { prefs: { read_first: true } });
    expect(autoAdjustments(me, [adj('poll_wait'), adj('read_first')], s)).toEqual({ read_first: true, poll_wait_scale: 1.5 });
    expect(autoAdjustments(learner(A, { prefs: { poll_wait_scale: 1.5 } }), [adj('poll_wait')], s)).toBeNull();
    expect(adjustmentToAsk(me, [adj('poll_wait'), adj('read_first')], s)?.key).toBe('read_first');
    expect(adjustmentToAsk(learner(A), [adj('read_first')], s)).toBeNull();
    setDeclined(A, 'poll_wait', true, s);
    setDeclined(A, 'read_first', true, s);
    expect(autoAdjustments(me, [adj('poll_wait')], s)).toBeNull();
    expect(adjustmentToAsk(me, [adj('read_first')], s)).toBeNull();
    expect(declined(B, s).size).toBe(0);
    setDeclined(A, 'poll_wait', false, s);
    expect([...declined(A, s)]).toEqual(['read_first']);
  });
});
