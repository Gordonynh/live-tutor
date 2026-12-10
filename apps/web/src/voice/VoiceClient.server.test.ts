// VoiceClient with server speech recognition (v0.4): `ready.stt` → record → `utter` + binary frame →
// `asr.final` → `ask {via: "speech"}`, and the fallbacks server → Web Speech → typing.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, UpMsg } from '@lt/contracts';
import type { VoiceEvent } from '../voiceBridge';
import { createServerAsr, type StartRecorder } from './capture';
import { VoiceClient, type SocketLike, type VoiceDeps, type VoiceOptions } from './VoiceClient';
import type { AsrCallbacks } from './speech';

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  /** text frames parsed; binary frames as `bin:<bytes>` */
  frames: (UpMsg | string)[] = [];
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string | ArrayBuffer) {
    this.frames.push(typeof data === 'string' ? (JSON.parse(data) as UpMsg) : `bin:${data.byteLength}`);
  }
  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  down(msg: DownMsg) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  take(): string[] {
    return this.frames.splice(0).map((m) =>
      typeof m === 'string' ? m : m.t === 'ask' ? `ask:${m.via}:${m.text}` : m.t === 'utter' ? `utter:${m.id}:${m.bytes}` : m.t,
    );
  }
}

const tone = (ms: number, amp = 0.3, rate = 48000): Float32Array =>
  Float32Array.from({ length: Math.round((rate * ms) / 1000) }, (_, i) => amp * Math.sin((2 * Math.PI * 440 * i) / rate));
const quiet = (ms: number, rate = 48000): Float32Array => new Float32Array(Math.round((rate * ms) / 1000));

function harness(opts: VoiceOptions = {}, over: Partial<VoiceDeps> = {}) {
  const track = { stop: vi.fn(), getSettings: () => ({ echoCancellation: true }), readyState: 'live' };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream;
  const h = {
    web: [] as string[],
    webCb: null as AsrCallbacks | null,
    frame: null as ((x: Float32Array) => void) | null,
    recorders: 0,
    events: [] as VoiceEvent[],
    client: null as unknown as VoiceClient,
    get ws() {
      return FakeSocket.all.at(-1)!;
    },
    errors: () => h.events.filter((e) => e.type === 'error').map((e) => (e as { code: string }).code),
  };
  const recorder: StartRecorder = async (_s, onFrame) => {
    h.recorders++;
    h.frame = onFrame;
    return { rate: 48000, stop: () => (h.frame = null) };
  };
  h.client = new VoiceClient({
    url: 'ws://test/ws/session',
    asr: 'auto',
    ...opts,
    deps: {
      socket: (url) => new FakeSocket(url),
      mic: async () => stream,
      vad: async () => ({ kind: 'rms', voiced: () => true, stop: () => {} }),
      asr: (cb) => {
        h.webCb = cb;
        return { start: () => h.web.push('start'), abort: () => h.web.push('abort') };
      },
      capture: (cb, s, upload) => createServerAsr(cb, { stream: s, upload, recorder }),
      keys: null,
      ...over,
    },
  });
  h.client.on((e) => h.events.push(e));
  return h;
}

async function ready(h: ReturnType<typeof harness>, stt: string | null = 'conn:whisper-1') {
  const started = h.client.start('p01');
  await vi.advanceTimersByTimeAsync(0);
  h.ws.open();
  await started;
  h.ws.down({ t: 'ready', session: 's1', asr: 'web-speech', tts: 'none', model: 'echo', ...(stt ? { stt } : {}) });
  h.ws.take();
}

/** press the button and say one question into the fake recorder */
async function speak(h: ReturnType<typeof harness>) {
  h.client.interrupt();
  await vi.waitFor(() => expect(h.frame).not.toBeNull());
  h.frame!(quiet(300));
  h.frame!(tone(1000));
  h.frame!(quiet(1200));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'] });
  FakeSocket.all = [];
});
afterEach(() => vi.useRealTimers());

describe('VoiceClient with server recognition', () => {
  it('ready.stt switches to the server: utter + binary, asr.final, then ask via speech', async () => {
    const h = harness();
    await ready(h);
    expect(h.client.caps.asr).toBe('server');
    expect(h.events.find((e) => e.type === 'ready')).toMatchObject({ stt: 'conn:whisper-1' });
    await speak(h);
    const sent = h.ws.take();
    expect(sent[0]).toBe('halt');
    expect(sent[1]).toMatch(/^utter:u1:\d+$/);
    expect(sent[2]).toBe(`bin:${sent[1]!.split(':')[2]}`); // the binary frame right after its utter
    expect(Number(sent[1]!.split(':')[2])).toBeLessThan(1_000_000);
    expect(h.web.filter((op) => op === 'start')).toEqual([]); // Web Speech never started
    h.ws.down({ t: 'asr.final', id: 'u1', text: '为什么角BED是平面角' });
    await vi.waitFor(() => expect(h.client.phase).toBe('deciding'));
    expect(h.ws.take()).toEqual(['ask:speech:为什么角BED是平面角']);
  });

  it('greets with asr "server" after a reconnect', async () => {
    const h = harness();
    await ready(h);
    h.ws.close();
    await vi.advanceTimersByTimeAsync(1000);
    h.ws.open();
    const greet = h.ws.frames[0] as Extract<UpMsg, { t: 'greet' }>;
    expect(greet.t).toBe('greet');
    expect(greet.caps.asr).toBe('server');
  });

  it('asr=web, or no stt on the server: Web Speech', async () => {
    const forced = harness({ asr: 'web' });
    await ready(forced);
    expect(forced.client.caps.asr).toBe('speech');
    forced.client.interrupt();
    expect(forced.web).toEqual(['start']);
    expect(forced.recorders).toBe(0);
    FakeSocket.all = [];
    const none = harness();
    await ready(none, null);
    expect(none.client.caps.asr).toBe('speech');
  });

  it('asr_unavailable from the server: falls back to Web Speech and listens again', async () => {
    const h = harness();
    await ready(h);
    await speak(h);
    h.ws.take();
    h.ws.down({ t: 'error', code: 'asr_unavailable', message: '服务端没有配置语音识别' });
    await vi.waitFor(() => expect(h.web.filter((op) => op === 'start')).toEqual(['start']));
    expect(h.client.caps.asr).toBe('speech');
    expect(h.client.phase).toBe('listening');
    expect(h.errors()).toContain('asr_unavailable');
    expect(h.events.filter((e) => e.type === 'caps').at(-1)).toMatchObject({ asr: true });
  });

  it('asr_failed: the error is shown and the button listening tries again with the server', async () => {
    const h = harness();
    await ready(h);
    await speak(h);
    h.ws.down({ t: 'error', code: 'asr_failed', message: '语音识别失败，请再说一次或打字' });
    await vi.waitFor(() => expect(h.recorders).toBe(2));
    expect(h.client.caps.asr).toBe('server');
    expect(h.errors()).toEqual(['asr_failed']);
  });

  it('three asr_failed in a row: Web Speech takes over (FIX4)', async () => {
    const h = harness();
    await ready(h);
    await speak(h);
    for (let n = 1; n <= 3; n++) {
      if (n > 1) {
        // still listening with the server: say it again into the new recorder
        await vi.waitFor(() => expect(h.frame).not.toBeNull());
        h.frame!(quiet(300));
        h.frame!(tone(1000));
        h.frame!(quiet(1200));
      }
      await vi.waitFor(() => expect(h.ws.take().some((f) => f.startsWith('utter:'))).toBe(true));
      h.ws.down({ t: 'error', code: 'asr_failed', message: '语音识别失败，请再说一次或打字' });
      if (n < 3) await vi.waitFor(() => expect(h.recorders).toBe(n + 1));
    }
    // the machine stops listening after its retries; the next question is heard by Web Speech
    await vi.waitFor(() => expect(h.client.caps.asr).toBe('speech'));
    expect(h.events.filter((e) => e.type === 'caps').at(-1)).toMatchObject({ asr: true });
    expect(h.recorders).toBe(3);
  });

  it('no Web Speech either: typing only after the server gives up', async () => {
    const h = harness({}, { asr: () => null });
    await ready(h);
    await speak(h);
    h.ws.down({ t: 'error', code: 'asr_unavailable', message: 'x' });
    await vi.waitFor(() => expect(h.events.some((e) => e.type === 'listen')).toBe(true));
    expect(h.client.caps.asr).toBe('none');
  });

  it('the recogniser does not answer: the upload times out and listening goes on', async () => {
    const h = harness({ sttWaitMs: 2000 });
    await ready(h);
    await speak(h);
    await vi.advanceTimersByTimeAsync(2100);
    await vi.waitFor(() => expect(h.recorders).toBe(2));
  });
});
