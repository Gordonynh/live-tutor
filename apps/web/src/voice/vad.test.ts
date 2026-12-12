// vad.ts: the v0.4–v0.6 entry point keeps working on top of the new loader: Silero when SIMD and the
// model are there, the RMS gate otherwise.
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  simd: true,
  load: null as null | (() => Promise<unknown>),
  rms: 0,
}));

vi.mock('./uplink/silero', () => ({
  simdSupported: () => h.simd,
  loadSilero: () => (h.load ? h.load() : Promise.reject(new Error('no model'))),
}));
vi.mock('./rms', () => ({
  createRmsVad: () => {
    h.rms++;
    return { kind: 'rms', voiced: () => false, stop: () => {} };
  },
}));

import { createVad } from './vad';

const stream = {} as MediaStream;
const cb = { onOnset: () => {}, onEnd: () => {} };

afterEach(() => {
  h.simd = true;
  h.load = null;
  h.rms = 0;
  vi.unstubAllGlobals();
});

describe('createVad', () => {
  it('silero: false → the RMS gate, Silero not loaded', async () => {
    h.load = () => Promise.reject(new Error('must not load'));
    const vad = await createVad(stream, cb, { silero: false });
    expect(vad.kind).toBe('rms');
    expect(h.rms).toBe(1);
  });

  it('no SIMD → the RMS gate', async () => {
    h.simd = false;
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect((await createVad(stream, cb)).kind).toBe('rms');
  });

  it('model not loadable → the RMS gate', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect((await createVad(stream, cb)).kind).toBe('rms');
  });

  it('loaded: frames from a 16 kHz ScriptProcessor go to the Silero detector; onset / quiet map to onOnset / onEnd', async () => {
    const pushed: Int16Array[] = [];
    const det = {
      onEdge: null as null | ((e: string, tag: number) => void),
      onFail: null as null | ((e: unknown) => void),
      push: (f: Int16Array) => pushed.push(f.slice()),
      setPlaying: vi.fn(),
      voicedWithin: () => true,
      dispose: vi.fn(),
    };
    h.load = async () => ({ detector: () => det });
    const node = {
      onaudioprocess: null as null | ((ev: { inputBuffer: { getChannelData(): Float32Array } }) => void),
      connect: vi.fn(),
      disconnect: vi.fn(),
    };
    const src = { connect: vi.fn(), disconnect: vi.fn() };
    const ctxs: { sampleRate: number; closed: boolean }[] = [];
    class FakeContext {
      state = 'running';
      destination = {};
      closed = false;
      constructor(readonly opts: { sampleRate: number }) {
        ctxs.push({ sampleRate: opts.sampleRate, closed: false });
      }
      createMediaStreamSource = () => src;
      createScriptProcessor = (size: number) => {
        expect(size).toBe(512);
        return node;
      };
      resume = async () => {};
      close = async () => void (ctxs.at(-1)!.closed = true);
    }
    vi.stubGlobal('AudioContext', FakeContext);
    const events: string[] = [];
    const vad = await createVad(stream, { onOnset: () => events.push('onset'), onEnd: () => events.push('end') });
    expect(vad.kind).toBe('silero');
    expect(ctxs[0]!.sampleRate).toBe(16000);
    node.onaudioprocess!({ inputBuffer: { getChannelData: () => new Float32Array(512).fill(0.5) } });
    expect(pushed).toHaveLength(1);
    expect(pushed[0]![0]).toBe(16384);
    det.onEdge!('onset', 0);
    det.onEdge!('voiced', 0);
    det.onEdge!('quiet', 0);
    expect(events).toEqual(['onset', 'end']);
    expect(vad.voiced()).toBe(true);
    vad.setPlaying!(true);
    expect(det.setPlaying).toHaveBeenCalledWith(true);
    vad.stop();
    expect(det.dispose).toHaveBeenCalled();
    expect(ctxs[0]!.closed).toBe(true);
  });
});
