// Server speech recognition, page side (v0.4, docs/V04-ARCH.md §5.3): record one question from the
// microphone stream VoiceClient already owns, cut it at the end of speech, encode it as 16 kHz mono
// PCM16 WAV and hand it to `upload` (VoiceClient sends `utter` + one binary frame on the session
// socket and resolves with the `asr.final` text). Same AsrHandle shape as speech.ts, so the
// interruption state machine (machine.ts) does not know which recogniser it drives.
//
// The recording lives in memory only and is dropped as soon as it is uploaded (minors' audio is
// never stored). Pure parts (Endpointer, downsample, encodeWav) are unit-tested; the AudioWorklet
// glue is exercised by the e2e test with Chrome's fake microphone.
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
