import { describe, expect, it, vi } from 'vitest';
import {
  Downsampler, Endpointer, RATE, Utterance, createServerAsr, downsample, encodeWav, recordOnce, rmsOf, UploadError,
  type Recorder, type StartRecorder,
} from './capture';
import type { AsrCallbacks } from './speech';

const tone = (ms: number, amp = 0.3, rate = RATE): Float32Array =>
  Float32Array.from({ length: Math.round((rate * ms) / 1000) }, (_, i) => amp * Math.sin((2 * Math.PI * 440 * i) / rate));
const quiet = (ms: number, rate = RATE): Float32Array => new Float32Array(Math.round((rate * ms) / 1000));

describe('encodeWav', () => {
  it('writes a 16 kHz mono PCM16 header and clamps samples', () => {
    const buf = encodeWav(Float32Array.from([0, 1, -1, 2]));
    const v = new DataView(buf);
    const text = (o: number) => String.fromCharCode(...new Uint8Array(buf, o, 4));
    expect([text(0), text(8), text(12), text(36)]).toEqual(['RIFF', 'WAVE', 'fmt ', 'data']);
    expect([v.getUint16(20, true), v.getUint16(22, true), v.getUint32(24, true), v.getUint16(34, true)]).toEqual([1, 1, 16000, 16]);
    expect(v.getUint32(40, true)).toBe(8);
    expect(buf.byteLength).toBe(52);
    expect([v.getInt16(44, true), v.getInt16(46, true), v.getInt16(48, true), v.getInt16(50, true)]).toEqual([0, 32767, -32768, 32767]);
  });
});

describe('downsample', () => {
  it('48 kHz → 16 kHz keeps the length ratio and the level, across chunk boundaries', () => {
    const x = tone(1000, 0.5, 48000);
    const one = downsample(x, 48000);
    expect(one.length).toBe(16000);
    const d = new Downsampler(48000);
    const parts = [d.push(x.subarray(0, 1001)), d.push(x.subarray(1001))];
    expect(parts[0]!.length + parts[1]!.length).toBe(16000);
    expect(rmsOf(one)).toBeGreaterThan(0.3);
    expect(downsample(x.subarray(0, 300), 16000).length).toBe(300);
  });
});

describe('Endpointer', () => {
  it('finds the start and the end of speech by silence', () => {
    const ep = new Endpointer({ onsetMs: 100, silenceMs: 800 });
    const events: [number, string][] = [];
    let t = 0;
    const feed = (rms: number, ms: number) => {
      for (const end = t + ms; t < end; t += 32) {
        const e = ep.push(rms, t);
        if (e) events.push([t, e]);
      }
    };
    feed(0.002, 500);
    feed(0.2, 1000);
    feed(0.002, 2000);
    expect(events.map((e) => e[1])).toEqual(['speech', 'end']);
    expect(ep.speechAt).toBeGreaterThanOrEqual(480);
    expect(events[1]![0] - ep.lastVoiced).toBeGreaterThanOrEqual(800);
  });

  it('gives up when nobody speaks and cuts a monologue at maxMs', () => {
    const silent = new Endpointer({ noSpeechMs: 1000 });
    let e = null;
    for (let t = 0; !e && t < 5000; t += 32) e = silent.push(0.001, t);
    expect(e).toBe('nospeech');
    const long = new Endpointer({ maxMs: 2000 });
    const got: string[] = [];
    for (let t = 0; t < 5000; t += 32) {
      const x = long.push(0.3, t);
      if (x) got.push(x);
    }
    expect(got).toEqual(['speech', 'max']);
  });

  it('a short click is not speech', () => {
    const ep = new Endpointer({ onsetMs: 100 });
    expect(ep.push(0.5, 0)).toBeNull();
    expect(ep.push(0.5, 32)).toBeNull();
    expect(ep.push(0.001, 64)).toBeNull();
    expect(ep.speaking).toBe(false);
  });
});

describe('Utterance', () => {
  it('keeps padMs around the voice and drops the rest', () => {
    const u = new Utterance({ padMs: 300, silenceMs: 800 });
    expect(u.push(quiet(1000))).toBeNull();
    expect(u.push(tone(1200))).toBe('speech');
    expect(u.push(quiet(2000))).toBe('end');
    const { wav, ms } = u.wav();
    expect(ms).toBeGreaterThan(1200 + 300);
    expect(ms).toBeLessThan(1200 + 2 * 300 + 100);
    expect(wav.byteLength).toBe(44 + Math.round((ms * RATE) / 1000) * 2);
  });
});

/** a recorder the test drives by hand */
function fakeRecorder() {
  const r = { onFrame: null as ((x: Float32Array) => void) | null, stopped: 0, started: 0 };
  const start: StartRecorder = async (_stream, onFrame) => {
    r.started++;
    r.onFrame = onFrame;
    const rec: Recorder = { rate: 48000, stop: () => void r.stopped++ };
    return rec;
  };
  return { r, start };
}

function callbacks() {
  const log: string[] = [];
  const cb: AsrCallbacks = {
    onInterim: (t) => log.push(`interim:${t}`),
    onFinal: (t) => log.push(`final:${t}`),
    onEnd: (e) => log.push(`end:${e ?? ''}`),
  };
  return { log, cb };
}

describe('createServerAsr', () => {
  const stream = {} as MediaStream;

  it('records one question, uploads it as WAV and reports the transcript', async () => {
    const { r, start } = fakeRecorder();
    const { log, cb } = callbacks();
    const upload = vi.fn(async (wav: ArrayBuffer, ms: number) => {
      expect(new DataView(wav).getUint32(24, true)).toBe(16000);
      expect(ms).toBeGreaterThan(1000);
      return ' 为什么角BED是平面角 ';
    });
    const asr = createServerAsr(cb, { stream, upload, recorder: start });
    asr.start();
    asr.start(); // a second start while busy is ignored
    await vi.waitFor(() => expect(r.onFrame).not.toBeNull());
    r.onFrame!(quiet(500, 48000));
    r.onFrame!(tone(1200, 0.3, 48000));
    r.onFrame!(quiet(1500, 48000));
    await vi.waitFor(() => expect(log.at(-1)).toBe('end:'));
    expect(log).toEqual(['interim:（在听…）', 'interim:（识别中…）', 'final:为什么角BED是平面角', 'end:']);
    expect(upload).toHaveBeenCalledTimes(1);
    expect(r.started).toBe(1);
    expect(r.stopped).toBe(1);
  });

  it('silence ends without a result; an empty transcript is no result; failures carry their code', async () => {
    const { r, start } = fakeRecorder();
    const { log, cb } = callbacks();
    let reply: Promise<string> = Promise.resolve('');
    const asr = createServerAsr(cb, { stream, upload: () => reply, recorder: start, endpoint: { noSpeechMs: 1000 } });
    asr.start();
    await vi.waitFor(() => expect(r.onFrame).not.toBeNull());
    r.onFrame!(quiet(1500, 48000));
    expect(log).toEqual(['end:']);

    asr.start();
    await vi.waitFor(() => expect(r.started).toBe(2));
    r.onFrame!(tone(600, 0.3, 48000));
    r.onFrame!(quiet(1500, 48000));
    await vi.waitFor(() => expect(log.at(-1)).toBe('end:'));
    expect(log.filter((l) => l.startsWith('final'))).toEqual([]);

    reply = Promise.reject(new UploadError('asr_unavailable'));
    asr.start();
    await vi.waitFor(() => expect(r.started).toBe(3));
    r.onFrame!(tone(600, 0.3, 48000));
    r.onFrame!(quiet(1500, 48000));
    await vi.waitFor(() => expect(log.at(-1)).toBe('end:asr_unavailable'));
  });

  it('abort drops everything that comes later', async () => {
    const { r, start } = fakeRecorder();
    const { log, cb } = callbacks();
    let release: (t: string) => void = () => {};
    const asr = createServerAsr(cb, { stream, upload: () => new Promise((res) => (release = res)), recorder: start });
    asr.start();
    await vi.waitFor(() => expect(r.onFrame).not.toBeNull());
    r.onFrame!(tone(600, 0.3, 48000));
    r.onFrame!(quiet(1500, 48000));
    asr.abort();
    release('太晚了');
    await Promise.resolve();
    expect(log.filter((l) => !l.startsWith('interim'))).toEqual([]);
  });

  it('a recorder that cannot start ends with audio-capture', async () => {
    const { log, cb } = callbacks();
    const asr = createServerAsr(cb, { stream, upload: async () => '', recorder: () => Promise.reject(new Error('no worklet')) });
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    asr.start();
    await vi.waitFor(() => expect(log).toEqual(['end:audio-capture']));
  });
});

describe('recordOnce (settings page)', () => {
  const mic = () => {
    const track = { stop: vi.fn() };
    const getUserMedia = vi.fn(async () => ({ getTracks: () => [track] }) as unknown as MediaStream);
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
    return track;
  };

  it('records one question as a 16 kHz WAV blob and closes the microphone', async () => {
    const track = mic();
    const { r, start } = fakeRecorder();
    const got = recordOnce(new AbortController().signal, { recorder: start });
    await vi.waitFor(() => expect(r.onFrame).not.toBeNull());
    await Promise.resolve();
    r.onFrame!(quiet(500, 48000));
    r.onFrame!(tone(1200, 0.3, 48000));
    r.onFrame!(quiet(1500, 48000));
    const blob = await got;
    expect(blob.type).toBe('audio/wav');
    expect(new DataView(await blob.arrayBuffer()).getUint32(24, true)).toBe(16000);
    expect(r.stopped).toBe(1);
    expect(track.stop).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it('abort and silence reject, and the microphone is closed either way', async () => {
    const track = mic();
    const { r, start } = fakeRecorder();
    const ctl = new AbortController();
    const got = recordOnce(ctl.signal, { recorder: start });
    await vi.waitFor(() => expect(r.onFrame).not.toBeNull());
    ctl.abort();
    await expect(got).rejects.toThrow('aborted');
    expect(track.stop).toHaveBeenCalledTimes(1);

    const second = fakeRecorder();
    const quietly = recordOnce(new AbortController().signal, { recorder: second.start, endpoint: { noSpeechMs: 1000 } });
    await vi.waitFor(() => expect(second.r.onFrame).not.toBeNull());
    await Promise.resolve();
    second.r.onFrame!(quiet(1500, 48000));
    await expect(quietly).rejects.toThrow('没有听到声音');
    expect(track.stop).toHaveBeenCalledTimes(2);
    vi.unstubAllGlobals();
  });
});
