import type { Lesson, Op, Poll, PollPlay, Utt } from '@lt/contracts';
import { clamp01 } from './util';

/** Silence between two utterances / two stanzas, in ms. */
export const UTT_GAP = 350;
export const STANZA_GAP = 800;

export interface TrackEntry {
  utt: Utt;
  /** stanza id, or null for qa / live utterances; a poll's sentences carry the stanza the poll follows */
  stanza: string | null;
  index: number;
  start: number;
  end: number;
  /** v0.6: id of the poll this sentence belongs to (its question, its hint, or a sentence of a poll.result) */
  poll?: string;
}

/** v0.6: where the main track stops to wait for the student's answer to a poll. */
export interface TrackPoll {
  /** Poll.id */
  id: string;
  /** the stanza the poll follows */
  after: string;
  /** main-track time at which the poll waits: the end of its question, or of the last sentence played after it */
  at: number;
  /** still waiting; false once a poll.result has moved the lesson on (right / reveal / skipped) */
  open: boolean;
}

export interface Track {
  entries: TrackEntry[];
  /** end of the last entry */
  dur: number;
  /** v0.6: the polls on this track, in track order (empty on answer tracks) */
  polls: TrackPoll[];
}

/**
 * v0.6: one thing played after a poll's question, in the order the poll.results came. The main track is
 * rebuilt from the lesson plus these steps, so the board stays a pure function of the main-track time.
 */
export interface PollStep {
  play: PollPlay;
  /** sentences sent with the result (right / reveal, the fixed sentence of unclear); absent = the lesson's own (play = hint / ask) */
  utts?: Utt[];
  /** the lesson moves on after this step (right / reveal / skipped) */
  done: boolean;
}

export function emptyTrack(): Track {
  return { entries: [], dur: 0, polls: [] };
}

/** Appends `utt` no earlier than `minStart`, leaving `gap` after the previous entry. Mutates `track`. */
export function appendEntry(track: Track, utt: Utt, stanza: string | null = null, gap = UTT_GAP, minStart = 0): TrackEntry {
  const start = Math.max(track.entries.length ? track.dur + gap : 0, minStart);
  const entry: TrackEntry = { utt, stanza, index: track.entries.length, start, end: start + utt.dur };
  track.entries.push(entry);
  track.dur = entry.end;
  return entry;
}

/** The sentences a poll step plays: the ones sent with the result, else the lesson's hint (play = hint) or question (play = ask). */
export function pollStepUtts(poll: Poll, step: PollStep): Utt[] {
  if (step.utts?.length) return step.utts;
  if (step.play === 'hint') return poll.hint;
  if (step.play === 'ask') return poll.ask;
  return [];
}

/**
 * The main track: every stanza, each followed by the polls that come after it (the question, then what
 * the poll.results have played so far). A poll whose stanza is not there (not prepared yet) or that has
 * no question is left out.
 */
export function buildMainTrack(lesson: Lesson, steps: ReadonlyMap<string, readonly PollStep[]> = new Map()): Track {
  const track = emptyTrack();
  const polls = lesson.polls ?? [];
  for (const stanza of lesson.stanzas) {
    stanza.utts.forEach((utt, i) => appendEntry(track, utt, stanza.id, i === 0 ? STANZA_GAP : UTT_GAP));
    for (const poll of polls) {
      if (poll.after !== stanza.id || !poll.ask.length || track.polls.some((p) => p.id === poll.id)) continue;
      const add = (utts: readonly Utt[]): void => {
        for (const u of utts) appendEntry(track, u, stanza.id).poll = poll.id;
      };
      add(poll.ask);
      let open = true;
      for (const step of steps.get(poll.id) ?? []) {
        add(pollStepUtts(poll, step));
        if (step.done) {
          open = false;
          break;
        }
      }
      track.polls.push({ id: poll.id, after: stanza.id, at: track.dur, open });
    }
  }
  return track;
}

/** v0.6: the first open poll whose waiting point lies in [from, to]. */
export function pollAhead(track: Track, from: number, to: number): TrackPoll | null {
  for (const p of track.polls) if (p.open && p.at >= from && p.at <= to) return p;
  return null;
}

/**
 * v0.6: maps a time on one track to the same moment on another track that holds the same utterances with
 * other durations (a speed package: same ids, other times) or with entries added (a poll.result, a newly
 * prepared stanza). Inside an utterance the position keeps its share of the sentence; in the silence after
 * one, the same distance past its end, never beyond the next utterance. Utterances are matched by id and
 * occurrence (a poll's question can be played twice). A time whose utterance is missing on `to` is clamped.
 */
export function mapTime(from: Track, to: Track, t: number): number {
  const { entry } = locate(from, t);
  if (!entry) return Math.min(Math.max(0, t), to.dur);
  let nth = 0;
  for (let i = 0; i < entry.index; i++) if (from.entries[i]!.utt.id === entry.utt.id) nth++;
  const twin = to.entries.filter((e) => e.utt.id === entry.utt.id)[nth];
  if (!twin) return Math.min(Math.max(0, t), to.dur);
  if (t < entry.end) {
    const share = entry.utt.dur > 0 ? (t - entry.start) / entry.utt.dur : 0;
    return twin.start + share * twin.utt.dur;
  }
  const next = to.entries[twin.index + 1];
  return Math.min(twin.end + (t - entry.end), next ? next.start : to.dur);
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
