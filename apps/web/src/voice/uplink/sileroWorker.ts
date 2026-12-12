// Neural voice detection, worker side (docs/V05-ARCH.md §6.2; AUDIO §13): Silero v5 on
// onnxruntime-web in a Dedicated Worker, one 512-sample frame (32 ms at 16 kHz) at a time.
//
// Three parts, so the same code runs in the worker and in Node tests:
//  - `edgeStep`: the frame-level state machine (pure). Speech probability per frame → `onset`
//    (first frame over the open threshold), `voiced` (enough frames: a real start) and `quiet`
//    (the end, also for an onset that never reached `voiced`).
//  - `SileroCore`: the ORT session, the RNN state [2,1,128] and a queue of at most 3 waiting
//    frames. When a fourth frame arrives the waiting ones are dropped and the RNN state is reset
//    (the model must not see a jump in the audio as if it were continuous). The edge machine is
//    kept, so one utterance is not split in two by a hiccup.
//  - the worker wiring at the bottom, active only inside a worker. ORT is imported dynamically on
//    `init`, so importing this module for its types or constants pulls no ORT code into the page.
//
// Thresholds follow whether the tutor is playing: idle 0.35 / 0.25 with 4 frames to confirm,
// playing 0.5 / 0.25 with 9 frames; 7 quiet frames end a segment in both. Input and output names
// are read from the session, never hard-coded. Audio frames live only in memory and are dropped
// after inference.
import type { VadEdge } from '../vad';

export const FRAME = 512;
export const RATE = 16000;
/** frames waiting for inference; one more and the waiting ones are dropped (with an RNN reset) */
export const QUEUE_MAX = 3;
/** samples of the previous frame put in front of the next one when `context` is on (Silero's own reference does this) */
export const CONTEXT = 64;

export interface SileroParams {
  /** probability at or above which a frame is speech */
  open: number;
  /** probability below which a frame is silence (between the two: no change) */
  close: number;
  /** speech frames from `onset` to `voiced` */
  minFrames: number;
  /** consecutive silent frames that end a segment */
  endFrames: number;
}

export const SILERO_IDLE: Readonly<SileroParams> = { open: 0.35, close: 0.25, minFrames: 4, endFrames: 7 };
export const SILERO_PLAYING: Readonly<SileroParams> = { open: 0.5, close: 0.25, minFrames: 9, endFrames: 7 };

export interface EdgeState {
  /** inside a segment (after `onset`, before `quiet`) */
  speaking: boolean;
  /** speech frames in this segment */
  frames: number;
  /** consecutive silent frames while speaking */
  still: number;
  /** `voiced` already sent for this segment */
  confirmed: boolean;
}

export const EDGE_START: Readonly<EdgeState> = { speaking: false, frames: 0, still: 0, confirmed: false };

/** One frame of the edge machine: the next state and the edges this frame produced (in order). */
export function edgeStep(s: EdgeState, p: number, k: SileroParams): { state: EdgeState; edges: VadEdge[] } {
  const edges: VadEdge[] = [];
  let { speaking, frames, still, confirmed } = s;
  if (p >= k.open) {
    still = 0;
    if (!speaking) {
      speaking = true;
      frames = 0;
      confirmed = false;
      edges.push('onset');
    }
    frames++;
    if (!confirmed && frames >= k.minFrames) {
      confirmed = true;
      edges.push('voiced');
    }
  } else if (p < k.close && speaking) {
    still++;
    if (still >= k.endFrames) {
      speaking = false;
      frames = 0;
      still = 0;
      confirmed = false;
      edges.push('quiet');
    }
  }
  return { state: { speaking, frames, still, confirmed }, edges };
}

// --- the session (structural types, so tests can pass onnxruntime-web or a fake) -------------------

export interface TensorLike {
  readonly data: ArrayLike<number | bigint> | Float32Array | BigInt64Array;
  readonly dims: readonly number[];
}

export interface OrtLike {
  Tensor: new (type: 'float32' | 'int64', data: Float32Array | BigInt64Array, dims: readonly number[]) => TensorLike;
}

export interface SessionLike {
  readonly inputNames: readonly string[];
  readonly outputNames: readonly string[];
  run(feeds: Record<string, TensorLike>): Promise<Record<string, TensorLike>>;
}

/** Which session input is the audio, the RNN state and the sample rate (by name, then by position). */
export function inputRoles(names: readonly string[]): { audio: string; state: string; rate: string } {
  const rate = names.find((n) => /^sr$|rate/i.test(n));
  const state = names.find((n) => n !== rate && /state|^h$|^h0$/i.test(n));
  const audio = names.find((n) => n !== rate && n !== state);
  if (rate && state && audio) return { audio, state, rate };
  if (names.length < 3) throw new Error(`Silero model has ${names.length} inputs, expected 3`);
  return { audio: names[0]!, state: names[1]!, rate: names[2]! };
}

export interface SileroOut {
  seq: number;
  /** caller's tag for the frame (the uplink's gen), echoed back */
  tag: number;
  /** reset generation the frame belongs to; outputs of an older generation are stale */
  gen: number;
  p: number;
  edges: VadEdge[];
}

export interface SileroStats {
  frames: number;
  dropped: number;
  /** RNN resets after a full queue */
  overflows: number;
  /** most frames ever waiting */
  maxQueue: number;
  /** total inference time */
  inferMs: number;
}

export interface CoreOptions {
  /** prepend the last 64 samples of the previous frame (576-sample input) */
  context?: boolean;
  queueMax?: number;
  onOut(out: SileroOut): void;
  onDrop?(n: number): void;
  /** inference failed: the core stops; the page goes back to levelVad */
  onFail?(err: unknown): void;
  now?: () => number;
}

interface Waiting {
  pcm: Float32Array;
  seq: number;
  tag: number;
  gen: number;
}

/** Owns the RNN state, the edge machine and the frame queue for one session. */
export class SileroCore {
  readonly stats: SileroStats = { frames: 0, dropped: 0, overflows: 0, maxQueue: 0, inferMs: 0 };
  private readonly roles: { audio: string; state: string; rate: string };
  private readonly rate: TensorLike;
  private rnn: TensorLike;
  private ctx = new Float32Array(CONTEXT);
  private edge: EdgeState = { ...EDGE_START };
  private params: SileroParams = SILERO_IDLE;
  private queue: Waiting[] = [];
  private busy = false;
  private gen = 0;
  /** zero the RNN state (and the context) before the next inference */
  private freshRnn = false;
  /** also restart the edge machine (after `reset()`) */
  private freshEdge = false;
  private dead = false;
  private drained: (() => void)[] = [];
  private readonly now: () => number;

  constructor(
    private readonly ort: OrtLike,
    private readonly session: SessionLike,
    private readonly opts: CoreOptions,
  ) {
    this.roles = inputRoles(session.inputNames);
    this.rate = new ort.Tensor('int64', BigInt64Array.from([BigInt(RATE)]), [1]);
    this.rnn = this.zeroState();
    this.now = opts.now ?? (() => performance.now());
  }

  get playing(): boolean {
    return this.params === SILERO_PLAYING;
  }

  get failed(): boolean {
    return this.dead;
  }

  get generation(): number {
    return this.gen;
  }

  /** One frame, as floats in [-1, 1] (Int16 / 32768). Inference runs in arrival order. */
  push(pcm: Float32Array, seq: number, tag = 0): void {
    if (this.dead) return;
    if (pcm.length !== FRAME) throw new Error(`Silero frame must be ${FRAME} samples, got ${pcm.length}`);
    const max = this.opts.queueMax ?? QUEUE_MAX;
    if (this.queue.length >= max) {
      const n = this.queue.length;
      this.queue = [];
      this.stats.dropped += n;
      this.stats.overflows++;
      this.freshRnn = true;
      this.opts.onDrop?.(n);
    }
    this.queue.push({ pcm, seq, tag, gen: this.gen });
    this.stats.maxQueue = Math.max(this.stats.maxQueue, this.queue.length);
    if (!this.busy) void this.pump();
  }

  /** Thresholds for "tutor playing" (0.5 / 9 frames) or idle (0.35 / 4 frames); from the next frame on. */
  setPlaying(on: boolean): void {
    this.params = on ? SILERO_PLAYING : SILERO_IDLE;
  }

  /** Forget everything (new listening turn, mute, playback over): queue, RNN state, edge machine. */
  reset(): void {
    this.gen++;
    this.queue = [];
    this.freshRnn = true;
    this.freshEdge = true;
  }

  /** Resolves when no frame is waiting or running. */
  idle(): Promise<void> {
    if (!this.busy && this.queue.length === 0) return Promise.resolve();
    return new Promise((r) => this.drained.push(r));
  }

  private zeroState(): TensorLike {
    return new this.ort.Tensor('float32', new Float32Array(2 * 1 * 128), [2, 1, 128]);
  }

  private async pump(): Promise<void> {
    this.busy = true;
    try {
      while (this.queue.length && !this.dead) {
        const item = this.queue.shift()!;
        if (this.freshRnn) {
          this.rnn = this.zeroState();
          this.ctx.fill(0);
          this.freshRnn = false;
        }
        if (this.freshEdge) {
          this.edge = { ...EDGE_START };
          this.freshEdge = false;
        }
        let p: number;
        try {
          p = await this.infer(item.pcm);
        } catch (err) {
          this.dead = true;
          this.queue = [];
          this.opts.onFail?.(err);
          break;
        }
        if (item.gen !== this.gen) continue; // reset while it ran
        const step = edgeStep(this.edge, p, this.params);
        this.edge = step.state;
        this.opts.onOut({ seq: item.seq, tag: item.tag, gen: item.gen, p, edges: step.edges });
      }
    } finally {
      this.busy = false;
      for (const r of this.drained.splice(0)) r();
    }
  }

  private async infer(pcm: Float32Array): Promise<number> {
    let input = pcm;
    if (this.opts.context) {
      input = new Float32Array(CONTEXT + FRAME);
      input.set(this.ctx, 0);
      input.set(pcm, CONTEXT);
      this.ctx = pcm.slice(FRAME - CONTEXT);
    }
    const t0 = this.now();
    const out = await this.session.run({
      [this.roles.audio]: new this.ort.Tensor('float32', input, [1, input.length]),
      [this.roles.state]: this.rnn,
      [this.roles.rate]: this.rate,
    });
    this.stats.inferMs += this.now() - t0;
    this.stats.frames++;
    let prob: TensorLike | undefined;
    let next: TensorLike | undefined;
    for (const name of this.session.outputNames) {
      const t = out[name];
      if (!t) continue;
      if (t.data.length === 2 * 128) next = t;
      else if (t.data.length === 1) prob = t;
    }
    if (!next) throw new Error('Silero gave no RNN state');
    if (!prob) throw new Error('Silero gave no probability');
    const p = Number(prob.data[0]);
    if (!Number.isFinite(p)) throw new Error(`Silero probability is not a number: ${String(prob.data[0])}`);
    this.rnn = next;
    return p;
  }
}

/** Int16 PCM → floats in [-1, 1), into `out` if given. */
export function toFloat(frame: Int16Array, out = new Float32Array(frame.length)): Float32Array {
  for (let i = 0; i < frame.length; i++) out[i] = frame[i]! / 32768;
  return out;
}

// --- messages between the page (silero.ts) and the worker ------------------------------------------

export type WorkerIn =
  /** model and wasm bytes are transferred; `wasm` null = ORT fetches the wasm from the `wasmPaths` directory */
  | { t: 'init'; model: ArrayBuffer; wasm: ArrayBuffer | null; wasmPaths: string; context: boolean }
  /** one frame as floats (the buffer is transferred) */
  | { t: 'frame'; seq: number; tag: number; pcm: Float32Array }
  | { t: 'playing'; on: boolean }
  | { t: 'reset' };

export type WorkerOut =
  | { t: 'ready'; inputs: string[]; outputs: string[]; ms: number }
  | { t: 'out'; seq: number; tag: number; gen: number; p: number; edges: VadEdge[] }
  | { t: 'drop'; n: number }
  | { t: 'error'; stage: 'init' | 'run'; message: string };

interface WorkerScope {
  postMessage(msg: WorkerOut): void;
  addEventListener(type: 'message', fn: (e: MessageEvent<WorkerIn>) => void): void;
}

/** Wires a SileroCore to worker messages. Exported for tests (a fake scope and a fake ORT). */
export function serve(scope: WorkerScope, loadOrt: () => Promise<OrtLike & OrtRuntime>): void {
  let core: SileroCore | null = null;
  const early: WorkerIn[] = [];
  let starting = false;
  const handle = (msg: WorkerIn): void => {
    if (msg.t === 'init') return void init(msg);
    if (!core) {
      if (starting && msg.t !== 'frame') early.push(msg); // frames before `ready` are not kept
      return;
    }
    if (msg.t === 'frame') core.push(msg.pcm, msg.seq, msg.tag);
    else if (msg.t === 'playing') core.setPlaying(msg.on);
    else if (msg.t === 'reset') core.reset();
  };
  const init = async (msg: Extract<WorkerIn, { t: 'init' }>): Promise<void> => {
    if (core || starting) return;
    starting = true;
    const t0 = performance.now();
    try {
      const ort = await loadOrt();
      ort.env.logLevel = 'error';
      ort.env.wasm.numThreads = 1; // not cross-origin isolated: no SharedArrayBuffer
      ort.env.wasm.proxy = false; // we are the worker already
      ort.env.wasm.initTimeout = 60000;
      // The bundled build carries its own JS glue; setting wasmPaths to a directory would make it
      // import a separate glue .mjs instead. With the bytes in hand only wasmBinary is set; without
      // them only the wasm file's URL is overridden.
      if (msg.wasm) ort.env.wasm.wasmBinary = new Uint8Array(msg.wasm);
      else ort.env.wasm.wasmPaths = { wasm: new URL('ort-wasm-simd-threaded.wasm', msg.wasmPaths).href };
      const session = await ort.InferenceSession.create(new Uint8Array(msg.model));
      core = new SileroCore(ort, session, {
        context: msg.context,
        onOut: (o) => scope.postMessage({ t: 'out', ...o }),
        onDrop: (n) => scope.postMessage({ t: 'drop', n }),
        onFail: (err) => scope.postMessage({ t: 'error', stage: 'run', message: String(err) }),
      });
      scope.postMessage({
        t: 'ready',
        inputs: [...session.inputNames],
        outputs: [...session.outputNames],
        ms: Math.round(performance.now() - t0),
      });
      for (const m of early.splice(0)) handle(m);
    } catch (err) {
      scope.postMessage({ t: 'error', stage: 'init', message: String(err) });
    } finally {
      starting = false;
    }
  };
  scope.addEventListener('message', (e) => handle(e.data));
}

/** The part of onnxruntime-web's module the worker configures. */
export interface OrtRuntime {
  env: {
    logLevel?: string;
    wasm: { numThreads?: number; proxy?: boolean; initTimeout?: number; wasmPaths?: unknown; wasmBinary?: unknown };
  };
  InferenceSession: { create(model: Uint8Array): Promise<SessionLike> };
}

const g = globalThis as { WorkerGlobalScope?: abstract new () => unknown };
if (typeof g.WorkerGlobalScope === 'function' && globalThis instanceof g.WorkerGlobalScope) {
  serve(globalThis as unknown as WorkerScope, async () => (await import('onnxruntime-web/wasm')) as unknown as OrtLike & OrtRuntime);
}
