// Barge-in verdict (docs/V05-ARCH.md §6.5): may a voice interrupt the tutor right now? A pure function
// of a handful of facts, decided from a table so every row is tested:
//
//   not playing                                   → allow   (nothing to interrupt: the voice is a question)
//   browser AEC + neural VAD, < 400 ms into a sentence → reject (AEC still converging)
//   no acoustic echo gate (headphones)            → allow
//   otherwise                                     → echo    (the echo gate decides, §6.4)
//
// Who gives the facts: `playing` and `sinceUttStartMs` come from the player position (VoiceClient's
// `pos`), `vadKind` from the uplink (levelVad or sileroWorker), `aec` from the microphone track
// settings, `echoGate` from the output device (headphones skip the acoustic gate, §6.4 item 7).
// The uplink's gate (uplink/gate.ts, WP7-A) opens on confirmed voice when the act is `allow`, or `echo`
// and the echo gate has verified the voice; it holds everything on `reject`. The voice machine
// (machine.ts) reads the same act on its `vad.*` inputs: `reject` ignores an onset and drops a dip,
// `echo` keeps a dip waiting for the echo gate, `allow` on confirmed voice halts.

export type VadKind = 'silero' | 'rms' | 'none';

export interface BargeFacts {
  /** the tutor is audible (lesson or live answer playing) */
  playing: boolean;
  vadKind: VadKind;
  /** the microphone track reports echoCancellation === true */
  aec: boolean;
  /** audible ms since the current sentence started */
  sinceUttStartMs: number;
  /** the acoustic echo gate applies (loudspeakers); false with headphones */
  echoGate: boolean;
}

/** Same values as the gate's `Verdict` (uplink/gate.ts). */
export type BargeAct = 'allow' | 'echo' | 'reject';

export type BargeWhy =
  /** nothing plays */
  | 'quiet'
  /** AEC + neural VAD within AEC_SETTLE_MS of a sentence start */
  | 'aec_settling'
  /** headphones: no acoustic gate */
  | 'no_gate'
  /** loudspeakers: the echo gate decides */
  | 'echo_gate';

export interface BargeVerdict {
  act: BargeAct;
  why: BargeWhy;
}

/** AEC convergence window at the start of each sentence (§6.5) */
export const AEC_SETTLE_MS = 400;

/** The table, in order: the first row whose test holds decides. Exported for the table test. */
export const BARGE_ROWS: ReadonlyArray<{ test: (f: BargeFacts) => boolean; verdict: BargeVerdict }> = [
  { test: (f) => !f.playing, verdict: { act: 'allow', why: 'quiet' } },
  { test: (f) => f.aec && f.vadKind === 'silero' && f.sinceUttStartMs < AEC_SETTLE_MS, verdict: { act: 'reject', why: 'aec_settling' } },
  { test: (f) => !f.echoGate, verdict: { act: 'allow', why: 'no_gate' } },
  { test: () => true, verdict: { act: 'echo', why: 'echo_gate' } },
];

export function bargeVerdict(f: BargeFacts): BargeVerdict {
  for (const row of BARGE_ROWS) if (row.test(f)) return row.verdict;
  /* c8 ignore next */
  return { act: 'echo', why: 'echo_gate' };
}
