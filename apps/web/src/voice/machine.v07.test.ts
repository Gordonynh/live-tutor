// v0.7 branch of the voice machine (docs/V05-ARCH.md §6.5; machine.ts header): onset → dip → confirm →
// halt with the barge-in verdict, the 1 s deadline, polling answered by voice, manual interrupt forcing
// the gate open, and the echo recheck undoing a barge-in.
import { describe, expect, it } from 'vitest';
import type { VoiceEvent } from '../voiceBridge';
import { DEFAULTS, UPLINK_TUNABLES, step, type Effect, type Input, type Outgoing, type State, type Tunables } from './machine';

const K: Tunables = { ...DEFAULTS, ...UPLINK_TUNABLES };

function run(inputs: Input[], from: State, k: Tunables = K) {
  let state = from;
  const effects: Effect[] = [];
  for (const i of inputs) {
    const r = step(state, i, k);
    state = r.state;
    effects.push(...r.effects);
  }
  return {
    state,
    events: effects.flatMap((e) => (e.do === 'emit' && e.event.type !== 'phase' ? [e.event] : [])),
    sent: effects.flatMap((e): Outgoing[] => (e.do === 'send' ? [e.msg] : [])),
    asr: effects.flatMap((e) => (e.do === 'asr' ? [e.op] : [])),
    forced: effects.filter((e) => e.do === 'force').length,
    timers: effects.flatMap((e) => (e.do === 'timer' ? [`${e.name}:${e.ms}`] : [])),
    phases: effects.flatMap((e) => (e.do === 'emit' && e.event.type === 'phase' ? [e.event.phase] : [])),
  };
}

const IDLE: State = { phase: 'idle', base: 'idle', by: null, tries: 0 };
const ANSWERING: State = { phase: 'answering', base: 'idle', by: null, tries: 0 };
const POLL: State = { ...IDLE, poll: { id: 'k1', n: 0, open: true } };

describe('voice machine v0.7: onset → dip → confirm → halt', () => {
  it('uses the 1 s confirmation deadline and longer listening with the uplink', () => {
    expect(K.confirmBy).toBe('voiced');
    expect(K.confirmMs).toBe(1000);
    expect(K.maxListenMs).toBeGreaterThanOrEqual(20000 + 800); // a 20 s utterance fits
    expect(DEFAULTS.confirmBy).toBe('timer'); // the v0.6 detector keeps its 300 ms timer
  });

  it('onset dips, confirmed voice halts (barge.onset before halt), then the question goes up', () => {
    const r = run(
      [
        { type: 'vad.onset', verdict: 'echo' },
        { type: 'vad.voiced', verdict: 'allow' },
        { type: 'asr.interim', text: '为什么' },
        { type: 'vad.end' },
        { type: 'asr.final', text: '为什么' },
      ],
      IDLE,
    );
    expect(r.phases).toEqual(['dipped', 'listening', 'deciding']);
    expect(r.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'vad' }, { t: 'ask', text: '为什么', via: 'speech' }]);
    expect(r.events.slice(0, 4)).toEqual<VoiceEvent[]>([
      { type: 'dip', volume: 0.2 },
      { type: 'pause', by: 'vad' },
      { type: 'dip', volume: 1 },
      { type: 'drop' },
    ]);
    expect(r.timers.slice(0, 3)).toEqual(['confirm:1000', 'confirm:null', `silence:${K.maxListenMs}`]);
    expect(r.forced).toBe(0); // only a manual interrupt forces the gate
  });

  it('a verdict of echo keeps the dip waiting; the deadline makes it a false trigger', () => {
    const r = run([{ type: 'vad.onset', verdict: 'echo' }, { type: 'vad.voiced', verdict: 'echo' }, { type: 'timer', name: 'confirm' }], IDLE);
    expect(r.phases).toEqual(['dipped', 'idle']);
    expect(r.sent).toEqual([{ t: 'barge.onset' }]);
    expect(r.events).toEqual([{ type: 'dip', volume: 0.2 }, { type: 'dip', volume: 1 }]);
    expect(r.asr).toEqual(['start', 'abort']);
  });

  it('reject: an onset is ignored, a confirmed voice during a dip is a false trigger', () => {
    expect(run([{ type: 'vad.onset', verdict: 'reject' }], IDLE)).toMatchObject({ phases: [], sent: [], events: [] });
    const r = run([{ type: 'vad.onset', verdict: 'allow' }, { type: 'vad.voiced', verdict: 'reject' }], ANSWERING);
    expect(r.phases).toEqual(['dipped', 'answering']); // back to the answer that was playing
    expect(r.events).toEqual([{ type: 'dip', volume: 0.2 }, { type: 'dip', volume: 1 }]);
  });

  it('the gate closing (drop) before confirmation restores the volume', () => {
    const r = run([{ type: 'vad.onset', verdict: 'echo' }, { type: 'vad.end' }], IDLE);
    expect(r.phases).toEqual(['dipped', 'idle']);
    expect(r.timers).toEqual(['confirm:1000', 'confirm:null']);
  });

  it('confirmed voice without an onset first halts at once; echo dips; reject does nothing', () => {
    const r = run([{ type: 'vad.voiced', verdict: 'allow' }], ANSWERING);
    expect(r.phases).toEqual(['listening']);
    expect(r.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'vad' }]);
    expect(r.events).toEqual([{ type: 'pause', by: 'vad' }, { type: 'drop' }]);
    expect(r.state).toMatchObject({ base: 'answering', by: 'vad' });
    expect(run([{ type: 'vad.voiced', verdict: 'echo' }], IDLE).phases).toEqual(['dipped']);
    expect(run([{ type: 'vad.voiced', verdict: 'reject' }], IDLE).phases).toEqual([]);
  });

  it('the v0.6 timer confirmation still works when the tunables say so', () => {
    const r = run([{ type: 'vad.onset' }, { type: 'timer', name: 'confirm' }], IDLE, DEFAULTS);
    expect(r.phases).toEqual(['dipped', 'listening']);
    expect(r.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'vad' }]);
  });

  it('while listening after a barge-in, more voice keeps the listening alive', () => {
    const listening = run([{ type: 'vad.voiced', verdict: 'allow' }], IDLE).state;
    expect(run([{ type: 'vad.voiced', verdict: 'allow' }], listening).timers).toEqual([`silence:${K.maxListenMs}`]);
    expect(run([{ type: 'vad.end' }], listening).timers).toEqual([`silence:${K.silenceMs}`]);
  });
});

describe('voice machine v0.7: manual interrupt', () => {
  it('button while playing: halt, listen, force the gate open', () => {
    const r = run([{ type: 'button' }], IDLE);
    expect(r.sent).toEqual([{ t: 'halt', by: 'button' }]);
    expect(r.forced).toBe(1);
    expect(r.asr).toEqual(['start']);
    expect(r.state).toMatchObject({ phase: 'listening', by: 'button' });
  });

  it('button during a dip: halt by button, forced open', () => {
    const r = run([{ type: 'vad.onset', verdict: 'echo' }, { type: 'button' }], IDLE);
    expect(r.sent).toEqual([{ t: 'barge.onset' }, { t: 'halt', by: 'button' }]);
    expect(r.forced).toBe(1);
    expect(r.state.phase).toBe('listening');
  });

  it('button while a poll waits: no halt, forced open, listening for the answer', () => {
    const r = run([{ type: 'button' }], POLL);
    expect(r.sent).toEqual([]);
    expect(r.forced).toBe(1);
    expect(r.state).toMatchObject({ phase: 'listening', by: 'button' });
  });

  it('button again while listening = never mind (no second force)', () => {
    const listening = run([{ type: 'button' }], IDLE).state;
    const r = run([{ type: 'button' }], listening);
    expect(r.forced).toBe(0);
    expect(r.sent).toEqual([{ t: 'resume' }]);
  });
});

describe('voice machine v0.7: polling answered by voice', () => {
  it('confirmed voice while a poll waits opens listening at once; the words go up as reply{via:"speech"}', () => {
    const r = run([{ type: 'vad.voiced', verdict: 'allow' }, { type: 'vad.end' }, { type: 'asr.final', text: '负一' }], POLL);
    expect(r.sent).toEqual([{ t: 'reply', poll: 'k1', text: '负一', via: 'speech' }]);
    expect(r.events).toEqual([{ type: 'caption', text: '负一', final: true }]); // no pause, no dip, no drop
    expect(r.phases).toEqual(['listening', 'deciding']);
    expect(r.forced).toBe(0);
  });

  it('an onset while a poll waits does the same (no verdict needed: nothing plays)', () => {
    const r = run([{ type: 'vad.onset', verdict: 'reject' }], POLL);
    expect(r.state).toMatchObject({ phase: 'listening', by: 'vad' });
    expect(r.sent).toEqual([]);
  });

  it('an echo recheck while answering a poll just stops listening (the poll keeps waiting)', () => {
    const listening = run([{ type: 'vad.voiced', verdict: 'allow' }], POLL).state;
    const r = run([{ type: 'echo' }], listening);
    expect(r.state.phase).toBe('idle');
    expect(r.state.poll?.open).toBe(true);
    expect(r.sent).toEqual([]);
  });
});

describe('voice machine v0.7: echo recheck', () => {
  it('the voice that halted the tutor was its echo: drop the listening and go on', () => {
    const listening = run([{ type: 'vad.onset', verdict: 'echo' }, { type: 'vad.voiced', verdict: 'allow' }], IDLE).state;
    const r = run([{ type: 'echo' }], listening);
    expect(r.asr).toEqual(['abort']);
    expect(r.events).toEqual([{ type: 'resume', reason: 'echo' }]);
    expect(r.sent).toEqual([{ t: 'resume' }]);
    expect(r.state.phase).toBe('idle');
  });

  it('after a button press the recheck does not apply (the student meant it)', () => {
    const listening = run([{ type: 'button' }], IDLE).state;
    expect(run([{ type: 'echo' }], listening)).toMatchObject({ sent: [], phases: [] });
  });
});
