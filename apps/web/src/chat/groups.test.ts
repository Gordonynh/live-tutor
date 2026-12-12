// Sidebar grouping (groups.ts): local calendar days, daylight-saving changes, pinned on top.
//
// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/session-calendar-groups.test.ts (the daylight-saving cases: calendar days, not 24-hour spans).
// Changes: vitest instead of node:test, the 昨天 bucket, a pinned group.
import type { ChatSession } from '@lt/contracts';
import { afterEach, describe, expect, it } from 'vitest';
import { GROUP_LABEL, dayGroup, groupSessions } from './groups';

const TZ = process.env.TZ;
afterEach(() => {
  if (TZ === undefined) delete process.env.TZ;
  else process.env.TZ = TZ;
});
const sec = (iso: string): number => new Date(iso).getTime() / 1000;

describe('dayGroup', () => {
  it('today, yesterday, within 7 days, earlier by local calendar date', () => {
    process.env.TZ = 'Asia/Shanghai';
    const now = new Date('2026-12-12T09:00:00+08:00').getTime();
    expect(dayGroup(sec('2026-12-12T00:01:00+08:00'), now)).toBe('today');
    expect(dayGroup(sec('2026-12-12T23:59:00+08:00'), now)).toBe('today'); // a little in the future: still today
    expect(dayGroup(sec('2026-12-11T23:59:00+08:00'), now)).toBe('yesterday');
    expect(dayGroup(sec('2026-12-11T00:00:00+08:00'), now)).toBe('yesterday');
    expect(dayGroup(sec('2026-12-10T23:00:00+08:00'), now)).toBe('week');
    expect(dayGroup(sec('2026-12-06T12:00:00+08:00'), now)).toBe('week'); // 6 days
    expect(dayGroup(sec('2026-12-05T12:00:00+08:00'), now)).toBe('earlier'); // 7 days
  });

  it('counts calendar days across a spring daylight-saving change', () => {
    process.env.TZ = 'America/New_York';
    const now = new Date('2026-03-09T12:00:00-04:00').getTime();
    expect(dayGroup(sec('2026-03-08T12:00:00-04:00'), now)).toBe('yesterday');
    expect(dayGroup(sec('2026-03-07T12:00:00-05:00'), now)).toBe('week');
    expect(dayGroup(sec('2026-03-02T12:00:00-05:00'), now)).toBe('earlier');
    expect(dayGroup(sec('2026-03-03T12:00:00-05:00'), now)).toBe('week');
    expect(dayGroup(sec('2026-03-09T01:00:00-04:00'), now)).toBe('today');
  });
});

const s = (id: string, updated: number, pinned = false): ChatSession => ({ id, title: id, lesson_id: null, pinned, created_at: updated, updated_at: updated, status: 'ready' });

describe('groupSessions', () => {
  it('puts pinned sessions first, then the day groups newest first, and leaves empty groups out', () => {
    process.env.TZ = 'Asia/Shanghai';
    const now = new Date('2026-12-12T09:00:00+08:00').getTime();
    const groups = groupSessions(
      [s('old', sec('2026-11-01T10:00:00+08:00')), s('t1', sec('2026-12-12T08:00:00+08:00')), s('t2', sec('2026-12-12T08:30:00+08:00')), s('pin', sec('2026-10-01T10:00:00+08:00'), true), s('y', sec('2026-12-11T10:00:00+08:00'))],
      now,
    );
    expect(groups.map((g) => [g.key, g.label, g.items.map((x) => x.id)])).toEqual([
      ['pinned', '置顶', ['pin']],
      ['today', '今天', ['t2', 't1']],
      ['yesterday', '昨天', ['y']],
      ['earlier', '更早', ['old']],
    ]);
    expect(GROUP_LABEL.week).toBe('7 天内');
    expect(groupSessions([], now)).toEqual([]);
  });
});
