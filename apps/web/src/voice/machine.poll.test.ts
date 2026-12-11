// v0.6 polling branch of the voice state machine (machine.ts header; docs/V05-ARCH.md §3.4, §5.4).
import { describe, expect, it } from 'vitest';
import type { PollResult } from '@lt/contracts';
import { DEFAULTS, INITIAL, hasPollVoice, pollInput, step, type Effect, type Input, type Outgoing, type PollEvent, type State } from './machine';

function run(inputs: Input[], from: State) {
  let state = from;
  const effects: Effect[] = [];
  for (const i of inputs) {
    const r = step(state, i);
    state = r.state;
    effects.push(...r.effects);
  }
  return {
    state,
    events: effects.flatMap((e) => (e.do === 'emit' && e.event.type !== 'phase' ? [e.event] : [])),
    polls: effects.flatMap((e): PollEvent[] => (e.do === 'poll' ? [e.event] : [])),
    sent: effects.flatMap((e): Outgoing[] => (e.do === 'send' ? [e.msg] : [])),
    asr: effects.flatMap((e) => (e.do === 'asr' ? [e.op] : [])),
    timers: effects.flatMap((e) => (e.do === 'timer' ? [`${e.name}:${e.ms}`] : [])),
    phases: effects.flatMap((e) => (e.do === 'emit' && e.event.type === 'phase' ? [e.event.phase] : [])),
  };
}

const IDLE: State = { phase: 'idle', base: 'idle', by: null, tries: 0 };
const OPEN: Input = { type: 'poll.open', poll: 'k1' };
const result = (r: Partial<PollResult>): Input => ({ type: 'poll.result', result: { t: 'poll.result', poll: 'k1', outcome: 'wrong', play: 'hint', tries: 1, ...r } });

describe('voice machine: polling', () => {
  it('a typed line while the poll waits is a reply, not a question; nothing is halted', () => {
    const r = run([OPEN, { type: 'typed', text: '负一' }], IDLE);
    expect(r.sent).toEqual([{ t: 'reply', poll: 'k1', text: '负一', via: 'typed' }]);
    expect(r.events).toEqual([]); // no pause, no drop
    expect(r.state.phase).toBe('deciding');
    expect(r.state.poll).toEqual({ id: 'k1', n: 0, open: false });
    expect(r.timers).toEqual([`ruling:${DEFAULTS.rulingMs}`]);
  });

  it('the button opens the microphone without a halt, and the words go up as a spoken reply', () => {
    const r = run([OPEN, { type: 'button' }, { type: 'asr.interim', text: '负' }, { type: 'asr.final', text: ' 负一 ' }], IDLE);
    expect(r.phases).toEqual(['listening', 'deciding']);
    expect(r.asr).toEqual(['start', 'abort']);
    expect(r.sent).toEqual([{ t: 'reply', poll: 'k1', text: '负一', via: 'speech' }]);
    expect(r.events).toEqual([
      { type: 'caption', text: '负', final: false },
      { type: 'caption', text: '负一', final: true },
    ]);
  });

  it('a voice onset while waiting listens at once: no dip, no barge.onset', () => {
    const r = run([OPEN, { type: 'vad.onset' }], IDLE);
    expect(r.state.phase).toBe('listening');
    expect(r.state.by).toBe('vad');
    expect(r.sent).toEqual([]);
    expect(r.events).toEqual([]);
    expect(r.timers).toEqual([`silence:${DEFAULTS.maxListenMs}`]);
  });

  it('listening that hears nothing goes back to waiting without resuming the lesson', () => {
    const vad = run([OPEN, { type: 'vad.onset' }, { type: 'asr.end' }], IDLE);
    expect(vad.state.phase).toBe('idle');
    expect(vad.state.poll?.open).toBe(true);
    expect(vad.events.some((e) => e.type === 'resume')).toBe(false);
    expect(vad.sent).toEqual([]);
    // a button press retries recognition, then asks for typing; still no resume
    const btn = run([OPEN, { type: 'button' }, { type: 'asr.end' }, { type: 'asr.end' }, { type: 'asr.end' }], IDLE);
    expect(btn.asr).toEqual(['start', 'start', 'start', 'abort']);
    expect(btn.events).toEqual([{ type: 'listen', mode: 'type' }]);
    expect(btn.state).toMatchObject({ phase: 'idle', poll: { id: 'k1', open: true } });
    expect(btn.sent).toEqual([]);
  });

  it('a tapped option is a reply with pick', () => {
    const r = run([OPEN, { type: 'pick', letter: 'B' }], IDLE);
    expect(r.sent).toEqual([{ t: 'reply', poll: 'k1', pick: 'B', via: 'tap' }]);
    // a second tap while the first is out is ignored
    expect(run([{ type: 'pick', letter: 'C' }, { type: 'typed', text: 'x' }], r.state).sent).toEqual([]);
  });

  it('countdown expiry sends poll.timeout with n counting per poll', () => {
    const a = run([OPEN, { type: 'poll.expired' }], IDLE);
    expect(a.sent).toEqual([{ t: 'poll.timeout', poll: 'k1', n: 1 }]);
    const b = run([result({ outcome: 'timeout', play: 'hint', tries: 1 }), OPEN, { type: 'poll.expired' }], a.state);
    expect(b.sent).toEqual([{ t: 'poll.timeout', poll: 'k1', n: 2 }]);
    // a different poll starts again at 1
    const c = run([{ type: 'poll.open', poll: 'k2' }, { type: 'poll.expired' }], IDLE);
    expect(c.sent).toEqual([{ t: 'poll.timeout', poll: 'k2', n: 1 }]);
    // nothing when not waiting
    expect(run([{ type: 'poll.expired' }], IDLE).sent).toEqual([]);
  });

  it('poll.result goes to the page unchanged; hint keeps the poll, right / reveal / skipped end it', () => {
    const asked = run([OPEN, { type: 'typed', text: '0' }], IDLE).state;
    const hint = run([result({})], asked);
    expect(hint.polls).toEqual([{ type: 'poll.result', result: expect.objectContaining({ outcome: 'wrong', play: 'hint' }) }]);
    expect(hint.state).toMatchObject({ phase: 'idle', poll: { id: 'k1', open: false } });
    expect(hint.timers).toEqual(['ruling:null']);
    for (const r of [result({ outcome: 'right', play: 'right', tries: 0 }), result({ play: 'reveal', tries: 2 }), result({ outcome: 'skipped', play: 'reveal', tries: 0 })]) {
      const s = run([r], asked).state;
      expect(s.phase).toBe('idle');
      expect(s.poll).toBeUndefined();
    }
  });

  it('a question instead of an answer: ruling, answer turn, then the page reopens the same poll', () => {
    const asked = run([OPEN, { type: 'typed', text: '为什么要代五' }], IDLE).state;
    const r = run(
      [
        result({ outcome: 'question', play: 'none', tries: 0 }),
        { type: 'ruling', verdict: 'commit', text: '为什么要代五', reason: null, qa: null },
        { type: 'turn.end', resume: null },
        OPEN,
      ],
      asked,
    );
    expect(r.phases).toEqual(['answering', 'idle']);
    expect(r.events.map((e) => e.type)).toEqual(['commit', 'turn.end']);
    expect(r.state.poll).toEqual({ id: 'k1', n: 0, open: true });
    // and a resume ruling for that question keeps waiting instead of resuming the lesson
    const q = run([result({ outcome: 'question', play: 'none', tries: 0 }), { type: 'ruling', verdict: 'resume', text: null, reason: 'echo', qa: null }], asked);
    expect(q.events.some((e) => e.type === 'resume')).toBe(false);
    expect(q.polls.map((p) => p.type)).toEqual(['poll.result', 'poll.wait']);
    expect(q.state).toMatchObject({ phase: 'idle', poll: { open: true } });
  });

  it('no result in time: the page is told to wait again', () => {
    const asked = run([OPEN, { type: 'typed', text: '3' }], IDLE).state;
    const r = run([{ type: 'timer', name: 'ruling' }], asked);
    expect(r.polls).toEqual([{ type: 'poll.wait', poll: 'k1' }]);
    expect(r.events).toEqual([]);
    expect(r.state).toMatchObject({ phase: 'idle', poll: { open: true } });
  });

  it('poll.close forgets the poll and stops listening quietly; stop clears it too', () => {
    const listening = run([OPEN, { type: 'button' }], IDLE).state;
    const r = run([{ type: 'poll.close' }], listening);
    expect(r.state).toMatchObject({ phase: 'idle' });
    expect(r.state.poll).toBeUndefined();
    expect(r.asr).toEqual(['abort']);
    expect(r.events).toEqual([]);
    expect(run([{ type: 'stop' }], listening).state).toEqual({ ...INITIAL, poll: undefined });
    // after the poll a typed line is a question again
    expect(run([{ type: 'typed', text: '为什么' }], r.state).sent.map((m) => m.t)).toEqual(['halt', 'ask']);
  });

  it('without a poll everything is as before (a typed question halts and asks)', () => {
    const r = run([{ type: 'typed', text: '为什么' }], IDLE);
    expect(r.sent).toEqual([{ t: 'halt', by: 'button' }, { t: 'ask', text: '为什么', via: 'typed' }]);
    // a poll.result for a poll the machine does not know is still handed on
    expect(run([result({})], IDLE).polls).toHaveLength(1);
  });

  it('hasPollVoice / pollInput', () => {
    expect(hasPollVoice({})).toBe(false);
    expect(hasPollVoice(null)).toBe(false);
    expect(hasPollVoice({ reply() {}, pollOpen() {}, pollClose() {}, pollExpired() {} })).toBe(true);
    expect(pollInput({ via: 'tap', pick: 'B' })).toEqual({ type: 'pick', letter: 'B' });
    expect(pollInput({ via: 'typed', text: ' 二 ' })).toEqual({ type: 'typed', text: '二' });
    expect(pollInput({ via: 'typed', text: ' ' })).toBeNull();
  });
});
