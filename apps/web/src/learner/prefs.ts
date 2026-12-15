// Playback preferences, one set per learner (docs/V10-ARCH.md §5.3). The server keeps them in `learners.prefs_json`
// (`LearnerPrefs`); the page keeps working from its local `lt.pref.*` keys (lesson/prefs.ts reads them on every open,
// offline too), which now hold the *current learner's* copy:
//
//   LearnerPrefs.speed            lt.pref.speed           1 | 1.25 | 1.5
//   LearnerPrefs.read_first       lt.pref.readFirst       "1" | "0"
//   LearnerPrefs.volume           lt.pref.volume          0 … 1
//   LearnerPrefs.poll_wait_scale  lt.pref.pollWaitScale   factor on a poll's wait (the result capped at 90 s)
//
// A key that is absent is the page default (`null` in LearnerPrefs). `lt.pref.syncMs` and `lt.pref.theme` stay per
// browser (they belong to the speakers and the screen, not to the person).
//
// - first start (no `lt.learner.migrated`): the browser-wide keys of v0.9 become the default learner's preferences when
//   the server has none for it yet;
// - every start: the current learner's server copy is written to the keys, unless a change made here could not be
//   saved (`lt.learner.dirty` names the learner): then the local copy goes up instead;
// - a change on the page (speed, volume, 「先读一遍题目」): `pushPrefs` sends the whole set, debounced;
// - switching learner: the keys get the new learner's copy (its absent fields: the page defaults).
import type { Adjustment, Learner, LearnerPrefs } from '@lt/contracts';
import { PREF_KEYS, READ_FIRST_KEY, toSpeed, toVolume } from '../lesson/prefs';
import { learnersApi, pageStore, readLearnerId, resolveLearner, writeLearnerId, type Store } from './api';

export const POLL_WAIT_KEY = 'lt.pref.pollWaitScale';
export const MIGRATED_KEY = 'lt.learner.migrated';
export const DIRTY_KEY = 'lt.learner.dirty';
/** a poll's wait never grows past this by the scale (§5.3) */
export const POLL_WAIT_CAP_MS = 90_000;
const SCALE_MIN = 0.5;
const SCALE_MAX = 3;
const PUSH_DELAY_MS = 500;

type Field = keyof LearnerPrefs;
const FIELDS: Field[] = ['speed', 'read_first', 'volume', 'poll_wait_scale'];
const KEY: Record<Field, string> = { speed: PREF_KEYS.speed, read_first: READ_FIRST_KEY, volume: PREF_KEYS.volume, poll_wait_scale: POLL_WAIT_KEY };

function get(store: Store | null, key: string): string | null {
  try {
    return store?.getItem(key) ?? null;
  } catch {
    return null;
  }
}
function set(store: Store | null, key: string, value: string | null): void {
  try {
    if (value === null) store?.removeItem(key);
    else store?.setItem(key, value);
  } catch {
    /* blocked storage: this page only */
  }
}

export function toScale(v: unknown): number | null {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN;
  if (!Number.isFinite(n)) return null;
  return Math.round(Math.min(SCALE_MAX, Math.max(SCALE_MIN, n)) * 100) / 100;
}

/** The preferences the local keys hold (absent or unreadable: null). */
export function readLocalPrefs(store: Store | null = pageStore()): LearnerPrefs {
  const raw = (f: Field): string | null => get(store, KEY[f]);
  const speed = raw('speed');
  const read = raw('read_first');
  const volume = raw('volume');
  return {
    speed: speed === null ? null : toSpeed(speed),
    read_first: read === '1' ? true : read === '0' ? false : null,
    volume: volume === null ? null : toVolume(volume),
    poll_wait_scale: toScale(raw('poll_wait_scale')),
  };
}

/** Writes a learner's preferences to the local keys; a null field removes its key (the page default). */
export function writeLocalPrefs(p: LearnerPrefs | null | undefined, store: Store | null = pageStore()): void {
  const v = p ?? {};
  set(store, KEY.speed, v.speed == null ? null : String(toSpeed(v.speed)));
  set(store, KEY.read_first, v.read_first == null ? null : v.read_first ? '1' : '0');
  set(store, KEY.volume, v.volume == null ? null : String(toVolume(v.volume)));
  const s = toScale(v.poll_wait_scale);
  set(store, KEY.poll_wait_scale, s === null ? null : String(s));
}

export const isEmpty = (p: LearnerPrefs | null | undefined): boolean => !p || FIELDS.every((f) => p[f] == null);
export const samePrefs = (a: LearnerPrefs | null | undefined, b: LearnerPrefs | null | undefined): boolean =>
  FIELDS.every((f) => (a?.[f] ?? null) === (b?.[f] ?? null));

/** The factor of `lt.pref.pollWaitScale`; 1 without one. */
export function readPollWaitScale(store: Store | null = pageStore()): number {
  return toScale(get(store, POLL_WAIT_KEY)) ?? 1;
}

/** A poll's wait with the learner's factor: never shorter than given, longer only up to 90 s. */
export function scaledWait(waitMs: number, scale: number = readPollWaitScale()): number {
  if (!(scale > 1) || waitMs >= POLL_WAIT_CAP_MS) return waitMs;
  return Math.min(POLL_WAIT_CAP_MS, Math.round(waitMs * scale));
}

export interface LearnerApi {
  patch: (lid: string, body: { prefs: LearnerPrefs }) => Promise<Learner>;
}

/**
 * Settles the page's learner at start: picks the current one (`lt.learner`, else the default), moves the v0.9 keys to
 * the default learner once, and brings the local keys and the server copy together. Returns the list with the
 * learners it changed, and the current one.
 */
export async function settleLearner(list: Learner[], store: Store | null = pageStore(), api: LearnerApi = learnersApi): Promise<{ list: Learner[]; current: Learner | null }> {
  const current = resolveLearner(list, readLearnerId(store));
  if (!current) return { list, current: null };
  writeLearnerId(current.id, store);
  const replace = (l: Learner): void => {
    list = list.map((x) => (x.id === l.id ? l : x));
  };
  const local = readLocalPrefs(store);
  if (get(store, MIGRATED_KEY) !== '1') {
    const def = list.find((l) => l.default) ?? current;
    if (isEmpty(def.prefs) && !isEmpty(local)) {
      try {
        replace(await api.patch(def.id, { prefs: local }));
      } catch {
        return { list, current }; // try again next start; the keys keep working meanwhile
      }
    }
    set(store, MIGRATED_KEY, '1');
  }
  const now = list.find((l) => l.id === current.id) ?? current;
  if (get(store, DIRTY_KEY) === now.id) {
    try {
      replace(await api.patch(now.id, { prefs: local }));
      set(store, DIRTY_KEY, null);
    } catch {
      /* still offline: keep the local copy */
    }
  } else if (!samePrefs(now.prefs, local)) writeLocalPrefs(now.prefs, store);
  return { list, current: list.find((l) => l.id === current.id) ?? now };
}

/** Switches the page to another learner: `lt.learner` and the local keys (the caller reloads the page's data). */
export function switchLearner(to: Learner, store: Store | null = pageStore()): void {
  writeLearnerId(to.id, store);
  set(store, DIRTY_KEY, null);
  writeLocalPrefs(to.prefs, store);
}

let pushTimer: ReturnType<typeof setTimeout> | null = null;
/** the promise of the push a newer change superseded: resolved when that newer one is done */
let pushWaiting: (() => void)[] = [];

/**
 * Saves the local keys as the current learner's preferences (after the page changed one), debounced. A failure marks
 * the learner dirty: the next start sends the local copy again.
 */
export function pushPrefs(store: Store | null = pageStore(), api: LearnerApi = learnersApi, delay = PUSH_DELAY_MS): Promise<void> {
  const lid = readLearnerId(store);
  if (!lid) return Promise.resolve();
  if (pushTimer) clearTimeout(pushTimer);
  return new Promise((done) => {
    pushWaiting.push(done);
    pushTimer = setTimeout(() => {
      pushTimer = null;
      const waiting = pushWaiting;
      pushWaiting = [];
      api
        .patch(lid, { prefs: readLocalPrefs(store) })
        .then(() => {
          if (get(store, DIRTY_KEY) === lid) set(store, DIRTY_KEY, null);
        })
        .catch(() => set(store, DIRTY_KEY, lid))
        .finally(() => waiting.forEach((f) => f()));
    }, delay);
  });
}

// ---------------------------------------------------------------- the adjustments of §5.3
//
// The tutor reports an adjustment (`LearnerOverview.adjustments`) when the learner's habits call for it; the page
// applies it:
//  - `poll_wait` (many polls timed out): on by itself (`poll_wait_scale` 1.5), unless the learner turned it off;
//  - `read_first` (the read stanza skipped again and again while 「先读一遍题目」 is on): asked once on the home card,
//    changed only on 「好」.
// What the learner turned off or declined is remembered per learner in this browser (`lt.learner.declined.<id>`), so
// neither comes back by itself. Whether one is in effect is read from the preferences, not from the report.

export const DECLINED_PREFIX = 'lt.learner.declined.';
export const POLL_WAIT_SCALE = 1.5;

/** The adjustment is in effect with these preferences (read_first: the read stanza is skipped, the page default). */
export function adjustmentOn(key: string, prefs: LearnerPrefs | null | undefined): boolean {
  if (key === 'read_first') return prefs?.read_first !== true;
  if (key === 'poll_wait') return (prefs?.poll_wait_scale ?? 1) > 1;
  return false;
}

/** The preferences with an adjustment switched on or off; null for a key the page does not know. */
export function withAdjustment(key: string, on: boolean, prefs: LearnerPrefs | null | undefined): LearnerPrefs | null {
  const p = prefs ?? {};
  if (key === 'read_first') return { ...p, read_first: !on };
  if (key === 'poll_wait') return { ...p, poll_wait_scale: on ? POLL_WAIT_SCALE : null };
  return null;
}

export function declined(lid: string, store: Store | null = pageStore()): Set<string> {
  return new Set((get(store, DECLINED_PREFIX + lid) ?? '').split(',').filter(Boolean));
}

/** Remembers that the learner turned an adjustment off (or declined it), or on again. */
export function setDeclined(lid: string, key: string, off: boolean, store: Store | null = pageStore()): void {
  const s = declined(lid, store);
  if (off) s.add(key);
  else s.delete(key);
  set(store, DECLINED_PREFIX + lid, s.size ? [...s].join(',') : null);
}

/** The adjustments to apply by themselves now (not in effect, not turned off): only `poll_wait`. */
export function autoAdjustments(learner: Learner, adjustments: readonly Adjustment[] | null | undefined, store: Store | null = pageStore()): LearnerPrefs | null {
  const off = declined(learner.id, store);
  let prefs: LearnerPrefs | null = null;
  for (const a of adjustments ?? [])
    if (a.key === 'poll_wait' && !off.has(a.key) && !adjustmentOn(a.key, prefs ?? learner.prefs)) prefs = withAdjustment(a.key, true, prefs ?? learner.prefs);
  return prefs;
}

/** The adjustment the home card asks about (once): `read_first` while the read stanza is still read first. */
export function adjustmentToAsk(learner: Learner, adjustments: readonly Adjustment[] | null | undefined, store: Store | null = pageStore()): Adjustment | null {
  const off = declined(learner.id, store);
  return (adjustments ?? []).find((a) => a.key === 'read_first' && !off.has(a.key) && !adjustmentOn(a.key, learner.prefs)) ?? null;
}

/** Saves a learner's preferences; the local keys follow when it is the page's learner. */
export async function savePrefs(learner: Learner, prefs: LearnerPrefs, store: Store | null = pageStore(), api: LearnerApi = learnersApi): Promise<Learner> {
  const l = await api.patch(learner.id, { prefs });
  if (readLearnerId(store) === learner.id) writeLocalPrefs(l.prefs, store);
  return l;
}
