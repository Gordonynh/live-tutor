import type { Lesson, Op, Utt } from '@lt/contracts';
import { clamp01 } from './util';

/** Silence between two utterances / two stanzas, in ms. */
export const UTT_GAP = 350;
export const STANZA_GAP = 800;

export interface TrackEntry {
  utt: Utt;
  /** stanza id, or null for qa / live utterances */
  stanza: string | null;
  index: number;
  start: number;
  end: number;
}

export interface Track {
  entries: TrackEntry[];
  /** end of the last entry */
  dur: number;
}

export function emptyTrack(): Track {
  return { entries: [], dur: 0 };
}

/** Appends `utt` no earlier than `minStart`, leaving `gap` after the previous entry. Mutates `track`. */
export function appendEntry(track: Track, utt: Utt, stanza: string | null = null, gap = UTT_GAP, minStart = 0): TrackEntry {
  const start = Math.max(track.entries.length ? track.dur + gap : 0, minStart);
  const entry: TrackEntry = { utt, stanza, index: track.entries.length, start, end: start + utt.dur };
  track.entries.push(entry);
  track.dur = entry.end;
  return entry;
}

export function buildMainTrack(lesson: Lesson): Track {
  const track = emptyTrack();
  for (const stanza of lesson.stanzas) {
    stanza.utts.forEach((utt, i) => appendEntry(track, utt, stanza.id, i === 0 ? STANZA_GAP : UTT_GAP));
  }
  return track;
}

export interface Located {
  /** last entry that has started at `t`, or null before the first one */
  entry: TrackEntry | null;
  /** t is inside [entry.start, entry.end) */
  inside: boolean;
  /** ms since the start of `entry`, clamped to its duration */
  ms: number;
}

export function locate(track: Track, t: number): Located {
  let lo = 0;
  let hi = track.entries.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (track.entries[mid]!.start <= t) {
      found = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  if (found < 0) return { entry: null, inside: false, ms: 0 };
  const entry = track.entries[found]!;
  return { entry, inside: t < entry.end, ms: Math.min(t - entry.start, entry.utt.dur) };
}

/**
 * Where to resume after an interruption at `t`: the start of the utterance being spoken,
 * or of the next one when `t` falls in a gap (nothing was cut off).
 */
export function resumePoint(track: Track, t: number): number {
  const { entry, inside } = locate(track, t);
  if (entry && inside) return entry.start;
  const next = track.entries[entry ? entry.index + 1 : 0];
  return next ? next.start : track.dur;
}

/** progress = clamp((now − t) / dur, 0, 1); an op with dur 0 is a step. */
export function opProgress(entry: TrackEntry, op: Op, t: number): number {
  const local = t - entry.start - op.t;
  if (local <= 0) return 0;
  return op.dur > 0 ? clamp01(local / op.dur) : 1;
}

/** Number of characters of `utt.say` already spoken at `ms` (for the caption highlight). */
export function spokenChars(utt: Utt, ms: number): number {
  if (ms <= 0) return 0;
  if (ms >= utt.dur) return utt.say.length;
  let n = 0;
  for (const [c0, c1, t0, t1] of utt.times) {
    if (ms >= t1) n = Math.max(n, c1);
    else if (ms >= t0) n = Math.max(n, c0 + Math.ceil(((ms - t0) / Math.max(1, t1 - t0)) * (c1 - c0)));
  }
  return n;
}
