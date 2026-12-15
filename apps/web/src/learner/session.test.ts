// The v1.0 fields of the lesson socket (voice/VoiceClient.ts; docs/V10-ARCH.md §8.2): `greet.learner` and `greet.chat`
// when the page knows them, `pos.rate` when the page reports a rate; without them the frames are the v0.9 ones.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UpMsg } from '@lt/contracts';
import { VoiceClient, type SocketLike, type VoiceOptions } from '../voice/VoiceClient';

class Sock implements SocketLike {
  static last: Sock | null = null;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: UpMsg[] = [];
  constructor(public url: string) {
    Sock.last = this;
  }
  send(data: string) {
    this.sent.push(JSON.parse(data) as UpMsg);
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
}

async function started(opts: VoiceOptions): Promise<Sock> {
  const c = new VoiceClient({ url: 'ws://test/ws/session', mic: false, ...opts, deps: { socket: (u) => new Sock(u), asr: () => null } });
  const p = c.start('p01');
  await vi.advanceTimersByTimeAsync(0);
  Sock.last!.open();
  await p;
  Sock.last!.onmessage?.({ data: JSON.stringify({ t: 'ready', session: 's1', asr: 'none', tts: 'none', model: 'echo' }) });
  c.setPosition({ stanza: 'b2', utt: 'b2.u1', ms: 10, state: 'playing' });
  return Sock.last!;
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('greet and pos (v1.0)', () => {
  it('carries the learner, the chat session and the rate', async () => {
    let rate = 1.25;
    const ws = await started({ learner: 'lr0000000000bb', chat: 's0000000000ab', rate: () => rate });
    expect(ws.sent[0]).toMatchObject({ t: 'greet', lesson_id: 'p01', learner: 'lr0000000000bb', chat: 's0000000000ab' });
    expect(ws.sent.filter((m) => m.t === 'pos').at(-1)).toMatchObject({ t: 'pos', stanza: 'b2', rate: 1.25 });
    rate = 9; // out of the contract's range: left out
    ws.sent.length = 0;
    await vi.advanceTimersByTimeAsync(1100);
    const ws2 = await started({ rate: () => rate });
    expect(ws2.sent.filter((m) => m.t === 'pos').at(-1)).not.toHaveProperty('rate');
  });
  it('leaves the fields out without them (v0.9 frames)', async () => {
    const ws = await started({ learner: null });
    expect(Object.keys(ws.sent[0]!).sort()).toEqual(['caps', 'lesson_id', 't']);
    expect(Object.keys(ws.sent.filter((m) => m.t === 'pos').at(-1)!).sort()).toEqual(['ms', 'stanza', 'state', 't', 'utt']);
  });
});
