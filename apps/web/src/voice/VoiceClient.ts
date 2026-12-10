// VoiceClient: the page side of a live session (WP5). It owns the session WebSocket, the
// microphone, voice detection and speech recognition, runs the interruption state machine
// (machine.ts) and tells the page what to do with the player through VoiceEvent.
import type { ClientCaps, DownMsg, UpMsg } from '@lt/contracts';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from '../voiceBridge';
import { DEFAULTS, INITIAL, step, type Effect, type Input, type State, type TimerName, type Tunables } from './machine';
import { createSpeech, type AsrCallbacks, type AsrHandle } from './speech';
import { createVad, type VadCallbacks, type VadHandle } from './vad';

/** The part of WebSocket that VoiceClient uses. */
export interface SocketLike {
  readyState: number;
  onopen: (() => void) | null;
  onmessage: ((e: { data: unknown }) => void) | null;
  onclose: (() => void) | null;
  send(data: string): void;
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
  deps?: Partial<VoiceDeps>;
}

const OPEN = 1;
/** SpeechRecognition errors that will not go away by trying again */
const ASR_FATAL = /^(network|not-allowed|service-not-allowed|language-not-supported)$/;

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
    keys: typeof window === 'undefined' ? null : window,
  };
}

function defaultUrl(): string {
  return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/session`;
}

function isEditable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el?.tagName && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName) || el.isContentEditable);
}

export class VoiceClient implements VoiceBridge {
  private state: State = INITIAL;
  private readonly tun: Tunables;
  private readonly deps: VoiceDeps;
  private readonly listeners = new Set<(e: VoiceEvent) => void>();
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
  private asr: AsrHandle | null = null;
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
    return { aec: this.aec, route: 'local', asr: this.asr ? 'speech' : 'none', vad: this.vad?.kind ?? 'none' };
  }

  on(listener: (e: VoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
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

  // ------------------------------------------------------------------ audio

  private async initAudio(): Promise<void> {
    const cb: AsrCallbacks = {
      onInterim: (text) => this.dispatch({ type: 'asr.interim', text }),
      onFinal: (text) => this.dispatch({ type: 'asr.final', text }),
      onEnd: (error) => {
        const fatal = !!error && ASR_FATAL.test(error);
        if (fatal) this.dropAsr(error!);
        this.dispatch({ type: 'asr.end', fatal });
      },
    };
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
    this.asr = this.opts.mic === false ? null : this.deps.asr(cb, track);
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

  /** Speech recognition does not work here (blocked, or its service is unreachable): voice can no
   *  longer interrupt, because a pause could never turn into a question. Button and typing remain. */
  private dropAsr(error: string): void {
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
        this.emit({ type: 'ready', session: msg.session, asr: msg.asr, tts: msg.tts, model: msg.model });
        this.dispatch({ type: 'start' });
        this.sendPos(true);
        break;
      case 'ruling':
        this.dispatch({ type: 'ruling', verdict: msg.verdict, text: msg.text ?? null, reason: msg.reason ?? null, qa: msg.qa ?? null });
        break;
      case 'live.utt':
        this.dispatch({ type: 'live', seq: msg.seq, utt: msg.utt });
        break;
      case 'turn.end':
        this.dispatch({ type: 'turn.end', resume: msg.resume });
        break;
      case 'error':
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

  private emit(event: VoiceEvent): void {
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
