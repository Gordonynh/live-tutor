import { describe, expect, it } from 'vitest';
import type { Utt } from '@lt/contracts';
import type { VoiceEvent } from '../voiceBridge';
import { DEFAULTS, INITIAL, step, type Effect, type Input, type Outgoing, type State } from './machine';

const utt = (id: string): Utt => ({ id, say: '因为。', audio: null, dur: 600, timing: 'interp', times: [], ops: [] });

/** Run inputs in order; collect what the machine asked for. */
function run(inputs: Input[], from: State = INITIAL) {
  let state = from;
  const effects: Effect[] = [];
  for (const i of inputs) {
    const r = step(state, i);
    state = r.state;
    effects.push(...r.effects);
  }
  const events = effects.flatMap((e) => (e.do === 'emit' && e.event.type !== 'phase' ? [e.event] : []));
  const sent = effects.flatMap((e): Outgoing[] => (e.do === 'send' ? [e.msg] : []));
  const asr = effects.flatMap((e) => (e.do === 'asr' ? [e.op] : []));
  const timers = effects.flatMap((e) => (e.do === 'timer' ? [`${e.name}:${e.ms}`] : []));
  const phases = effects.flatMap((e) => (e.do === 'emit' && e.event.type === 'phase' ? [e.event.phase] : []));
  return { state, events, sent, asr, timers, phases };
}

const IDLE: State = { phase: 'idle', base: 'idle', by: null };
const commit: Input = { type: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: 'q1' };
const echo: Input = { type: 'ruling', verdict: 'resume', text: null, reason: 'echo', qa: null };

describe('voice state machine', () => {
  it('does nothing until the session is ready', () => {
    expect(run([{ type: 'vad.onset' }, { type: 'button' }, { type: 'typed', text: 'x' }])).toMatchObject({
      state: INITIAL, events: [], sent: [],
    });
    expect(run([{ type: 'start' }]).state.phase).toBe('idle');
  });

  it('voice onset ducks, 300 ms later pauses, the question is ruled and answered', () => {
    const r = run(
      [
        { type: 'vad.onset' },
        { type: 'asr.interim', text: '为什' },
        { type: 'timer', name: 'confirm' },
        { type: 'asr.interim', text: '为什么' },
        { type: 'vad.end' },
        { type: 'asr.final', text: ' 为什么 ' },
        { type: 'asr.end' },
        commit,
        { type: 'live', seq: 0, utt: utt('qa.q1.u1') },
        { type: 'turn.end', resume: { beat: 'b3', utt: 'b3.u2' } },
      ],
      IDLE,
    );
    expect(r.phases).toEqual(['ducked', 'listening', 'deciding', 'answering', 'idle']);
    expect(r.events).toEqual<VoiceEvent[]>([
      { type: 'duck', volume: 0.2 },
      { type: 'caption', text: '为什', final: false },
      { type: 'pause', by: 'vad' },
      { type: 'duck', volume: 1 },
      { type: 'drop' },
      { type: 'caption', text: '为什么', final: false },
      { type: 'caption', text: '为什么', final: true },
      { type: 'commit', text: '为什么', qa: 'q1' },
      { type: 'live', seq: 0, utt: utt('qa.q1.u1') },
      { type: 'turn.end', resume: { beat: 'b3', utt: 'b3.u2' } },
    ]);
    expect(r.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'vad' }, { t: 'ask', text: '为什么', via: 'speech' }]);
    expect(r.asr).toEqual(['start']);
    expect(r.timers).toEqual([
      `confirm:${DEFAULTS.confirmMs}`, `silence:${DEFAULTS.maxListenMs}`, `silence:${DEFAULTS.silenceMs}`,
      'silence:null', `ruling:${DEFAULTS.rulingMs}`, 'ruling:null',
    ]);
  });

  it('a false trigger only dips the volume', () => {
    const r = run([{ type: 'vad.onset' }, { type: 'vad.end' }], IDLE);
    expect(r.state).toEqual(IDLE);
    expect(r.events).toEqual([{ type: 'duck', volume: 0.2 }, { type: 'duck', volume: 1 }]);
    expect(r.sent).toEqual([{ t: 'barge.onset' }]);
    expect(r.asr).toEqual(['start', 'abort']);
    expect(r.timers).toEqual(['confirm:300', 'confirm:null']);
  });

  it('echo, noise or silence resume from the paused position', () => {
    const paused: Input[] = [{ type: 'vad.onset' }, { type: 'timer', name: 'confirm' }];
    const ruled = run([...paused, { type: 'asr.final', text: '所以角BED' }, echo], IDLE);
    expect(ruled.state.phase).toBe('idle');
    expect(ruled.events.at(-1)).toEqual({ type: 'resume', reason: 'echo' });

    for (const end of [{ type: 'asr.end' }, { type: 'timer', name: 'silence' }] as Input[]) {
      const quiet = run([...paused, end], IDLE);
      expect(quiet.state.phase).toBe('idle');
      expect(quiet.events.at(-1)).toEqual({ type: 'resume', reason: 'no-speech' });
      expect(quiet.sent.at(-1)).toEqual({ t: 'resume' });
    }
    // an empty final result is not a question; the recognition's end decides
    expect(run([...paused, { type: 'asr.final', text: '  ' }], IDLE).state.phase).toBe('listening');
    // no ruling at all (socket stalled): the lesson goes on
    const stalled = run([...paused, { type: 'asr.final', text: '为什么' }, { type: 'timer', name: 'ruling' }], IDLE);
    expect(stalled.events.at(-1)).toEqual({ type: 'resume', reason: 'timeout' });
    expect(stalled.state.phase).toBe('idle');
  });

  it('the button pauses at once; pressed again it means never mind', () => {
    const r = run([{ type: 'button' }], IDLE);
    expect(r.state).toEqual({ phase: 'listening', base: 'idle', by: 'button' });
    expect(r.events).toEqual([{ type: 'pause', by: 'button' }, { type: 'drop' }]);
    expect(r.sent).toEqual([{ t: 'halt', by: 'button' }]);
    expect(r.asr).toEqual(['start']);

    // recognition gave up: keep waiting, the student may type
    expect(run([{ type: 'asr.end' }], r.state).state.phase).toBe('listening');
    const typed = run([{ type: 'asr.end' }, { type: 'typed', text: 'BE怎么算' }], r.state);
    expect(typed.sent).toEqual([{ t: 'ask', text: 'BE怎么算', via: 'typed' }]);
    expect(typed.state.phase).toBe('deciding');

    const again = run([{ type: 'button' }], r.state);
    expect(again.state.phase).toBe('idle');
    expect(again.events).toEqual([{ type: 'resume', reason: 'cancel' }]);
    expect(again.sent).toEqual([{ t: 'resume' }]);
    expect(again.asr).toEqual(['abort']);

    // while ducked the button wins over the confirm timer
    const ducked = run([{ type: 'vad.onset' }, { type: 'button' }], IDLE);
    expect(ducked.state).toMatchObject({ phase: 'listening', by: 'button' });
    expect(ducked.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'button' }]);
    expect(ducked.events).toEqual([{ type: 'duck', volume: 0.2 }, { type: 'pause', by: 'button' }, { type: 'duck', volume: 1 }, { type: 'drop' }]);
    expect(ducked.timers).toEqual(['confirm:300', 'confirm:null']);
  });

  it('a typed question halts and asks in one go', () => {
    const r = run([{ type: 'typed', text: '能不能用向量法' }, commit], IDLE);
    expect(r.events).toEqual([{ type: 'pause', by: 'button' }, { type: 'drop' }, { type: 'commit', text: '为什么', qa: 'q1' }]);
    expect(r.sent).toEqual([{ t: 'halt', by: 'button' }, { t: 'ask', text: '能不能用向量法', via: 'typed' }]);
    expect(r.state.phase).toBe('answering');
  });

  it('interrupting an answer drops it; a resume ruling waits for turn.end to go back', () => {
    const answering = run([{ type: 'typed', text: 'q' }, commit, { type: 'live', seq: 0, utt: utt('a') }], IDLE).state;
    const r = run(
      [
        { type: 'vad.onset' },
        { type: 'live', seq: 1, utt: utt('b') }, // still ducked: the answer goes on
        { type: 'timer', name: 'confirm' },
        { type: 'live', seq: 2, utt: utt('c') }, // in flight when we halted: discarded
        { type: 'asr.final', text: '第一句' },
        echo,
        { type: 'live', seq: 3, utt: utt('d') },
        { type: 'turn.end', resume: { beat: 'b1', utt: 'b1.u1' } },
      ],
      answering,
    );
    expect(r.events.map((e) => (e.type === 'live' ? `live${e.seq}` : e.type))).toEqual([
      'duck', 'live1', 'pause', 'duck', 'drop', 'caption', 'resume', 'turn.end',
    ]);
    expect(r.state.phase).toBe('idle');

    // a false trigger during the answer returns to answering
    expect(run([{ type: 'vad.onset' }, { type: 'vad.end' }], answering).state.phase).toBe('answering');
    // turn.end while ducked: a later false trigger returns to idle
    const ended = run([{ type: 'vad.onset' }, { type: 'turn.end', resume: null }, { type: 'vad.end' }], answering);
    expect(ended.state.phase).toBe('idle');
    // the student says go on
    const skip = run([{ type: 'user.resume' }], answering);
    expect(skip.events).toEqual([{ type: 'drop' }]);
    expect(skip.sent).toEqual([{ t: 'resume' }]);
  });

  it('a second typed question while deciding ends in the second answer', () => {
    const r = run([{ type: 'typed', text: 'a' }, { type: 'typed', text: 'b' }, echo, commit, { type: 'live', seq: 0, utt: utt('x') }], IDLE);
    expect(r.state.phase).toBe('answering');
    expect(r.events.map((e) => e.type)).toEqual(['pause', 'drop', 'resume', 'pause', 'drop', 'commit', 'live']);
  });

  it('stop restores the player and clears everything', () => {
    const ducked = run([{ type: 'vad.onset' }, { type: 'stop' }], IDLE);
    expect(ducked.state).toEqual(INITIAL);
    expect(ducked.events.at(-1)).toEqual({ type: 'duck', volume: 1 });
    expect(ducked.timers.slice(-3)).toEqual(['confirm:null', 'silence:null', 'ruling:null']);
    const listening = run([{ type: 'button' }, { type: 'stop' }], IDLE);
    expect(listening.events.at(-1)).toEqual({ type: 'resume', reason: 'closed' });
    expect(listening.asr).toEqual(['start', 'abort']);
  });
});
