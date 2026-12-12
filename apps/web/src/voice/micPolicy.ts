// Uplink policy (docs/V05-ARCH.md §6.5): the one place that decides whether microphone frames may go
// up right now. Pure; VoiceClient recomputes it on every change of its inputs, hands the result to the
// uplink (`UplinkHandle.set`) and logs one line only when the result changes (`policyLine`).
//
// "Uplink off" never closes the microphone (muting stops the frames, not the device, §6.2): the
// uplink keeps measuring levels and filling its pre-roll, it only keeps the gate shut.

import type { LinkPhase } from './link';

/** What the tutor / the page is doing, as far as the microphone is concerned. */
export type MicPlay =
  /** the voice machine is listening for a question (after a confirmed barge-in or the button) */
  | 'listening'
  /** a poll waits for the student's answer: nothing plays, speech is the answer (§3.4) */
  | 'polling'
  /** the tutor is audible: the lesson or a live answer */
  | 'playing'
  /** nothing plays and nobody is asked (between sentences, after the end, waiting for a ruling) */
  | 'idle';

export interface MicFacts {
  link: LinkPhase;
  /** the student paused the lesson (P key, play button); a pause made by a barge-in is `listening` */
  paused: boolean;
  /** the microphone stream and the uplink are running */
  micReady: boolean;
  /** the student muted the microphone (`muted`, the only capture switch, GLOSSARY §6) */
  muted: boolean;
  play: MicPlay;
  /** voice may interrupt by itself (the `vad` setting, off until docs/AEC-RESULT.md) */
  vad: boolean;
}

export type MicWhy =
  | 'link' // the session is not ready
  | 'mic' // no microphone (denied, missing, starting)
  | 'muted'
  | 'listening'
  | 'paused'
  | 'polling'
  | 'vad_off' // voice does not interrupt by itself: only the button opens the microphone
  | 'barge' // the tutor plays and a voice may interrupt
  | 'open'; // nothing plays: a voice is a question

export interface MicDecision {
  uplink: boolean;
  why: MicWhy;
}

/** In order; the first row whose test holds decides. Exported for the table test. */
export const MIC_ROWS: ReadonlyArray<{ test: (f: MicFacts) => boolean; decision: MicDecision }> = [
  { test: (f) => f.link !== 'ready', decision: { uplink: false, why: 'link' } },
  { test: (f) => !f.micReady, decision: { uplink: false, why: 'mic' } },
  { test: (f) => f.muted, decision: { uplink: false, why: 'muted' } },
  // the button pauses the lesson and listens: that pause must not shut the microphone
  { test: (f) => f.play === 'listening', decision: { uplink: true, why: 'listening' } },
  { test: (f) => f.paused, decision: { uplink: false, why: 'paused' } },
  // nothing plays while a poll waits, so no barge-in verdict is needed (§6.5); also with `vad` off
  { test: (f) => f.play === 'polling', decision: { uplink: true, why: 'polling' } },
  { test: (f) => !f.vad, decision: { uplink: false, why: 'vad_off' } },
  { test: (f) => f.play === 'playing', decision: { uplink: true, why: 'barge' } },
  { test: () => true, decision: { uplink: true, why: 'open' } },
];

export function micPolicy(f: MicFacts): MicDecision {
  for (const row of MIC_ROWS) if (row.test(f)) return row.decision;
  /* c8 ignore next */
  return { uplink: false, why: 'link' };
}

/** The log line for a new decision, or null when it is the same as the previous one. */
export function policyLine(prev: MicDecision | null, next: MicDecision): string | null {
  if (prev && prev.uplink === next.uplink && prev.why === next.why) return null;
  return `uplink ${next.uplink ? 'on' : 'off'} (${next.why})`;
}
