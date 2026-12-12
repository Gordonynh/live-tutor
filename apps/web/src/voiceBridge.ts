// Shared seam between the page / player (WP3) and the voice layer (WP5, src/voice/).
// Created by WP5 because it did not exist yet; keep it small. See docs/handoff/WP5.md.
//
// The page talks to the voice layer only through this interface: it calls the methods and maps the
// events onto the Player. The voice layer never touches the Player directly.
import type { PlayState, ResumeAt, Utt } from '@lt/contracts';

/** Where the player is: sent upstream as `pos`, and attached to barge.onset / halt. */
export interface PlaybackPos {
  stanza: string | null;
  utt: string | null;
  /** audible ms inside `utt` */
  ms: number;
  state: PlayState;
}

/** off → idle ⇄ dipped → listening → deciding → answering → idle */
export type VoicePhase = 'off' | 'idle' | 'dipped' | 'listening' | 'deciding' | 'answering';

export type VoiceEvent =
  | { type: 'phase'; phase: VoicePhase }
  /** connection: `ready` carries the server's names for asr / tts / model, and (v0.4) the server
   *  recogniser `stt` when questions are recognised on the server */
  | { type: 'ready'; session: string; asr: string; tts: string; model: string; stt?: string | null }
  | { type: 'closed' }
  | { type: 'error'; code: string; message: string }
  /** what the microphone can do right now: `asr` = questions can be spoken, `vad` = a voice
   *  interrupts by itself. Sent when it becomes known (the microphone may be granted after
   *  `ready`) and whenever it changes. */
  | { type: 'caps'; asr: boolean; vad: boolean }
  /** who answers changed (FailoverVoice): the session service, or the lesson's own branches while
   *  the service cannot be reached. A `ready` for the new side follows. */
  | { type: 'route'; route: 'session' | 'local'; reason: 'unreachable' | 'dropped' | 'restored' }
  /** set the player volume: 0.2 on voice onset, 1 when it turned out to be a false trigger */
  | { type: 'dip'; volume: number }
  /** pause the player and remember the position */
  | { type: 'pause'; by: 'vad' | 'button' }
  /** discard live utterances that have not started playing (sent with every confirmed interrupt) */
  | { type: 'drop' }
  /** continue from the paused position (echo / noise / no speech / student said go on) */
  | { type: 'resume'; reason: string | null }
  /** speech recognition subtitle */
  | { type: 'caption'; text: string; final: boolean }
  /** still paused for a question, but speech recognition heard nothing and has stopped: ask the
   *  student to type. The lesson goes on by itself (`resume`, reason "no-question") a while later. */
  | { type: 'listen'; mode: 'type' }
  /** the question was accepted: play one cached `_filler` utterance now */
  | { type: 'commit'; text: string; qa: string | null; turn?: number }
  /** one sentence of the answer: Player.appendUtt(utt). v0.6: commit / live / turn.end carry the server's
   *  answer number `turn` (§5.4); the player drops sentences of an older turn */
  /** v0.8: `stream` = its audio comes as binary frames of this stream (`Player.feedStream`) */
  | { type: 'live'; seq: number; utt: Utt; turn?: number; stream?: number }
  /** no more sentences in this answer. When the queued ones have played: clear live marks, wait
   *  600 ms, replay the lesson from the start of `resume.utt` */
  | { type: 'turn.end'; resume: ResumeAt | null; turn?: number };

export interface VoiceBridge {
  readonly phase: VoicePhase;
  /** open the session socket and, at the same time, the microphone and speech recognition (best
   *  effort). Questions are accepted once `phase` has left "off". */
  start(lessonId: string): Promise<void>;
  stop(): void;
  /** subscribe; returns the unsubscribe function */
  on(listener: (e: VoiceEvent) => void): () => void;
  /** the player reports its position: call on every change of stanza / utt / state, and about once a second */
  setPosition(pos: PlaybackPos): void;
  /** space bar / button: pause now and listen; pressed again while listening = never mind, go on */
  interrupt(): void;
  /** a typed question */
  ask(text: string): void;
  /** the student wants the lesson to go on */
  resume(): void;
}
