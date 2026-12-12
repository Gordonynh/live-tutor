// sileroWorker: edge machine, queue (≤ 3, drop + RNN reset), thresholds while playing, reset
// generations and the worker message wiring, on a scripted fake session (the real model runs in
// silero.fixtures.test.ts).
import { describe, expect, it } from 'vitest';
import type { VadEdge } from '../vad';
import {
  CONTEXT,
  EDGE_START,
  FRAME,
  QUEUE_MAX,
  SILERO_IDLE,
  SILERO_PLAYING,
  SileroCore,
  edgeStep,
  inputRoles,
  serve,
  toFloat,
  type EdgeState,
  type OrtLike,
  type OrtRuntime,
  type SessionLike,
  type SileroOut,
  type TensorLike,
  type WorkerIn,
  type WorkerOut,
} from './sileroWorker';

/** Run edgeStep over a probability sequence; edges as "frame:edge". */
function edges(ps: number[], k = SILERO_IDLE): string[] {
  let s: EdgeState = { ...EDGE_START };
  const out: string[] = [];
  ps.forEach((p, i) => {
    const r = edgeStep(s, p, k);
    s = r.state;
    for (const e of r.edges) out.push(`${i}:${e}`);
  });
  return out;
}

describe('edgeStep', () => {
  it('onset on the first frame at the open threshold, voiced after 4 speech frames, quiet after 7 silent ones', () => {
    expect(edges([0, 0.35, 0.9, 0.9, 0.9, 0.9, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0])).toEqual(['1:onset', '4:voiced', '12:quiet']);
  });

  it('the hysteresis band (0.25 ≤ p < 0.35) neither counts as speech nor as silence', () => {
    // 3 speech frames + band frames: never voiced; band frames do not end it either
    expect(edges([0.5, 0.5, 0.5, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3])).toEqual(['0:onset']);
    // a band frame between silent frames does not restart the count
    expect(edges([0.5, 0.5, 0.5, 0.5, 0.1, 0.1, 0.1, 0.3, 0.1, 0.1, 0.1, 0.1])).toEqual(['0:onset', '3:voiced', '11:quiet']);
  });

  it('a short onset that never reaches voiced still ends with quiet (a misfire)', () => {
    expect(edges([0.6, 0.6, 0, 0, 0, 0, 0, 0, 0])).toEqual(['0:onset', '8:quiet']);
  });

  it('speech frames reset the silent run', () => {
    const ps = [0.9, 0.9, 0.9, 0.9, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.9, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1];
    expect(edges(ps)).toEqual(['0:onset', '3:voiced', '17:quiet']);
  });

  it('while the tutor plays: 0.5 to open, 9 frames to confirm', () => {
    expect(edges([0.45, 0.45, 0.45], SILERO_PLAYING)).toEqual([]);
    const ps = Array(10).fill(0.6);
    expect(edges(ps, SILERO_PLAYING)).toEqual(['0:onset', '8:voiced']);
    expect(edges(ps, SILERO_IDLE)).toEqual(['0:onset', '3:voiced']);
  });

  it('minFrames 1 gives onset and voiced on the same frame, in that order', () => {
    expect(edges([0.9], { ...SILERO_IDLE, minFrames: 1 })).toEqual(['0:onset', '0:voiced']);
  });

  it('is pure: the input state is not changed', () => {
    const s: EdgeState = { ...EDGE_START };
    edgeStep(s, 0.9, SILERO_IDLE);
    expect(s).toEqual(EDGE_START);
  });
});

describe('inputRoles', () => {
  it('reads the names of the v5 model and of other exports', () => {
    expect(inputRoles(['input', 'state', 'sr'])).toEqual({ audio: 'input', state: 'state', rate: 'sr' });
    expect(inputRoles(['sr', 'x', 'h'])).toEqual({ audio: 'x', state: 'h', rate: 'sr' });
    expect(inputRoles(['a', 'b', 'c'])).toEqual({ audio: 'a', state: 'b', rate: 'c' });
    expect(() => inputRoles(['input'])).toThrow(/3/);
  });
});

// --- fake ORT ----------------------------------------------------------------------------------

class FakeTensor implements TensorLike {
  constructor(
    readonly type: string,
    readonly data: Float32Array | BigInt64Array,
    readonly dims: readonly number[],
  ) {}
}

const fakeOrt: OrtLike = { Tensor: FakeTensor as unknown as OrtLike['Tensor'] };

interface Call {
  audio: Float32Array;
  state: Float32Array;
  rate: bigint;
  done(p: number): void;
  fail(err: unknown): void;
}

/** A session whose runs stay pending until the test settles them (or `auto` answers at once). */
class FakeSession implements SessionLike {
  readonly inputNames = ['input', 'state', 'sr'];
  readonly outputNames = ['output', 'stateN'];
  calls: Call[] = [];
  auto: ((audio: Float32Array) => number) | null = null;
  private n = 0;

  run(feeds: Record<string, TensorLike>): Promise<Record<string, TensorLike>> {
    const audio = feeds.input!.data as Float32Array;
    const state = feeds.state!.data as Float32Array;
    const rate = (feeds.sr!.data as BigInt64Array)[0]!;
    const step = ++this.n;
    const result = (p: number) => ({
      output: new FakeTensor('float32', [p] as unknown as Float32Array, [1, 1]), // exact p (no float32 rounding)
      // the new state remembers how many runs fed it, so a reset is visible as zeros again
      stateN: new FakeTensor('float32', new Float32Array(256).fill(state[0]! + 1), [2, 1, 128]),
    });
    if (this.auto) return Promise.resolve(result(this.auto(audio)));
    return new Promise((resolve, reject) => {
      this.calls.push({ audio, state, rate, done: (p) => resolve(result(p)), fail: reject });
      void step;
    });
  }

  /** settle the oldest pending run and let the core continue */
  async settle(p: number): Promise<Call> {
    const c = this.calls.shift();
    if (!c) throw new Error('no pending run');
    c.done(p);
    await tick();
    return c;
  }
}

const tick = () => new Promise<void>((r) => setTimeout(r, 0));
const frame = (v = 0.01) => new Float32Array(FRAME).fill(v);

function core(opts: Partial<ConstructorParameters<typeof SileroCore>[2]> = {}) {
  const session = new FakeSession();
  const outs: SileroOut[] = [];
  const drops: number[] = [];
  const fails: unknown[] = [];
  const c = new SileroCore(fakeOrt, session, {
    onOut: (o) => outs.push(o),
    onDrop: (n) => drops.push(n),
    onFail: (e) => fails.push(e),
    ...opts,
  });
  return { c, session, outs, drops, fails };
}

describe('SileroCore', () => {
  it('feeds audio [1, 512], the RNN state [2, 1, 128] and the rate 16000, and carries the state forward', async () => {
    const { c, session, outs } = core();
    c.push(frame(0.5), 0, 7);
    c.push(frame(0.25), 1, 7);
    const first = await session.settle(0.9);
    expect(first.audio.length).toBe(FRAME);
    expect(first.audio[0]).toBe(0.5);
    expect(first.state.length).toBe(256);
    expect(first.state[0]).toBe(0);
    expect(first.rate).toBe(16000n);
    const second = await session.settle(0.9);
    expect(second.state[0]).toBe(1); // the state returned by the first run
    expect(outs.map((o) => [o.seq, o.tag, o.p])).toEqual([
      [0, 7, 0.9],
      [1, 7, 0.9],
    ]);
    expect(outs[0]!.edges).toEqual(['onset']);
  });

  it('with context: 576 samples, the previous frame’s last 64 in front', async () => {
    const { c, session } = core({ context: true });
    const a = Float32Array.from({ length: FRAME }, (_, i) => i / FRAME);
    c.push(a, 0);
    c.push(frame(0.7), 1);
    const first = await session.settle(0.1);
    expect(first.audio.length).toBe(CONTEXT + FRAME);
    expect(Array.from(first.audio.subarray(0, CONTEXT))).toEqual(Array(CONTEXT).fill(0));
    const second = await session.settle(0.1);
    expect(Array.from(second.audio.subarray(0, CONTEXT))).toEqual(Array.from(a.subarray(FRAME - CONTEXT)));
    expect(second.audio[CONTEXT]).toBeCloseTo(0.7);
  });

  it(`keeps at most ${QUEUE_MAX} frames waiting; one more drops them and resets the RNN state, not the edge machine`, async () => {
    const { c, session, outs, drops } = core();
    c.push(frame(), 0); // running
    await tick();
    c.push(frame(), 1);
    c.push(frame(), 2);
    c.push(frame(), 3); // 3 waiting
    expect(c.stats.maxQueue).toBe(3);
    expect(drops).toEqual([]);
    c.push(frame(), 4); // overflow: 1, 2, 3 dropped
    expect(drops).toEqual([3]);
    expect(c.stats).toMatchObject({ dropped: 3, overflows: 1 });
    await session.settle(0.9); // frame 0: onset
    const next = await session.settle(0.9); // frame 4: after the RNN reset
    expect(next.state[0]).toBe(0);
    expect(outs.map((o) => o.seq)).toEqual([0, 4]);
    expect(outs.map((o) => o.edges)).toEqual([['onset'], []]); // still the same segment: no second onset
  });

  it('a running frame does not count as waiting', async () => {
    const { c, drops } = core();
    for (let i = 0; i < 4; i++) c.push(frame(), i); // 1 running + 3 waiting
    expect(drops).toEqual([]);
  });

  it('reset(): waiting frames dropped, the running one’s result discarded, RNN and edge machine restart', async () => {
    const { c, session, outs } = core();
    c.push(frame(), 0);
    c.push(frame(), 1);
    await tick();
    c.reset();
    expect(c.generation).toBe(1);
    await session.settle(0.9); // frame 0 belongs to generation 0: no output
    expect(outs).toEqual([]);
    c.push(frame(), 2);
    const after = await session.settle(0.9);
    expect(after.state[0]).toBe(0);
    expect(outs).toEqual([{ seq: 2, tag: 0, gen: 1, p: 0.9, edges: ['onset'] }]);
  });

  it('setPlaying switches the thresholds from the next frame on', async () => {
    const { c, session, outs } = core();
    session.auto = () => 0.45;
    c.setPlaying(true);
    expect(c.playing).toBe(true);
    for (let i = 0; i < 3; i++) c.push(frame(), i);
    await c.idle();
    expect(outs.flatMap((o) => o.edges)).toEqual([]); // 0.45 < 0.5
    c.setPlaying(false);
    c.push(frame(), 3);
    await c.idle();
    expect(outs.at(-1)!.edges).toEqual(['onset']); // 0.45 ≥ 0.35
  });

  it('an inference error stops the core and reports once', async () => {
    const { c, session, fails, outs } = core();
    c.push(frame(), 0);
    c.push(frame(), 1);
    session.calls.shift()!.fail(new Error('boom'));
    await tick();
    expect(fails).toHaveLength(1);
    expect(c.failed).toBe(true);
    c.push(frame(), 2);
    expect(session.calls).toHaveLength(0);
    expect(outs).toEqual([]);
  });

  it('a missing state or a non-number probability is an error', async () => {
    const session = new FakeSession();
    session.run = async () => ({ output: new FakeTensor('float32', Float32Array.of(NaN), [1, 1]), stateN: new FakeTensor('float32', new Float32Array(256), [2, 1, 128]) });
    const fails: unknown[] = [];
    const c = new SileroCore(fakeOrt, session, { onOut: () => {}, onFail: (e) => fails.push(e) });
    c.push(frame(), 0);
    await c.idle();
    expect(String(fails[0])).toMatch(/not a number/);
    const s2 = new FakeSession();
    s2.run = async () => ({ output: new FakeTensor('float32', Float32Array.of(0.5), [1, 1]) });
    const fails2: unknown[] = [];
    const c2 = new SileroCore(fakeOrt, s2, { onOut: () => {}, onFail: (e) => fails2.push(e) });
    c2.push(frame(), 0);
    await c2.idle();
    expect(String(fails2[0])).toMatch(/RNN state/);
  });

  it('rejects frames that are not 512 samples', () => {
    const { c } = core();
    expect(() => c.push(new Float32Array(480), 0)).toThrow(/512/);
  });

  // Worst case: a frame starts running with 3 waiting behind it; while it runs a 4th arrives (overflow:
  // the 3 go, the 4th waits) and a 5th: its result comes out 5 frames behind the newest. Never more.
  it('a slow model never builds up delay: with inference 3× slower than real time, results stay ≤ 5 frames behind', async () => {
    const { c, session, outs } = core();
    const lag: number[] = [];
    let pushed = 0;
    // 30 frames arrive; the model finishes one run for every three frames that arrive
    for (let i = 0; i < 30; i++) {
      c.push(frame(), pushed++);
      if (i % 3 === 2 && session.calls.length) {
        const before = outs.length;
        await session.settle(0.1);
        for (const o of outs.slice(before)) lag.push(pushed - 1 - o.seq);
      }
    }
    expect(c.stats.overflows).toBeGreaterThan(0);
    expect(Math.max(...lag)).toBeLessThanOrEqual(QUEUE_MAX + 2);
  });
});

describe('toFloat', () => {
  it('scales Int16 by 1/32768', () => {
    expect(Array.from(toFloat(Int16Array.of(0, 16384, -32768, 32767)))).toEqual([0, 0.5, -1, 32767 / 32768]);
  });
});

// --- worker wiring ----------------------------------------------------------------------------

function fakeScope() {
  const posted: WorkerOut[] = [];
  let listener: ((e: MessageEvent<WorkerIn>) => void) | null = null;
  return {
    posted,
    scope: {
      postMessage: (m: WorkerOut) => posted.push(m),
      addEventListener: (_t: 'message', fn: (e: MessageEvent<WorkerIn>) => void) => (listener = fn),
    },
    send: (m: WorkerIn) => listener!({ data: m } as MessageEvent<WorkerIn>),
  };
}

function fakeRuntime(session: SessionLike, fail = false) {
  const env: OrtRuntime['env'] = { wasm: {} };
  const created: Uint8Array[] = [];
  const rt: OrtLike & OrtRuntime = {
    ...fakeOrt,
    env,
    InferenceSession: {
      create: async (m: Uint8Array) => {
        created.push(m);
        if (fail) throw new Error('bad model');
        return session;
      },
    },
  };
  return { rt, env, created };
}

describe('serve (worker side)', () => {
  it('init configures ORT (1 thread, no proxy, given wasm bytes) and answers ready with the names', async () => {
    const session = new FakeSession();
    session.auto = () => 0.9;
    const { rt, env, created } = fakeRuntime(session);
    const w = fakeScope();
    serve(w.scope, async () => rt);
    const wasm = new Uint8Array([1, 2, 3]).buffer;
    w.send({ t: 'init', model: new Uint8Array([9]).buffer, wasm, wasmPaths: 'http://x/voice-models/', context: true });
    await tick();
    expect(env).toMatchObject({ logLevel: 'error', wasm: { numThreads: 1, proxy: false, initTimeout: 60000 } });
    expect(Array.from(env.wasm.wasmBinary as Uint8Array)).toEqual([1, 2, 3]);
    expect(env.wasm.wasmPaths).toBeUndefined(); // the bundled glue stays in use (a directory would make ORT import a separate .mjs)
    expect(Array.from(created[0]!)).toEqual([9]);
    expect(w.posted[0]).toMatchObject({ t: 'ready', inputs: ['input', 'state', 'sr'], outputs: ['output', 'stateN'] });
    w.send({ t: 'frame', seq: 0, tag: 3, pcm: frame() });
    await tick();
    expect(w.posted[1]).toEqual({ t: 'out', seq: 0, tag: 3, gen: 0, p: 0.9, edges: ['onset'] as VadEdge[] });
  });

  it('playing and reset sent while ORT starts are applied once it is ready; frames before ready are not kept', async () => {
    const session = new FakeSession();
    session.auto = () => 0.45;
    const { rt, env } = fakeRuntime(session);
    const w = fakeScope();
    serve(w.scope, async () => rt);
    w.send({ t: 'init', model: new ArrayBuffer(1), wasm: null, wasmPaths: 'http://x/voice-models/', context: false });
    w.send({ t: 'playing', on: true });
    w.send({ t: 'frame', seq: 0, tag: 0, pcm: frame() });
    w.send({ t: 'reset' });
    await tick();
    await tick();
    w.send({ t: 'frame', seq: 1, tag: 0, pcm: frame() });
    await tick();
    const outs = w.posted.filter((m) => m.t === 'out');
    expect(outs).toEqual([{ t: 'out', seq: 1, tag: 0, gen: 1, p: 0.45, edges: [] }]); // 0.45 < 0.5 (playing)
    expect(env.wasm.wasmPaths).toEqual({ wasm: 'http://x/voice-models/ort-wasm-simd-threaded.wasm' });
  });

  it('a model that does not load answers error/init; an inference error answers error/run', async () => {
    const w = fakeScope();
    serve(w.scope, async () => fakeRuntime(new FakeSession(), true).rt);
    w.send({ t: 'init', model: new ArrayBuffer(1), wasm: null, wasmPaths: 'http://x/', context: false });
    await tick();
    expect(w.posted).toEqual([{ t: 'error', stage: 'init', message: 'Error: bad model' }]);

    const session = new FakeSession();
    const w2 = fakeScope();
    serve(w2.scope, async () => fakeRuntime(session).rt);
    w2.send({ t: 'init', model: new ArrayBuffer(1), wasm: null, wasmPaths: 'http://x/', context: false });
    await tick();
    w2.send({ t: 'frame', seq: 0, tag: 0, pcm: frame() });
    session.calls[0]!.fail(new Error('oom'));
    await tick();
    expect(w2.posted.at(-1)).toEqual({ t: 'error', stage: 'run', message: 'Error: oom' });
  });

  it('drops are reported', async () => {
    const session = new FakeSession();
    const w = fakeScope();
    serve(w.scope, async () => fakeRuntime(session).rt);
    w.send({ t: 'init', model: new ArrayBuffer(1), wasm: null, wasmPaths: 'http://x/', context: false });
    await tick();
    for (let i = 0; i < 5; i++) w.send({ t: 'frame', seq: i, tag: 0, pcm: frame() });
    expect(w.posted.filter((m) => m.t === 'drop')).toEqual([{ t: 'drop', n: 3 }]);
  });
});
