// v0.7 parts of capture.ts: the lesson microphone with a fake mediaDevices (docs/V05-ARCH.md §6.2
// "设备变化", v0.7 acceptance 8), and the utterance relay over the uplink (V07-contracts §2, §4).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UpMsg } from '@lt/contracts';
import {
  MAX_FRAMES, MicSource, UtterRelay, deviceKey, isHeadset, outputInfo, permitOf, wavOfPcm,
  type DeviceSource, type MicEvents, type OutputInfo, type PermitWatch, type UtterPort,
} from './capture';
import type { AsrCallbacks } from './speech';

// ------------------------------------------------------------------ fakes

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
  /** the device was unplugged */
  unplug() {
    this.readyState = 'ended';
    this.dispatchEvent(new Event('ended'));
  }
}

function fakeStream(deviceId: string) {
  const track = new FakeTrack(deviceId);
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream;
  return { track, stream };
}

type Dev = { kind: MediaDeviceKind; label: string; deviceId: string };

class FakeDevices implements DeviceSource {
  list: Dev[] = [];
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
  get listening() {
    return this.fns.size;
  }
  change(list: Dev[]) {
    this.list = list;
    for (const fn of [...this.fns]) fn();
  }
}

const MAC_IN: Dev = { kind: 'audioinput', label: 'MacBook Pro Microphone', deviceId: 'in-mac' };
const USB_IN: Dev = { kind: 'audioinput', label: 'USB Microphone', deviceId: 'in-usb' };
const SPEAKERS: Dev = { kind: 'audiooutput', label: 'Default - MacBook Pro Speakers', deviceId: 'default' };
const PODS: Dev = { kind: 'audiooutput', label: 'Default - AirPods Pro', deviceId: 'default' };

function micHarness(opts: { fail?: () => unknown; permit?: PermitWatch | null; headset?: boolean } = {}) {
  const devices = new FakeDevices();
  devices.list = [USB_IN, MAC_IN, SPEAKERS];
  const h = {
    devices,
    opens: 0,
    nextId: 'in-usb',
    fail: opts.fail ?? null,
    streams: [] as Array<MediaStream | null>,
    states: [] as string[],
    outputs: [] as OutputInfo[],
    tracks: [] as FakeTrack[],
    src: null as unknown as MicSource,
  };
  const ev: MicEvents = {
    stream: (s) => h.streams.push(s),
    state: (open, permit) => h.states.push(`${open}/${permit}`),
    output: (info) => h.outputs.push(info),
  };
  h.src = new MicSource(
    {
      open: async () => {
        h.opens++;
        if (h.fail) throw h.fail();
        const { track, stream } = fakeStream(h.nextId);
        h.tracks.push(track);
        return stream;
      },
      devices,
      permit: opts.permit === undefined ? null : async () => opts.permit!,
      headset: opts.headset,
    },
    ev,
  );
  return h;
}

const flush = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

// ------------------------------------------------------------------ pure helpers

describe('device helpers', () => {
  it('permitOf: refusal is denied, everything else absent', () => {
    expect(permitOf({ name: 'NotAllowedError' })).toBe('denied');
    expect(permitOf({ name: 'SecurityError' })).toBe('denied');
    expect(permitOf({ name: 'PermissionDeniedError' })).toBe('denied');
    expect(permitOf({ name: 'NotFoundError' })).toBe('absent');
    expect(permitOf({ name: 'NotReadableError' })).toBe('absent');
    expect(permitOf(new Error('x'))).toBe('absent');
    expect(permitOf(null)).toBe('absent');
  });

  it('isHeadset: headphone names in English and Chinese, not speakers or a bluetooth speaker', () => {
    for (const l of ['AirPods Pro', 'Default - Bose QC Headphones', 'USB Headset', '小米蓝牙耳机', 'Galaxy Buds2', 'Wired Earphones'])
      expect(isHeadset(l), l).toBe(true);
    for (const l of ['MacBook Pro Speakers', 'Built-in Output', 'JBL Flip 5 (Bluetooth)', 'HDMI', ''])
      expect(isHeadset(l), l).toBe(false);
  });

  it('deviceKey: stable, differs by device, never the label itself', () => {
    const a = deviceKey('MacBook Pro Speakers');
    expect(a).toMatch(/^[0-9a-f]{8}$/);
    expect(deviceKey('MacBook Pro Speakers')).toBe(a);
    expect(deviceKey('AirPods Pro')).not.toBe(a);
  });

  it('outputInfo: the default output, its headset mode and key; no label = no key', () => {
    expect(outputInfo([MAC_IN, SPEAKERS])).toEqual({ headset: false, key: deviceKey(SPEAKERS.label) });
    expect(outputInfo([PODS, { kind: 'audiooutput', label: 'Speakers', deviceId: 'x' }])).toEqual({ headset: true, key: deviceKey(PODS.label) });
    expect(outputInfo([{ kind: 'audiooutput', label: '', deviceId: '' }])).toEqual({ headset: false, key: null });
    expect(outputInfo([SPEAKERS], true).headset).toBe(true); // the student ticked "headphones"
    expect(outputInfo([])).toEqual({ headset: false, key: null });
  });
});

// ------------------------------------------------------------------ MicSource (acceptance 8)

describe('MicSource with a fake mediaDevices', () => {
  it('opens once, reports the output device, listens for devicechange; stop releases everything', async () => {
    const h = micHarness();
    const stream = await h.src.start();
    expect(stream).not.toBeNull();
    expect(h.states).toEqual(['starting/prompt', 'on/granted']);
    expect(h.outputs).toEqual([{ headset: false, key: deviceKey(SPEAKERS.label) }]);
    expect(h.devices.listening).toBe(1);
    h.src.stop();
    expect(h.tracks[0]!.stopped).toBe(true);
    expect(h.devices.listening).toBe(0);
  });

  it('input unplugged (track ended): reopens the default input', async () => {
    const h = micHarness();
    await h.src.start();
    h.nextId = 'in-mac';
    h.tracks[0]!.unplug();
    await flush();
    expect(h.opens).toBe(2);
    expect(h.streams).toHaveLength(2);
    expect(h.streams[1]).not.toBe(h.streams[0]);
    expect(h.tracks[0]!.stopped).toBe(true);
    expect(h.src.stream).toBe(h.streams[1]);
  });

  it('input unplugged (devicechange no longer lists it): reopens', async () => {
    const h = micHarness();
    await h.src.start();
    h.nextId = 'in-mac';
    h.devices.change([MAC_IN, SPEAKERS]);
    await flush();
    expect(h.opens).toBe(2);
    expect(h.src.stream!.getAudioTracks()[0]!.getSettings().deviceId).toBe('in-mac');
  });

  it('a devicechange that keeps the input does not reopen', async () => {
    const h = micHarness();
    await h.src.start();
    h.devices.change([USB_IN, MAC_IN, { kind: 'audioinput', label: 'Webcam', deviceId: 'cam' }, SPEAKERS]);
    await flush();
    expect(h.opens).toBe(1);
    expect(h.outputs).toHaveLength(1); // the output did not change either
  });

  it('device ids hidden (no permission yet): no false "input gone"', async () => {
    const h = micHarness();
    await h.src.start();
    h.devices.change([{ kind: 'audioinput', label: '', deviceId: '' }, SPEAKERS]);
    await flush();
    expect(h.opens).toBe(1);
  });

  it('reopen fails: stream(null) and state off, so the page shows the microphone card', async () => {
    const h = micHarness();
    await h.src.start();
    h.fail = () => Object.assign(new Error('gone'), { name: 'NotFoundError' });
    h.tracks[0]!.unplug();
    await flush();
    expect(h.streams.at(-1)).toBeNull();
    expect(h.states.at(-1)).toBe('off/absent');
    expect(h.src.stream).toBeNull();
    // the student plugs a microphone back in and presses retry
    h.fail = null;
    await h.src.reopen();
    expect(h.states.at(-1)).toBe('on/granted');
  });

  it('refused at the first open: denied, and a later grant opens it by itself', async () => {
    const watch: PermitWatch = { state: 'denied', onchange: null };
    const h = micHarness({ fail: () => Object.assign(new Error('no'), { name: 'NotAllowedError' }), permit: watch });
    expect(await h.src.start()).toBeNull();
    expect(h.states.at(-1)).toBe('off/denied');
    await flush();
    expect(watch.onchange).not.toBeNull();
    h.fail = null;
    watch.state = 'granted';
    watch.onchange!();
    await flush();
    expect(h.opens).toBe(2);
    expect(h.states.at(-1)).toBe('on/granted');
    h.src.stop();
    expect(watch.onchange).toBeNull();
  });

  it('output changes: headset mode re-decided and the new device key reported (coupling reload)', async () => {
    const h = micHarness();
    await h.src.start();
    h.devices.change([USB_IN, PODS, SPEAKERS]);
    await flush();
    expect(h.opens).toBe(1); // the input stayed
    expect(h.outputs).toEqual([
      { headset: false, key: deviceKey(SPEAKERS.label) },
      { headset: true, key: deviceKey(PODS.label) },
    ]);
    h.devices.change([USB_IN, SPEAKERS]); // AirPods taken out
    await flush();
    expect(h.outputs.at(-1)).toEqual({ headset: false, key: deviceKey(SPEAKERS.label) });
    expect(JSON.stringify(h.outputs)).not.toContain('MacBook'); // never the raw label
  });

  it('events of a stopped source are ignored', async () => {
    const h = micHarness();
    await h.src.start();
    h.src.stop();
    h.tracks[0]!.unplug();
    h.devices.change([MAC_IN]);
    await flush();
    expect(h.opens).toBe(1);
  });
});

// ------------------------------------------------------------------ UtterRelay

const frame = (v: number) => new Int16Array(512).fill(v);

function relayHarness(streaming = true) {
  const h = {
    up: [] as Array<UpMsg | string>,
    open: true,
    streaming,
    capped: 0,
    seq: 0,
    interim: [] as string[],
    finals: [] as string[],
    ends: [] as Array<string | undefined>,
    relay: null as unknown as UtterRelay,
    /** JSON messages as "t" or "t:detail", binary frames as "pcm:<first sample>" / "wav:<bytes>" */
    log(): string[] {
      return h.up.splice(0).map((m) => (typeof m === 'string' ? m : m.t === 'utter.open' ? `open:${m.id}:${m.pre_ms}` : m.t === 'utter.close' ? `close:${m.id}:${m.reason}` : m.t === 'utter' ? `utter:${m.id}` : m.t));
    },
  };
  const cb: AsrCallbacks = {
    onInterim: (t) => h.interim.push(t),
    onFinal: (t) => h.finals.push(t),
    onEnd: (e) => h.ends.push(e),
  };
  const port: UtterPort = {
    json: (msg) => (h.open ? (h.up.push(msg), true) : false),
    binary: (d) => {
      if (!h.open) return false;
      h.up.push(d instanceof Int16Array ? `pcm:${d[0]}` : `wav:${d.byteLength}`);
      return true;
    },
    streaming: () => h.streaming,
    nextId: () => `u${++h.seq}`,
    capped: () => h.capped++,
  };
  h.relay = new UtterRelay(cb, port, { finalMs: 15000, noSpeechMs: 6000 });
  return h;
}

describe('UtterRelay (streaming)', () => {
  it('released: utter.open with pre_ms, pre-roll then live frames, utter.close, partials as captions, final', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(864);
    h.relay.gateFrame(frame(1)); // pre-roll
    h.relay.gateFrame(frame(2)); // live
    h.relay.partial('u1', '为什么');
    h.relay.gateClose('end');
    expect(h.log()).toEqual(['open:u1:864', 'pcm:1', 'pcm:2', 'close:u1:end']);
    h.relay.partial('u9', '别人的'); // another id: ignored
    h.relay.partial('u1', '为什么二面角');
    expect(h.relay.final('u1', ' 为什么二面角是这个角？ ')).toBe(true);
    expect(h.interim).toEqual(['（在听…）', '为什么', '为什么二面角']);
    expect(h.finals).toEqual(['为什么二面角是这个角？']);
    expect(h.ends).toEqual([undefined]);
    expect(h.relay.busy).toBe(false);
  });

  it('held until release: nothing goes up while the tutor is only dipped (halt before utter.open)', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.gateOpen(864);
    h.relay.gateFrame(frame(1));
    h.relay.gateFrame(frame(2));
    expect(h.log()).toEqual([]);
    h.relay.release();
    h.relay.gateFrame(frame(3));
    expect(h.log()).toEqual(['open:u1:864', 'pcm:1', 'pcm:2', 'pcm:3']);
  });

  it('a held utterance that ended before the release goes up whole, open … close', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.gateOpen(320);
    h.relay.gateFrame(frame(1));
    h.relay.gateClose('end');
    h.relay.gateFrame(frame(9)); // after the close: not part of it
    h.relay.release();
    expect(h.log()).toEqual(['open:u1:320', 'pcm:1', 'close:u1:end']);
  });

  it('abort while held: nothing ever goes up; abort while live: utter.close abort and no transcript awaited', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.gateOpen(864);
    h.relay.gateFrame(frame(1));
    h.relay.abort();
    expect(h.log()).toEqual([]);
    expect(h.ends).toEqual([]); // abort is silent: the machine asked for it
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    h.relay.gateFrame(frame(2));
    h.relay.abort();
    expect(h.log()).toEqual(['open:u1:0', 'pcm:2', 'close:u1:abort']); // the held one never took an id
    expect(h.relay.final('u1', '迟到的')).toBe(false);
  });

  it('the gate gives up (forced open, nobody spoke): utter.close abort, the machine hears "nothing"', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(864);
    h.relay.gateClose('abort');
    expect(h.log()).toEqual(['open:u1:864', 'close:u1:abort']);
    expect(h.ends).toEqual([undefined]);
    expect(h.finals).toEqual([]);
  });

  it('20 s cap: frame 625 closes with reason max and tells the uplink', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(864);
    for (let i = 0; i < MAX_FRAMES + 5; i++) h.relay.gateFrame(frame(1));
    const log = h.log();
    expect(log.filter((x) => x === 'pcm:1')).toHaveLength(MAX_FRAMES);
    expect(log.at(-1)).toBe('close:u1:max');
    expect(h.capped).toBe(1);
  });

  it('not armed (the machine ignored this voice): the gate opening is not ours', () => {
    const h = relayHarness();
    h.relay.gateOpen(864);
    h.relay.gateFrame(frame(1));
    h.relay.gateClose('end');
    expect(h.log()).toEqual([]);
  });

  it('no transcript within finalMs: asr_timeout; errors with our id end it with their code', () => {
    const h = relayHarness();
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    h.relay.gateClose('end');
    vi.advanceTimersByTime(15000);
    expect(h.ends).toEqual(['asr_timeout']);
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    h.relay.gateClose('end');
    expect(h.relay.failed('u9', 'asr_failed')).toBe(false); // not ours
    expect(h.relay.failed('u2', 'asr_failed')).toBe(true);
    expect(h.ends.at(-1)).toBe('asr_failed');
  });

  it('armed but nothing heard within noSpeechMs: ends without a result (the machine retries or asks to type)', () => {
    const h = relayHarness();
    h.relay.start();
    vi.advanceTimersByTime(5999);
    expect(h.ends).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(h.ends).toEqual([undefined]);
  });

  it('socket closed at utter.open: ends with "closed"; frames refused while live are counted', () => {
    const h = relayHarness();
    h.open = false;
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    expect(h.ends).toEqual(['closed']);
    h.open = true;
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    h.open = false;
    h.relay.gateFrame(frame(1));
    expect(h.relay.lost).toBe(1);
  });
});

describe('UtterRelay (whole utterance, no streaming)', () => {
  it('records while the gate is open and sends utter + one WAV when it closes', () => {
    const h = relayHarness(false);
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(864);
    h.relay.gateFrame(frame(1));
    h.relay.gateFrame(frame(2));
    expect(h.log()).toEqual([]);
    h.relay.gateClose('end');
    const sent = h.up.slice();
    expect(h.log()).toEqual(['utter:u1', `wav:${44 + 2 * 1024}`]);
    expect(sent[0]).toMatchObject({ t: 'utter', id: 'u1', mime: 'audio/wav', rate: 16000, ms: 64, bytes: 44 + 2048 });
    expect(h.interim.at(-1)).toBe('（识别中…）');
    expect(h.relay.final('u1', '负一')).toBe(true);
    expect(h.finals).toEqual(['负一']);
  });

  it('abort from the gate: nothing uploaded', () => {
    const h = relayHarness(false);
    h.relay.start();
    h.relay.release();
    h.relay.gateOpen(0);
    h.relay.gateFrame(frame(1));
    h.relay.gateClose('abort');
    expect(h.log()).toEqual([]);
    expect(h.ends).toEqual([undefined]);
  });
});

describe('wavOfPcm', () => {
  it('writes a 16 kHz mono PCM16 header and the samples little-endian', () => {
    const wav = wavOfPcm([Int16Array.from([1, -2]), Int16Array.from([32767])]);
    const v = new DataView(wav);
    expect(wav.byteLength).toBe(44 + 6);
    expect(String.fromCharCode(...new Uint8Array(wav, 0, 4))).toBe('RIFF');
    expect(v.getUint32(24, true)).toBe(16000);
    expect(v.getUint32(40, true)).toBe(6);
    expect([v.getInt16(44, true), v.getInt16(46, true), v.getInt16(48, true)]).toEqual([1, -2, 32767]);
  });
});
