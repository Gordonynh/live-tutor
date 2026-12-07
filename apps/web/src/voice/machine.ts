// The interruption state machine (MVP-ARCH §5 "打断流程", §9.3) as a pure function:
// step(state, input) → next state + effects. VoiceClient feeds it and carries out the effects.
//
//   off → idle ⇄ dipped → listening → deciding → answering → idle
//
//   idle       lesson is playing (or paused by the user); VAD is armed
//   dipped     voice onset: volume at 20 %, speech recognition started, 300 ms to confirm
//   listening  playback paused, waiting for the question. After a button press recognition is
//              restarted when the browser ends it in silence (asrRetries times); then the page
//              is told to ask for typing (`listen`) and the lesson goes on after typeMs
//   deciding   question sent, waiting for the server's ruling
//   answering  ruling.commit received, live utterances arrive until turn.end
import type { ResumeAt, Utt } from '@lt/contracts';
import type { VoiceEvent, VoicePhase } from '../voiceBridge';

export interface Tunables {
  /** player volume while dipped */
  dip: number;
  /** voice must last this long before playback pauses */
  confirmMs: number;
  /** after the voice stops, wait this long for the recognition result */
  silenceMs: number;
  /** longest VAD-triggered listening without a result */
  maxListenMs: number;
  /** longest wait for a ruling */
  rulingMs: number;
  /** button-triggered listening: how many times recognition is started again after it ended
   *  without a result (the browser gives up after a few seconds of silence) */
  asrRetries: number;
  /** ... and once it has given up for good, how long the student has to type before the lesson goes on */
  typeMs: number;
}

export const DEFAULTS: Tunables = {
  dip: 0.2, confirmMs: 300, silenceMs: 4000, maxListenMs: 12000, rulingMs: 8000, asrRetries: 2, typeMs: 20000,
};

export interface State {
  phase: VoicePhase;
  /** phase to return to when a dip turns out to be a false trigger */
  base: 'idle' | 'answering';
  /** what started the current listening */
  by: 'vad' | 'button' | null;
  /** recognition restarts used up in the current listening; asrRetries + 1 = given up */
  tries: number;
}

export const INITIAL: State = { phase: 'off', base: 'idle', by: null, tries: 0 };

export type TimerName = 'confirm' | 'silence' | 'ruling';

export type Input =
  | { type: 'start' } // session is ready
  | { type: 'stop' } // session closed or stopped
  | { type: 'vad.onset' }
  | { type: 'vad.end' } // voice stopped, or the onset was a misfire
  | { type: 'timer'; name: TimerName }
  | { type: 'button' } // space bar / button
  | { type: 'typed'; text: string }
  | { type: 'user.resume' }
  | { type: 'asr.interim'; text: string }
  | { type: 'asr.final'; text: string }
  /** recognition is over (after a final result, an error, or silence); `fatal`: it cannot be started again */
  | { type: 'asr.end'; fatal?: boolean }
  | { type: 'ruling'; verdict: 'commit' | 'resume'; text: string | null; reason: string | null; qa: string | null }
  | { type: 'live'; seq: number; utt: Utt }
  | { type: 'turn.end'; resume: ResumeAt | null };

/** Upstream messages; VoiceClient adds the playback position. */
export type Outgoing =
  | { t: 'barge.onset' }
  | { t: 'halt'; by: 'vad' | 'button' }
  | { t: 'ask'; text: string; via: 'speech' | 'typed' }
  | { t: 'resume' };

export type Effect =
  | { do: 'emit'; event: VoiceEvent }
  | { do: 'send'; msg: Outgoing }
  | { do: 'asr'; op: 'start' | 'abort' }
  /** (re)start a timer; ms = null cancels it */
  | { do: 'timer'; name: TimerName; ms: number | null };

export function step(s: State, i: Input, k: Tunables = DEFAULTS): { state: State; effects: Effect[] } {
  const effects: Effect[] = [];
  let n = s;
  const emit = (event: VoiceEvent) => effects.push({ do: 'emit', event });
  const send = (msg: Outgoing) => effects.push({ do: 'send', msg });
  const asr = (op: 'start' | 'abort') => effects.push({ do: 'asr', op });
  const timer = (name: TimerName, ms: number | null) => effects.push({ do: 'timer', name, ms });
  const to = (phase: VoicePhase, more: Partial<State> = {}) => (n = { ...n, ...more, phase });

  /** a confirmed interruption: pause, forget queued live utterances, cancel the server's answer */
  const halt = (by: 'vad' | 'button') => {
    emit({ type: 'pause', by });
    if (s.phase === 'dipped') emit({ type: 'dip', volume: 1 }); // full volume again for whatever plays next
    emit({ type: 'drop' });
    send({ t: 'halt', by });
  };
  const askTyped = (text: string) => {
    send({ t: 'ask', text, via: 'typed' });
    timer('ruling', k.rulingMs);
    to('deciding', { by: null });
  };
  /** listening ended without a question */
  const goOn = (reason: string) => {
    asr('abort');
    timer('silence', null);
    emit({ type: 'resume', reason });
    send({ t: 'resume' });
    to('idle', { by: null });
  };
  const commit = (text: string | null, qa: string | null) => {
    emit({ type: 'commit', text: text ?? '', qa });
    to('answering', { by: null });
  };

  if (s.phase === 'off') {
    if (i.type === 'start') to('idle', { base: 'idle', by: null });
  } else if (i.type === 'stop') {
    for (const name of ['confirm', 'silence', 'ruling'] as const) timer(name, null);
    asr('abort');
    if (s.phase === 'dipped') emit({ type: 'dip', volume: 1 });
    if (s.phase === 'listening' || s.phase === 'deciding') emit({ type: 'resume', reason: 'closed' });
    // an answer was under way: its turn.end will never arrive, and the player would wait for it for ever
    if (s.phase === 'answering' || s.base === 'answering') emit({ type: 'turn.end', resume: null });
    to('off', { base: 'idle', by: null });
  } else if (i.type === 'turn.end') {
    emit({ type: 'turn.end', resume: i.resume });
    if (s.phase === 'answering') to('idle');
    else n = { ...n, base: 'idle' };
  } else if (s.phase === 'idle' || s.phase === 'answering') {
    switch (i.type) {
      case 'vad.onset':
        emit({ type: 'dip', volume: k.dip });
        send({ t: 'barge.onset' });
        asr('start');
        timer('confirm', k.confirmMs);
        to('dipped', { base: s.phase });
        break;
      case 'button':
        halt('button');
        asr('start');
        to('listening', { base: s.phase, by: 'button', tries: 0 });
        break;
      case 'typed':
        halt('button');
        askTyped(i.text);
        break;
      case 'live':
        if (s.phase === 'answering') emit({ type: 'live', seq: i.seq, utt: i.utt });
        break;
      case 'ruling': // a second typed question was ruled after the first one
        if (i.verdict === 'commit') {
          emit({ type: 'pause', by: 'button' });
          emit({ type: 'drop' });
          commit(i.text, i.qa);
        }
        break;
      case 'user.resume':
        if (s.phase === 'answering') {
          emit({ type: 'drop' });
          send({ t: 'resume' });
        }
        break;
    }
  } else if (s.phase === 'dipped') {
    switch (i.type) {
      case 'timer':
        if (i.name !== 'confirm') break;
        halt('vad');
        timer('silence', k.maxListenMs);
        to('listening', { by: 'vad', tries: 0 });
        break;
      case 'vad.end': // false trigger: nothing happened
        timer('confirm', null);
        asr('abort');
        emit({ type: 'dip', volume: 1 });
        to(s.base);
        break;
      case 'button':
        timer('confirm', null);
        halt('button');
        to('listening', { by: 'button', tries: 0 });
        break;
      case 'typed':
        timer('confirm', null);
        asr('abort');
        halt('button');
        askTyped(i.text);
        break;
      case 'asr.interim':
        emit({ type: 'caption', text: i.text, final: false });
        break;
      case 'live':
        if (s.base === 'answering') emit({ type: 'live', seq: i.seq, utt: i.utt });
        break;
    }
  } else if (s.phase === 'listening') {
    switch (i.type) {
      case 'asr.interim':
        emit({ type: 'caption', text: i.text, final: false });
        break;
      case 'asr.final': {
        const text = i.text.trim();
        if (!text) break; // asr.end follows
        emit({ type: 'caption', text, final: true });
        timer('silence', null);
        send({ t: 'ask', text, via: 'speech' });
        timer('ruling', k.rulingMs);
        to('deciding', { by: null });
        break;
      }
      case 'asr.end':
        if (s.by === 'vad') goOn('no-speech');
        else if (s.tries < k.asrRetries && !i.fatal) {
          // The browser stops recognising after a few seconds without speech. A button press
          // means "I am about to ask", so listen again instead of going deaf behind "在听…".
          asr('start');
          n = { ...n, tries: s.tries + 1 };
        } else if (s.tries <= k.asrRetries) {
          // Still nothing (or recognition is gone): stop pretending to listen. The student may be
          // typing, so the pause stays for a while, then the lesson goes on.
          emit({ type: 'listen', mode: 'type' });
          timer('silence', k.typeMs);
          n = { ...n, tries: k.asrRetries + 1 };
        }
        break;
      case 'timer':
        if (i.name === 'silence') goOn(s.by === 'vad' ? 'no-speech' : 'no-question');
        break;
      case 'vad.onset':
        if (s.by === 'vad') timer('silence', k.maxListenMs);
        break;
      case 'vad.end':
        if (s.by === 'vad') timer('silence', k.silenceMs);
        break;
      case 'button':
      case 'user.resume':
        goOn('cancel');
        break;
      case 'typed':
        asr('abort');
        timer('silence', null);
        askTyped(i.text);
        break;
    }
  } else if (s.phase === 'deciding') {
    switch (i.type) {
      case 'ruling':
        timer('ruling', null);
        if (i.verdict === 'commit') commit(i.text, i.qa);
        else {
          emit({ type: 'resume', reason: i.reason });
          to('idle');
        }
        break;
      case 'timer':
        if (i.name !== 'ruling') break;
        emit({ type: 'resume', reason: 'timeout' });
        to('idle');
        break;
      case 'typed':
        askTyped(i.text);
        break;
    }
  }

  if (n.phase !== s.phase) emit({ type: 'phase', phase: n.phase });
  return { state: n, effects };
}
