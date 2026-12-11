// VoiceClient: the page side of a live session (WP5). It owns the session WebSocket, the
// microphone, voice detection and speech recognition, runs the interruption state machine
// (machine.ts) and tells the page what to do with the player through VoiceEvent.
import type { ClientCaps, DownMsg, UpMsg } from '@lt/contracts';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from '../voiceBridge';
import { DEFAULTS, INITIAL, pollInput, step, type Effect, type Input, type PageEvent, type PollVoice, type State, type TimerName, type Tunables } from './machine';
import { captureSupported, createServerAsr, UploadError } from './capture';
import { createSpeech, type AsrCallbacks, type AsrHandle } from './speech';
import { createVad, type VadCallbacks, type VadHandle } from './vad';

/** The part of WebSocket that VoiceClient uses. */
export interface SocketLike {
  readyState: number;
  onopen: (() => void) | null;
  onmessage: ((e: { data: unknown }) => void) | null;
  onclose: (() => void) | null;
  /** text frames, and (v0.4) one binary frame of audio after each `utter` */
  send(data: string | ArrayBuffer): void;
  close(): void;
}

/** Browser facilities, replaceable in tests. */
export interface VoiceDeps {
  socket(url: string): SocketLike;
  /** microphone with echo cancellation; rejects when denied or missing */
  mic(): Promise<MediaStream>;
  vad(stream: MediaStream, cb: VadCallbacks): Promise<VadHandle>;
  /** null when the browser has no speech recognition */
  asr(cb: AsrCallbacks, track: MediaStreamTrack | null): AsrHandle | null;
  /** v0.4 server recognition: record from `stream` and `upload` each question; null when the
   *  browser cannot record (no AudioWorklet) */
  capture(cb: AsrCallbacks, stream: MediaStream, upload: (wav: ArrayBuffer, ms: number) => Promise<string>): AsrHandle | null;
  /** where the space bar is listened for; null disables it */
  keys: Pick<EventTarget, 'addEventListener' | 'removeEventListener'> | null;
}

export interface VoiceOptions extends Partial<Tunables> {
  /** session endpoint; default ws(s)://<page host>/ws/session */
  url?: string;
  /** false: no microphone at all, only typed questions and the button */
  mic?: boolean;
  /** true: a voice interrupts the lesson by itself. Off unless asked for: on loudspeakers the
   *  lesson's own sound can trigger it, and echo cancellation has not been measured on real
   *  hardware yet (no docs/AEC-RESULT.md). Without it the microphone only serves speech
   *  recognition after the button or the space bar. */
  vad?: boolean;
  /** how long the promise of start() waits for the microphone (a permission prompt may stay open
   *  for ever). The socket does not wait for it at all. */
  micWaitMs?: number;
  /** which recogniser: 'auto' (default) = the server's when `ready.stt` names one, else Web Speech;
   *  'web' = Web Speech only (also `?asr=web` in the page address) */
  asr?: 'auto' | 'web';
  /** how long to wait for `asr.final` after an upload */
  sttWaitMs?: number;
  deps?: Partial<VoiceDeps>;
}

const OPEN = 1;
/** SpeechRecognition errors that will not go away by trying again */
const ASR_FATAL = /^(network|not-allowed|service-not-allowed|language-not-supported)$/;
/** server recognition errors after which the page stops using it and falls back to Web Speech */
const SERVER_GONE = /^(asr_unavailable|audio-capture)$/;
// FIX4: this many server recognition failures in a row (asr_failed / asr_timeout) also hand over to Web Speech
const SERVER_FLAKY = /^(asr_failed|asr_timeout)$/;
const SERVER_MAX_FAILS = 3;

/** What to tell the student when speech recognition is lost, by the error code of the Web Speech API
 *  (the raw code, `not-allowed`, used to be shown as it is: FIX3 §13). */
export function asrErrorText(error: string): string {
  const typing = '语音提问已关闭，仍然可以点「打断提问」后打字。';
  switch (error) {
    case 'not-allowed':
    case 'service-not-allowed':
      return `浏览器没有允许使用麦克风或语音识别，${typing}`;
    case 'network':
      return `连不上语音识别服务，${typing}`;
    case 'language-not-supported':
      return `这个浏览器的语音识别不支持中文，${typing}`;
    default:
      return `语音识别不可用，${typing}`;
  }
}

function defaultDeps(): VoiceDeps {
  return {
    socket: (url) => new WebSocket(url) as unknown as SocketLike,
    mic: () =>
      navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      }),
    vad: (stream, cb) => createVad(stream, cb),
    asr: (cb, track) => createSpeech(cb, { track }),
    capture: (cb, stream, upload) => (captureSupported() ? createServerAsr(cb, { stream, upload }) : null),
    keys: typeof window === 'undefined' ? null : window,
  };
}

function asrMode(): 'auto' | 'web' {
  try {
    return new URLSearchParams(location.search).get('asr') === 'web' ? 'web' : 'auto';
  } catch {
    return 'auto';
  }
}

function defaultUrl(): string {
  return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/session`;
}

/** v0.6: the answer number of a `ruling` / `live.utt` / `turn.end`, when the server sent one */
function turnOf(msg: object): { turn?: number } {
  const t = (msg as { turn?: unknown }).turn;
  return typeof t === 'number' ? { turn: t } : {};
}

function isEditable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el?.tagName && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName) || el.isContentEditable);
}

export class VoiceClient implements VoiceBridge, PollVoice {
  private state: State = INITIAL;
  private readonly tun: Tunables;
  private readonly deps: VoiceDeps;
  private readonly listeners = new Set<(e: PageEvent) => void>();
  private readonly timers = new Map<TimerName, ReturnType<typeof setTimeout>>();
  private queue: Input[] = [];
  private running = false;

  private lessonId = '';
  private stopped = true;
  private ws: SocketLike | null = null;
  private retry = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private stream: MediaStream | null = null;
  private vad: VadHandle | null = null;
  /** the recogniser the state machine drives: `serverAsr` or `webAsr` (or none) */
  private asr: AsrHandle | null = null;
  private webAsr: AsrHandle | null = null;
  private serverAsr: AsrHandle | null = null;
  private serverFails = 0; // server recognition failures in a row
  /** `ready.stt` of the current connection: the server can recognise speech */
  private serverStt: string | null = null;
  /** server recognition failed for good on this page (unavailable, or recording impossible) */
  private serverOff = false;
  private asrCb: AsrCallbacks | null = null;
  private uploads = new Map<string, { resolve(text: string): void; reject(e: Error): void; timer: ReturnType<typeof setTimeout> }>();
  private uttSeq = 0;
  private aec = false;
  private pos: PlaybackPos = { stanza: null, utt: null, ms: 0, state: 'paused' };
  private sentPos = '';
  private sentPosAt = 0;

  constructor(private readonly opts: VoiceOptions = {}) {
    this.tun = { ...DEFAULTS, ...opts };
    this.deps = { ...defaultDeps(), ...opts.deps };
  }

  get phase(): VoicePhase {
    return this.state.phase;
  }

  /** what the greet message reports */
  get caps(): ClientCaps {
    const asr = !this.asr ? 'none' : this.asr === this.serverAsr ? 'server' : 'speech';
    return { aec: this.aec, route: 'local', asr, vad: this.vad?.kind ?? 'none' };
  }

  /** listeners receive VoiceEvent and, v0.6, the poll events and session remarks (`PageEvent`) */
  on(listener: (e: VoiceEvent) => void): () => void {
    const fn = listener as (e: PageEvent) => void;
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /**
   * Never rejects: problems arrive as `error` / `closed` events and the socket reconnects.
   *
   * The socket and the microphone are opened at the same time. `greet` goes out as soon as the
   * socket is open, with whatever is known about the microphone by then, so typed questions and
   * the button work without waiting for a permission prompt; a `caps` event follows when the
   * microphone has settled. The returned promise resolves when the first connection attempt is
   * over and the microphone has settled (or after `micWaitMs`).
   */
  async start(lessonId: string): Promise<void> {
    this.stop();
    this.lessonId = lessonId;
    this.stopped = false;
    this.deps.keys?.addEventListener('keydown', this.onKey);
    const audio = this.initAudio().catch((e) => console.warn('[voice] audio setup failed', e));
    const waited = Promise.race([audio, new Promise((r) => setTimeout(r, this.opts.micWaitMs ?? 4000))]);
    await Promise.all([this.connect(), waited]);
  }

  stop(): void {
    this.stopped = true;
    this.deps.keys?.removeEventListener('keydown', this.onKey);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
    this.dispatch({ type: 'stop' });
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    this.vad?.stop();
    this.vad = null;
    this.asr?.abort();
    this.asr = null;
    this.webAsr?.abort();
    this.webAsr = null;
    this.serverAsr?.abort();
    this.serverAsr = null;
    this.serverStt = null;
    this.serverOff = false;
    this.failUploads('closed');
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
  }

  setPosition(pos: PlaybackPos): void {
    this.pos = pos;
    this.sendPos(false);
  }

  interrupt(): void {
    this.dispatch({ type: 'button' });
  }

  ask(text: string): void {
    if (text.trim()) this.dispatch({ type: 'typed', text: text.trim() });
  }

  resume(): void {
    this.dispatch({ type: 'user.resume' });
  }

  // ------------------------------------------------------------------ v0.6 polls (PollVoice)

  pollOpen(poll: string): void {
    this.dispatch({ type: 'poll.open', poll });
  }

  pollClose(): void {
    this.dispatch({ type: 'poll.close' });
  }

  reply(r: Parameters<PollVoice['reply']>[0]): void {
    const input = pollInput(r);
    if (input) this.dispatch(input);
  }

  pollExpired(): void {
    this.dispatch({ type: 'poll.expired' });
  }

  // ------------------------------------------------------------------ audio

  private async initAudio(): Promise<void> {
    const cb: AsrCallbacks = {
      onInterim: (text) => this.dispatch({ type: 'asr.interim', text }),
      onFinal: (text) => {
        this.serverFails = 0;
        this.dispatch({ type: 'asr.final', text });
      },
      onEnd: (error) => {
        const onServer = this.asr === this.serverAsr;
        if (onServer && error && SERVER_FLAKY.test(error)) this.serverFails += 1;
        const gone = !!error && (SERVER_GONE.test(error) || (SERVER_FLAKY.test(error) && this.serverFails >= SERVER_MAX_FAILS));
        if (gone && onServer) {
          // server recognition is gone: Web Speech takes over (the machine listens again with it)
          this.serverOff = true;
          this.selectAsr();
          if (!this.asr) this.dropAsr(error);
          return this.dispatch({ type: 'asr.end', fatal: !this.asr });
        }
        const fatal = !!error && ASR_FATAL.test(error);
        if (fatal) this.dropAsr(error!);
        this.dispatch({ type: 'asr.end', fatal });
      },
    };
    this.asrCb = cb;
    let stream: MediaStream | null = null;
    if (this.opts.mic !== false) {
      try {
        stream = await this.deps.mic();
      } catch (e) {
        this.emit({ type: 'error', code: 'mic_unavailable', message: String(e) });
      }
    }
    if (this.stopped) return stream?.getTracks().forEach((t) => t.stop());
    this.stream = stream;
    const track = stream?.getAudioTracks()[0] ?? null;
    this.aec = track?.getSettings?.().echoCancellation === true;
    // `mic: false` means button and typing only: no recogniser either (it would open the microphone itself)
    this.webAsr = this.opts.mic === false ? null : this.deps.asr(cb, track);
    this.selectAsr(false);
    // the button was pressed before the microphone was there: start listening now
    if (this.state.phase === 'listening' && this.state.by === 'button') this.asr?.start();
    // Voice interrupts only when asked for (see VoiceOptions.vad), and only when its words can be
    // recognised; otherwise the button and typing remain.
    if (stream && this.asr && this.opts.vad === true) {
      this.emitCaps(); // questions can be spoken already; the detector takes a while to load
      try {
        const vad = await this.deps.vad(stream, {
          onOnset: () => this.dispatch({ type: 'vad.onset' }),
          onEnd: () => this.dispatch({ type: 'vad.end' }),
        });
        if (this.stopped || this.stream !== stream) return vad.stop();
        if (this.asr) this.vad = vad;
        else vad.stop(); // recognition was lost while the detector was loading
      } catch (e) {
        this.emit({ type: 'error', code: 'vad_unavailable', message: String(e) });
      }
    }
    if (!this.stopped) this.emitCaps();
  }

  private emitCaps(): void {
    this.emit({ type: 'caps', asr: this.asr !== null, vad: this.vad !== null });
  }

  /**
   * Pick the recogniser: the server's when the session offers one (`ready.stt`), the page may
   * record (a microphone stream, AudioWorklet) and `?asr=web` is not set; otherwise Web Speech;
   * otherwise none (typing). Called when the microphone settles and on every `ready`.
   */
  private selectAsr(announce = true): void {
    const before = this.asr;
    let next = this.webAsr;
    const mode = this.opts.asr ?? asrMode();
    if (this.serverStt && mode !== 'web' && !this.serverOff && this.stream && this.asrCb) {
      this.serverAsr ??= this.deps.capture(this.asrCb, this.stream, (wav, ms) => this.upload(wav, ms));
      if (this.serverAsr) next = this.serverAsr;
    }
    if (next === before) return;
    before?.abort();
    this.asr = next;
    if (announce) this.emitCaps();
  }

  /** `utter` + the WAV as one binary frame; resolves with the `asr.final` text. */
  private upload(wav: ArrayBuffer, ms: number): Promise<string> {
    const ws = this.ws;
    if (!ws || ws.readyState !== OPEN) return Promise.reject(new UploadError('closed'));
    const id = `u${++this.uttSeq}`;
    return new Promise<string>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.uploads.delete(id);
        reject(new UploadError('asr_timeout'));
      }, this.opts.sttWaitMs ?? 15000);
      this.uploads.set(id, { resolve, reject, timer });
      this.send({ t: 'utter', id, mime: 'audio/wav', rate: 16000, ms, bytes: wav.byteLength });
      ws.send(wav);
    });
  }

  /** settle the oldest pending upload (errors carry no id: one question is recognised at a time) */
  private settleUpload(id: string | null, text: string | null, code?: string): boolean {
    const key = id && this.uploads.has(id) ? id : this.uploads.keys().next().value;
    if (key === undefined) return false;
    const p = this.uploads.get(key)!;
    this.uploads.delete(key);
    clearTimeout(p.timer);
    if (text !== null) p.resolve(text);
    else p.reject(new UploadError(code ?? 'asr_failed'));
    return true;
  }

  private failUploads(code: string): void {
    while (this.settleUpload(null, null, code));
  }

  /** Speech recognition does not work here (blocked, or its service is unreachable): voice can no
   *  longer interrupt, because a pause could never turn into a question. Button and typing remain. */
  private dropAsr(error: string): void {
    if (this.asr === this.webAsr) this.webAsr = null;
    this.asr = null;
    this.vad?.stop();
    this.vad = null;
    this.emit({ type: 'error', code: 'asr_unavailable', message: asrErrorText(error) });
    this.emitCaps();
  }

  // ------------------------------------------------------------------ socket

  private connect(): Promise<void> {
    return new Promise((resolve) => {
      let ws: SocketLike;
      try {
        ws = this.deps.socket(this.opts.url ?? defaultUrl());
      } catch (e) {
        this.emit({ type: 'error', code: 'socket_failed', message: String(e) });
        this.emit({ type: 'closed' });
        this.reconnectLater();
        return resolve();
      }
      this.ws = ws;
      ws.onopen = () => {
        this.send({ t: 'greet', lesson_id: this.lessonId, caps: this.caps });
        resolve();
      };
      ws.onmessage = (e) => {
        if (this.ws !== ws || typeof e.data !== 'string') return;
        let msg: DownMsg;
        try {
          msg = JSON.parse(e.data) as DownMsg;
        } catch {
          return;
        }
        this.receive(msg);
      };
      ws.onclose = () => {
        resolve();
        if (this.ws !== ws) return;
        this.ws = null;
        this.failUploads('closed');
        this.dispatch({ type: 'stop' });
        this.emit({ type: 'closed' });
        this.reconnectLater();
      };
    });
  }

  private reconnectLater(): void {
    if (this.stopped || this.retryTimer) return;
    const delay = Math.min(10_000, 1000 * 2 ** this.retry++);
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null;
      if (!this.stopped) void this.connect();
    }, delay);
  }

  private receive(msg: DownMsg): void {
    switch (msg.t) {
      case 'ready':
        this.retry = 0;
        this.serverStt = msg.stt ?? null;
        this.selectAsr();
        this.emit({ type: 'ready', session: msg.session, asr: msg.asr, tts: msg.tts, model: msg.model, ...(msg.stt ? { stt: msg.stt } : {}) });
        this.dispatch({ type: 'start' });
        this.sendPos(true);
        break;
      case 'ruling':
        this.dispatch({ type: 'ruling', verdict: msg.verdict, text: msg.text ?? null, reason: msg.reason ?? null, qa: msg.qa ?? null, ...turnOf(msg) });
        break;
      case 'live.utt':
        this.dispatch({ type: 'live', seq: msg.seq, utt: msg.utt, ...turnOf(msg) });
        break;
      case 'turn.end':
        this.dispatch({ type: 'turn.end', resume: msg.resume, ...turnOf(msg) });
        break;
      // v0.6
      case 'poll.result':
        this.dispatch({ type: 'poll.result', result: msg });
        break;
      case 'notice':
        this.emit({ type: 'notice', code: msg.code, text: msg.text });
        break;
      case 'tutor.state':
        this.emit({ type: 'tutor.state', state: msg.state });
        break;
      case 'asr.final':
        this.settleUpload(msg.id ?? null, msg.text);
        break;
      case 'error':
        if (/^(asr_failed|asr_unavailable|audio_too_long)$/.test(msg.code)) this.settleUpload(null, null, msg.code);
        this.emit({ type: 'error', code: msg.code, message: msg.message });
        break;
    }
  }

  private send(msg: UpMsg): void {
    if (this.ws?.readyState === OPEN) this.ws.send(JSON.stringify(msg));
  }

  private sendPos(force: boolean): void {
    if (this.state.phase === 'off') return;
    const { stanza, utt, state } = this.pos;
    const key = `${stanza}|${utt}|${state}`;
    const now = Date.now();
    if (!force && key === this.sentPos && now - this.sentPosAt < 1000) return;
    this.sentPos = key;
    this.sentPosAt = now;
    this.send({ t: 'pos', stanza, utt, ms: Math.round(this.pos.ms), state });
  }

  // ------------------------------------------------------------------ state machine

  private dispatch(input: Input): void {
    this.queue.push(input);
    if (this.running) return; // a listener called back into us: finish the current input first
    this.running = true;
    try {
      for (let next = this.queue.shift(); next; next = this.queue.shift()) {
        const { state, effects } = step(this.state, next, this.tun);
        this.state = state;
        for (const fx of effects) this.perform(fx);
      }
    } finally {
      this.running = false;
    }
  }

  private perform(fx: Effect): void {
    switch (fx.do) {
      case 'emit':
      case 'poll':
        this.emit(fx.event);
        break;
      case 'send': {
        const { utt } = this.pos;
        const ms = Math.round(this.pos.ms);
        if (fx.msg.t === 'barge.onset') this.send({ t: 'barge.onset', utt, ms });
        else if (fx.msg.t === 'halt') this.send({ t: 'halt', by: fx.msg.by, utt, ms });
        else this.send(fx.msg);
        break;
      }
      case 'asr':
        if (fx.op === 'start') this.asr?.start();
        else this.asr?.abort();
        break;
      case 'timer': {
        const old = this.timers.get(fx.name);
        if (old !== undefined) clearTimeout(old);
        this.timers.delete(fx.name);
        if (fx.ms !== null) this.timers.set(fx.name, setTimeout(() => this.onTimer(fx.name), fx.ms));
        break;
      }
    }
  }

  private onTimer(name: TimerName): void {
    this.timers.delete(name);
    // "≥ 300 ms and the voice is still there": a blip that already stopped is a false trigger
    if (name === 'confirm' && this.vad && !this.vad.voiced()) this.dispatch({ type: 'vad.end' });
    else this.dispatch({ type: 'timer', name });
  }

  private emit(event: PageEvent): void {
    for (const fn of [...this.listeners]) {
      try {
        fn(event);
      } catch (e) {
        console.error('[voice] listener failed', e);
      }
    }
  }

  private onKey = (ev: Event): void => {
    const e = ev as KeyboardEvent;
    if (e.code !== 'Space' || e.repeat || e.ctrlKey || e.metaKey || e.altKey || isEditable(e.target)) return;
    if (this.state.phase === 'off') return;
    e.preventDefault();
    this.interrupt();
  };
}
