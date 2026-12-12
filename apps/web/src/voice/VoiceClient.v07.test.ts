// VoiceClient v0.7 wiring (docs/V05-ARCH.md §6.1–6.5, §7; WP7-D) against a scripted uplink, a fake
// socket and a fake mediaDevices: the barge-in order on the wire (barge.onset → halt → utter.open → PCM →
// utter.close → ask), polling answered by voice, whole utterances without streaming, micPolicy, manual
// interrupt with the IME guard and debounce, reconnect backoff, caps.update, device changes.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, UpMsg } from '@lt/contracts';
import { VoiceClient, inEditable, isInterruptKey, type SocketLike, type UplinkAct, type UplinkCtx, type UplinkHandle, type VoiceOptions } from './VoiceClient';
import { deviceKey, type DeviceSource } from './capture';
import type { PageEvent } from './machine';
import { hasDockVoice } from '../lesson/dockModel';

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  /** JSON messages as objects, binary frames as "pcm:<bytes>" / "wav:<bytes>" */
  sent: Array<UpMsg | string> = [];
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string | ArrayBuffer | Int16Array) {
    if (typeof data === 'string') this.sent.push(JSON.parse(data) as UpMsg);
    else this.sent.push(data instanceof Int16Array ? `pcm:${data.byteLength}` : `wav:${data.byteLength}`);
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
  /** what went up since the last call, short: "halt:vad", "utter.open:864", "pcm×28", … */
  take(): string[] {
    const out: string[] = [];
    for (const m of this.sent.splice(0)) {
      const s =
        typeof m === 'string' ? m
        : m.t === 'halt' ? `halt:${m.by}`
        : m.t === 'ask' ? `ask:${m.via}:${m.text}`
        : m.t === 'reply' ? `reply:${m.via}:${m.text}`
        : m.t === 'utter.open' ? `utter.open:${m.pre_ms}`
        : m.t === 'utter.close' ? `utter.close:${m.reason}`
        : m.t;
      const last = out.at(-1);
      const run = last?.match(/^(pcm:\d+)×(\d+)$/);
      if (s.startsWith('pcm:') && (last === s || run?.[1] === s)) out[out.length - 1] = `${s}×${run ? Number(run[2]) + 1 : 2}`;
      else out.push(s);
    }
    return out;
  }
}

class FakeTrack extends EventTarget {
  readyState: 'live' | 'ended' = 'live';
  stopped = false;
  constructor(readonly deviceId: string) {
    super();
  }
  getSettings() {
    return { deviceId: this.deviceId, echoCancellation: true };
  }
  stop() {
    this.stopped = true;
  }
}

class FakeDevices implements DeviceSource {
  list = [
    { kind: 'audioinput' as MediaDeviceKind, label: 'USB Microphone', deviceId: 'in-usb' },
    { kind: 'audiooutput' as MediaDeviceKind, label: 'Default - MacBook Pro Speakers', deviceId: 'default' },
  ];
  private fns = new Set<() => void>();
  async enumerateDevices() {
    return this.list.map((d) => ({ ...d }));
  }
  addEventListener(_t: 'devicechange', fn: () => void) {
    this.fns.add(fn);
  }
  removeEventListener(_t: 'devicechange', fn: () => void) {
    this.fns.delete(fn);
  }
  change(list: FakeDevices['list']) {
    this.list = list;
    for (const fn of [...this.fns]) fn();
  }
}

class FakeUplink implements UplinkHandle {
  kind: 'silero' | 'rms' = 'rms';
  ctx: UplinkCtx | null = null;
  sets = 0;
  forced = 0;
  shut = vi.fn();
  swapped: MediaStream[] = [];
  outputs: Array<{ headset: boolean; key: string | null }> = [];
  stopped = false;
  set(ctx: UplinkCtx) {
    this.ctx = ctx;
    this.sets++;
  }
  force() {
    this.forced++;
  }
  swap(stream: MediaStream) {
    this.swapped.push(stream);
  }
  output(info: { headset: boolean; key: string | null }) {
    this.outputs.push(info);
  }
  stop() {
    this.stopped = true;
  }
}

const frame = () => new Int16Array(512);
const READY: DownMsg = { t: 'ready', session: 's1', asr: 'openai:x', tts: 'none', model: 'echo', stt: 'openai:x', stream: { asr: true, tts: false } };
const READY_WHOLE: DownMsg = { t: 'ready', session: 's1', asr: 'openai:x', tts: 'none', model: 'echo', stt: 'openai:x' };

function harness(opts: VoiceOptions = {}) {
  const keys = new EventTarget();
  const devices = new FakeDevices();
  const h = {
    keys,
    devices,
    up: new FakeUplink(),
    act: null as ((a: UplinkAct) => void) | null,
    tracks: [] as FakeTrack[],
    micFail: null as Error | null,
    events: [] as PageEvent[],
    client: null as unknown as VoiceClient,
    get ws() {
      return FakeSocket.all.at(-1)!;
    },
    /** page events since the last call, without phase / caps / mic */
    take(): string[] {
      return h.events.splice(0).flatMap((e) => (e.type === 'phase' || e.type === 'caps' || e.type === 'mic' ? [] : [e.type === 'dip' ? `dip:${e.volume}` : e.type === 'caption' ? `caption:${e.text}` : e.type]));
    },
    /** one gate cycle: open (+ pre-roll), n live frames, close */
    say(n = 3, pre = 27, why: 'voice' | 'force' = 'voice') {
      h.act!({ k: 'open', why, preMs: pre * 32 });
      for (let i = 0; i < pre; i++) h.act!({ k: 'send', pcm: frame(), pre: true });
      for (let i = 0; i < n; i++) h.act!({ k: 'send', pcm: frame(), pre: false });
      h.act!({ k: 'close', reason: 'end' });
    },
  };
  h.client = new VoiceClient({
    url: 'ws://test/ws/session',
    vad: true,
    asr: 'auto',
    ...opts,
    deps: {
      socket: (url) => new FakeSocket(url),
      mic: async () => {
        if (h.micFail) throw h.micFail;
        const track = new FakeTrack(`in-${h.tracks.length}`);
        h.tracks.push(track);
        return { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream;
      },
      vad: async () => {
        throw new Error('the v0.6 detector must not be used with the uplink');
      },
      asr: () => ({ start: () => undefined, abort: () => undefined }), // Web Speech present but unused
      capture: () => {
        throw new Error('the v0.4 recorder must not be used with the uplink');
      },
      keys,
      devices,
      permit: null,
      uplink: async (_stream, act) => {
        h.act = act;
        return h.up;
      },
      ...opts.deps,
    },
  });
  h.client.on((e) => h.events.push(e as PageEvent));
  return h;
}

async function ready(h: ReturnType<typeof harness>, msg: DownMsg = READY) {
  const started = h.client.start('p03');
  await vi.advanceTimersByTimeAsync(0);
  h.ws.open();
  await started;
  h.ws.down(msg);
  h.client.setPosition({ stanza: 'b2', utt: 'b2.u3', ms: 2000, state: 'playing' });
  h.ws.take();
  h.take();
}

const key = (over: Record<string, unknown> = {}) => {
  const e = new Event('keydown', { cancelable: true });
  const { target, ...rest } = over;
  Object.assign(e, { code: 'Space', repeat: false, ...rest });
  if (target) Object.defineProperty(e, 'target', { value: target });
  return e;
};

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
  vi.spyOn(console, 'info').mockImplementation(() => undefined);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('VoiceClient v0.7: streaming barge-in', () => {
  it('greets with asr "stream" once the uplink runs, and sends no caps.update when nothing changed', async () => {
    const h = harness();
    const started = h.client.start('p03');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.open();
    await started;
    expect(h.ws.sent[0]).toEqual({ t: 'greet', lesson_id: 'p03', caps: { aec: true, route: 'local', asr: 'stream', vad: 'rms' } });
    h.ws.down(READY);
    expect(h.ws.sent.filter((m) => typeof m !== 'string' && m.t === 'caps.update')).toEqual([]);
  });

  it('onset → dip + barge.onset; gate open → halt BEFORE utter.open; PCM frames; close → partials → ask', async () => {
    const h = harness();
    await ready(h);
    expect(h.up.ctx).toMatchObject({ uplink: true, playing: true });
    expect(h.up.ctx!.verdict()).toBe('echo'); // loudspeakers: the echo gate decides

    h.act!({ k: 'onset' });
    expect(h.client.phase).toBe('dipped');
    expect(h.take()).toEqual(['dip:0.2']);
    expect(h.ws.take()).toEqual(['barge.onset']);

    h.say(3, 27);
    expect(h.ws.take()).toEqual(['halt:vad', 'utter.open:864', 'pcm:1024×30', 'utter.close:end']);
    expect(h.client.phase).toBe('listening');
    expect(h.take()).toEqual(['pause', 'dip:1', 'drop', 'caption:（在听…）']);

    h.ws.down({ t: 'asr.partial', id: 'u1', text: '为什么' });
    h.ws.down({ t: 'asr.final', id: 'u1', text: '为什么二面角是这个角？' });
    expect(h.take()).toEqual(['caption:为什么', 'caption:为什么二面角是这个角？']);
    expect(h.ws.take()).toEqual(['ask:speech:为什么二面角是这个角？']);
    expect(h.client.phase).toBe('deciding');
    expect(h.client.audioDigest).toMatchObject({ dips: 1, barges: 1, falseDips: 0 });
  });

  it('a candidate that drops restores the volume; nothing goes up but barge.onset', async () => {
    const h = harness();
    await ready(h);
    h.act!({ k: 'onset' });
    h.act!({ k: 'drop' });
    expect(h.client.phase).toBe('idle');
    expect(h.take()).toEqual(['dip:0.2', 'dip:1']);
    expect(h.ws.take()).toEqual(['barge.onset']);
    expect(h.client.audioDigest.falseDips).toBe(1);
  });

  it('the echo recheck undoes a barge-in: utter.close abort, resume', async () => {
    const h = harness();
    await ready(h);
    h.act!({ k: 'onset' });
    h.act!({ k: 'open', why: 'voice', preMs: 864 });
    h.act!({ k: 'send', pcm: frame(), pre: true });
    h.ws.take();
    h.act!({ k: 'echo' });
    expect(h.ws.take()).toEqual(['utter.close:abort', 'resume']);
    expect(h.take()).toContain('resume');
    expect(h.client.phase).toBe('idle');
  });

  it('the echo gate held a voice: the page is told (unheard)', async () => {
    const h = harness();
    await ready(h);
    h.act!({ k: 'blocked' });
    expect(h.events).toContainEqual({ type: 'unheard' });
    expect(h.client.audioDigest.held).toBe(1);
  });

  it('the uplink is given a per-frame verdict: AEC settling at a sentence start, headset, nothing playing', async () => {
    const h = harness();
    await ready(h);
    h.act!({ k: 'detector', kind: 'silero' });
    h.up.kind = 'silero';
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u4', ms: 0, state: 'playing' });
    expect(h.up.ctx!.verdict()).toBe('reject');
    vi.advanceTimersByTime(400); // the position is extrapolated between reports
    expect(h.up.ctx!.verdict()).toBe('echo');
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u4', ms: 900, state: 'paused' });
    expect(h.up.ctx!.verdict()).toBe('allow');
  });
});

describe('VoiceClient v0.7: polling, whole utterances, vad off', () => {
  it('a poll is answered by voice: no halt, utter.open → frames → close → reply{via:"speech"}', async () => {
    const h = harness();
    await ready(h);
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u5', ms: 1800, state: 'polling' });
    h.client.pollOpen('k1');
    h.ws.take();
    h.say(2, 10);
    expect(h.ws.take()).toEqual(['utter.open:320', 'pcm:1024×12', 'utter.close:end']);
    h.ws.down({ t: 'asr.final', id: 'u1', text: '负一' });
    expect(h.ws.take()).toEqual(['reply:speech:负一']);
    expect(h.take()).not.toContain('pause');
  });

  it('polling with vad off still answers by voice (nothing plays, §6.5)', async () => {
    const h = harness({ vad: false });
    await ready(h);
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u5', ms: 1800, state: 'polling' });
    h.client.pollOpen('k1');
    expect(h.up.ctx!.uplink).toBe(true);
    h.ws.take();
    h.say(1, 5);
    h.ws.down({ t: 'asr.final', id: 'u1', text: 'B' });
    expect(h.ws.take().at(-1)).toBe('reply:speech:B');
  });

  it('no ready.stream: the same utterance goes up as utter + one WAV', async () => {
    const h = harness();
    await ready(h, READY_WHOLE);
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u5', ms: 0, state: 'paused' });
    h.client.interrupt();
    expect(h.up.forced).toBe(1);
    h.ws.take();
    h.say(3, 27, 'force');
    expect(h.ws.take()).toEqual(['utter', `wav:${44 + 30 * 1024}`]);
    h.ws.down({ t: 'asr.final', id: 'u1', text: '这一步为什么' });
    expect(h.ws.take()).toEqual(['ask:speech:这一步为什么']);
  });

  it('a stream the server refuses (asr_unavailable with its id): whole utterances for the rest of the connection', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    h.ws.take();
    h.act!({ k: 'open', why: 'force', preMs: 0 });
    h.ws.down({ t: 'error', code: 'asr_unavailable', message: '服务端没有配置流式识别', id: 'u1' });
    h.act!({ k: 'close', reason: 'abort' });
    vi.advanceTimersByTime(300);
    h.ws.take();
    // the button listening tries again; the next utterance is a WAV
    h.act!({ k: 'open', why: 'voice', preMs: 64 });
    h.act!({ k: 'send', pcm: frame(), pre: true });
    h.act!({ k: 'close', reason: 'end' });
    expect(h.ws.take()).toEqual(['utter', `wav:${44 + 1024}`]);
  });

  it('vad off: the uplink is off while the tutor plays, voice does nothing; the button opens it and forces the gate', async () => {
    const h = harness({ vad: false });
    await ready(h);
    expect(h.up.ctx!.uplink).toBe(false);
    h.act!({ k: 'onset' });
    expect(h.client.phase).toBe('idle');
    expect(h.ws.take()).toEqual([]);
    h.client.interrupt();
    expect(h.ws.take()).toEqual(['halt:button']);
    expect(h.up.ctx!.uplink).toBe(true); // listening: frames may go up before the gate is forced
    expect(h.up.forced).toBe(1);
    h.say(2, 27, 'force');
    expect(h.ws.take()).toEqual(['utter.open:864', 'pcm:1024×29', 'utter.close:end']);
  });

  it('muting stops the uplink (an utterance in flight is aborted) and keeps the device open', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    h.act!({ k: 'open', why: 'force', preMs: 0 });
    h.ws.take();
    h.events.splice(0);
    h.client.setMuted(true);
    expect(h.ws.take()).toEqual(['utter.close:abort']);
    expect(h.up.ctx!.uplink).toBe(false);
    expect(h.events).toContainEqual({ type: 'mic', state: 'muted', permit: 'granted' });
    expect(h.tracks[0]!.stopped).toBe(false);
    h.client.setMuted(false);
    expect(h.events).toContainEqual({ type: 'mic', state: 'on', permit: 'granted' });
  });

  it('logs the uplink decision once per change', async () => {
    const h = harness();
    await ready(h);
    const info = vi.mocked(console.info);
    info.mockClear();
    for (let i = 0; i < 5; i++) h.client.setPosition({ stanza: 'b2', utt: 'b2.u3', ms: 2000 + i * 100, state: 'playing' });
    expect(info).not.toHaveBeenCalled();
    h.client.setMuted(true);
    h.client.setMuted(true);
    expect(info.mock.calls.map((c) => c[0])).toEqual(['[voice] uplink off (muted)']);
  });
});

describe('VoiceClient v0.7: manual interrupt keys', () => {
  it('isInterruptKey: Space only, not composing, not 229, not repeated, no modifiers, not handled, not in a field', () => {
    expect(isInterruptKey({ code: 'Space' })).toBe(true);
    expect(isInterruptKey({ code: 'KeyA' })).toBe(false);
    expect(isInterruptKey({ code: 'Space', isComposing: true })).toBe(false);
    expect(isInterruptKey({ code: 'Space', keyCode: 229 })).toBe(false);
    expect(isInterruptKey({ code: 'Space', repeat: true })).toBe(false);
    for (const m of ['ctrlKey', 'metaKey', 'altKey'] as const) expect(isInterruptKey({ code: 'Space', [m]: true })).toBe(false);
    expect(isInterruptKey({ code: 'Space', defaultPrevented: true })).toBe(false);
    expect(isInterruptKey({ code: 'Space', target: { tagName: 'TEXTAREA' } as unknown as EventTarget })).toBe(false);
    expect(isInterruptKey({ code: 'Space', target: { tagName: 'BUTTON' } as unknown as EventTarget })).toBe(true);
  });

  it('inEditable uses closest(): inside a dialog, a menu or a contenteditable, but not a plain button', () => {
    document.body.innerHTML = `
      <div role="dialog"><button id="in-dialog">x</button></div>
      <div role="menu"><span id="in-menu">x</span></div>
      <div contenteditable="true"><b id="in-edit">x</b></div>
      <div contenteditable="false"><b id="not-edit">x</b></div>
      <button id="plain">打断</button>`;
    const $ = (id: string) => document.getElementById(id);
    expect(inEditable($('in-dialog'))).toBe(true);
    expect(inEditable($('in-menu'))).toBe(true);
    expect(inEditable($('in-edit'))).toBe(true);
    expect(inEditable($('not-edit'))).toBe(false);
    expect(inEditable($('plain'))).toBe(false);
    expect(inEditable(null)).toBe(false);
  });

  it('Space while an IME composes does nothing; a focused button does not swallow it and loses the focus', async () => {
    const h = harness();
    await ready(h);
    const composing = key({ isComposing: true });
    h.keys.dispatchEvent(composing);
    h.keys.dispatchEvent(key({ keyCode: 229 }));
    expect(h.client.phase).toBe('idle');
    expect(composing.defaultPrevented).toBe(false);

    const button = { tagName: 'BUTTON', blur: vi.fn() };
    const press = key({ target: button });
    h.keys.dispatchEvent(press);
    expect(press.defaultPrevented).toBe(true);
    expect(button.blur).toHaveBeenCalled();
    expect(h.client.phase).toBe('listening');
    expect(h.ws.take()).toEqual(['halt:button']);
    expect(h.up.forced).toBe(1);
  });

  it('one 300 ms debounce shared by button and Space: a double click, a key bounce or a click plus Space is one press (§6.5)', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    h.client.interrupt(); // double click
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(100);
    h.keys.dispatchEvent(key()); // Space 100 ms after the click: the same press, listening goes on
    expect(h.client.phase).toBe('listening');
    vi.advanceTimersByTime(250);
    h.keys.dispatchEvent(key()); // 350 ms after the click: a new press, never mind
    expect(h.client.phase).toBe('idle');
    vi.advanceTimersByTime(100);
    h.client.interrupt(); // a click 100 ms after that key press: the same press
    expect(h.client.phase).toBe('idle');
    vi.advanceTimersByTime(200);
    h.keys.dispatchEvent(key()); // 300 ms after the last accepted press: a new one
    expect(h.client.phase).toBe('listening');
    expect(h.client.audioDigest.manual).toBe(2);
  });
});

describe('VoiceClient v0.7: connection', () => {
  it('reconnects after 0, 2, 3, 5 s, then every 5 s; a ready resets the backoff', async () => {
    const h = harness();
    await ready(h);
    const dialsAt: number[] = [];
    const t0 = Date.now();
    let n = FakeSocket.all.length;
    h.ws.close();
    for (let i = 0; i < 6; i++) {
      // each new socket fails before ready
      for (let ms = 0; ms <= 6000 && FakeSocket.all.length === n; ms += 100) await vi.advanceTimersByTimeAsync(ms === 0 ? 0 : 100);
      n = FakeSocket.all.length;
      dialsAt.push(Date.now() - t0);
      h.ws.close();
    }
    const gaps = dialsAt.map((t, i) => t - (i ? dialsAt[i - 1]! : 0));
    expect(gaps).toEqual([0, 2000, 3000, 5000, 5000, 5000]);

    // this time it comes back: greet again (with the current caps), then the backoff starts over
    for (let ms = 0; FakeSocket.all.length === n && ms < 6000; ms += 100) await vi.advanceTimersByTimeAsync(100);
    h.ws.open();
    h.ws.down(READY);
    expect(h.client.phase).toBe('idle');
    const count = FakeSocket.all.length;
    h.ws.close();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeSocket.all.length).toBe(count + 1);
  });

  it('caps.update when the detector is upgraded after greet', async () => {
    const h = harness();
    await ready(h);
    h.up.kind = 'silero';
    h.act!({ k: 'detector', kind: 'silero' });
    expect(h.ws.sent).toContainEqual({ t: 'caps.update', caps: { aec: true, route: 'local', asr: 'stream', vad: 'silero' } });
    h.ws.sent.splice(0);
    h.act!({ k: 'detector', kind: 'silero' }); // no change: nothing sent
    expect(h.ws.sent).toEqual([]);
  });

  it('an utterance cut by a dropped socket is not resumed; the link down turns the uplink off', async () => {
    const h = harness();
    await ready(h);
    h.client.interrupt();
    h.act!({ k: 'open', why: 'force', preMs: 0 });
    h.ws.close();
    expect(h.up.ctx!.uplink).toBe(false);
    expect(h.client.phase).toBe('off');
    h.act!({ k: 'send', pcm: frame(), pre: false }); // late frames go nowhere
    expect(h.ws.sent.filter((m) => typeof m === 'string')).toEqual([]);
  });
});

describe('VoiceClient v0.7: device changes (fake mediaDevices)', () => {
  it('output device changes: headset mode re-decided, the uplink gets the new device key, the verdict follows', async () => {
    const h = harness();
    await ready(h);
    expect(h.up.outputs).toEqual([{ headset: false, key: deviceKey('Default - MacBook Pro Speakers') }]);
    expect(h.up.ctx!.verdict()).toBe('echo');
    h.devices.change([...h.devices.list.slice(0, 1), { kind: 'audiooutput', label: 'Default - AirPods Pro', deviceId: 'default' }]);
    await vi.advanceTimersByTimeAsync(0);
    expect(h.up.outputs.at(-1)).toEqual({ headset: true, key: deviceKey('Default - AirPods Pro') });
    expect(h.up.ctx!.verdict()).toBe('allow'); // headphones: no acoustic gate
  });

  it('input unplugged: the microphone is reopened and the same uplink taps the new stream', async () => {
    const h = harness();
    await ready(h);
    h.tracks[0]!.readyState = 'ended';
    h.tracks[0]!.dispatchEvent(new Event('ended'));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.tracks).toHaveLength(2);
    expect(h.up.swapped).toHaveLength(1);
    expect(h.up.ctx!.uplink).toBe(true);
  });

  it('input unplugged and nothing to reopen: mic off (the card), uplink off, button and typing remain', async () => {
    const h = harness();
    await ready(h);
    h.micFail = Object.assign(new Error('none'), { name: 'NotFoundError' });
    h.events.splice(0);
    h.tracks[0]!.readyState = 'ended';
    h.tracks[0]!.dispatchEvent(new Event('ended'));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.events).toContainEqual({ type: 'mic', state: 'off', permit: 'absent' });
    expect(h.up.ctx!.uplink).toBe(false);
    h.client.ask('为什么');
    expect(h.ws.take()).toEqual(['halt:button', 'ask:typed:为什么']);
    // plugged back in, the page retries from the microphone card
    h.micFail = null;
    await h.client.reopenMic();
    expect(h.events).toContainEqual({ type: 'mic', state: 'on', permit: 'granted' });
  });

  it('microphone refused at start: mic denied, greet without a detector, typing works', async () => {
    const h = harness();
    h.micFail = Object.assign(new Error('no'), { name: 'NotAllowedError' });
    const started = h.client.start('p03');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.open();
    await started;
    expect(h.client.micStatus).toEqual({ state: 'denied', permit: 'denied' });
    expect(h.ws.sent[0]).toMatchObject({ t: 'greet', caps: { vad: 'none' } });
    expect(h.events).toContainEqual({ type: 'error', code: 'mic_unavailable', message: 'NotAllowedError: no' });
  });
});

describe('VoiceClient v0.7: the dock seam (DockVoice of lesson/dockModel.ts)', () => {
  it('is a DockVoice: mic view, onMic on every change, onFrame per captured frame', async () => {
    const h = harness();
    expect(hasDockVoice(h.client)).toBe(true);
    const views: string[] = [];
    h.client.onMic((m) => views.push(`${m.micState}/${m.micPermit}/${m.muted ? 'muted' : '-'}/${m.uplink ? 'up' : '-'}/${m.unheard}`));
    await ready(h);
    expect(views.at(-1)).toBe('on/granted/-/-/0');
    h.client.interrupt();
    h.act!({ k: 'open', why: 'force', preMs: 0 });
    expect(views.at(-1)).toBe('on/granted/-/up/0'); // frames are going up
    h.act!({ k: 'close', reason: 'abort' });
    expect(views.at(-1)).toBe('on/granted/-/-/0');
    h.act!({ k: 'blocked' });
    expect(views.at(-1)).toBe('on/granted/-/-/1');
    h.client.setMuted(true);
    expect(views.at(-1)).toBe('muted/granted/muted/-/1');
    const n = views.length;
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u3', ms: 2500, state: 'playing' });
    expect(views).toHaveLength(n); // nothing changed for the dock

    const frames: Array<[number, number, boolean]> = [];
    const off = h.client.onFrame((f, floor, heard) => frames.push([f.length, floor, heard]));
    h.act!({ k: 'frame', pcm: frame(), floor: 0.002, heard: false });
    off();
    h.act!({ k: 'frame', pcm: frame(), floor: 0.002, heard: true });
    expect(frames).toEqual([[512, 0.002, false]]);
  });
});

describe('VoiceClient v0.7 integration (uplink runner)', () => {
  it('vad defaults off: during playback the uplink is held and a voice does not halt (acceptance 7)', async () => {
    const h = harness({ vad: undefined });
    await ready(h);
    expect(h.up.ctx).toMatchObject({ uplink: false, playing: true, muted: false });
    h.act!({ k: 'onset' });
    h.say(3, 27);
    expect(h.ws.take().filter((m) => m.startsWith('halt') || m.startsWith('barge'))).toEqual([]);
    expect(h.take()).not.toContain('pause');
  });

  it('the mute switch reaches the uplink as `muted` (frames dropped), other "no"s only hold the gate', async () => {
    const h = harness();
    await ready(h);
    expect(h.up.ctx).toMatchObject({ uplink: true, muted: false });
    h.client.setMuted(true);
    expect(h.up.ctx).toMatchObject({ uplink: false, muted: true });
    h.client.setMuted(false);
    h.client.setPosition({ stanza: 'b2', utt: 'b2.u3', ms: 2500, state: 'paused' });
    expect(h.up.ctx).toMatchObject({ uplink: false, muted: false });
  });

  it('an uplink that cannot start (no AudioWorklet, worklet failed) leaves the v0.6 capture in charge', async () => {
    let recorder = 0;
    const h = harness({
      deps: {
        uplink: async () => {
          throw new Error('AudioWorklet missing');
        },
        capture: () => {
          recorder++;
          return { start: () => undefined, abort: () => undefined };
        },
      },
    });
    await ready(h, READY_WHOLE);
    expect(recorder).toBe(1); // the v0.4 recorder serves the server recogniser
    expect(h.ws.sent.some((m) => typeof m === 'string' && m.includes('"asr":"stream"'))).toBe(false);
  });
});
