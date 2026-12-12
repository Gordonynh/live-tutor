// Neural voice detection, page side (docs/V05-ARCH.md §6.2, §6.8; AUDIO §12): load the Silero v5
// model and the onnxruntime-web wasm from /voice-models/ (same origin; scripts/fetch-voice-models.mjs
// copies them out of node_modules at build time, the dev server serves them straight from there),
// start the Dedicated Worker (sileroWorker.ts) and hand out frame detectors for VadSwitch.
//
//  - preload: `preloadSilero()` when the lesson page opens; `loadSilero()` later finds it ready.
//  - one load at a time (a promise chain); a failed load leaves no trace, the next call retries.
//  - Cache Storage keeps the bytes across lessons and reloads, keyed by their SHA-256 from
//    /voice-models/manifest.json, so a new build with new files never reads stale ones.
//  - two time limits: 15 s for the small manifest (fail fast when the files are not served at all),
//    then 60 s for the model, the wasm and the worker start.
//  - SIMD probe: `WebAssembly.validate` on a tiny v128 module; without SIMD Silero is never loaded
//    and levelVad stays.
//  - the worker and its session outlive a lesson (a lesson only resets the RNN state); the result
//    is cached even if the caller gave up while it loaded.
//
// Frames go to the worker as 512 floats (2 KB, transferred); the page keeps its own Int16 frame
// for the pre-roll. Nothing here touches the disk or logs audio.
import type { FrameVad, VadEdge } from '../vad';
// type-only: a value import would put sileroWorker.ts (and its lazy onnxruntime-web chunk) into the page bundle
import type { WorkerIn, WorkerOut } from './sileroWorker';

/** samples per frame (= sileroWorker FRAME) */
export const FRAME = 512;
/** a frame at or above this probability counts as voice for voicedWithin() (= SILERO_IDLE.close = SILERO_PLAYING.close) */
export const VOICED_P = 0.25;

export const MODEL_DIR = '/voice-models/';
export const MANIFEST_FILE = 'manifest.json';
export const MODEL_FILE = 'silero_vad_v5.onnx';
export const WASM_FILE = 'ort-wasm-simd-threaded.wasm';
export const STAGE1_MS = 15_000;
export const STAGE2_MS = 60_000;
export const CACHE_NAME = 'lt-voice-models';
/** a progress line per MiB downloaded */
export const PROGRESS_BYTES = 1 << 20;
/** prepend the previous frame's last 64 samples; chosen by the fixture measurement (docs/handoff/V07-B.md) */
export const USE_CONTEXT = true;

export interface VoiceManifest {
  files: Record<string, { bytes: number; sha256: string }>;
}

export interface WorkerLike {
  postMessage(msg: WorkerIn, transfer?: Transferable[]): void;
  addEventListener(type: 'message', fn: (e: MessageEvent<WorkerOut>) => void): void;
  addEventListener(type: 'error', fn: (e: ErrorEvent | Event) => void): void;
  terminate(): void;
}

export interface LoaderDeps {
  fetch: (url: string, init?: RequestInit) => Promise<Response>;
  /** null when Cache Storage is unavailable (not a secure context) */
  caches: CacheStorage | null;
  spawn(): WorkerLike;
  simd(): boolean;
  /** hex SHA-256; null skips the check (no crypto.subtle outside a secure context) */
  digest: ((bytes: Uint8Array) => Promise<string>) | null;
  /** base URL the model directory resolves against */
  base: string;
  context: boolean;
  log(msg: string, extra?: Record<string, unknown>): void;
  warn(msg: string, extra?: Record<string, unknown>): void;
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(id: unknown): void;
  now(): number;
}

// (module (func (result v128) i32.const 0 i8x16.splat i8x16.popcnt))
const SIMD_PROBE = new Uint8Array([
  0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123, 3, 2, 1, 0, 10, 10, 1, 8, 0, 65, 0, 253, 15, 253, 98, 11,
]);

/** WebAssembly SIMD available? Validates (does not instantiate) a one-function v128 module. */
export function simdSupported(wasm: { validate(b: BufferSource): boolean } | null = globalThis.WebAssembly ?? null): boolean {
  try {
    return typeof wasm === 'object' && wasm !== null && wasm.validate(SIMD_PROBE);
  } catch {
    return false;
  }
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const d = await crypto.subtle.digest('SHA-256', bytes as Uint8Array<ArrayBuffer>);
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, '0')).join('');
}

export function defaultDeps(): LoaderDeps {
  const secure = typeof isSecureContext === 'boolean' ? isSecureContext : false;
  return {
    fetch: (url, init) => fetch(url, init),
    caches: secure && typeof caches === 'object' ? caches : null,
    spawn: () => new Worker(new URL('./sileroWorker.ts', import.meta.url), { type: 'module', name: 'silero' }) as WorkerLike,
    simd: () => simdSupported(),
    digest: secure && typeof crypto === 'object' && crypto.subtle ? sha256Hex : null,
    base: typeof location === 'object' ? location.href : 'http://127.0.0.1/',
    context: USE_CONTEXT,
    log: (msg, extra) => console.info(`[silero] ${msg}`, extra ?? ''),
    warn: (msg, extra) => console.warn(`[silero] ${msg}`, extra ?? ''),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
    now: () => performance.now(),
  };
}

// --- module state: one engine per page ---------------------------------------------------------

let chain: Promise<unknown> = Promise.resolve();
let cached: SileroEngine | null = null;
let preloading = false;

/** For tests: forget the cached engine (terminating its worker) and the lock. */
export function resetSileroLoader(): void {
  cached?.terminate();
  cached = null;
  chain = Promise.resolve();
  preloading = false;
}

export function sileroCached(): SileroEngine | null {
  return cached && !cached.broken ? cached : null;
}

class StageTimeout extends Error {
  constructor(stage: 1 | 2, ms: number) {
    super(`Silero load: stage ${stage} took longer than ${ms} ms`);
    this.name = 'TimeoutError';
  }
}

function abortError(signal: AbortSignal): unknown {
  return signal.reason ?? new DOMException('aborted', 'AbortError');
}

/** Load (or return) the engine. Rejects on abort, timeout, missing SIMD or any download / init error. */
export function loadSilero(signal?: AbortSignal, deps: LoaderDeps = defaultDeps()): Promise<SileroEngine> {
  const ready = sileroCached();
  if (ready) return Promise.resolve(ready);
  const run = chain.then(() => loadOnce(signal, deps));
  chain = run.catch(() => undefined); // a failure does not block the next try
  return run;
}

/** Start loading in the background (lesson page open). No-op when loaded, loading or without SIMD. */
export function preloadSilero(deps: LoaderDeps = defaultDeps()): void {
  if (sileroCached() || preloading || !deps.simd()) return;
  preloading = true;
  deps.log('preload');
  loadSilero(undefined, deps)
    .catch((e) => deps.warn('preload failed; levelVad stays', { error: String(e) }))
    .finally(() => (preloading = false));
}

async function loadOnce(signal: AbortSignal | undefined, deps: LoaderDeps): Promise<SileroEngine> {
  const ready = sileroCached();
  if (ready) return ready;
  if (signal?.aborted) throw abortError(signal);
  if (!deps.simd()) throw new Error('WebAssembly SIMD is not available; levelVad stays');
  const inner = new AbortController();
  const follow = () => inner.abort(signal ? abortError(signal) : undefined);
  signal?.addEventListener('abort', follow);
  let timer = deps.setTimeout(() => inner.abort(new StageTimeout(1, STAGE1_MS)), STAGE1_MS);
  const t0 = deps.now();
  try {
    deps.log('load', { secure: deps.caches !== null, threads: 1, proxy: false });
    const manifest = await fetchManifest(inner.signal, deps);
    deps.clearTimeout(timer);
    timer = deps.setTimeout(() => inner.abort(new StageTimeout(2, STAGE2_MS)), STAGE2_MS);
    const [model, wasm] = await Promise.all([
      asset(MODEL_FILE, manifest, inner.signal, deps),
      asset(WASM_FILE, manifest, inner.signal, deps),
    ]);
    if (inner.signal.aborted) throw abortError(inner.signal);
    const engine = await start(model, wasm, inner.signal, deps);
    cached = engine; // kept even if the caller has given up meanwhile
    deps.log('ready; kept for later lessons', { ms: Math.round(deps.now() - t0), initMs: engine.initMs });
    if (signal?.aborted) throw abortError(signal);
    return engine;
  } finally {
    deps.clearTimeout(timer);
    inner.abort();
    signal?.removeEventListener('abort', follow);
  }
}

async function fetchManifest(signal: AbortSignal, deps: LoaderDeps): Promise<VoiceManifest> {
  const url = new URL(MODEL_DIR + MANIFEST_FILE, deps.base).href;
  const res = await deps.fetch(url, { signal, cache: 'no-cache' });
  if (!res.ok) throw new Error(`${MANIFEST_FILE}: HTTP ${res.status}`);
  const m = (await res.json()) as VoiceManifest;
  if (!m || typeof m.files !== 'object') throw new Error(`${MANIFEST_FILE}: no file list`);
  return m;
}

async function asset(name: string, manifest: VoiceManifest, signal: AbortSignal, deps: LoaderDeps): Promise<Uint8Array> {
  const meta = manifest.files[name];
  if (!meta) throw new Error(`${MANIFEST_FILE} does not list ${name}`);
  const url = new URL(MODEL_DIR + name, deps.base).href;
  const key = `${url}?sha256=${meta.sha256}`;
  const store = deps.caches ? await deps.caches.open(CACHE_NAME).catch(() => null) : null;
  if (store) {
    const hit = await store.match(key).catch(() => undefined);
    if (hit) {
      const bytes = new Uint8Array(await hit.arrayBuffer());
      if (bytes.length === meta.bytes) {
        deps.log('cache hit', { name, bytes: bytes.length });
        return bytes;
      }
    }
  }
  const bytes = await download(name, url, signal, deps);
  if (bytes.length !== meta.bytes) throw new Error(`${name}: ${bytes.length} bytes, manifest says ${meta.bytes}`);
  if (deps.digest) {
    const sha = await deps.digest(bytes);
    if (sha !== meta.sha256) throw new Error(`${name}: SHA-256 does not match the manifest`);
  }
  if (store) {
    try {
      await store.put(key, new Response(bytes.slice(), { headers: { 'Content-Type': 'application/octet-stream' } }));
      for (const req of await store.keys()) {
        if (req.url.startsWith(`${url}?sha256=`) && req.url !== key) await store.delete(req);
      }
    } catch (e) {
      deps.warn('cache write failed', { name, error: String(e) });
    }
  }
  return bytes;
}

async function download(name: string, url: string, signal: AbortSignal, deps: LoaderDeps): Promise<Uint8Array> {
  const t0 = deps.now();
  let headMs = 0;
  let got = 0;
  let phase: 'head' | 'body' = 'head';
  try {
    const res = await deps.fetch(url, { signal });
    headMs = deps.now() - t0;
    deps.log('response', { name, status: res.status, ms: Math.round(headMs) });
    if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
    phase = 'body';
    let bytes: Uint8Array;
    if (res.body) {
      const reader = res.body.getReader();
      const parts: Uint8Array[] = [];
      let mark = PROGRESS_BYTES;
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          parts.push(value);
          got += value.length;
          if (got >= mark) {
            deps.log('progress', { name, bytes: got });
            mark += PROGRESS_BYTES;
          }
        }
      } finally {
        reader.releaseLock();
      }
      bytes = new Uint8Array(got);
      let at = 0;
      for (const p of parts) {
        bytes.set(p, at);
        at += p.length;
      }
    } else {
      bytes = new Uint8Array(await res.arrayBuffer());
      got = bytes.length;
    }
    const ms = deps.now() - t0;
    const bodyMs = ms - headMs;
    deps.log('downloaded', {
      name,
      bytes: got,
      ms: Math.round(ms),
      headMs: Math.round(headMs),
      bodyMs: Math.round(bodyMs),
      bytesPerSec: Math.round((got * 1000) / Math.max(1, bodyMs)),
    });
    return bytes;
  } catch (e) {
    deps.warn('download failed', {
      name,
      bytes: got,
      ms: Math.round(deps.now() - t0),
      phase,
      aborted: signal.aborted,
      error: String(e),
    });
    throw e;
  }
}

function start(model: Uint8Array, wasm: Uint8Array, signal: AbortSignal, deps: LoaderDeps): Promise<SileroEngine> {
  const own = (b: Uint8Array): ArrayBuffer =>
    b.byteOffset === 0 && b.byteLength === b.buffer.byteLength ? (b.buffer as ArrayBuffer) : (b.slice().buffer as ArrayBuffer);
  const worker = deps.spawn();
  return new Promise<SileroEngine>((resolve, reject) => {
    let settled = false;
    const fail = (err: unknown) => {
      if (settled) return;
      settled = true;
      worker.terminate();
      reject(err);
    };
    signal.addEventListener('abort', () => fail(abortError(signal)), { once: true });
    worker.addEventListener('error', (e) => fail(new Error(`Silero worker: ${(e as ErrorEvent).message ?? 'error'}`)));
    worker.addEventListener('message', (e) => {
      const m = e.data;
      if (settled) return;
      if (m.t === 'ready') {
        settled = true;
        resolve(new SileroEngine(worker, m));
      } else if (m.t === 'error') fail(new Error(`Silero worker ${m.stage}: ${m.message}`));
    });
    const modelBuf = own(model);
    const wasmBuf = own(wasm);
    worker.postMessage(
      { t: 'init', model: modelBuf, wasm: wasmBuf, wasmPaths: new URL(MODEL_DIR, deps.base).href, context: deps.context },
      [modelBuf, wasmBuf],
    );
  });
}

// --- the engine (one worker) and its detectors ---------------------------------------------------

/** The loaded worker. One detector is attached at a time (one lesson page). */
export class SileroEngine {
  readonly inputs: string[];
  readonly outputs: string[];
  readonly initMs: number;
  broken = false;
  private current: SileroVad | null = null;
  /** mirrors the worker's reset generation */
  gen = 0;
  seq = 0;

  constructor(
    private readonly worker: WorkerLike,
    ready: Extract<WorkerOut, { t: 'ready' }>,
  ) {
    this.inputs = ready.inputs;
    this.outputs = ready.outputs;
    this.initMs = ready.ms;
    worker.addEventListener('message', (e) => this.receive(e.data));
    worker.addEventListener('error', (e) => this.breakDown(new Error(`Silero worker: ${(e as ErrorEvent).message ?? 'error'}`)));
  }

  /** A detector for one lesson; a previous one is detached (and its state reset). */
  detector(): SileroVad {
    if (this.current) this.current.dispose();
    const vad = new SileroVad(this);
    this.current = vad;
    this.send({ t: 'reset' });
    this.send({ t: 'playing', on: false });
    return vad;
  }

  /** @internal */
  send(msg: WorkerIn, transfer?: Transferable[]): void {
    if (this.broken) return;
    if (msg.t === 'reset') this.gen++;
    this.worker.postMessage(msg, transfer);
  }

  /** @internal */
  detach(vad: SileroVad): void {
    if (this.current !== vad) return;
    this.current = null;
    this.send({ t: 'reset' });
  }

  terminate(): void {
    this.broken = true;
    this.worker.terminate();
  }

  private receive(m: WorkerOut): void {
    if (m.t === 'out') {
      if (m.gen === this.gen) this.current?.deliver(m.p, m.edges, m.tag);
    } else if (m.t === 'drop') this.current?.dropped(m.n);
    else if (m.t === 'error' && m.stage === 'run') this.breakDown(new Error(m.message));
  }

  private breakDown(err: Error): void {
    if (this.broken) return;
    this.broken = true;
    if (cached === this) cached = null; // the next loadSilero starts a new worker
    this.worker.terminate();
    const vad = this.current;
    this.current = null;
    vad?.fail(err);
  }
}

/** A FrameVad backed by the worker. */
export class SileroVad implements FrameVad {
  readonly kind = 'silero' as const;
  onEdge: ((edge: VadEdge, tag: number) => void) | null = null;
  onFail: ((err: unknown) => void) | null = null;
  /** last speech probability and when (performance.now) a frame was last at or above the close threshold */
  lastP = 0;
  private lastVoicedAt = -Infinity;
  private playing = false;
  private closed = false;
  readonly stats = { sent: 0, dropped: 0 };

  constructor(private readonly engine: SileroEngine) {}

  push(frame: Int16Array, tag = 0): void {
    if (this.closed) return;
    if (frame.length !== FRAME) throw new Error(`frame must be ${FRAME} samples`);
    const pcm = new Float32Array(FRAME);
    for (let i = 0; i < FRAME; i++) pcm[i] = frame[i]! / 32768;
    this.stats.sent++;
    this.engine.send({ t: 'frame', seq: this.engine.seq++, tag, pcm }, [pcm.buffer]);
  }

  setPlaying(on: boolean): void {
    if (this.closed || on === this.playing) return;
    this.playing = on;
    this.engine.send({ t: 'playing', on });
  }

  reset(): void {
    if (this.closed) return;
    this.lastP = 0;
    this.lastVoicedAt = -Infinity;
    this.engine.send({ t: 'reset' });
  }

  /** a frame at or above the close threshold within the last `ms` */
  voicedWithin(ms: number): boolean {
    return performance.now() - this.lastVoicedAt <= ms;
  }

  dispose(): void {
    if (this.closed) return;
    this.closed = true;
    this.onEdge = null;
    this.engine.detach(this);
  }

  /** @internal */
  deliver(p: number, edges: VadEdge[], tag: number): void {
    if (this.closed) return;
    this.lastP = p;
    if (p >= VOICED_P) this.lastVoicedAt = performance.now();
    for (const e of edges) this.onEdge?.(e, tag);
  }

  /** @internal */
  dropped(n: number): void {
    this.stats.dropped += n;
  }

  /** @internal */
  fail(err: unknown): void {
    if (this.closed) return;
    this.closed = true;
    this.onFail?.(err);
  }
}
