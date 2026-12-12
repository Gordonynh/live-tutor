// @vitest-environment node
// silero.ts: SIMD probe, one load at a time, Cache Storage keyed by SHA-256, the two time limits,
// abort, retry after failure, and the page-side engine / detector over a fake worker.
import { createHash } from 'node:crypto';
import { afterEach, describe, expect, it } from 'vitest';
import type { VadEdge } from '../vad';
import {
  CACHE_NAME,
  MANIFEST_FILE,
  MODEL_FILE,
  STAGE1_MS,
  STAGE2_MS,
  WASM_FILE,
  loadSilero,
  preloadSilero,
  resetSileroLoader,
  sileroCached,
  simdSupported,
  type LoaderDeps,
  type WorkerLike,
} from './silero';
import { FRAME as WORKER_FRAME, SILERO_IDLE, SILERO_PLAYING, type WorkerIn, type WorkerOut } from './sileroWorker';
import { FRAME, VOICED_P } from './silero';

describe('constants shared with the worker (kept apart so the page bundle has no ORT)', () => {
  it('frame size and voice threshold match sileroWorker', () => {
    expect(FRAME).toBe(WORKER_FRAME);
    expect(VOICED_P).toBe(SILERO_IDLE.close);
    expect(VOICED_P).toBe(SILERO_PLAYING.close);
  });
});

afterEach(() => resetSileroLoader());

const BASE = 'http://127.0.0.1:5273/lesson';
const MODEL = new Uint8Array(3000).map((_, i) => i % 251);
const WASM = new Uint8Array(5000).map((_, i) => (i * 7) % 253);
const sha = (b: Uint8Array) => createHash('sha256').update(b).digest('hex');

function manifestFor(model = MODEL, wasm = WASM) {
  return {
    files: {
      [MODEL_FILE]: { bytes: model.length, sha256: sha(model) },
      [WASM_FILE]: { bytes: wasm.length, sha256: sha(wasm) },
    },
  };
}

/** Cache Storage in memory (one shared store per test). */
class FakeCaches {
  stores = new Map<string, Map<string, Uint8Array>>();
  async open(name: string) {
    let m = this.stores.get(name);
    if (!m) this.stores.set(name, (m = new Map()));
    const store = m;
    return {
      match: async (key: string) => (store.has(key) ? new Response(store.get(key)!.slice()) : undefined),
      put: async (key: string, res: Response) => void store.set(key, new Uint8Array(await res.arrayBuffer())),
      keys: async () => [...store.keys()].map((url) => ({ url })),
      delete: async (req: { url: string }) => store.delete(req.url),
    };
  }
}

class FakeWorker implements WorkerLike {
  posted: { msg: WorkerIn; transfer?: Transferable[] }[] = [];
  terminated = false;
  private on: { message: ((e: MessageEvent<WorkerOut>) => void)[]; error: ((e: Event) => void)[] } = { message: [], error: [] };
  postMessage(msg: WorkerIn, transfer?: Transferable[]) {
    this.posted.push({ msg, transfer });
  }
  addEventListener(type: 'message' | 'error', fn: (e: never) => void) {
    (this.on[type] as ((e: never) => void)[]).push(fn);
  }
  terminate() {
    this.terminated = true;
  }
  reply(m: WorkerOut) {
    for (const fn of this.on.message) fn({ data: m } as MessageEvent<WorkerOut>);
  }
  crash(message: string) {
    for (const fn of this.on.error) fn({ message } as unknown as Event);
  }
  sent<T extends WorkerIn['t']>(t: T) {
    return this.posted.filter((p) => p.msg.t === t).map((p) => p.msg as Extract<WorkerIn, { t: T }>);
  }
}

interface Rig {
  deps: LoaderDeps;
  fetched: string[];
  workers: FakeWorker[];
  caches: FakeCaches;
  logs: string[];
  warns: string[];
  /** fire every pending timer with this delay */
  fire(ms: number): void;
  /** answer `ready` on the newest worker once it got `init` */
  ready(): Promise<void>;
  serve: Map<string, () => Promise<Response>>;
}

const flush = async () => {
  for (let i = 0; i < 20; i++) await new Promise<void>((r) => setTimeout(r, 0));
};

/** Response that only settles when the request is aborted. */
const hang = (signal?: AbortSignal | null) =>
  new Promise<Response>((_, reject) => signal?.addEventListener('abort', () => reject(signal.reason)));

function rig(opts: { simd?: boolean; caches?: FakeCaches | null; manifest?: unknown; model?: Uint8Array; wasm?: Uint8Array } = {}): Rig {
  const fetched: string[] = [];
  const workers: FakeWorker[] = [];
  const logs: string[] = [];
  const warns: string[] = [];
  const timers = new Map<number, { fn: () => void; ms: number }>();
  let id = 0;
  const caches = opts.caches === null ? null : (opts.caches ?? new FakeCaches());
  const serve = new Map<string, () => Promise<Response>>([
    [MANIFEST_FILE, async () => Response.json(opts.manifest ?? manifestFor())],
    [MODEL_FILE, async () => new Response((opts.model ?? MODEL).slice())],
    [WASM_FILE, async () => new Response((opts.wasm ?? WASM).slice())],
  ]);
  let lastSignal: AbortSignal | null | undefined;
  const r: Rig = {
    fetched,
    workers,
    caches: caches ?? new FakeCaches(),
    logs,
    warns,
    serve,
    deps: {
      fetch: async (url, init) => {
        const name = url.slice(url.lastIndexOf('/') + 1);
        expect(url).toBe(`http://127.0.0.1:5273/voice-models/${name}`);
        fetched.push(name);
        lastSignal = init?.signal;
        const make = serve.get(name);
        if (!make) return new Response('no', { status: 404 });
        const res = await Promise.race([make(), hang(init?.signal)]);
        return res;
      },
      caches: caches as unknown as CacheStorage | null,
      spawn: () => {
        const w = new FakeWorker();
        workers.push(w);
        return w;
      },
      simd: () => opts.simd ?? true,
      digest: async (b) => sha(b),
      base: BASE,
      context: true,
      log: (m) => logs.push(m),
      warn: (m) => warns.push(m),
      setTimeout: (fn, ms) => {
        timers.set(++id, { fn, ms });
        return id;
      },
      clearTimeout: (t) => void timers.delete(t as number),
      now: () => 0,
    },
    fire(ms) {
      for (const [k, t] of [...timers]) {
        if (t.ms === ms) {
          timers.delete(k);
          t.fn();
        }
      }
    },
    async ready() {
      await flush();
      const w = workers.at(-1)!;
      expect(w.sent('init')).toHaveLength(1);
      w.reply({ t: 'ready', inputs: ['input', 'state', 'sr'], outputs: ['output', 'stateN'], ms: 12 });
      await flush();
    },
  };
  void lastSignal;
  return r;
}

describe('simdSupported', () => {
  it('validates the v128 probe with WebAssembly (true in this Node)', () => {
    expect(simdSupported()).toBe(true);
  });
  it('false when validate says no, throws, or WebAssembly is missing', () => {
    expect(simdSupported({ validate: () => false })).toBe(false);
    expect(
      simdSupported({
        validate: () => {
          throw new Error('x');
        },
      }),
    ).toBe(false);
    expect(simdSupported(null)).toBe(false);
  });
  it('the probe is a module that a WebAssembly without SIMD would reject (it uses a v128 result)', () => {
    let seen: Uint8Array | null = null;
    simdSupported({ validate: (b) => ((seen = new Uint8Array(b as ArrayBuffer)), true) });
    expect(Array.from(seen!.subarray(0, 4))).toEqual([0, 97, 115, 109]);
    expect(seen!.includes(0x7b)).toBe(true); // v128 value type
  });
});

describe('loadSilero', () => {
  it('fetches the manifest, the model and the wasm, starts the worker with the bytes transferred, and caches the engine', async () => {
    const r = rig();
    const p = loadSilero(undefined, r.deps);
    await r.ready();
    const engine = await p;
    expect(r.fetched.sort()).toEqual([MANIFEST_FILE, MODEL_FILE, WASM_FILE].sort());
    const init = r.workers[0]!.posted[0]!;
    expect(init.msg).toMatchObject({ t: 'init', wasmPaths: 'http://127.0.0.1:5273/voice-models/', context: true });
    const m = init.msg as Extract<WorkerIn, { t: 'init' }>;
    expect(new Uint8Array(m.model)).toEqual(MODEL);
    expect(new Uint8Array(m.wasm!)).toEqual(WASM);
    expect(init.transfer).toEqual([m.model, m.wasm]);
    expect(engine.inputs).toEqual(['input', 'state', 'sr']);
    expect(sileroCached()).toBe(engine);
    // later lessons: no fetch, same engine
    expect(await loadSilero(undefined, r.deps)).toBe(engine);
    expect(r.fetched).toHaveLength(3);
  });

  it('one load at a time: concurrent calls share one download and one worker', async () => {
    const r = rig();
    const a = loadSilero(undefined, r.deps);
    const b = loadSilero(undefined, r.deps);
    await r.ready();
    expect(await a).toBe(await b);
    expect(r.fetched.filter((n) => n === MANIFEST_FILE)).toHaveLength(1);
    expect(r.workers).toHaveLength(1);
  });

  it('Cache Storage: a second page load reads the bytes from the cache, keyed by SHA-256', async () => {
    const caches = new FakeCaches();
    const r1 = rig({ caches });
    const p1 = loadSilero(undefined, r1.deps);
    await r1.ready();
    await p1;
    const store = caches.stores.get(CACHE_NAME)!;
    expect([...store.keys()].sort()).toEqual(
      [
        `http://127.0.0.1:5273/voice-models/${MODEL_FILE}?sha256=${sha(MODEL)}`,
        `http://127.0.0.1:5273/voice-models/${WASM_FILE}?sha256=${sha(WASM)}`,
      ].sort(),
    );
    resetSileroLoader(); // a reload: the module state is gone, the cache is not
    const r2 = rig({ caches });
    const p2 = loadSilero(undefined, r2.deps);
    await r2.ready();
    await p2;
    expect(r2.fetched).toEqual([MANIFEST_FILE]);
    expect(r2.logs.filter((l) => l === 'cache hit')).toHaveLength(2);
  });

  it('a new build (new SHA-256) downloads again and drops the stale cache entry', async () => {
    const caches = new FakeCaches();
    const r1 = rig({ caches });
    const p1 = loadSilero(undefined, r1.deps);
    await r1.ready();
    await p1;
    resetSileroLoader();
    const model2 = MODEL.map((x) => x ^ 1);
    const r2 = rig({ caches, model: model2, manifest: manifestFor(model2, WASM) });
    const p2 = loadSilero(undefined, r2.deps);
    await r2.ready();
    await p2;
    expect(r2.fetched.sort()).toEqual([MANIFEST_FILE, MODEL_FILE].sort());
    const keys = [...caches.stores.get(CACHE_NAME)!.keys()].filter((k) => k.includes(MODEL_FILE));
    expect(keys).toEqual([`http://127.0.0.1:5273/voice-models/${MODEL_FILE}?sha256=${sha(model2)}`]);
  });

  it('works without Cache Storage and without crypto.subtle (not a secure context)', async () => {
    const r = rig({ caches: null });
    r.deps.digest = null;
    const p = loadSilero(undefined, r.deps);
    await r.ready();
    await expect(p).resolves.toBeTruthy();
  });

  it('a wrong size or digest fails the load; the next call starts over', async () => {
    const r = rig({ manifest: { files: { ...manifestFor().files, [WASM_FILE]: { bytes: WASM.length, sha256: '0'.repeat(64) } } } });
    await expect(loadSilero(undefined, r.deps)).rejects.toThrow(/SHA-256/);
    expect(r.workers).toHaveLength(0);
    const r2 = rig({ manifest: { files: { ...manifestFor().files, [MODEL_FILE]: { bytes: 1, sha256: sha(MODEL) } } } });
    await expect(loadSilero(undefined, r2.deps)).rejects.toThrow(/bytes/);
    const r3 = rig();
    const p = loadSilero(undefined, r3.deps);
    await r3.ready();
    await expect(p).resolves.toBeTruthy();
  });

  it('a missing file (404) or a manifest without it fails', async () => {
    const r = rig();
    r.serve.delete(MODEL_FILE);
    await expect(loadSilero(undefined, r.deps)).rejects.toThrow(/HTTP 404/);
    const r2 = rig({ manifest: { files: {} } });
    await expect(loadSilero(undefined, r2.deps)).rejects.toThrow(/does not list/);
  });

  it(`stage 1 (${STAGE1_MS} ms): a manifest that never comes fails fast`, async () => {
    const r = rig();
    r.serve.set(MANIFEST_FILE, () => new Promise<Response>(() => {}));
    const p = loadSilero(undefined, r.deps);
    await flush();
    r.fire(STAGE2_MS); // not armed yet
    r.fire(STAGE1_MS);
    await expect(p).rejects.toThrow(/stage 1/);
  });

  it(`stage 2 (${STAGE2_MS} ms): model, wasm and worker start must finish in time`, async () => {
    const r = rig();
    r.serve.set(WASM_FILE, () => new Promise<Response>(() => {}));
    const p = loadSilero(undefined, r.deps);
    await flush();
    r.fire(STAGE1_MS); // already cleared: no effect
    await flush();
    r.fire(STAGE2_MS);
    await expect(p).rejects.toThrow(/stage 2/);
    // a worker that never answers is covered by the same limit
    const r2 = rig();
    const p2 = loadSilero(undefined, r2.deps);
    await flush();
    expect(r2.workers).toHaveLength(1);
    r2.fire(STAGE2_MS);
    await expect(p2).rejects.toThrow(/stage 2/);
    expect(r2.workers[0]!.terminated).toBe(true);
  });

  it('the caller can abort; the download stops and the next load works', async () => {
    const r = rig();
    r.serve.set(MODEL_FILE, () => new Promise<Response>(() => {}));
    const ac = new AbortController();
    const p = loadSilero(ac.signal, r.deps);
    await flush();
    ac.abort(new DOMException('left the lesson', 'AbortError'));
    await expect(p).rejects.toThrow(/left the lesson/);
    expect(r.warns).toContain('download failed');
    const r2 = rig();
    const p2 = loadSilero(undefined, r2.deps);
    await r2.ready();
    await expect(p2).resolves.toBeTruthy();
  });

  it('an already aborted signal rejects at once', async () => {
    const r = rig();
    const ac = new AbortController();
    ac.abort();
    await expect(loadSilero(ac.signal, r.deps)).rejects.toBeTruthy();
    expect(r.fetched).toEqual([]);
  });

  it('without SIMD nothing is fetched', async () => {
    const r = rig({ simd: false });
    await expect(loadSilero(undefined, r.deps)).rejects.toThrow(/SIMD/);
    expect(r.fetched).toEqual([]);
  });

  it('a worker that fails to start rejects the load and is terminated', async () => {
    const r = rig();
    const p = loadSilero(undefined, r.deps);
    await flush();
    r.workers[0]!.reply({ t: 'error', stage: 'init', message: 'no wasm' });
    await expect(p).rejects.toThrow(/no wasm/);
    expect(r.workers[0]!.terminated).toBe(true);
    expect(sileroCached()).toBeNull();
  });
});

describe('preloadSilero', () => {
  it('starts one background load; does nothing without SIMD or once loaded', async () => {
    const r = rig();
    preloadSilero(r.deps);
    preloadSilero(r.deps); // already preloading
    await r.ready();
    expect(r.workers).toHaveLength(1);
    expect(sileroCached()).not.toBeNull();
    preloadSilero(r.deps);
    await flush();
    expect(r.workers).toHaveLength(1);
    resetSileroLoader();
    const r2 = rig({ simd: false });
    preloadSilero(r2.deps);
    await flush();
    expect(r2.fetched).toEqual([]);
  });

  it('a failed preload only warns', async () => {
    const r = rig();
    r.serve.delete(MANIFEST_FILE);
    preloadSilero(r.deps);
    await flush();
    expect(r.warns).toContain('preload failed; levelVad stays');
  });
});

describe('SileroEngine and SileroVad (page side)', () => {
  async function loaded() {
    const r = rig();
    const p = loadSilero(undefined, r.deps);
    await r.ready();
    const engine = await p;
    const w = r.workers[0]!;
    return { r, engine, w };
  }

  it('push sends 512 floats with the tag, transferred; the caller keeps its Int16 frame', async () => {
    const { engine, w } = await loaded();
    const vad = engine.detector();
    const frame = new Int16Array(FRAME).fill(16384);
    vad.push(frame, 5);
    const sent = w.posted.at(-1)!;
    expect(sent.msg).toMatchObject({ t: 'frame', tag: 5 });
    const pcm = (sent.msg as Extract<WorkerIn, { t: 'frame' }>).pcm;
    expect(pcm).toBeInstanceOf(Float32Array);
    expect(pcm[0]).toBe(0.5);
    expect(sent.transfer).toEqual([pcm.buffer]);
    expect(frame[0]).toBe(16384);
    expect(() => vad.push(new Int16Array(10))).toThrow(/512/);
  });

  it('edges of the current generation reach onEdge with their tag; edges from before a reset do not', async () => {
    const { engine, w } = await loaded();
    const vad = engine.detector();
    const got: [VadEdge, number][] = [];
    vad.onEdge = (e, tag) => got.push([e, tag]);
    const gen = engine.gen;
    w.reply({ t: 'out', seq: 0, tag: 2, gen, p: 0.9, edges: ['onset'] });
    expect(got).toEqual([['onset', 2]]);
    expect(vad.lastP).toBe(0.9);
    expect(vad.voicedWithin(150)).toBe(true);
    vad.reset();
    expect(w.posted.at(-1)!.msg).toEqual({ t: 'reset' });
    w.reply({ t: 'out', seq: 1, tag: 2, gen, p: 0.9, edges: ['voiced'] }); // stale
    expect(got).toHaveLength(1);
    w.reply({ t: 'out', seq: 2, tag: 3, gen: engine.gen, p: 0.1, edges: ['quiet'] });
    expect(got).toEqual([
      ['onset', 2],
      ['quiet', 3],
    ]);
  });

  it('setPlaying is sent on change only; drops are counted', async () => {
    const { engine, w } = await loaded();
    const vad = engine.detector();
    const before = w.sent('playing').length;
    vad.setPlaying(true);
    vad.setPlaying(true);
    vad.setPlaying(false);
    expect(w.sent('playing').slice(before)).toEqual([
      { t: 'playing', on: true },
      { t: 'playing', on: false },
    ]);
    w.reply({ t: 'drop', n: 3 });
    expect(vad.stats.dropped).toBe(3);
  });

  it('a new detector (next lesson) detaches the old one; dispose resets the worker state', async () => {
    const { engine, w } = await loaded();
    const a = engine.detector();
    const seen: VadEdge[] = [];
    a.onEdge = (e) => seen.push(e);
    const b = engine.detector();
    w.reply({ t: 'out', seq: 0, tag: 0, gen: engine.gen, p: 0.9, edges: ['onset'] });
    expect(seen).toEqual([]);
    const resets = w.sent('reset').length;
    b.dispose();
    expect(w.sent('reset').length).toBe(resets + 1);
    b.push(new Int16Array(FRAME)); // ignored after dispose
    expect(w.sent('frame')).toHaveLength(0);
  });

  it('an inference error in the worker: onFail, the worker is terminated and the next load starts a new one', async () => {
    const { r, engine, w } = await loaded();
    const vad = engine.detector();
    const fails: unknown[] = [];
    vad.onFail = (e) => fails.push(e);
    w.reply({ t: 'error', stage: 'run', message: 'oom' });
    expect(fails).toHaveLength(1);
    expect(w.terminated).toBe(true);
    expect(sileroCached()).toBeNull();
    vad.push(new Int16Array(FRAME)); // no throw, nothing sent
    const p = loadSilero(undefined, r.deps);
    await r.ready();
    expect(await p).not.toBe(engine);
    expect(r.workers).toHaveLength(2);
  });

  it('a crashed worker (error event) is handled the same way', async () => {
    const { engine, w } = await loaded();
    const vad = engine.detector();
    let failed = false;
    vad.onFail = () => (failed = true);
    w.crash('script error');
    expect(failed).toBe(true);
    expect(sileroCached()).toBeNull();
  });
});
