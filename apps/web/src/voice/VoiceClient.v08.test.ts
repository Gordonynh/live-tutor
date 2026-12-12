// VoiceClient v0.8 (docs/V05-ARCH.md §5.7, §7; docs/handoff/V08-0.md §7): streamed live answers. Greet says
// `caps.tts = "stream"` only once the player's ring worklet is ready (and never when it failed or took too long);
// binary down frames go to the stream sink as they are; `live.utt.stream`, `live.times` and `live.sealed` reach the
// page as events. A fake socket, no microphone.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, UpMsg, Utt } from '@lt/contracts';
import { STREAM_WAIT_MS, VoiceClient, type SocketLike, type StreamSink } from './VoiceClient';
import type { PageEvent } from './machine';

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  binaryType = 'blob';
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: UpMsg[] = [];
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string | ArrayBuffer | Int16Array) {
    if (typeof data === 'string') this.sent.push(JSON.parse(data) as UpMsg);
  }
  close() {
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
  binary(buf: ArrayBuffer) {
    this.onmessage?.({ data: buf });
  }
}

const READY: DownMsg = { t: 'ready', session: 's1', asr: 'none', tts: 'openai:tts', model: 'echo', stream: { asr: false, tts: true } };
const UTT: Utt = { id: 'qa.live1.u1', say: '因为垂足落在边上。', audio: null, dur: 1800, timing: 'interp', times: [[0, 9, 0, 1800]], ops: [] } as unknown as Utt;

function frame(stream: number, sample0: number, samples = 480): ArrayBuffer {
  const buf = new ArrayBuffer(8 + samples * 2);
  const v = new DataView(buf);
  v.setUint32(0, stream, false);
  v.setUint32(4, sample0, false);
  return buf;
}

function harness(sink: StreamSink | null) {
  const events: PageEvent[] = [];
  const client = new VoiceClient({
    url: 'ws://test/ws/session',
    mic: false,
    stream: sink,
    deps: { socket: (url) => new FakeSocket(url), keys: new EventTarget(), permit: null },
  });
  client.on((e) => events.push(e as PageEvent));
  return { client, events, get ws() {
    return FakeSocket.all.at(-1)!;
  } };
}

async function greetOf(h: ReturnType<typeof harness>, waitMs = 0): Promise<UpMsg> {
  const started = h.client.start('p03');
  await vi.advanceTimersByTimeAsync(waitMs);
  h.ws.open();
  await started;
  return h.ws.sent[0]!;
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
  vi.spyOn(console, 'info').mockImplementation(() => undefined);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('VoiceClient v0.8: streamed answers', () => {
  it('greets with caps.tts "stream" once the ring is ready, and asks for ArrayBuffer frames', async () => {
    const h = harness({ ready: Promise.resolve(true), feed: () => undefined });
    const greet = await greetOf(h);
    expect(greet).toMatchObject({ t: 'greet', caps: { tts: 'stream' } });
    expect(h.ws.binaryType).toBe('arraybuffer');
  });

  it('no caps.tts when the ring failed, when it is late, or without a sink (v0.7 greet unchanged)', async () => {
    const failed = await greetOf(harness({ ready: Promise.resolve(false), feed: () => undefined }));
    expect((failed as { caps: object }).caps).not.toHaveProperty('tts');
    const late = harness({ ready: new Promise<boolean>(() => undefined), feed: () => undefined });
    const g = await greetOf(late, STREAM_WAIT_MS + 10);
    expect((g as { caps: object }).caps).not.toHaveProperty('tts');
    const none = await greetOf(harness(null));
    expect((none as { caps: object }).caps).not.toHaveProperty('tts');
  });

  it('binary frames go to the sink unchanged; live.utt carries its stream; live.times / live.sealed reach the page', async () => {
    const fed: ArrayBuffer[] = [];
    const h = harness({ ready: Promise.resolve(true), feed: (f) => fed.push(f) });
    await greetOf(h);
    h.ws.down(READY);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null, turn: 1 } as DownMsg);
    h.ws.down({ t: 'live.utt', seq: 0, turn: 1, stream: 7, utt: UTT } as DownMsg);
    const f1 = frame(7, 0);
    const f2 = frame(7, 480);
    h.ws.binary(f1);
    h.ws.binary(f2);
    h.ws.down({ t: 'live.times', utt: UTT.id, times: [[0, 2, 0, 410], [2, 9, 410, 1690]] } as DownMsg);
    h.ws.down({ t: 'live.sealed', utt: UTT.id, dur: 1712 } as DownMsg);
    expect(fed).toEqual([f1, f2]);
    expect(fed[0]).toBe(f1);
    const live = h.events.find((e) => e.type === 'live');
    expect(live).toMatchObject({ type: 'live', seq: 0, turn: 1, stream: 7 });
    expect(h.events.find((e) => e.type === 'live.times')).toEqual({ type: 'live.times', utt: UTT.id, times: [[0, 2, 0, 410], [2, 9, 410, 1690]] });
    expect(h.events.find((e) => e.type === 'live.sealed')).toEqual({ type: 'live.sealed', utt: UTT.id, dur: 1712 });
  });

  it('a whole-sentence live.utt has no stream; frames are dropped when the page did not claim streaming', async () => {
    const fed: ArrayBuffer[] = [];
    const h = harness({ ready: Promise.resolve(false), feed: (f) => fed.push(f) });
    await greetOf(h);
    h.ws.down({ ...READY, stream: { asr: false, tts: false } } as DownMsg);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null, turn: 1 } as DownMsg);
    h.ws.down({ t: 'live.utt', seq: 0, turn: 1, utt: { ...UTT, audio: 'x.mp3' } } as DownMsg);
    h.ws.binary(frame(7, 0));
    expect(fed).toEqual([]);
    const live = h.events.find((e) => e.type === 'live');
    expect(live).toBeDefined();
    expect(live).not.toHaveProperty('stream');
  });
});
