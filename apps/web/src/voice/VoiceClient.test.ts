import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, UpMsg, Utt } from '@lt/contracts';
import type { VoiceEvent } from '../voiceBridge';
import { VoiceClient, asrErrorText, type SocketLike, type VoiceDeps, type VoiceOptions } from './VoiceClient';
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

/** `vad: true` unless overridden: most of these tests are about voice interrupting */
function harness(over: Partial<VoiceDeps> = {}, opts: VoiceOptions = {}) {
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
    take: () => h.events.splice(0).filter((e) => e.type !== 'phase' && (e.type as string) !== 'mic').map((e) => e.type),
    get ws() {
      return FakeSocket.all.at(-1)!;
    },
  };
  h.client = new VoiceClient({
    url: 'ws://test/ws/session',
    vad: true,
    ...opts,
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
  h.client.setPosition({ stanza: 'b3', utt: 'b3.u2', ms: 2400.4, state: 'playing' });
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
  it('greets with its capabilities and reports the position', async () => {
    const h = harness();
    const started = h.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    expect(h.client.phase).toBe('off');
    h.ws.open();
    await started;
    expect(h.ws.url).toBe('ws://test/ws/session');
    expect(h.ws.sent).toEqual([
      { t: 'greet', lesson_id: 'p01', caps: { aec: true, route: 'local', asr: 'speech', vad: 'silero' } },
    ]);
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
    expect(h.events.filter((e) => (e.type as string) !== 'mic')).toEqual([
      { type: 'caps', asr: true, vad: false }, // the recogniser is there, the detector still loading
      { type: 'caps', asr: true, vad: true },
      { type: 'ready', session: 's1', asr: 'web-speech', tts: 'none', model: 'echo' },
      { type: 'phase', phase: 'idle' },
    ]);

    h.ws.take();
    const pos = { stanza: 'b3', utt: 'b3.u2', ms: 100.6, state: 'playing' as const };
    h.client.setPosition(pos);
    h.client.setPosition({ ...pos, ms: 400 }); // same sentence, less than a second later: not sent
    expect(h.ws.sent).toEqual([{ t: 'pos', stanza: 'b3', utt: 'b3.u2', ms: 101, state: 'playing' }]);
    vi.advanceTimersByTime(1000);
    h.client.setPosition({ ...pos, ms: 1100 });
    h.client.setPosition({ ...pos, ms: 1200, state: 'paused' });
    expect(h.ws.take()).toEqual(['pos', 'pos', 'pos']);
  });

  it('onset → dip → pause → ask → commit → live → turn.end', async () => {
    const h = harness();
    await ready(h);

    h.vad!.onOnset();
    expect(h.client.phase).toBe('dipped');
    expect(h.events).toContainEqual({ type: 'dip', volume: 0.2 });
    expect(h.ws.sent).toEqual([{ t: 'barge.onset', utt: 'b3.u2', ms: 2400 }]);
    expect(h.asrOps).toEqual(['start']);

    vi.advanceTimersByTime(299);
    expect(h.client.phase).toBe('dipped');
    vi.advanceTimersByTime(1);
    expect(h.client.phase).toBe('listening');
    expect(h.ws.take()).toEqual(['barge.onset', 'halt:vad']);
    expect(h.take()).toEqual(['dip', 'pause', 'dip', 'drop']);

    h.asr!.onInterim('为什么角');
    h.asr!.onFinal('为什么角BED是平面角');
    h.asr!.onEnd();
    expect(h.client.phase).toBe('deciding');
    expect(h.ws.take()).toEqual(['ask:speech:为什么角BED是平面角']);

    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么角BED是平面角', reason: null, qa: 'q1' });
    h.ws.down({ t: 'live.utt', seq: 0, utt: utt('qa.q1.u1') });
    expect(h.client.phase).toBe('answering');
    h.ws.down({ t: 'turn.end', resume: { stanza: 'b3', utt: 'b3.u2' } });
    expect(h.client.phase).toBe('idle');
    expect(h.events.filter((e) => e.type !== 'phase')).toEqual<VoiceEvent[]>([
      { type: 'caption', text: '为什么角', final: false },
      { type: 'caption', text: '为什么角BED是平面角', final: true },
      { type: 'commit', text: '为什么角BED是平面角', qa: 'q1' },
      { type: 'live', seq: 0, utt: utt('qa.q1.u1') },
      { type: 'turn.end', resume: { stanza: 'b3', utt: 'b3.u2' } },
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
    expect(h.take()).toEqual(['dip', 'dip']);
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

    h.keys.dispatchEvent(space()); // within 300 ms: the same press (debounce)
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(300);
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
    expect(h.ws.sent[0]).toMatchObject({ t: 'greet', caps: { aec: false, asr: 'none', vad: 'none' } });
    expect(h.events).toContainEqual({ type: 'error', code: 'mic_unavailable', message: 'Error: denied' });
    expect(h.events).toContainEqual({ type: 'caps', asr: false, vad: false });
    expect(h.vad).toBeNull();
    h.ws.down(READY);
    h.client.interrupt();
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(600_000); // stays put until the student types or presses again
    expect(h.client.phase).toBe('listening');
    h.client.ask('为什么');
    expect(h.ws.take().slice(-1)).toEqual(['ask:typed:为什么']);
  });

  it('says in Chinese why speech recognition was lost, never the raw error code (FIX3 §13)', async () => {
    for (const code of ['not-allowed', 'service-not-allowed', 'network', 'language-not-supported', 'something-new']) {
      const text = asrErrorText(code);
      expect(text, code).toMatch(/打字/);
      expect(text, code).not.toMatch(/[a-z]{3,}/); // no English code leaks into the chat column
    }
    expect(asrErrorText('not-allowed')).toContain('麦克风');
    const h = harness();
    await ready(h);
    const seen: string[] = [];
    h.client.on((e) => {
      if (e.type === 'error') seen.push(`${e.code}:${e.message}`);
    });
    h.vad!.onOnset();
    vi.advanceTimersByTime(300);
    h.asr!.onEnd('not-allowed');
    expect(seen).toEqual([`asr_unavailable:${asrErrorText('not-allowed')}`]);
  });

  it('gives up voice interruption when speech recognition cannot work', async () => {
    const h = harness();
    await ready(h);
    h.vad!.onOnset();
    vi.advanceTimersByTime(300);
    h.asr!.onEnd('network'); // e.g. the recognition service is unreachable
    expect(h.client.phase).toBe('idle');
    expect(h.take()).toEqual(['dip', 'pause', 'dip', 'drop', 'error', 'caps', 'resume']);
    expect(h.events).toEqual([]);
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
      if (e.type === 'pause') h.client.setPosition({ stanza: 'b3', utt: 'b3.u2', ms: 2500, state: 'paused' });
      if (e.type === 'commit') h.client.resume(); // skip every answer
    });
    h.client.ask('为什么');
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null });
    expect(h.ws.take()).toEqual(['pos', 'halt:button', 'ask:typed:为什么', 'resume']);
    expect(h.take()).toEqual(['pause', 'drop', 'commit', 'drop']);
  });

  it('voice does not interrupt unless it was asked for (review defect 7)', async () => {
    const on = harness();
    await ready(on);
    expect(on.client.caps.vad).toBe('silero');

    const h = harness({}, { vad: undefined });
    await ready(h);
    expect(h.vad).toBeNull(); // the detector was not even loaded
    expect(h.client.caps).toMatchObject({ asr: 'speech', vad: 'none' });

    // the microphone still serves the button: press, speak, ask
    h.client.interrupt();
    expect(h.asrOps).toEqual(['start']);
    h.asr!.onFinal('为什么');
    expect(h.ws.take()).toEqual(['halt:button', 'ask:speech:为什么']);
  });

  it('tells the page what the microphone can do', async () => {
    const off = harness({}, { vad: false });
    const quiet = off.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    off.ws.open();
    await quiet;
    const noMic = (h: { events: VoiceEvent[] }) => h.events.filter((e) => (e.type as string) !== 'mic');
    expect(noMic(off)).toEqual([{ type: 'caps', asr: true, vad: false }]);

    const on = harness();
    const loud = on.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    on.ws.open();
    await loud;
    expect(noMic(on)).toEqual([{ type: 'caps', asr: true, vad: false }, { type: 'caps', asr: true, vad: true }]);

    const typing = harness({}, { mic: false });
    const mute = typing.client.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    typing.ws.open();
    await mute;
    expect(noMic(typing)).toEqual([{ type: 'caps', asr: false, vad: false }]);
    expect(typing.asr).toBeNull();
  });

  it('opens the socket without waiting for the microphone (review defect 6)', async () => {
    let grant!: (s: MediaStream) => void;
    const h = harness({ mic: () => new Promise<MediaStream>((r) => (grant = r)) }); // a permission prompt nobody answers
    const stream = { getTracks: () => [h.track], getAudioTracks: () => [h.track] } as unknown as MediaStream;
    void h.client.start('p01');
    expect(FakeSocket.all).toHaveLength(1); // at once, not after micWaitMs
    h.ws.open();
    expect(h.ws.sent).toEqual([{ t: 'greet', lesson_id: 'p01', caps: { aec: false, route: 'local', asr: 'none', vad: 'none' } }]);
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
    h.ws.take();

    // a typed question is answered while the prompt is still open
    h.client.ask('为什么');
    expect(h.ws.take()).toEqual(['halt:button', 'ask:typed:为什么']);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null });
    h.ws.down({ t: 'turn.end', resume: null });
    expect(h.client.phase).toBe('idle');

    // the button too; when the microphone is granted in the middle of that, listening starts
    h.client.interrupt();
    expect(h.client.phase).toBe('listening');
    expect(h.asrOps).toEqual([]);
    h.take();
    grant(stream);
    await vi.advanceTimersByTimeAsync(0);
    expect(h.asrOps).toEqual(['start']);
    expect(h.take()).toEqual(['caps', 'caps']);
    expect(h.client.caps).toMatchObject({ aec: true, asr: 'speech', vad: 'silero' });
    // v0.7: the late microphone is reported upstream (caps.update), once per change
    const updates = h.ws.sent.filter((m) => m.t === 'caps.update');
    expect(updates.at(-1)).toEqual({ t: 'caps.update', caps: { aec: true, route: 'local', asr: 'speech', vad: 'silero' } });
    h.asr!.onFinal('BE 怎么算');
    expect(h.ws.take().filter((t) => t !== 'caps.update')).toEqual(['halt:button', 'ask:speech:BE 怎么算']);
  });

  it('button listening survives the recogniser giving up, then asks for typing and goes on (review defect 4)', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    expect(h.asrOps).toEqual(['start']);
    h.take();
    h.ws.take();

    h.asr!.onEnd('no-speech'); // Chrome: a few seconds without speech
    expect(h.asrOps).toEqual(['start', 'start']);
    h.asr!.onEnd('no-speech');
    expect(h.asrOps).toEqual(['start', 'start', 'start']);
    expect(h.take()).toEqual([]);
    h.asr!.onEnd('no-speech'); // enough
    expect(h.asrOps).toEqual(['start', 'start', 'start']);
    expect(h.events).toEqual([{ type: 'listen', mode: 'type' }]);
    expect(h.client.phase).toBe('listening');

    vi.advanceTimersByTime(19_999);
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(1);
    expect(h.client.phase).toBe('idle');
    expect(h.take()).toEqual(['listen', 'resume']);
    expect(h.ws.take()).toEqual(['resume']);

    // speaking after a restart is a question like any other
    h.client.interrupt();
    h.asr!.onEnd('no-speech');
    h.asr!.onFinal('为什么');
    expect(h.ws.take()).toEqual(['halt:button', 'ask:speech:为什么']);
    vi.advanceTimersByTime(7999); // only the ruling timer is running
    expect(h.client.phase).toBe('deciding');
  });

  it('a socket that drops in the middle of an answer closes the turn (review defect 3)', async () => {
    const h = harness();
    await ready(h);
    h.client.ask('为什么');
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: 'q1' });
    h.ws.down({ t: 'live.utt', seq: 0, utt: utt('qa.q1.u1') });
    h.take();
    h.ws.close();
    expect(h.events).toEqual<VoiceEvent[]>([
      { type: 'turn.end', resume: null },
      { type: 'phase', phase: 'off' },
      { type: 'closed' },
    ]);
  });

  it('a socket that cannot even be created counts as closed and is retried', async () => {
    let fail = true;
    const h = harness({
      socket: (url) => {
        if (fail) throw new Error('blocked');
        return new FakeSocket(url);
      },
    });
    await h.client.start('p01');
    expect(h.take()).toEqual(['error', 'closed', 'caps', 'caps']);
    fail = false;
    vi.advanceTimersByTime(1000);
    h.ws.open();
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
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
    expect(h.ws.take()).toEqual(['greet', 'pos']);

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

describe('VoiceClient v0.6 wiring (integration)', () => {
  it('replies to a poll, passes poll.result / notice / tutor.state to the page, and numbers turns', async () => {
    const h = harness({}, { vad: false });
    await ready(h);
    const events = h.events as unknown as { type: string; [k: string]: unknown }[];
    h.client.pollOpen('k1');
    h.client.reply({ text: '负一', via: 'typed' });
    const reply = h.ws.sent.at(-1) as unknown as Record<string, unknown>;
    expect(reply).toEqual({ t: 'reply', poll: 'k1', text: '负一', via: 'typed' });
    h.ws.down({ t: 'poll.result', poll: 'k1', outcome: 'right', play: 'right', tries: 1, utts: [] } as unknown as DownMsg);
    expect(events.find((e) => e.type === 'poll.result')).toMatchObject({ result: { poll: 'k1', outcome: 'right' } });
    h.client.pollOpen('k2');
    h.client.reply({ pick: 'B', via: 'tap' });
    expect(h.ws.sent.at(-1)).toMatchObject({ t: 'reply', poll: 'k2', pick: 'B', via: 'tap' });
    h.ws.down({ t: 'poll.result', poll: 'k2', outcome: 'wrong', play: 'hint', tries: 1, pick: 'B' } as unknown as DownMsg);
    h.client.pollOpen('k2');
    h.client.pollExpired();
    expect(h.ws.sent.at(-1)).toMatchObject({ t: 'poll.timeout', poll: 'k2' });
    h.ws.down({ t: 'notice', code: 'model_fallback', text: 'x' } as unknown as DownMsg);
    h.ws.down({ t: 'tutor.state', state: 'thinking' } as unknown as DownMsg);
    expect(events.filter((e) => e.type === 'notice' || e.type === 'tutor.state').map((e) => e.type)).toEqual(['notice', 'tutor.state']);
    // turns ride on commit / live / turn.end
    h.ws.down({ t: 'poll.result', poll: 'k2', outcome: 'reveal', play: 'reveal', tries: 2, utts: [] } as unknown as DownMsg);
    h.events.splice(0);
    h.client.ask('为什么');
    h.ws.down({ t: 'ruling', verdict: 'commit', text: '为什么', reason: null, qa: null, turn: 3 } as unknown as DownMsg);
    h.ws.down({ t: 'live.utt', seq: 0, utt: utt('live.u1'), turn: 3 } as unknown as DownMsg);
    h.ws.down({ t: 'turn.end', resume: null, turn: 3 } as unknown as DownMsg);
    const turns = events.filter((e) => ['commit', 'live', 'turn.end'].includes(e.type)).map((e) => [e.type, e.turn]);
    expect(turns).toEqual([['commit', 3], ['live', 3], ['turn.end', 3]]);
  });
});
