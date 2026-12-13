// Learner preferences (v0.6, docs/V05-ARCH.md §5.3, §5.5, §8; glossary §7): kept in localStorage under
// `lt.pref.*`, checked on every read. A missing, unreadable or out-of-range value gives the default, so a
// hand-edited or stale entry can never break the page. Nothing here leaves the browser.
//
//   lt.pref.speed   1 | 1.25 | 1.5    playback speed (a lesson package voiced for that speed, §5.5)
//   lt.pref.volume  0 … 1             tutor volume, step 0.05 (local only, the server never hears of it)
//   lt.pref.syncMs  −300 … 300        board-vs-sound offset in ms, step 10 (added to board readouts only,
//                                     never to the `pos` / `halt` reports, §5.3)

export const SPEEDS = [1, 1.25, 1.5] as const;
export type Speed = (typeof SPEEDS)[number];

export const SYNC_MIN = -300;
export const SYNC_MAX = 300;
export const SYNC_STEP = 10;
export const VOLUME_STEP = 0.05;

export interface Prefs {
  speed: Speed;
  volume: number;
  syncMs: number;
}

export const PREF_DEFAULTS: Prefs = { speed: 1, volume: 1, syncMs: 0 };

export const PREF_KEYS: Record<keyof Prefs, string> = {
  speed: 'lt.pref.speed',
  volume: 'lt.pref.volume',
  syncMs: 'lt.pref.syncMs',
};

/** The part of Storage used here (tests pass a Map-backed stub). */
export type PrefStore = Pick<Storage, 'getItem' | 'setItem'>;

function defaultStore(): PrefStore | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // storage blocked (privacy mode, sandboxed frame)
  }
}

/** A number written by hand ("1.25", " 1 ") or by us; anything else is NaN. */
function num(raw: string | null): number {
  if (raw === null || raw.trim() === '') return NaN;
  return Number(raw);
}

/** Only exactly one of SPEEDS; anything else is 1. */
export function toSpeed(v: unknown): Speed {
  const n = typeof v === 'number' ? v : typeof v === 'string' ? num(v) : NaN;
  return (SPEEDS as readonly number[]).includes(n) ? (n as Speed) : PREF_DEFAULTS.speed;
}

/** [0, 1] in steps of 0.05; NaN / Infinity give the default. */
export function toVolume(v: unknown): number {
  const n = typeof v === 'number' ? v : typeof v === 'string' ? num(v) : NaN;
  if (!Number.isFinite(n)) return PREF_DEFAULTS.volume;
  const c = Math.min(1, Math.max(0, n));
  return Number((Math.round(c / VOLUME_STEP) * VOLUME_STEP).toFixed(2));
}

/** [−300, 300] ms in steps of 10; NaN / Infinity give 0. */
export function toSyncMs(v: unknown): number {
  const n = typeof v === 'number' ? v : typeof v === 'string' ? num(v) : NaN;
  if (!Number.isFinite(n)) return PREF_DEFAULTS.syncMs;
  const r = Math.round(Math.min(SYNC_MAX, Math.max(SYNC_MIN, n)) / SYNC_STEP) * SYNC_STEP;
  return r === 0 ? 0 : r; // no −0
}

const CHECK: { [K in keyof Prefs]: (v: unknown) => Prefs[K] } = { speed: toSpeed, volume: toVolume, syncMs: toSyncMs };

export function readPref<K extends keyof Prefs>(name: K, store: PrefStore | null = defaultStore()): Prefs[K] {
  let raw: string | null = null;
  try {
    raw = store?.getItem(PREF_KEYS[name]) ?? null;
  } catch {
    raw = null;
  }
  return raw === null ? PREF_DEFAULTS[name] : CHECK[name](raw);
}

export function readPrefs(store: PrefStore | null = defaultStore()): Prefs {
  return { speed: readPref('speed', store), volume: readPref('volume', store), syncMs: readPref('syncMs', store) };
}

/** Stores the checked value and returns it (what was actually kept). */
export function writePref<K extends keyof Prefs>(name: K, value: unknown, store: PrefStore | null = defaultStore()): Prefs[K] {
  const v = CHECK[name](value);
  try {
    store?.setItem(PREF_KEYS[name], String(v));
  } catch {
    /* quota or blocked storage: the value still applies to this page */
  }
  return v;
}

/** "+40 ms", "−120 ms", "0 ms" (the menu's readout). */
export function syncLabel(ms: number): string {
  const v = toSyncMs(ms);
  return v > 0 ? `+${v} ms` : v < 0 ? `−${-v} ms` : '0 ms';
}

/** "1×", "1.25×". */
export function speedLabel(s: number): string {
  return `${s}×`;
}

// ---- chat client (docs/handoff/CHAT.md): 「先读一遍题目」. Lessons start with the reading stanza `b0` (读题, the problem read
// out line by line); off (the default) opens a lesson at the first stanza after it, the 审题 part that picks out only what
// matters: in the chat panel and on a direct `?lesson=` link, finished or still being prepared. Only "1" means on.
//
//   lt.pref.readFirst  "1" | "0"   read the problem aloud first

export const READ_FIRST_KEY = 'lt.pref.readFirst';

export function readReadFirst(store: PrefStore | null = defaultStore()): boolean {
  try {
    return store?.getItem(READ_FIRST_KEY) === '1';
  } catch {
    return false;
  }
}

export function writeReadFirst(on: boolean, store: PrefStore | null = defaultStore()): boolean {
  try {
    store?.setItem(READ_FIRST_KEY, on ? '1' : '0');
  } catch {
    /* blocked storage: applies to this page only */
  }
  return on;
}

/** The stanza a lesson starts at: after the reading stanza `b0` unless the learner wants it read first (null: the start). */
export function startStanza(stanzas: readonly { id: string }[], readFirst: boolean): string | null {
  if (readFirst || stanzas[0]?.id !== 'b0' || stanzas.length < 2) return null;
  return stanzas[1]!.id;
}

/** May a lesson still being prepared start playing with the stanzas it has so far? Not while all it has is the reading
 * stanza `b0` and the learner skips it: it starts with the stanza after `b0`, once that one is ready. */
export function canStart(stanzas: readonly { id: string }[], readFirst: boolean): boolean {
  return stanzas.length > 0 && (readFirst || stanzas[0]!.id !== 'b0' || stanzas.length >= 2);
}
