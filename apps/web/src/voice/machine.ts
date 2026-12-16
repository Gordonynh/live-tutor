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
//
// v0.6 polling branch (docs/V05-ARCH.md §3.4, §5.4, §7; docs/handoff/V06-A.md §3): while the tutor waits
// for the answer to a poll (`State.poll.open`) nothing is playing, so nothing is interrupted: the
// button or a voice opens the microphone straight away (no dip, no halt, no barge.onset), and what the
// student says, types or taps goes up as `reply{poll, text?, pick?, via}` instead of `ask`. A countdown
// that runs out (the page's PollTimer) goes up as `poll.timeout{poll, n}`. The server's `poll.result` is
// handed to the page unchanged (`{do: 'poll'}` effect); the page plays what it says and calls
// `poll.open` again when it waits once more (after a hint, a fixed sentence, or the answer to a question
// asked instead of an answer). Listening that ends without a reply goes back to waiting quietly: the
// lesson is not resumed, it was never paused by us.
//
// v0.7 (docs/V05-ARCH.md §6.5, WP7-D): onset → dip → confirm → halt. With the always-on uplink the
// detector reports `vad.onset` (suspected voice) and `vad.voiced` (confirmed voice: the uplink's gate
// opened), each with the barge-in verdict (bargeVerdict.ts) for that moment. `onset` dips unless the
// verdict is `reject`; `voiced` halts when it is `allow`, keeps the dip while it is `echo` (the echo gate
// has not verified the voice yet), and is a false trigger on `reject`. With `confirmBy: 'voiced'` the confirm timer is a deadline (1 s, §6.4 item 6):
// no confirmation in time = false trigger. The v0.6 detector (vad.ts) has no `voiced` event: there the
// timer itself confirms (`confirmBy: 'timer'`, 300 ms). A manual interrupt (button / space) also asks the
// uplink to force its gate open (`{do: 'force'}`, 94 frames ≈ 3 s), in polling too. `echo` is the echo
// gate's recheck after a barge-in (`echoGate.recheck()`): the voice was the tutor's own sound, so the
// listening it started is dropped and the lesson goes on.
import type { BargeAct } from './bargeVerdict';
import type { MicPermit, MicState } from './capture';
import type { LiveFig, NoticeCode, PollResult, PollTimeout, Reply, ResumeAt, TimeSpan, TutorState, Utt } from '@lt/contracts';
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
  /** v0.7: what confirms a dip. 'timer' (v0.6 detector): the confirm timer halts. 'voiced' (uplink):
   *  `vad.voiced` with an allowing verdict halts and the confirm timer is the deadline for it */
  confirmBy: 'timer' | 'voiced';
}

export const DEFAULTS: Tunables = {
  dip: 0.2, confirmMs: 300, silenceMs: 4000, maxListenMs: 12000, rulingMs: 8000, asrRetries: 2, typeMs: 20000, confirmBy: 'timer',
};

/** v0.7 settings when the uplink drives the machine: confirmation by `vad.voiced` within 1 s (§6.4 item 6) */
export const UPLINK_TUNABLES: Partial<Tunables> = {
  confirmBy: 'voiced',
  confirmMs: 1000,
  // the gate delimits the utterance (≤ 20 s, pre-roll included); `vad.end` = the gate closed, then the
  // transcript is awaited (streamed: well under a second; whole WAV: a few seconds)
  maxListenMs: 24000,
  silenceMs: 8000,
};

export interface State {
  phase: VoicePhase;
  /** phase to return to when a dip turns out to be a false trigger */
  base: 'idle' | 'answering';
  /** what started the current listening */
  by: 'vad' | 'button' | null;
  /** recognition restarts used up in the current listening; asrRetries + 1 = given up */
  tries: number;
  /** v0.6: the poll being asked, from `poll.open` until its last result (absent = no poll) */
  poll?: PollWait;
}

/** The poll the tutor is asking. */
export interface PollWait {
  /** Poll.id */
  id: string;
  /** `poll.timeout` messages sent for this poll so far */
  n: number;
  /** waiting for an answer right now: the question (or hint) has been played and no reply is in flight */
  open: boolean;
}

export const INITIAL: State = { phase: 'off', base: 'idle', by: null, tries: 0 };

export type TimerName = 'confirm' | 'silence' | 'ruling';

export type Input =
  | { type: 'start' } // session is ready
  | { type: 'stop' } // session closed or stopped
  /** suspected voice; v0.7 carries the barge-in verdict (absent = v0.6 detector, treated as `allow`) */
  | { type: 'vad.onset'; verdict?: BargeAct }
  /** v0.7: confirmed voice with the barge-in verdict for this moment */
  | { type: 'vad.voiced'; verdict: BargeAct }
  | { type: 'vad.end' } // voice stopped (`quiet`), or the onset was a misfire
  /** v0.7: the echo gate's recheck says the voice that halted the tutor was its own echo */
  | { type: 'echo' }
  | { type: 'timer'; name: TimerName }
  | { type: 'button' } // space bar / button
  | { type: 'typed'; text: string }
  | { type: 'user.resume' }
  | { type: 'asr.interim'; text: string }
  | { type: 'asr.final'; text: string }
  /** recognition is over (after a final result, an error, or silence); `fatal`: it cannot be started again */
  | { type: 'asr.end'; fatal?: boolean }
  /** v0.6: `turn` numbers the answer (§5.4); passed on to the page with commit / live / turn.end */
  | { type: 'ruling'; verdict: 'commit' | 'resume'; text: string | null; reason: string | null; qa: string | null; turn?: number }
  /** v0.8: `stream` = the sentence's audio comes as binary frames of this stream (absent = whole-sentence audio) */
  | { type: 'live'; seq: number; utt: Utt; turn?: number; stream?: number }
  | { type: 'turn.end'; resume: ResumeAt | null; turn?: number }
  // ---- v0.6 polling (see the header)
  /** the page waits for the answer to `poll` now (question or hint played; also after a question turn) */
  | { type: 'poll.open'; poll: string }
  /** the page stopped asking (moved on, sought away, the lesson was reloaded) */
  | { type: 'poll.close' }
  /** the page's countdown ran out with nothing typed */
  | { type: 'poll.expired' }
  /** an option of the choice card was tapped */
  | { type: 'pick'; letter: string }
  /** `poll.result` from the server */
  | { type: 'poll.result'; result: PollResult };

/** Upstream messages; VoiceClient adds the playback position. */
export type Outgoing =
  | { t: 'barge.onset' }
  | { t: 'halt'; by: 'vad' | 'button' }
  | { t: 'ask'; text: string; via: 'speech' | 'typed' }
  | { t: 'resume' }
  | Reply
  | PollTimeout;

/** What the page hears about polls (from the `{do: 'poll'}` effect). */
export type PollEvent =
  /** the server's judgement, unchanged: the page plays `utts` (or the lesson's hint / ask as `play` says) */
  | { type: 'poll.result'; result: PollResult }
  /** a reply or timeout got no result in time: the page waits for an answer again (countdown restarts) */
  | { type: 'poll.wait'; poll: string };

/** Session messages the page shows but the machine has no part in (VoiceClient emits them as they come). */
export type SessionRemark =
  | { type: 'notice'; code: NoticeCode; text: string }
  | { type: 'tutor.state'; state: TutorState['state'] }
  /** v0.7: the microphone's state (`micState`) and permission (`micPermit`) changed: the dock and the
   *  microphone card follow it (`denied` / `off` after a lost device show the card) */
  | { type: 'mic'; state: MicState; permit: MicPermit }
  /** v0.7 (§6.4 item 9): the echo gate held a voice back for 608 ms: show 「没听清，按空格打断」 for 6 s */
  | { type: 'unheard' }
  /** v0.8 (§5.7): the engine's character timing of a streamed sentence (`Player.liveTimes`) */
  | { type: 'live.times'; utt: string; times: TimeSpan[] }
  /** v0.8: the last frame of a streamed sentence went out; its real length (`Player.liveSealed`) */
  | { type: 'live.sealed'; utt: string; dur: number }
  /** v1.1 (docs/V11-ARCH.md §6.3): a figure of the live answer (`Player.addLiveFig`), sent only after `caps.draw` */
  | { type: 'live.fig'; fig: LiveFig };

/** Everything a page listener may receive from a bridge that speaks v0.6. */
export type PageEvent = VoiceEvent | PollEvent | SessionRemark;

/**
 * What a bridge offers on top of VoiceBridge when the session can judge poll answers. The page checks
 * with `hasPollVoice` and otherwise treats polls as unjudgeable (offline: fixed sentence, `skipped`).
 * VoiceClient implements each method as one `dispatch` of the input of the same meaning.
 */
export interface PollVoice {
  pollOpen(poll: string): void;
  pollClose(): void;
  /** typed answer (`text`) or tapped option (`pick`); spoken answers are routed by the machine itself */
  reply(r: { text?: string; pick?: string; via: 'typed' | 'tap' }): void;
  pollExpired(): void;
}

export function hasPollVoice(v: unknown): v is PollVoice {
  const o = v as Partial<PollVoice> | null;
  return !!o && typeof o.reply === 'function' && typeof o.pollOpen === 'function' && typeof o.pollClose === 'function' && typeof o.pollExpired === 'function';
}

/** The input a PollVoice method stands for (for VoiceClient). */
export function pollInput(r: Parameters<PollVoice['reply']>[0]): Input | null {
  if (r.via === 'tap') return r.pick ? { type: 'pick', letter: r.pick } : null;
  const text = r.text?.trim();
  return text ? { type: 'typed', text } : null;
}

export type Effect =
  | { do: 'emit'; event: VoiceEvent }
  /** v0.6: tell the page about a poll (VoiceClient emits the event to its listeners as it is) */
  | { do: 'poll'; event: PollEvent }
  | { do: 'send'; msg: Outgoing }
  | { do: 'asr'; op: 'start' | 'abort' }
  /** v0.7: manual interrupt: force the uplink's gate open (`forceOpen`, 94 frames) */
  | { do: 'force' }
  /** (re)start a timer; ms = null cancels it */
  | { do: 'timer'; name: TimerName; ms: number | null };

export function step(s: State, i: Input, k: Tunables = DEFAULTS): { state: State; effects: Effect[] } {
  const effects: Effect[] = [];
  let n = s;
  const emit = (event: VoiceEvent) => effects.push({ do: 'emit', event });
  const send = (msg: Outgoing) => effects.push({ do: 'send', msg });
  const asr = (op: 'start' | 'abort') => effects.push({ do: 'asr', op });
  const timer = (name: TimerName, ms: number | null) => effects.push({ do: 'timer', name, ms });
  const force = () => effects.push({ do: 'force' });
  const to = (phase: VoicePhase, more: Partial<State> = {}) => (n = { ...n, ...more, phase });

  /** a confirmed interruption: pause, forget queued live utterances, cancel the server's answer */
  const halt = (by: 'vad' | 'button') => {
    emit({ type: 'pause', by });
    if (s.phase === 'dipped') emit({ type: 'dip', volume: 1 }); // full volume again for whatever plays next
    emit({ type: 'drop' });
    send({ t: 'halt', by });
  };
  /** suspected voice while the tutor plays: lower the volume, tell the server, wait for the confirmation */
  const dipNow = () => {
    emit({ type: 'dip', volume: k.dip });
    send({ t: 'barge.onset' });
    asr('start');
    timer('confirm', k.confirmMs);
    to('dipped', { base: s.phase === 'answering' ? 'answering' : 'idle' });
  };
  /** the dip was not a voice after all: full volume, forget what was heard */
  const falseTrigger = () => {
    timer('confirm', null);
    asr('abort');
    emit({ type: 'dip', volume: 1 });
    to(s.base);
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
  /** v0.6: the input's answer number, when the server sent one */
  const turnOf = (): { turn?: number } => ('turn' in i && typeof i.turn === 'number' ? { turn: i.turn } : {});
  const commit = (text: string | null, qa: string | null) => {
    emit({ type: 'commit', text: text ?? '', qa, ...turnOf() });
    to('answering', { by: null });
  };
  // ---- v0.6 polling helpers
  const poll = s.poll;
  const waiting = !!poll?.open;
  const setPoll = (p: PollWait | undefined) => (n = { ...n, poll: p });
  /** stop any listening of our own without resuming the lesson (polling never paused it) */
  const quiet = () => {
    if (s.phase === 'listening') {
      asr('abort');
      timer('silence', null);
    }
  };
  /** a reply or timeout is on its way: wait for poll.result */
  const sent = (msg: Reply | PollTimeout, more: Partial<PollWait> = {}) => {
    quiet();
    send(msg);
    timer('ruling', k.rulingMs);
    setPoll({ ...poll!, ...more, open: false });
    to('deciding', { by: null });
  };
  const reply = (r: Omit<Reply, 't' | 'poll'>) => sent({ t: 'reply', poll: poll!.id, ...r });

  if (s.phase === 'off') {
    if (i.type === 'start') to('idle', { base: 'idle', by: null });
  } else if (i.type === 'stop') {
    for (const name of ['confirm', 'silence', 'ruling'] as const) timer(name, null);
    asr('abort');
    if (s.phase === 'dipped') emit({ type: 'dip', volume: 1 });
    if (s.phase === 'listening' || s.phase === 'deciding') emit({ type: 'resume', reason: 'closed' });
    // an answer was under way: its turn.end will never arrive, and the player would wait for it for ever
    if (s.phase === 'answering' || s.base === 'answering') emit({ type: 'turn.end', resume: null });
    to('off', { base: 'idle', by: null, poll: undefined });
  } else if (i.type === 'poll.open') {
    // a new poll starts counting timeouts from 0; the same poll keeps its count
    if (s.phase === 'deciding' && poll) timer('ruling', null);
    quiet();
    setPoll({ id: i.poll, n: poll?.id === i.poll ? poll.n : 0, open: true });
    if (s.phase === 'listening' || (s.phase === 'deciding' && poll)) to('idle', { by: null });
  } else if (i.type === 'poll.close') {
    if (poll) {
      if (s.phase === 'deciding') timer('ruling', null);
      quiet();
      setPoll(undefined);
      if (s.phase === 'listening' || s.phase === 'deciding') to('idle', { by: null });
    }
  } else if (i.type === 'poll.result') {
    effects.push({ do: 'poll', event: { type: 'poll.result', result: i.result } });
    if (poll && i.result.poll === poll.id && s.phase !== 'answering') {
      timer('ruling', null);
      quiet();
      const r = i.result;
      if (r.outcome === 'question') {
        // the answer was a question: the ruling and the answer turn follow, then the page reopens the poll
        timer('ruling', k.rulingMs);
        setPoll({ ...poll, open: false });
        to('deciding', { by: null });
      } else {
        // right / reveal / skipped end the poll; a hint or the fixed sentence plays, then poll.open again
        const over = r.play === 'right' || r.play === 'reveal' || r.outcome === 'skipped';
        setPoll(over ? undefined : { ...poll, open: false });
        if (s.phase === 'listening' || s.phase === 'deciding') to('idle', { by: null });
      }
    }
  } else if (i.type === 'poll.expired') {
    if (waiting) sent({ t: 'poll.timeout', poll: poll!.id, n: poll!.n + 1 }, { n: poll!.n + 1 });
  } else if (i.type === 'pick') {
    if (waiting && (s.phase === 'idle' || s.phase === 'listening')) reply({ pick: i.letter, via: 'tap' });
  } else if (waiting && (s.phase === 'idle' || s.phase === 'listening') && i.type === 'typed') {
    reply({ text: i.text, via: 'typed' });
  } else if (waiting && s.phase === 'idle' && (i.type === 'button' || i.type === 'vad.onset' || i.type === 'vad.voiced')) {
    // nothing is playing: open the microphone at once, the words are the answer (no verdict needed)
    asr('start');
    if (i.type === 'button') force();
    else timer('silence', k.maxListenMs);
    to('listening', { by: i.type === 'button' ? 'button' : 'vad', tries: 0 });
  } else if (waiting && s.phase === 'listening') {
    switch (i.type) {
      case 'asr.interim':
        emit({ type: 'caption', text: i.text, final: false });
        break;
      case 'asr.final': {
        const text = i.text.trim();
        if (!text) break;
        emit({ type: 'caption', text, final: true });
        reply({ text, via: 'speech' });
        break;
      }
      case 'asr.end':
        if (s.by === 'button' && s.tries < k.asrRetries && !i.fatal) {
          asr('start');
          n = { ...n, tries: s.tries + 1 };
        } else {
          // nothing heard: keep waiting (the countdown goes on); a button press is asked to type
          if (s.by === 'button') emit({ type: 'listen', mode: 'type' });
          quiet();
          to('idle', { by: null });
        }
        break;
      case 'timer':
        if (i.name === 'silence') {
          quiet();
          to('idle', { by: null });
        }
        break;
      case 'vad.onset':
      case 'vad.voiced':
        if (s.by === 'vad') timer('silence', k.maxListenMs);
        break;
      case 'vad.end':
        if (s.by === 'vad') timer('silence', k.silenceMs);
        break;
      case 'button':
      case 'user.resume':
      case 'echo':
        quiet();
        to('idle', { by: null });
        break;
    }
  } else if (
    poll && !poll.open && s.phase === 'deciding' &&
    ((i.type === 'timer' && i.name === 'ruling') || (i.type === 'ruling' && i.verdict === 'resume'))
  ) {
    // no poll.result in time, or the question asked instead of an answer was not taken up: wait for an
    // answer again (never `resume`: the lesson is not to go on while the poll waits)
    timer('ruling', null);
    effects.push({ do: 'poll', event: { type: 'poll.wait', poll: poll.id } });
    setPoll({ ...poll, open: true });
    to('idle', { by: null });
  } else if (poll && !poll.open && s.phase === 'deciding' && i.type === 'typed') {
    // a reply is on its way: a second one would race the first; the page keeps its input meanwhile
  } else if (i.type === 'turn.end') {
    emit({ type: 'turn.end', resume: i.resume, ...turnOf() });
    if (s.phase === 'answering') to('idle');
    else n = { ...n, base: 'idle' };
  } else if (s.phase === 'idle' || s.phase === 'answering') {
    switch (i.type) {
      case 'vad.onset':
        if (i.verdict === 'reject') break;
        dipNow();
        break;
      case 'vad.voiced':
        // confirmed without a suspicion first (the detector may skip `onset`)
        if (i.verdict === 'allow') {
          send({ t: 'barge.onset' });
          asr('start');
          halt('vad');
          timer('silence', k.maxListenMs);
          to('listening', { base: s.phase, by: 'vad', tries: 0 });
        } else if (i.verdict === 'echo') dipNow();
        break;
      case 'button':
        halt('button');
        asr('start');
        force();
        to('listening', { base: s.phase, by: 'button', tries: 0 });
        break;
      case 'typed':
        halt('button');
        askTyped(i.text);
        break;
      case 'live':
        if (s.phase === 'answering') emit({ type: 'live', seq: i.seq, utt: i.utt, ...turnOf(), ...(i.stream ? { stream: i.stream } : {}) });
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
        if (k.confirmBy === 'voiced') {
          falseTrigger(); // no confirmation within the deadline
          break;
        }
        halt('vad');
        timer('silence', k.maxListenMs);
        to('listening', { by: 'vad', tries: 0 });
        break;
      case 'vad.voiced':
        if (i.verdict === 'allow') {
          timer('confirm', null);
          halt('vad');
          timer('silence', k.maxListenMs);
          to('listening', { by: 'vad', tries: 0 });
        } else if (i.verdict === 'reject') falseTrigger();
        break; // `echo`: the echo gate is not sure yet, keep waiting until the deadline
      case 'vad.end': // false trigger: nothing happened
        falseTrigger();
        break;
      case 'button':
        timer('confirm', null);
        halt('button');
        force();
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
        if (s.base === 'answering') emit({ type: 'live', seq: i.seq, utt: i.utt, ...turnOf(), ...(i.stream ? { stream: i.stream } : {}) });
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
      case 'vad.voiced':
        if (s.by === 'vad') timer('silence', k.maxListenMs);
        break;
      case 'echo':
        if (s.by === 'vad') goOn('echo');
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
