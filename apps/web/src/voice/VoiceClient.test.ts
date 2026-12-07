import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, UpMsg, Utt } from '@lt/contracts';
import type { VoiceEvent } from '../voiceBridge';
import { VoiceClient, type SocketLike, type VoiceDeps } from './VoiceClient';
import type { AsrCallbacks } from './speech';
import type { VadCallbacks } from './vad';

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: UpMsg[] = [];
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data) as UpMsg);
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
  /** messages sent since the last call, as "t" or "t:detail" */
  take(): string[] {
    return this.sent.splice(0).map((m) => (m.t === 'halt' ? `halt:${m.by}` : m.t === 'ask' ? `ask:${m.via}:${m.text}` : m.t));
  }
}

const READY: DownMsg = { t: 'ready', session: 's1', asr: 'web-speech', tts: 'none', model: 'echo' };
const utt = (id: string): Utt => ({ id, say: '因为。', audio: null, dur: 600, timing: 'interp', times: [], ops: [] });

function harness(over: Partial<VoiceDeps> = {}) {
  const keys = new EventTarget();
  const track = { stop: vi.fn(), getSettings: () => ({ echoCancellation: true }), readyState: 'live' };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream;
  const h = {
    keys, track,
    vad: null as VadCallbacks | null,
    voiced: true,
    vadStopped: false,
    asr: null as AsrCallbacks | null,
    asrOps: [] as string[],
    events: [] as VoiceEvent[],
    client: null as unknown as VoiceClient,
    /** events since the last call, without phase changes */
    take: () => h.events.splice(0).filter((e) => e.type !== 'phase').map((e) => e.type),
    get ws() {
      return FakeSocket.all.at(-1)!;
    },
  };
  h.client = new VoiceClient({
    url: 'ws://test/ws/session',
    deps: {
      socket: (url) => new FakeSocket(url),
      mic: async () => stream,
      vad: async (_s, cb) => {
        h.vad = cb;
        return { kind: 'silero', voiced: () => h.voiced, stop: () => (h.vadStopped = true) };
      },
      asr: (cb) => {
        h.asr = cb;
        return { start: () => h.asrOps.push('start'), abort: () => h.asrOps.push('abort') };
      },
      keys,
      ...over,
    },
  });
  h.client.on((e) => h.events.push(e));
  return h;
}

/** start() and bring the session to idle at b3.u2 */
async function ready(h: ReturnType<typeof harness>) {
  const started = h.client.start('p01');
  await vi.advanceTimersByTimeAsync(0);
  h.ws.open();
  await started;
  h.ws.down(READY);
  h.client.setPosition({ beat: 'b3', utt: 'b3.u2', ms: 2400.4, state: 'playing' });
  h.ws.take();
  h.take();
}

const space = (target?: object) => {
  const e = new Event('keydown', { cancelable: true });
  Object.assign(e, { code: 'Space', repeat: false });
  if (target) Object.defineProperty(e, 'target', { value: target });
  return e;
};

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
});
afterEach(() => vi.useRealTimers());

describe('VoiceClient', () => {
  it('says hello with its capabilities and reports the position', async () => {
    const h = harness();
    const started = h.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    expect(h.client.phase).toBe('off');
    h.ws.open();
    await started;
    expect(h.ws.url).toBe('ws://test/ws/session');
    expect(h.ws.sent).toEqual([
      { t: 'hello', lesson_id: 'p01', caps: { aec: true, route: 'local', asr: 'speech', vad: 'silero' } },
    ]);
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
    expect(h.events[0]).toEqual({ type: 'ready', session: 's1', asr: 'web-speech', tts: 'none', model: 'echo' });

    h.ws.take();
    const pos = { beat: 'b3', utt: 'b3.u2', ms: 100.6, state: 'playing' as const };
    h.client.setPosition(pos);
    h.client.setPosition({ ...pos, ms: 400 }); // same sentence, less than a second later: not sent
    expect(h.ws.sent).toEqual([{ t: 'pos', beat: 'b3', utt: 'b3.u2', ms: 101, state: 'playing' }]);
    vi.advanceTimersByTime(1000);
    h.client.setPosition({ ...pos, ms: 1100 });
    h.client.setPosition({ ...pos, ms: 1200, state: 'paused' });
    expect(h.ws.take()).toEqual(['pos', 'pos', 'pos']);
  });

  it('onset → duck → pause → ask → commit → live → turn.end', async () => {
    const h = harness();
    await ready(h);

    h.vad!.onOnset();
    expect(h.client.phase).toBe('ducked');
    expect(h.events).toContainEqual({ type: 'duck', volume: 0.2 });
    expect(h.ws.sent).toEqual([{ t: 'barge.onset', utt: 'b3.u2', ms: 2400 }]);
    expect(h.asrOps).toEqual(['start']);

    vi.advanceTimersByTime(299);
    expect(h.client.phase).toBe('ducked');
    vi.advanceTimersByTime(1);
    expect(h.client.phase).toBe('listening');
    expect(h.ws.take()).toEqual(['barge.onset', 'halt:vad']);
    expect(h.take()).toEqual(['duck', 'pause', 'duck', 'drop']);

    h.asr!.onInterim('为什么角');
    h.asr!.onFinal('为什么角BED是平面角');
    h.asr!.onEnd();
    expect(h.client.phase).toBe('deciding');
    expect(h.ws.take()).toEqual(['ask:speech:为什么角BED是平面角']);

    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么角BED是平面角', reason: null, qa: 'q1' });
    h.ws.down({ t: 'live.utt', seq: 0, utt: utt('qa.q1.u1') });
    expect(h.client.phase).toBe('answering');
    h.ws.down({ t: 'turn.end', resume: { beat: 'b3', utt: 'b3.u2' } });
    expect(h.client.phase).toBe('idle');
    expect(h.events.filter((e) => e.type !== 'phase')).toEqual<VoiceEvent[]>([
      { type: 'caption', text: '为什么角', final: false },
      { type: 'caption', text: '为什么角BED是平面角', final: true },
      { type: 'commit', text: '为什么角BED是平面角', qa: 'q1' },
      { type: 'live', seq: 0, utt: utt('qa.q1.u1') },
      { type: 'turn.end', resume: { beat: 'b3', utt: 'b3.u2' } },
    ]);
    vi.advanceTimersByTime(60_000); // no stray timers
    expect(h.client.phase).toBe('idle');
    expect(h.ws.take()).toEqual([]);
  });

  it('a blip that stopped before 300 ms is a false trigger', async () => {
    const h = harness();
    await ready(h);
    h.vad!.onOnset();
    h.voiced = false; // VAD has not reported the end yet, but there is no voice any more
    vi.advanceTimersByTime(300);
    expect(h.client.phase).toBe('idle');
    expect(h.take()).toEqual(['duck', 'duck']);
    expect(h.events).toEqual([]);
    expect(h.ws.take()).toEqual(['barge.onset']);
    expect(h.asrOps).toEqual(['start', 'abort']);
  });

  it('an echo ruling resumes; silence after a pause resumes too', async () => {
    const h = harness();
    await ready(h);
    h.vad!.onOnset();
    vi.advanceTimersByTime(300);
    h.asr!.onFinal('所以角BED就是');
    h.ws.down({ t: 'ruling', verdict: 'resume', text: null, reason: 'echo', qa: null });
    expect(h.client.phase).toBe('idle');
    expect(h.events.at(-2)).toEqual({ type: 'resume', reason: 'echo' });

    h.vad!.onOnset();
    vi.advanceTimersByTime(300);
    h.vad!.onEnd();
    h.ws.take();
    vi.advanceTimersByTime(3999);
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(1);
    expect(h.client.phase).toBe('idle');
    expect(h.events.at(-2)).toEqual({ type: 'resume', reason: 'no-speech' });
    expect(h.ws.take()).toEqual(['resume']);
  });

  it('the space bar interrupts, except while typing', async () => {
    const h = harness();
    await ready(h);
    const typing = space({ tagName: 'INPUT' });
    h.keys.dispatchEvent(typing);
    expect(h.client.phase).toBe('idle');
    expect(typing.defaultPrevented).toBe(false);

    const press = space();
    h.keys.dispatchEvent(press);
    expect(press.defaultPrevented).toBe(true);
    expect(h.client.phase).toBe('listening');
    expect(h.ws.take()).toEqual(['halt:button']);
    expect(h.take()).toEqual(['pause', 'drop']);

    h.keys.dispatchEvent(space()); // never mind
    expect(h.client.phase).toBe('idle');
    expect(h.ws.take()).toEqual(['resume']);
    expect(h.take()).toEqual(['resume']);

    h.client.ask('  BE 怎么算  ');
    h.client.ask('   ');
    expect(h.ws.take()).toEqual(['halt:button', 'ask:typed:BE 怎么算']);
    expect(h.client.phase).toBe('deciding');
  });

  it('works without a microphone or speech recognition: button and typing only', async () => {
    const h = harness({ mic: () => Promise.reject(new Error('denied')), asr: () => null });
    const started = h.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.open();
    await started;
    expect(h.ws.sent[0]).toMatchObject({ t: 'hello', caps: { aec: false, asr: 'none', vad: 'none' } });
    expect(h.events).toContainEqual({ type: 'error', code: 'mic_unavailable', message: 'Error: denied' });
    expect(h.vad).toBeNull();
    h.ws.down(READY);
    h.client.interrupt();
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(60_000); // stays put until the student types or presses again
    expect(h.client.phase).toBe('listening');
    h.client.ask('为什么');
    expect(h.ws.take().slice(-1)).toEqual(['ask:typed:为什么']);
  });

  it('gives up voice interruption when speech recognition cannot work', async () => {
    const h = harness();
    await ready(h);
    h.vad!.onOnset();
    vi.advanceTimersByTime(300);
    h.asr!.onEnd('network'); // e.g. the recognition service is unreachable
    expect(h.client.phase).toBe('idle');
    expect(h.take()).toEqual(['duck', 'pause', 'duck', 'drop', 'error', 'resume']);
    expect(h.vadStopped).toBe(true);
    expect(h.client.caps).toMatchObject({ asr: 'none', vad: 'none' });
    h.client.interrupt(); // the button still pauses, a typed question still goes out
    h.client.ask('为什么');
    expect(h.ws.take().slice(-2)).toEqual(['halt:button', 'ask:typed:为什么']);
    expect(h.asrOps).toEqual(['start']);

    const quiet = harness();
    await ready(quiet);
    quiet.vad!.onOnset();
    vi.advanceTimersByTime(300);
    quiet.asr!.onEnd('no-speech'); // an ordinary miss keeps voice on
    expect(quiet.vadStopped).toBe(false);
    expect(quiet.client.caps.vad).toBe('silero');
  });

  it('a listener may call back into the client', async () => {
    const h = harness();
    await ready(h);
    h.client.on((e) => {
      if (e.type === 'pause') h.client.setPosition({ beat: 'b3', utt: 'b3.u2', ms: 2500, state: 'paused' });
      if (e.type === 'commit') h.client.resume(); // skip every answer
    });
    h.client.ask('为什么');
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null });
    expect(h.ws.take()).toEqual(['pos', 'halt:button', 'ask:typed:为什么', 'resume']);
    expect(h.take()).toEqual(['pause', 'drop', 'commit', 'drop']);
  });

  it('reconnects after the socket drops and cleans up on stop', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    const first = h.ws;
    first.close();
    expect(h.client.phase).toBe('off');
    expect(h.take()).toEqual(['pause', 'drop', 'resume', 'closed']);
    h.keys.dispatchEvent(space()); // nothing to interrupt while offline
    expect(h.client.phase).toBe('off');

    vi.advanceTimersByTime(1000);
    expect(FakeSocket.all).toHaveLength(2);
    h.ws.open();
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
    expect(h.ws.take()).toEqual(['hello', 'pos']);

    h.client.stop();
    expect(h.client.phase).toBe('off');
    expect(h.vadStopped).toBe(true);
    expect(h.track.stop).toHaveBeenCalled();
    expect(h.ws.readyState).toBe(3);
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.all).toHaveLength(2); // no reconnect after stop
    first.down(READY); // a stale socket is ignored
    expect(h.client.phase).toBe('off');
  });
});
