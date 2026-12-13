// The chat client's pure parts (ChatApp.tsx): which sessions became ready meanwhile, the tab title.
import type { ChatSession, ChatStatus } from '@lt/contracts';
import { describe, expect, it } from 'vitest';
import { APP_TITLE, newlyReady, tabTitle } from './ChatApp';
import { canStart, readReadFirst, startStanza, writeReadFirst } from '../lesson/prefs';

const S = (id: string, status: ChatStatus): ChatSession => ({ id, title: id, lesson_id: null, pinned: false, created_at: 0, updated_at: 0, status });

describe('newlyReady', () => {
  it('names sessions that went from preparing to ready, except the open one and ones seen for the first time', () => {
    const before = new Map<string, ChatStatus>([
      ['a', 'preparing'],
      ['b', 'preparing'],
      ['c', 'ready'],
      ['d', 'preparing'],
    ]);
    const after = [S('a', 'ready'), S('b', 'ready'), S('c', 'ready'), S('d', 'failed'), S('e', 'ready')];
    expect(newlyReady(before, after, 'b')).toEqual(['a']);
    expect(newlyReady(new Map(), after, null)).toEqual([]);
    // c was ready in this page before, is prepared again because a new session shares its lesson: not news
    expect(newlyReady(new Map([['c', 'preparing']]), after, null, new Set(['c']))).toEqual([]);
  });
});

describe('tabTitle', () => {
  it('counts what became ready', () => {
    expect(tabTitle(0)).toBe(APP_TITLE);
    expect(tabTitle(2)).toBe(`(2) ${APP_TITLE}`);
  });
});

describe('先读一遍题目 (lt.pref.readFirst)', () => {
  const store = (): Pick<Storage, 'getItem' | 'setItem'> => {
    const m = new Map<string, string>();
    return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v) };
  };
  it('is off by default and kept as "1" / "0"', () => {
    const s = store();
    expect(readReadFirst(s)).toBe(false);
    writeReadFirst(true, s);
    expect(readReadFirst(s)).toBe(true);
    expect(s.getItem('lt.pref.readFirst')).toBe('1');
    writeReadFirst(false, s);
    expect(readReadFirst(s)).toBe(false);
    expect(readReadFirst(null)).toBe(false);
  });
  it('starts after the reading stanza b0 unless it is wanted', () => {
    const st = [{ id: 'b0' }, { id: 'b1' }, { id: 'b2' }];
    expect(startStanza(st, false)).toBe('b1');
    expect(startStanza(st, true)).toBeNull();
    expect(startStanza([{ id: 'b0' }], false)).toBeNull(); // nothing after it yet
    expect(startStanza([{ id: 's1' }, { id: 's2' }], false)).toBeNull(); // no reading stanza
  });
  it('a streamed lesson waits for the stanza after b0 unless the reading is wanted', () => {
    expect(canStart([{ id: 'b0' }], false)).toBe(false);
    expect(canStart([{ id: 'b0' }], true)).toBe(true);
    expect(canStart([{ id: 'b0' }, { id: 'b1' }], false)).toBe(true);
    expect(canStart([{ id: 'b1' }], false)).toBe(true); // prep left the reading stanza out
    expect(canStart([], true)).toBe(false);
  });
});
