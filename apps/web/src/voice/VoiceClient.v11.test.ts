// VoiceClient v1.1 (docs/V11-ARCH.md §6.1, §6.3; WP11-7): a page whose board draws live figures says `caps.draw: true`
// in greet (and keeps saying it in caps.update); `live.fig` reaches the page as `{type: 'live.fig', fig}`, in the order
// it came, before the sentence that uses it. A page that did not claim drawing greets as v1.0 and ignores `live.fig`.
// A fake socket, no microphone.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, LiveFig, UpMsg, Utt } from '@lt/contracts';
import { VoiceClient, type SocketLike } from './VoiceClient';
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
}

const READY: DownMsg = { t: 'ready', session: 's1', asr: 'none', tts: 'openai:tts', model: 'echo' } as DownMsg;
const UTT: Utt = { id: 'qa.live1.u2', say: '连接 OQ。', audio: null, dur: 1200, timing: 'interp', times: [[0, 5, 0, 1200]], ops: [] } as unknown as Utt;
const ADD: LiveFig = { t: 'live.fig', turn: 1, name: 'F', add: { kind: 'solid3d', pts: { Q: [1, 1, 1] }, segs: { OQ: ['O', 'Q'] } } };

function harness(draw?: boolean) {
  const events: PageEvent[] = [];
  const client = new VoiceClient({
    url: 'ws://test/ws/session',
    mic: false,
    ...(draw === undefined ? {} : { draw }),
    deps: { socket: (url) => new FakeSocket(url), keys: new EventTarget(), permit: null },
  });
  client.on((e) => events.push(e as PageEvent));
  return { client, events, get ws() {
    return FakeSocket.all.at(-1)!;
  } };
}

async function greetOf(h: ReturnType<typeof harness>): Promise<UpMsg> {
  const started = h.client.start('p01');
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

describe('VoiceClient v1.1: live figures', () => {
  it('a drawing page greets with caps.draw true; caps keeps it', async () => {
    const h = harness(true);
    expect(await greetOf(h)).toEqual({ t: 'greet', lesson_id: 'p01', caps: { aec: false, route: 'local', asr: 'none', vad: 'none', draw: true } });
    expect(h.client.caps.draw).toBe(true);
  });

  it('without draw (or draw false) the greet is byte for byte v1.0', async () => {
    for (const draw of [undefined, false]) {
      FakeSocket.all = [];
      const greet = await greetOf(harness(draw));
      expect(JSON.stringify(greet)).toBe('{"t":"greet","lesson_id":"p01","caps":{"aec":false,"route":"local","asr":"none","vad":"none"}}');
    }
  });

  it('live.fig reaches the page unchanged, before the sentence that uses it', async () => {
    const h = harness(true);
    await greetOf(h);
    h.ws.down(READY);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null, turn: 1 } as DownMsg);
    h.ws.down(ADD);
    h.ws.down({ t: 'live.utt', seq: 0, turn: 1, utt: UTT } as DownMsg);
    const kinds = h.events.map((e) => e.type).filter((t) => t === 'live.fig' || t === 'live' || t === 'commit');
    expect(kinds).toEqual(['commit', 'live.fig', 'live']);
    expect(h.events.find((e) => e.type === 'live.fig')).toEqual({ type: 'live.fig', fig: ADD });
  });

  it('a page that did not claim drawing ignores live.fig', async () => {
    const h = harness();
    await greetOf(h);
    h.ws.down(READY);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null, turn: 1 } as DownMsg);
    h.ws.down(ADD);
    expect(h.events.some((e) => e.type === 'live.fig')).toBe(false);
  });
});
