// Sidebar grouping of the sessions: pinned ones on top, then 今天 / 昨天 / 7 天内 / 更早 by last use.
//
// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Sources: web/lib/relative-time.ts (`getDayGroupKey`: local calendar days compared on a uniform UTC axis, so a 23- or
// 25-hour day at a daylight-saving change counts as one day), web/lib/session-organization.ts (pinned first, then by
// recency) and web/components/SessionList.tsx (buckets in order). Changes: a 「昨天」 bucket, a 「置顶」 group, Chinese
// labels, no i18n.
import type { ChatSession } from '@lt/contracts';

export type DayGroup = 'today' | 'yesterday' | 'week' | 'earlier';
export type GroupKey = 'pinned' | DayGroup;

export const GROUP_LABEL: Record<GroupKey, string> = {
  pinned: '置顶',
  today: '今天',
  yesterday: '昨天',
  week: '7 天内',
  earlier: '更早',
};

const ORDER: GroupKey[] = ['pinned', 'today', 'yesterday', 'week', 'earlier'];

/** `timestamp` in seconds; `now` in milliseconds (tests). */
export function dayGroup(timestamp: number, now: number = Date.now()): DayGroup {
  const today = new Date(now);
  const day = new Date(timestamp * 1000);
  // compare local calendar dates on a uniform UTC axis: a local day can have 23 or 25 hours
  const startOfToday = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  const startOfDay = Date.UTC(day.getFullYear(), day.getMonth(), day.getDate());
  const diff = Math.floor((startOfToday - startOfDay) / 86_400_000);
  if (diff <= 0) return 'today';
  if (diff === 1) return 'yesterday';
  if (diff < 7) return 'week';
  return 'earlier';
}

export interface SessionGroup {
  key: GroupKey;
  label: string;
  items: ChatSession[];
}

/** Pinned first, then by last use; empty groups are left out. */
export function groupSessions(sessions: readonly ChatSession[], now: number = Date.now()): SessionGroup[] {
  const sorted = [...sessions].sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.updated_at - a.updated_at || a.id.localeCompare(b.id));
  const buckets = new Map<GroupKey, ChatSession[]>();
  for (const s of sorted) {
    const key: GroupKey = s.pinned ? 'pinned' : dayGroup(s.updated_at, now);
    buckets.set(key, [...(buckets.get(key) ?? []), s]);
  }
  return ORDER.filter((k) => buckets.has(k)).map((key) => ({ key, label: GROUP_LABEL[key], items: buckets.get(key)! }));
}
