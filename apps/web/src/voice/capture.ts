// Server speech recognition, page side (v0.4, docs/V04-ARCH.md §5.3): record one question from the
// microphone stream VoiceClient already owns, cut it at the end of speech, encode it as 16 kHz mono
// PCM16 WAV and hand it to `upload` (VoiceClient sends `utter` + one binary frame on the session
// socket and resolves with the `asr.final` text). Same AsrHandle shape as speech.ts, so the
// interruption state machine (machine.ts) does not know which recogniser it drives.
//
// The recording lives in memory only and is dropped as soon as it is uploaded (minors' audio is
// never stored). Pure parts (Endpointer, downsample, encodeWav) are unit-tested; the AudioWorklet
// glue is exercised by the e2e test with Chrome's fake microphone.
//
// v0.7 (docs/V05-ARCH.md §6.1–6.3, §6.2 "设备变化", WP7-D) adds, at the end of this file:
// - `MicSource`: opens the microphone once per lesson and keeps it open; reopens the default input when
//   the device is unplugged (track `ended`, `devicechange`); reports output device changes (headset mode,
//   hashed device key for the echo gate's per-device coupling); watches the permission so a microphone
//   granted later is opened by itself. No raw device label is kept or reported, only its hash.
// - `UtterRelay`: an AsrHandle over the always-on uplink. The uplink's gate decides which frames are
//   speech; the relay sends them as a stream (`utter.open` → PCM16LE frames → `utter.close`, docs/handoff/
//   V07-contracts.md §2) when the session offers streaming, else as one WAV (`utter` + binary, v0.4). It
//   holds an utterance back until the voice machine has halted the tutor (halt before utter.open), and
//   keeps nothing after the utterance went up (20 s cap, memory only).
// The v0.4 recorder above stays for sessions without the uplink and for the settings page (recordOnce).
import type { Utter, UtterClose, UtterOpen } from '@lt/contracts';
import type { AsrCallbacks, AsrHandle } from './speech';

export const RATE = 16000;

export interface EndpointOptions {
  /** absolute RMS a frame must exceed to count as voice (full scale = 1) */
  minRms: number;
  /** ... and this multiple of the noise floor measured before speech */
  ratio: number;
  /** voice this long = the question has started */
  onsetMs: number;
  /** silence this long after speech = the question is over */
  silenceMs: number;
  /** longest question */
  maxMs: number;
  /** nothing said within this long: give up (the state machine listens again or asks to type) */
  noSpeechMs: number;
  /** audio kept before the detected onset and after the last voiced frame */
  padMs: number;
}

export const ENDPOINT_DEFAULTS: EndpointOptions = {
  minRms: 0.015, ratio: 3, onsetMs: 100, silenceMs: 800, maxMs: 15000, noSpeechMs: 6000, padMs: 300,
};

export type EndpointEvent = 'speech' | 'end' | 'max' | 'nospeech';

/** Speech start / end on a stream of frame levels. Times are ms of audio (not wall clock). */
export class Endpointer {
  readonly opts: EndpointOptions;
  speaking = false;
  floor = 0.004;
  /** ms where the voice started (onset - onsetMs), and where it was last heard */
  speechAt: number | null = null;
  lastVoiced = 0;
  private voicedSince: number | null = null;
  private done = false;

  constructor(opts: Partial<EndpointOptions> = {}) {
    this.opts = { ...ENDPOINT_DEFAULTS, ...opts };
  }

  push(rms: number, t: number): EndpointEvent | null {
    if (this.done) return null;
    const o = this.opts;
    const voiced = rms > Math.max(o.minRms, this.floor * o.ratio);
    if (!this.speaking) {
      if (voiced) {
        this.voicedSince ??= t;
        if (t - this.voicedSince >= o.onsetMs) {
          this.speaking = true;
          this.speechAt = this.voicedSince;
          this.lastVoiced = t;
          return 'speech';
        }
      } else {
        this.voicedSince = null;
        this.floor += (rms - this.floor) * (rms < this.floor ? 0.3 : 0.05);
      }
      if (t >= o.noSpeechMs) return this.finish('nospeech');
      return null;
    }
    if (voiced) this.lastVoiced = t;
    if (t - this.lastVoiced >= o.silenceMs) return this.finish('end');
    if (t - this.speechAt! >= o.maxMs) return this.finish('max');
    return null;
  }

  private finish(e: EndpointEvent): EndpointEvent {
    this.done = true;
    return e;
  }
}

export function rmsOf(x: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < x.length; i++) sum += x[i]! * x[i]!;
  return x.length ? Math.sqrt(sum / x.length) : 0;
}

/** Box-filter decimation to `to` Hz; `carry` keeps the fractional position between calls. */
export class Downsampler {
  private pos = 0;
  private acc = 0;
  private n = 0;
  constructor(readonly from: number, readonly to = RATE) {}

  push(input: Float32Array): Float32Array {
    if (this.from === this.to) return input.slice();
    const step = this.from / this.to;
    const out: number[] = [];
    for (let i = 0; i < input.length; i++) {
      this.acc += input[i]!;
      this.n++;
      this.pos += 1;
      if (this.pos >= step) {
        out.push(this.acc / this.n);
        this.pos -= step;
        this.acc = 0;
        this.n = 0;
      }
    }
    return Float32Array.from(out);
  }
}

/** One-shot helper of Downsampler. */
export function downsample(input: Float32Array, from: number, to = RATE): Float32Array {
  return new Downsampler(from, to).push(input);
}

/** 16-bit mono PCM WAV of `samples` (−1..1). */
export function encodeWav(samples: Float32Array, rate = RATE): ArrayBuffer {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (off: number, s: string) => [...s].forEach((c, i) => v.setUint8(off + i, c.charCodeAt(0)));
  str(0, 'RIFF');
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]!));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buf;
}

/** Collects 16 kHz frames and cuts one question out of them. Pure: feed `push`, read `wav()`. */
export class Utterance {
  readonly ep: Endpointer;
  private chunks: Float32Array[] = [];
  private total = 0;
  constructor(opts: Partial<EndpointOptions> = {}, private readonly frameMs = 32) {
    this.ep = new Endpointer(opts);
  }

  get ms(): number {
    return (this.total / RATE) * 1000;
  }

  /** 16 kHz samples in, measured in frames of `frameMs`. Returns the final event ('end', 'max',
   *  'nospeech') as soon as one happens (the rest of the chunk is dropped), else 'speech' when the
   *  voice started in this chunk, else null. */
  push(samples: Float32Array): EndpointEvent | null {
    let seen: EndpointEvent | null = null;
    const frame = Math.round((RATE * this.frameMs) / 1000);
    for (let off = 0; off < samples.length; off += frame) {
      const part = samples.subarray(off, Math.min(samples.length, off + frame));
      this.chunks.push(part.slice());
      this.total += part.length;
      const event = this.ep.push(rmsOf(part), this.ms);
      if (event === 'speech') seen = event;
      else if (event) return event;
    }
    return seen;
  }

  /** the question with `padMs` around the voice, as WAV, and its length in ms */
  wav(): { wav: ArrayBuffer; ms: number } {
    const all = new Float32Array(this.total);
    let at = 0;
    for (const c of this.chunks) {
      all.set(c, at);
      at += c.length;
    }
    const { padMs } = this.ep.opts;
    const from = Math.max(0, Math.floor((((this.ep.speechAt ?? 0) - padMs) * RATE) / 1000));
    const to = Math.min(all.length, Math.ceil(((this.ep.lastVoiced + padMs) * RATE) / 1000));
    const cut = all.subarray(from, Math.max(from, to));
    this.chunks = []; // drop the recording as soon as it is encoded
    this.total = 0;
    return { wav: encodeWav(cut), ms: Math.round((cut.length / RATE) * 1000) };
  }
}

/** A running microphone tap: delivers mono Float32 frames at `rate` until stopped. */
export interface Recorder {
  rate: number;
  stop(): void;
}
export type StartRecorder = (stream: MediaStream, onFrame: (x: Float32Array) => void) => Promise<Recorder>;

const WORKLET = `
class LtCapture extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(2048); this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) {
      for (let i = 0; i < ch.length; i++) {
        this.buf[this.n++] = ch[i];
        if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice(0)); this.n = 0; }
      }
    }
    return true;
  }
}
registerProcessor('lt-capture', LtCapture);
`;

/** AudioWorklet tap on the stream (no ScriptProcessor: deprecated and on the main thread). */
export const startWorkletRecorder: StartRecorder = async (stream, onFrame) => {
  const ctx = new AudioContext();
  const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
  try {
    await ctx.audioWorklet.addModule(url);
  } finally {
    URL.revokeObjectURL(url);
  }
  if (ctx.state === 'suspended') await ctx.resume().catch(() => undefined);
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, 'lt-capture', { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1 });
  const mute = ctx.createGain();
  mute.gain.value = 0; // keeps the graph pulled without making a sound
  node.port.onmessage = (e: MessageEvent<Float32Array>) => onFrame(e.data);
  source.connect(node).connect(mute).connect(ctx.destination);
  return {
    rate: ctx.sampleRate,
    stop() {
      node.port.onmessage = null;
      source.disconnect();
      node.disconnect();
      void ctx.close();
    },
  };
};

export function captureSupported(): boolean {
  return typeof AudioWorkletNode !== 'undefined' && typeof AudioContext !== 'undefined';
}

/** Why an upload failed, as an AsrCallbacks.onEnd error (`asr_unavailable` makes VoiceClient fall
 *  back to browser recognition). */
export class UploadError extends Error {
  constructor(readonly code: string, message = code) {
    super(message);
  }
}

export interface ServerAsrOptions {
  stream: MediaStream;
  /** send the recording; resolves with the transcript ('' = nothing recognised) */
  upload(wav: ArrayBuffer, ms: number): Promise<string>;
  endpoint?: Partial<EndpointOptions>;
  recorder?: StartRecorder;
}

/** AsrHandle over the session's server recogniser. One question per start(). */
export function createServerAsr(cb: AsrCallbacks, opts: ServerAsrOptions): AsrHandle {
  let run = 0; // bumps on every start / abort: late callbacks of an older run are dropped
  let rec: Recorder | null = null;
  let busy = false; // recording or waiting for the transcript

  const stopRec = () => {
    rec?.stop();
    rec = null;
  };

  return {
    start() {
      if (busy) return;
      busy = true;
      const me = ++run;
      const utt = new Utterance(opts.endpoint);
      let down: Downsampler | null = null;
      let ended = false;
      const finish = (event: EndpointEvent) => {
        ended = true;
        stopRec();
        if (event === 'nospeech') {
          busy = false;
          return cb.onEnd();
        }
        const { wav, ms } = utt.wav();
        cb.onInterim('（识别中…）');
        opts.upload(wav, ms).then(
          (text) => {
            if (run !== me) return;
            busy = false;
            if (text.trim()) cb.onFinal(text.trim());
            cb.onEnd();
          },
          (e: unknown) => {
            if (run !== me) return;
            busy = false;
            cb.onEnd(e instanceof UploadError ? e.code : 'asr_failed');
          },
        );
      };
      (opts.recorder ?? startWorkletRecorder)(opts.stream, (frame) => {
        if (run !== me || ended || !down) return;
        const event = utt.push(down.push(frame));
        if (event === 'speech') cb.onInterim('（在听…）');
        else if (event) finish(event);
      }).then(
        (r) => {
          if (run !== me) return r.stop();
          rec = r;
          down = new Downsampler(r.rate);
        },
        (e: unknown) => {
          if (run !== me) return;
          busy = false;
          console.warn('[voice] recording failed', e);
          cb.onEnd('audio-capture');
        },
      );
    },
    abort() {
      run++;
      busy = false;
      stopRec();
    },
  };
}

/** One question from the microphone as a 16 kHz WAV Blob (the settings page's 「录一句试试」).
 *  Opens the microphone, cuts at the end of speech like the session recogniser, closes the
 *  microphone again; nothing is kept. Rejects on abort or when nothing was said. */
export async function recordOnce(
  signal: AbortSignal,
  opts: { endpoint?: Partial<EndpointOptions>; recorder?: StartRecorder } = {},
): Promise<Blob> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
  });
  let rec: Recorder | null = null;
  try {
    return await new Promise<Blob>((resolve, reject) => {
      const utt = new Utterance(opts.endpoint);
      let down: Downsampler | null = null;
      let done = false;
      const end = (err: Error | null, blob?: Blob) => {
        if (done) return;
        done = true;
        rec?.stop();
        signal.removeEventListener('abort', onAbort);
        if (err) reject(err);
        else resolve(blob!);
      };
      const onAbort = () => end(new DOMException('aborted', 'AbortError'));
      if (signal.aborted) return onAbort();
      signal.addEventListener('abort', onAbort);
      (opts.recorder ?? startWorkletRecorder)(stream, (frame) => {
        if (done || !down) return;
        const event = utt.push(down.push(frame));
        if (event === 'nospeech') end(new Error('没有听到声音'));
        else if (event === 'end' || event === 'max') end(null, new Blob([utt.wav().wav], { type: 'audio/wav' }));
      }).then(
        (r) => {
          rec = r;
          if (done) return r.stop();
          down = new Downsampler(r.rate);
        },
        (e: unknown) => end(e instanceof Error ? e : new Error(String(e))),
      );
    });
  } finally {
    rec = null;
    for (const t of stream.getTracks()) t.stop();
  }
}

// ======================================================================== v0.7: microphone lifecycle

/** getUserMedia constraints of the lesson microphone (browser AEC stays on, §6.4 item 7) */
export const MIC_CONSTRAINTS: MediaTrackConstraints = {
  echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1,
};

/** `micState` (GLOSSARY §6) */
export type MicState = 'off' | 'starting' | 'on' | 'muted' | 'denied';
/** `micPermit` (GLOSSARY §6) */
export type MicPermit = 'granted' | 'denied' | 'prompt' | 'absent';

/** What a getUserMedia rejection means for the permission. */
export function permitOf(error: unknown): MicPermit {
  const name = (error as { name?: unknown } | null)?.name;
  if (name === 'NotAllowedError' || name === 'SecurityError' || name === 'PermissionDeniedError') return 'denied';
  return 'absent';
}

/** Output device names that mean the student wears headphones (no loudspeaker echo). */
const HEADSET = /head(phone|set)|ear(phone|bud|pod)|airpods|\bbuds\d*\b|耳机|耳麦/i;

export function isHeadset(label: string): boolean {
  return HEADSET.test(label);
}

/** FNV-1a 32-bit of the device label, hex: a stable key per device that does not store its name. */
export function deviceKey(label: string): string {
  // the same key as echoGate.ts `outputKey` (FNV-1a over UTF-16 units of the trimmed label), so the
  // coupling the AEC test page stores is the one a lesson on that device loads
  const t = label.trim();
  let h = 0x811c9dc5;
  for (let i = 0; i < t.length; i++) {
    h ^= t.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}

/** The output device the lesson plays on, as the echo gate needs it. */
export interface OutputInfo {
  /** headphones: skip the acoustic echo gate (§6.4 item 7) */
  headset: boolean;
  /** `deviceKey` of the output label; null when the browser gives no label (permission not granted yet) */
  key: string | null;
}

type DeviceEntry = Pick<MediaDeviceInfo, 'kind' | 'label' | 'deviceId'>;

/** The default output among `devices` (Chrome lists it as deviceId "default"; else the first). `forced`:
 *  the student said in the settings that they wear headphones. */
export function outputInfo(devices: readonly DeviceEntry[], forced = false): OutputInfo {
  const outs = devices.filter((d) => d.kind === 'audiooutput');
  const out = outs.find((d) => d.deviceId === 'default') ?? outs[0];
  const label = out?.label ?? '';
  return { headset: forced || isHeadset(label), key: label ? deviceKey(label) : null };
}

export function sameOutput(a: OutputInfo | null, b: OutputInfo): boolean {
  return !!a && a.headset === b.headset && a.key === b.key;
}

/** The part of navigator.mediaDevices that MicSource uses besides opening (replaceable in tests). */
export interface DeviceSource {
  enumerateDevices(): Promise<DeviceEntry[]>;
  addEventListener(type: 'devicechange', fn: () => void): void;
  removeEventListener(type: 'devicechange', fn: () => void): void;
}

/** The part of PermissionStatus MicSource uses. */
export interface PermitWatch {
  state: string;
  onchange: (() => void) | null;
}

export interface MicEvents {
  /** a new stream is live (first open, or reopened after the device went away); null: lost and could not
   *  be reopened (the page shows the microphone card) */
  stream(stream: MediaStream | null): void;
  /** opening state or permission changed */
  state(open: 'starting' | 'on' | 'off', permit: MicPermit): void;
  /** the output device changed (or became known) */
  output(info: OutputInfo): void;
}

export interface MicSourceOptions {
  /** open the default input with MIC_CONSTRAINTS */
  open(): Promise<MediaStream>;
  devices: DeviceSource | null;
  /** navigator.permissions.query({name: 'microphone'}), null when unsupported */
  permit?: (() => Promise<PermitWatch | null>) | null;
  /** the student said they wear headphones */
  headset?: boolean;
}

/**
 * The lesson microphone (§6.2): opened once, kept open for the whole lesson (muting stops the uplink,
 * not the device). Handles the two device events of §6.2 (修订 14) and nothing else:
 * - input lost (the track ends, or `devicechange` no longer lists its device): reopen the default input;
 *   on failure report `stream(null)` and state `off`;
 * - output changed: recompute the headset mode and the device key and report them.
 * A permission that turns to `granted` while the microphone is off reopens it by itself.
 */
export class MicSource {
  stream: MediaStream | null = null;
  permit: MicPermit = 'prompt';
  open: 'starting' | 'on' | 'off' = 'off';
  out: OutputInfo | null = null;
  /** why the last open failed (shown as the `mic_unavailable` error) */
  error: unknown = null;
  private gen = 0; // bumps on every (re)open and on stop: late callbacks of an older one are dropped
  private stopped = false;
  private watching: PermitWatch | null = null;
  private busy: Promise<MediaStream | null> | null = null;

  constructor(private readonly opts: MicSourceOptions, private readonly ev: MicEvents) {}

  /** Open the microphone (once; a second call while opening returns the same promise). */
  start(): Promise<MediaStream | null> {
    this.stopped = false;
    this.opts.devices?.addEventListener('devicechange', this.onDeviceChange);
    void this.watchPermit();
    return this.reopen();
  }

  stop(): void {
    this.stopped = true;
    this.gen++;
    this.opts.devices?.removeEventListener('devicechange', this.onDeviceChange);
    if (this.watching) this.watching.onchange = null;
    this.watching = null;
    this.release();
    this.busy = null;
  }

  /** Open again with the default input (also the page's "retry" on the microphone card). */
  reopen(): Promise<MediaStream | null> {
    if (this.busy) return this.busy;
    const me = ++this.gen;
    this.setState('starting', this.permit);
    const run = (async (): Promise<MediaStream | null> => {
      let stream: MediaStream;
      try {
        stream = await this.opts.open();
      } catch (e) {
        if (me !== this.gen) return null;
        this.error = e;
        this.release();
        this.setState('off', permitOf(e));
        this.ev.stream(null);
        return null;
      }
      if (me !== this.gen || this.stopped) {
        stream.getTracks().forEach((t) => t.stop());
        return null;
      }
      this.release();
      this.stream = stream;
      const track = stream.getAudioTracks()[0];
      (track as Partial<MediaStreamTrack> | undefined)?.addEventListener?.('ended', this.onEnded);
      this.setState('on', 'granted');
      this.ev.stream(stream);
      await this.checkOutput();
      return stream;
    })();
    this.busy = run;
    void run.finally(() => {
      if (this.busy === run) this.busy = null;
    });
    return run;
  }

  /** the device id of the live input track, when the browser tells */
  private inputId(): string | null {
    const track = this.stream?.getAudioTracks()[0];
    return track?.getSettings?.().deviceId ?? null;
  }

  private release(): void {
    const old = this.stream;
    this.stream = null;
    const track = old?.getAudioTracks()[0];
    (track as Partial<MediaStreamTrack> | undefined)?.removeEventListener?.('ended', this.onEnded);
    old?.getTracks().forEach((t) => t.stop());
  }

  private setState(open: 'starting' | 'on' | 'off', permit: MicPermit): void {
    if (open === this.open && permit === this.permit) return;
    this.open = open;
    this.permit = permit;
    this.ev.state(open, permit);
  }

  private onEnded = (): void => {
    if (this.stopped) return;
    void this.reopen();
  };

  private onDeviceChange = (): void => {
    if (this.stopped) return;
    void this.checkDevices();
  };

  private async checkDevices(): Promise<void> {
    const list = await this.list();
    if (!list || this.stopped) return;
    const id = this.inputId();
    const track = this.stream?.getAudioTracks()[0];
    const inputs = list.filter((d) => d.kind === 'audioinput');
    // the ids are empty before permission; only a listed-and-missing id means the input went away
    const gone = !!track && (track.readyState === 'ended' || (!!id && inputs.some((d) => d.deviceId) && !inputs.some((d) => d.deviceId === id)));
    if (gone) await this.reopen();
    else this.takeOutput(list);
  }

  private async checkOutput(): Promise<void> {
    const list = await this.list();
    if (list && !this.stopped) this.takeOutput(list);
  }

  private takeOutput(list: DeviceEntry[]): void {
    const info = outputInfo(list, this.opts.headset === true);
    if (sameOutput(this.out, info)) return;
    this.out = info;
    this.ev.output(info);
  }

  private async list(): Promise<DeviceEntry[] | null> {
    try {
      return (await this.opts.devices?.enumerateDevices()) ?? null;
    } catch {
      return null;
    }
  }

  private async watchPermit(): Promise<void> {
    if (!this.opts.permit || this.watching) return;
    let w: PermitWatch | null = null;
    try {
      w = await this.opts.permit();
    } catch {
      return;
    }
    if (!w || this.stopped) return;
    this.watching = w;
    w.onchange = () => {
      if (this.stopped) return;
      if (w!.state === 'granted' && !this.stream) void this.reopen();
      else if (w!.state === 'denied' && !this.stream) this.setState('off', 'denied');
    };
  }
}

// ======================================================================== v0.7: utterances over the uplink

/** Upstream PCM frame: 512 samples of PCM16LE = 1024 bytes = 32 ms (docs/handoff/V07-contracts.md §2) */
export const FRAME_SAMPLES = 512;
export const FRAME_MS = 32;
/** 20 s per utterance, pre-roll included = 625 frames */
export const MAX_FRAMES = 625;
/** `utter.open.pre_ms` upper bound */
export const PRE_MS_MAX = 2000;

/** 16-bit mono PCM WAV of whole PCM16 frames (the uplink's frames, for the v0.4 `utter` path). */
export function wavOfPcm(frames: readonly Int16Array[], rate = RATE): ArrayBuffer {
  const samples = frames.reduce((n, f) => n + f.length, 0);
  const buf = new ArrayBuffer(44 + samples * 2);
  const v = new DataView(buf);
  const str = (off: number, s: string) => [...s].forEach((c, i) => v.setUint8(off + i, c.charCodeAt(0)));
  str(0, 'RIFF');
  v.setUint32(4, 36 + samples * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, samples * 2, true);
  let at = 44;
  for (const f of frames) {
    for (let i = 0; i < f.length; i++, at += 2) v.setInt16(at, f[i]!, true);
  }
  return buf;
}

/** How the relay reaches the session socket (VoiceClient). */
export interface UtterPort {
  /** a JSON message up; false when the socket is not open (the message is dropped) */
  json(msg: Utter | UtterOpen | UtterClose): boolean;
  /** a binary frame up; false when the socket is not open */
  binary(data: Int16Array | ArrayBuffer): boolean;
  /** the session streams recognition (`ready.stream.asr`) */
  streaming(): boolean;
  /** a new utterance id, unique in the session */
  nextId(): string;
  /** the 20 s cap was reached: the uplink must close its gate now */
  capped(): void;
}

export interface RelayOptions {
  /** how long to wait for `asr.final` after the utterance went up (default 15000) */
  finalMs?: number;
  /** listening that hears nothing: end after this long (default 6000, as the v0.4 recorder) */
  noSpeechMs?: number;
}

type RelayStage =
  /** nothing in flight */
  | 'none'
  /** the gate is open but the machine has not released yet (the tutor is only dipped): frames are held */
  | 'held'
  /** streaming: utter.open went up, frames go up as they come */
  | 'live'
  /** whole utterance: recording until the gate closes, then utter + WAV */
  | 'whole'
  /** sent; waiting for asr.final */
  | 'wait';

/**
 * AsrHandle over the uplink. The machine's `asr start` arms it, `asr abort` drops everything; VoiceClient
 * calls `release()` once the machine is listening (after the halt) and forwards the uplink's gate events
 * (`gateOpen` / `gateFrame` / `gateClose`) and the session's `asr.partial` / `asr.final` / `error{id}`.
 */
export class UtterRelay implements AsrHandle {
  private stage: RelayStage = 'none';
  private armed = false;
  private released = false;
  private id: string | null = null;
  private frames: Int16Array[] = [];
  private preMs = 0;
  private count = 0;
  /** reason of a gate that closed while the utterance was held */
  private closedBy: 'end' | 'max' | 'abort' | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private dropped = 0;

  constructor(private readonly cb: AsrCallbacks, private readonly port: UtterPort, private readonly opts: RelayOptions = {}) {}

  /** frames the socket refused while streaming (for `audioDigest`) */
  get lost(): number {
    return this.dropped;
  }

  /** the id of the utterance waiting for its transcript or being streamed */
  get current(): string | null {
    return this.id;
  }

  get busy(): boolean {
    return this.stage !== 'none';
  }

  start(): void {
    this.armed = true;
    if (this.stage === 'none') this.wait(this.opts.noSpeechMs ?? 6000, () => this.end());
  }

  abort(): void {
    this.armed = false;
    this.released = false;
    if (this.stage === 'live' && this.id) this.port.json({ t: 'utter.close', id: this.id, reason: 'abort' });
    this.reset();
  }

  /** The machine is listening: what the gate holds (and what it opens next) may go up. */
  release(): void {
    if (!this.armed || this.released) return;
    this.released = true;
    if (this.stage !== 'held') return;
    const held = this.frames;
    const closedBy = this.closedBy;
    this.frames = [];
    this.closedBy = null;
    this.stage = 'none';
    this.begin(this.preMs, held);
    if (closedBy) this.gateClose(closedBy);
  }

  /** The uplink's gate opened; its pre-roll frames follow as `gateFrame` calls, then the live ones. */
  gateOpen(preMs: number): void {
    if (this.stage !== 'none') return;
    if (!this.armed) return; // nobody asked for it (the machine ignored this voice)
    const pre = Math.max(0, Math.min(PRE_MS_MAX, Math.round(preMs)));
    if (!this.released) {
      this.clearTimer();
      this.stage = 'held';
      this.frames = [];
      this.preMs = pre;
      this.count = 0;
      this.closedBy = null;
      return;
    }
    this.begin(pre, []);
  }

  gateFrame(pcm: Int16Array): void {
    if (this.stage === 'held' && !this.closedBy) {
      if (this.count >= MAX_FRAMES) return;
      this.frames.push(pcm.slice());
      this.count++;
    } else if (this.stage === 'live') {
      if (!this.port.binary(pcm)) this.dropped++;
      if (++this.count >= MAX_FRAMES) this.cap();
    } else if (this.stage === 'whole') {
      this.frames.push(pcm.slice());
      if (++this.count >= MAX_FRAMES) this.cap();
    }
  }

  gateClose(reason: 'end' | 'max' | 'abort'): void {
    if (this.stage === 'held') {
      this.closedBy = reason;
      return;
    }
    if (this.stage === 'live' && this.id) {
      this.port.json({ t: 'utter.close', id: this.id, reason });
      if (reason === 'abort') return this.nothing();
      this.awaitFinal();
    } else if (this.stage === 'whole') {
      if (reason === 'abort') return this.nothing();
      this.upload();
    }
  }

  /** `asr.partial` from the session */
  partial(id: string, text: string): void {
    if (id === this.id && (this.stage === 'live' || this.stage === 'wait') && text.trim()) this.cb.onInterim(text);
  }

  /** `asr.final` from the session; false when it is not ours */
  final(id: string | null, text: string): boolean {
    if (this.stage !== 'wait' && this.stage !== 'live') return false;
    if (id !== null && id !== this.id) return false;
    this.reset();
    this.armed = false;
    this.released = false;
    if (text.trim()) this.cb.onFinal(text.trim());
    this.cb.onEnd();
    return true;
  }

  /** `error` about our utterance (or, without an id, while we wait); false when it is not ours */
  failed(id: string | null, code: string): boolean {
    if (this.stage !== 'wait' && this.stage !== 'live') return false;
    if (id !== null && id !== this.id) return false;
    this.reset();
    this.armed = false;
    this.released = false;
    this.cb.onEnd(code);
    return true;
  }

  // -------------------------------------------------------------- internals

  private begin(preMs: number, frames: Int16Array[]): void {
    this.clearTimer();
    this.id = this.port.nextId();
    this.count = frames.length;
    if (this.port.streaming()) {
      this.stage = 'live';
      if (!this.port.json({ t: 'utter.open', id: this.id, rate: 16000, pre_ms: preMs })) {
        this.reset();
        this.armed = false;
        this.released = false;
        return this.cb.onEnd('closed');
      }
      for (const f of frames) if (!this.port.binary(f)) this.dropped++;
      this.cb.onInterim('（在听…）');
      if (this.count >= MAX_FRAMES) this.cap();
    } else {
      this.stage = 'whole';
      this.frames = frames;
      this.cb.onInterim('（在听…）');
      if (this.count >= MAX_FRAMES) this.cap();
    }
  }

  private cap(): void {
    this.port.capped();
    this.gateClose('max');
  }

  private upload(): void {
    const frames = this.frames;
    this.frames = []; // the recording is dropped as soon as it is encoded
    const wav = wavOfPcm(frames);
    const ms = Math.round((frames.reduce((n, f) => n + f.length, 0) / RATE) * 1000);
    if (!this.port.json({ t: 'utter', id: this.id!, mime: 'audio/wav', rate: RATE, ms, bytes: wav.byteLength }) || !this.port.binary(wav)) {
      this.reset();
      this.armed = false;
      this.released = false;
      return this.cb.onEnd('closed');
    }
    this.cb.onInterim('（识别中…）');
    this.awaitFinal();
  }

  private awaitFinal(): void {
    this.stage = 'wait';
    this.frames = [];
    this.wait(this.opts.finalMs ?? 15000, () => this.failed(null, 'asr_timeout'));
  }

  /** the utterance was given up: no transcript will come */
  private nothing(): void {
    this.reset();
    this.armed = false;
    this.released = false;
    this.cb.onEnd();
  }

  /** listening heard nothing in time */
  private end(): void {
    if (this.stage !== 'none') return;
    this.armed = false;
    this.released = false;
    this.cb.onEnd();
  }

  private reset(): void {
    this.clearTimer();
    this.stage = 'none';
    this.id = null;
    this.frames = [];
    this.preMs = 0;
    this.count = 0;
    this.closedBy = null;
  }

  private wait(ms: number, fn: () => void): void {
    this.clearTimer();
    this.timer = setTimeout(() => {
      this.timer = null;
      fn();
    }, ms);
  }

  private clearTimer(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
}
