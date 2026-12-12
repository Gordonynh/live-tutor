// gate: state sequences, pre-roll on opening, tail, 20 s cap, forceOpen, echo-gate holding.
import { describe, expect, it } from 'vitest';
import {
  BLOCKED_FRAMES, FORCE_FRAMES, Gate, MAX_FRAMES, NO_ECHO, TAIL_LEVEL, TAIL_NEURAL, type GateAct, type GateEnv,
} from './gate';

const F = (v: number) => new Int16Array(512).fill(v);
const idle: GateEnv = { verdict: 'allow', echo: NO_ECHO, neural: false };
const kinds = (acts: GateAct[]) => acts.map((a) => (a.k === 'send' ? (a.pre ? 'pre' : 'send') : a.k));

describe('gate', () => {
  it('uses the V05 §6.3 / AUDIO §14.10 frame counts', () => {
    expect([TAIL_NEURAL, TAIL_LEVEL, FORCE_FRAMES, BLOCKED_FRAMES, MAX_FRAMES]).toEqual([7, 1, 94, 19, 625]);
  });

  it('closed → open (pre-roll first, oldest first, then the live frame) → tail → closed', () => {
    const g = new Gate();
    for (let i = 1; i <= 30; i++) expect(g.frame(F(i), 0.001, idle)).toEqual([]);
    expect(g.pre.count('all')).toBe(27);
    const open = g.edge('voiced', idle);
    expect(open[0]).toEqual({ k: 'open', why: 'voice', preMs: 864 });
    expect(open.slice(1).map((a) => (a.k === 'send' ? a.pcm[0] : null))).toEqual(Array.from({ length: 27 }, (_, i) => i + 4));
    expect(g.state).toBe('open');
    expect(g.pre.size).toBe(0);
    expect(kinds(g.frame(F(31), 0.1, idle))).toEqual(['send']);
    expect(g.edge('quiet', idle)).toEqual([]);
    expect(g.state).toBe('tail');
    expect(kinds(g.frame(F(32), 0.001, idle))).toEqual(['send', 'close']);
    expect(g.state).toBe('closed');
  });

  it('tail is 7 frames with sileroWorker, and a voice inside the tail carries on the same utterance', () => {
    const g = new Gate();
    const env = { ...idle, neural: true };
    g.edge('voiced', env);
    g.edge('quiet', env);
    const states: string[] = [];
    for (let i = 0; i < 3; i++) {
      g.frame(F(1), 0, env);
      states.push(g.state);
    }
    expect(g.edge('voiced', env)).toEqual([]); // no new open
    expect(g.state).toBe('open');
    g.edge('quiet', env);
    const acts: GateAct[] = [];
    for (let i = 0; i < 7; i++) acts.push(...g.frame(F(1), 0, env));
    expect(kinds(acts)).toEqual([...Array(7).fill('send'), 'close']);
    expect(acts.at(-1)).toEqual({ k: 'close', reason: 'end' });
    expect(states).toEqual(['tail', 'tail', 'tail']);
  });

  it('closes with `max` after 625 frames, pre-roll included', () => {
    const g = new Gate();
    for (let i = 0; i < 27; i++) g.frame(F(i), 0, idle);
    g.edge('voiced', idle);
    let closeAt = -1;
    for (let i = 0; i < 700 && closeAt < 0; i++) {
      const acts = g.frame(F(1), 0.1, idle);
      if (acts.some((a) => a.k === 'close')) {
        closeAt = i;
        expect(acts.at(-1)).toEqual({ k: 'close', reason: 'max' });
      }
    }
    expect(closeAt + 1 + 27).toBe(MAX_FRAMES); // 598 live frames + 27 pre-roll = 625 = 640 000 bytes
    expect(g.state).toBe('closed');
    // still talking, no new edge: stays closed and fills the pre-roll again
    g.frame(F(2), 0.1, idle);
    expect(g.state).toBe('closed');
    expect(g.pre.size).toBe(1);
  });

  it('onset then quiet without opening: drop', () => {
    const g = new Gate();
    expect(g.edge('onset', idle)).toEqual([{ k: 'onset' }]);
    expect(g.edge('onset', idle)).toEqual([]);
    expect(g.edge('quiet', idle)).toEqual([{ k: 'drop' }]);
    expect(g.edge('quiet', idle)).toEqual([]);
  });

  it('echo mode: voice is held until the echo gate verifies it, `blocked` after exactly 19 frames', () => {
    const g = new Gate();
    const held: GateEnv = { verdict: 'echo', echo: { verified: false, dipOk: true, thr: 0.05 }, neural: false };
    expect(g.edge('voiced', held)).toEqual([{ k: 'onset' }]);
    expect(g.held).toBe(true);
    const acts: GateAct[] = [];
    for (let i = 0; i < 25; i++) acts.push(...g.frame(F(i), 0.1, held));
    expect(kinds(acts)).toEqual(['blocked']);
    expect(g.state).toBe('closed');
    const ok: GateEnv = { ...held, echo: { ...held.echo, verified: true } };
    const opened = g.frame(F(99), 0.1, ok);
    expect(opened[0]).toMatchObject({ k: 'open', why: 'voice' });
    expect(kinds(opened).slice(-1)).toEqual(['send']); // the live frame after the pre-roll
  });

  it('reject (AEC converging) holds the voice; allow later opens it with the pre-roll', () => {
    const g = new Gate();
    const rej: GateEnv = { ...idle, verdict: 'reject' };
    g.edge('voiced', rej);
    for (let i = 0; i < 5; i++) g.frame(F(i), 0.1, rej);
    expect(g.state).toBe('closed');
    const acts = g.frame(F(5), 0.1, idle);
    expect(acts[0]).toEqual({ k: 'open', why: 'voice', preMs: 5 * 32 });
  });

  it('echo mode: frames the echo gate takes for echo stay out unless they lead into the voice', () => {
    const g = new Gate();
    const env: GateEnv = { verdict: 'echo', echo: { verified: false, dipOk: false, thr: 0.05 }, neural: false };
    for (let i = 0; i < 10; i++) g.frame(F(10 + i), 0.01, env); // below the echo threshold: echo
    g.frame(F(2), 0.08, env); // above: may be a voice
    g.frame(F(3), 0.01, { ...env, echo: { ...env.echo, dipOk: true } }); // dip-worthy window: voice-like
    expect(g.pre.count('all')).toBe(2); // allow mode would not reach back over an echo frame
    const open = g.edge('voiced', { ...env, echo: { verified: true, dipOk: true, thr: 0.05 } });
    const pre = open.filter((a) => a.k === 'send').map((a) => (a as { pcm: Int16Array }).pcm[0]);
    expect(pre).toEqual([17, 18, 19, 2, 3]); // 3 frames of lead-in, then the run; contiguous
  });

  it('forceOpen: opens at once, closes with `abort` after 94 frames without a voice', () => {
    const g = new Gate();
    for (let i = 0; i < 10; i++) g.frame(F(i), 0, idle);
    const acts = g.force(false, true);
    expect(acts[0]).toEqual({ k: 'open', why: 'force', preMs: 320 });
    g.edge('quiet', idle); // ignored while forced and nothing heard
    expect(g.state).toBe('open');
    let closed: GateAct | undefined;
    let n = 0;
    while (!closed && n < 200) {
      n++;
      closed = g.frame(F(1), 0, idle).find((a) => a.k === 'close');
    }
    expect(n).toBe(FORCE_FRAMES);
    expect(closed).toEqual({ k: 'close', reason: 'abort' });
  });

  it('forceOpen with a voice: ends normally (tail, `end`); keepPre=false sends no idle frames', () => {
    const g = new Gate();
    for (let i = 0; i < 10; i++) g.frame(F(i), 0, idle);
    expect(g.force(false, false)[0]).toEqual({ k: 'open', why: 'force', preMs: 0 });
    g.frame(F(1), 0, idle);
    g.edge('voiced', idle);
    g.frame(F(1), 0.1, idle);
    g.edge('quiet', idle);
    expect(g.state).toBe('tail');
    expect(g.frame(F(1), 0, idle).at(-1)).toEqual({ k: 'close', reason: 'end' });
  });

  it('forceOpen while already talking counts the voice as heard', () => {
    const g = new Gate();
    g.force(true, true);
    g.edge('quiet', idle);
    expect(g.state).toBe('tail');
  });

  it('abort: closes an open utterance with `abort`, drops a candidate, clears the pre-roll', () => {
    const g = new Gate();
    g.frame(F(1), 0, idle);
    g.edge('onset', idle);
    expect(g.abort()).toEqual([{ k: 'drop' }]);
    expect(g.pre.size).toBe(0);
    g.edge('voiced', idle);
    expect(g.abort()).toEqual([{ k: 'close', reason: 'abort' }]);
    expect(g.abort()).toEqual([]);
  });
});
