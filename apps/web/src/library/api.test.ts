// Library URLs, file checks and the event stream (api.ts, events.ts).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PREP_TEXT, classify, isLibraryPath, naturalCompare, prepOf, readRoute, routeUrl } from './api';
import { EVENTS_URL, subscribeLibrary } from './events';
import { FakeES } from './testkit';

afterEach(() => vi.unstubAllGlobals());

describe('routes', () => {
  it('reads /library, /library/<id> and ?q=', () => {
    expect(readRoute({ pathname: '/library', search: '' })).toEqual({ paper: null, question: null });
    expect(readRoute({ pathname: '/library/pp0123456789ab/', search: '?q=42&mic=0' })).toEqual({ paper: 'pp0123456789ab', question: 42 });
    expect(readRoute({ pathname: '/library', search: '?q=abc' }).question).toBeNull();
  });
  it('builds URLs keeping the page parameters, dropping the chat ones', () => {
    expect(routeUrl({ paper: 'pp1', question: 7 }, '?s=s1&lesson=p01&mic=0&q=3')).toBe('/library/pp1?mic=0&q=7');
    expect(routeUrl({ paper: null, question: null }, '?voice=local&q=2')).toBe('/library?voice=local');
  });
  it('isLibraryPath', () => {
    expect(['/library', '/library/', '/library/pp1'].map(isLibraryPath)).toEqual([true, true, true]);
    expect(['/', '/librarything', '/settings'].map(isLibraryPath)).toEqual([false, false, false]);
  });
});

describe('files and badges', () => {
  it('classify by type or extension, with the caps', () => {
    expect(classify({ name: 'a.PDF', type: '', size: 1 })).toEqual({ kind: 'pdf' });
    expect(classify({ name: 'a.heic', type: '', size: 1 })).toEqual({ kind: 'photo' });
    expect(classify({ name: 'a.jpg', type: 'image/jpeg', size: 41 * 1024 * 1024 })).toEqual({ error: '超过 40 MB' });
  });
  it('natural order', () => {
    expect(['p10', 'p2', 'p1'].sort(naturalCompare)).toEqual(['p1', 'p2', 'p10']);
  });
  it('lesson status → badge', () => {
    expect([prepOf('ready'), prepOf('failed'), prepOf('tts'), prepOf(null)].map((p) => PREP_TEXT[p])).toEqual(['可以听', '失败', '备课中', '未备']);
  });
});

describe('subscribeLibrary', () => {
  it('one stream, named events parsed, live state reported, closed on demand', () => {
    FakeES.all = [];
    vi.stubGlobal('EventSource', FakeES);
    const onImport = vi.fn();
    const onQuestion = vi.fn();
    const live = vi.fn();
    const close = subscribeLibrary({ onImport, onQuestion }, live);
    expect(FakeES.all.map((e) => e.url)).toEqual([EVENTS_URL]);
    FakeES.open(EVENTS_URL);
    expect(live).toHaveBeenLastCalledWith(true);
    FakeES.emit(EVENTS_URL, 'import', { batch_id: 'ib1', ord: 0, state: 'running', pages_done: 1, pages_total: 2, questions: 0 });
    FakeES.emit(EVENTS_URL, 'question', { id: 3, prep: 'ready' });
    FakeES.emit(EVENTS_URL, 'paper', { id: 'pp1' }); // no handler: ignored
    expect(onImport.mock.calls[0]![0].pages_total).toBe(2);
    expect(onQuestion).toHaveBeenCalledWith({ id: 3, prep: 'ready' });
    FakeES.all[0]!.onerror?.();
    expect(live).toHaveBeenLastCalledWith(false);
    close();
    expect(FakeES.all[0]!.readyState).toBe(2);
  });
});
