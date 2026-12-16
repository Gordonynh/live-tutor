// VoiceClient: the page side of a live session (WP5). It owns the session WebSocket, the
// microphone, voice detection and speech recognition, runs the interruption state machine
// (machine.ts) and tells the page what to do with the player through VoiceEvent.
//
// v0.7 (docs/V05-ARCH.md §6.1–6.5, §7, WP7-D):
// - The connection follows `linkStep` (link.ts): retries after 0, 2, 3, 5 s, then every 5 s.
// - The microphone is a `MicSource` (capture.ts): opened once, kept for the lesson; an unplugged input
//   is reopened on the default device, an output change re-decides the headset mode and hands the
//   hashed device key to the uplink (the echo gate keeps its coupling per output device).
// - With an uplink (`deps.uplink`, the always-on pipeline of uplink/, WP7-A/B/C) the uplink's gate
//   replaces the v0.6 detector (vad.ts) and the v0.4 recorder: its actions (`UplinkAct`) drive the
//   machine (onset → dip, gate open → confirmed → halt, drop → false trigger) and the `UtterRelay`
//   (utter.open + PCM frames + utter.close when `ready.stream.asr`, else utter + WAV). `micPolicy` is the
//   one place that decides whether frames may go up; `bargeVerdict` is evaluated per frame by the uplink
//   through `UplinkCtx.verdict()`. Without an uplink everything works as in v0.6.
// - `caps.update` goes up whenever the capabilities change after greet (late microphone, detector
//   upgrade, recogniser change).
// - Space interrupts unless the focus is in an editable field, a dialog or a menu, an IME composition
//   is going on (`isComposing`, keyCode 229), the key repeats, carries a modifier or was handled
//   already; a focused button does not swallow it (it is blurred). Button and Space share a 300 ms
//   debounce.
import type { ClientCaps, DownMsg, UpMsg } from '@lt/contracts';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from '../voiceBridge';
import { DEFAULTS, INITIAL, UPLINK_TUNABLES, pollInput, step, type Effect, type Input, type PageEvent, type PollVoice, type State, type TimerName, type Tunables } from './machine';
import {
  MIC_CONSTRAINTS, MicSource, UtterRelay, captureSupported, createServerAsr, deviceKey, UploadError,
  type DeviceSource, type MicPermit, type MicState, type OutputInfo, type PermitWatch,
} from './capture';
import { bargeVerdict, type BargeAct, type BargeFacts } from './bargeVerdict';
import { micPolicy, policyLine, type MicDecision, type MicPlay } from './micPolicy';
import { LINK_INITIAL, linkStep, type LinkEvent, type LinkState } from './link';
import { createSpeech, type AsrCallbacks, type AsrHandle } from './speech';
import { createVad, type VadCallbacks, type VadHandle } from './vad';
import type { UplinkPlayback } from './uplink';

/** The part of WebSocket that VoiceClient uses. */
export interface SocketLike {
  readyState: number;
  onopen: (() => void) | null;
  onmessage: ((e: { data: unknown }) => void) | null;
  onclose: (() => void) | null;
  /** text frames; (v0.4) one binary WAV frame after each `utter`; (v0.7) PCM16LE frames of a stream */
  send(data: string | ArrayBuffer | Int16Array): void;
  close(): void;
  /** bytes queued but not sent yet (browsers have it; a warning is logged above 256 KB) */
  bufferedAmount?: number;
  /** v0.8: binary down frames (streamed answers) arrive as ArrayBuffers */
  binaryType?: string;
}

/**
 * What the uplink tells VoiceClient, frame by frame: the actions of uplink/frames.ts `step()` (WP7-A:
 * the gate's `GateAct` plus `detector` / `meter` / `vad` / `reset`) and `echo` from the echo gate's
 * recheck (WP7-C), so a runner can forward `step()`'s actions unchanged. The order within one frame
 * matters: `open` comes before its `send`s, the pre-roll frames (`pre: true`) before the live ones.
 * `meter`, `vad` and `reset` belong to the runner (levelMeter, sileroWorker) and are ignored here.
 */
export type UplinkAct =
  /** suspected voice while the gate is closed (dip candidate) */
  | { k: 'onset' }
  /** the candidate ended without the gate opening (restore the volume) */
  | { k: 'drop' }
  /** a voice was held back by the echo gate for 608 ms (§6.4 item 9) */
  | { k: 'blocked' }
  /** the gate opened: on confirmed voice (the verdict allowed it) or forced by a manual interrupt */
  | { k: 'open'; why: 'voice' | 'force'; preMs: number }
  /** one 512-sample frame of the open utterance */
  | { k: 'send'; pcm: Int16Array; pre: boolean }
  /** the gate closed: speech ended (after the tail), 20 s reached, or given up (forced, nobody spoke) */
  | { k: 'close'; reason: 'end' | 'max' | 'abort' }
  /** the detector in charge changed (levelVad hot-upgraded to sileroWorker, or back): caps.update */
  | { k: 'detector'; kind: 'silero' | 'rms' }
  /** the echo gate's recheck after a barge-in: that voice was the tutor's echo */
  | { k: 'echo' }
  /** one captured frame for levelMeter / voiceBars: the detector's noise floor and whether it may be
   *  shown (false while the tutor plays and the echo gate has not confirmed the student); memory only */
  | { k: 'frame'; pcm: Int16Array; floor: number; heard: boolean }
  // the runner's own (ignored by VoiceClient)
  | { k: 'meter'; level: number; show: boolean }
  | { k: 'vad'; pcm: Int16Array; gen: number }
  | { k: 'reset' };

/** What VoiceClient tells the uplink whenever any of it changes. */
export interface UplinkCtx {
  /** micPolicy: frames may go up (the gate may open); false keeps the gate shut (pre-roll still fills) */
  uplink: boolean;
  /** the tutor is audible: playback thresholds of the detectors, echo gate active */
  playing: boolean;
  /** the barge-in verdict right now (bargeVerdict.ts); cheap, call it per frame */
  verdict(): BargeAct;
  /** the student muted the microphone: drop the frames (pre-roll cleared); any other "no" only holds the gate */
  muted?: boolean;
}

/** The always-on uplink pipeline (uplink/, WP7-A/B/C), as VoiceClient drives it. */
export interface UplinkHandle {
  readonly kind: 'silero' | 'rms';
  set(ctx: UplinkCtx): void;
  /** manual interrupt: force the gate open (`forceOpen`, 94 frames ≈ 3 s) */
  force(): void;
  /** close the gate now, no `close` action (the page reached the 20 s cap first) */
  shut(): void;
  /** the input device changed: tap this stream instead (same worklet, pre-roll cleared, §6.2) */
  swap(stream: MediaStream): void;
  /** the output device changed (headset mode, per-device echo coupling, §6.4 items 4 and 7) */
  output(info: OutputInfo): void;
  stop(): void;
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
  /** v0.7: device list and `devicechange` (navigator.mediaDevices); null: no device handling */
  devices: DeviceSource | null;
  /** v0.7: the microphone permission, watched so a later grant opens the microphone */
  permit: (() => Promise<PermitWatch | null>) | null;
  /** v0.7: the always-on uplink on the microphone stream; null: the v0.6 detector and v0.4 recorder */
  uplink: ((stream: MediaStream, act: (a: UplinkAct) => void) => Promise<UplinkHandle>) | null;
}

export interface VoiceOptions extends Partial<Tunables> {
  /** session endpoint; default ws(s)://<page host>/ws/session */
  url?: string;
  /** false: no microphone at all, only typed questions and the button */
  mic?: boolean;
  /** true: a voice interrupts the lesson by itself. Off unless asked for: on loudspeakers the
   *  lesson's own sound can trigger it, and echo cancellation has not been measured on real
   *  hardware yet (no docs/AEC-RESULT.md). Without it the microphone only serves speech
   *  recognition after the button or the space bar (and, with the uplink, poll answers). */
  vad?: boolean;
  /** how long the promise of start() waits for the microphone (a permission prompt may stay open
   *  for ever). The socket does not wait for it at all. */
  micWaitMs?: number;
  /** which recogniser: 'auto' (default) = the server's when `ready.stt` names one, else Web Speech;
   *  'web' = Web Speech only (also `?asr=web` in the page address) */
  asr?: 'auto' | 'web';
  /** how long to wait for `asr.final` after an upload */
  sttWaitMs?: number;
  /** v0.7: the student said they wear headphones (skips the acoustic echo gate) */
  headset?: boolean;
  /** v0.7: false keeps the v0.6 detector and v0.4 recorder even where the uplink could run (`?uplink=0`) */
  uplink?: boolean;
  /** v0.7: the lesson player's audio engine: exact echo reference and the dip (uplink/index.ts) */
  playback?: () => UplinkPlayback | null;
  /** v0.8: the page can play streamed live answers (the player's ring worklet). Greet says `caps.tts = "stream"`
   *  only when `ready` resolved true; binary frames from the server go to `feed`. */
  stream?: StreamSink | null;
  /** v1.0 (docs/V10-ARCH.md §3.3, §8.2): the page's current learner (`lt.learner`), sent in `greet.learner`; absent or
   *  null leaves the field out (the server uses the default learner) */
  learner?: string | null;
  /** v1.0: the chat session the lesson was opened from, sent in `greet.chat` (finds the question) */
  chat?: string | null;
  /** v1.0: the current playback rate, sent in `pos.rate` (only for the play summary); absent: no `rate` */
  rate?: () => number | null;
  /** v1.1 (docs/V11-ARCH.md §6.3): the page's board draws live figures (`player.addLiveFig`); greet then says
   *  `caps.draw = true` and the server may draw in its live answers (`live.fig`). Absent / false: not claimed */
  draw?: boolean;
  deps?: Partial<VoiceDeps>;
}

/** v0.8 (§5.7, §6.6): where the page plays streamed answers (`Player.streamReady` / `Player.feedStream`). */
export interface StreamSink {
  /** resolves true once the ring worklet is loaded; false: whole-sentence audio only */
  readonly ready: Promise<boolean>;
  /** one binary down frame: 8-byte header (stream, sample0; u32 big-endian) + PCM16LE 24 kHz */
  feed(frame: ArrayBuffer): void;
}

/** how long greet waits for the ring worklet before going without streamed answers */
export const STREAM_WAIT_MS = 1500;

const OPEN = 1;
/** manual interrupts closer than this are one press (button and space, §6.5) */
export const INTERRUPT_DEBOUNCE_MS = 300;
/** socket send queue above which a warning is logged once per utterance */
const BUFFER_WARN = 256 * 1024;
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

/** The parts of a keydown event the space bar rule reads. */
export interface KeyLike {
  code?: string;
  key?: string;
  repeat?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  defaultPrevented?: boolean;
  isComposing?: boolean;
  keyCode?: number;
  target?: EventTarget | null;
}

/** Elements inside which Space belongs to the element: text entry, dialogs, menus. */
const EDITABLE = 'input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="textbox"], [role="dialog"], [role="menu"]';

export function inEditable(target: EventTarget | null | undefined): boolean {
  const el = target as (Partial<HTMLElement> & { closest?: (s: string) => Element | null }) | null | undefined;
  if (!el) return false;
  if (typeof el.closest === 'function') return el.closest(EDITABLE) !== null;
  return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName ?? '') || el.isContentEditable === true;
}

/** Is this keydown a manual interrupt (§6.5)? Not in an IME composition, not repeated, no modifier,
 *  not handled already, not inside an editable element, a dialog or a menu. Buttons do not count as
 *  editable (GAP-L V12: Space must work while the interrupt button has the focus). */
export function isInterruptKey(e: KeyLike): boolean {
  if (e.code !== 'Space') return false;
  if (e.isComposing || e.keyCode === 229) return false;
  if (e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return false;
  return !inEditable(e.target);
}

function defaultDeps(): VoiceDeps {
  const md = typeof navigator !== 'undefined' ? navigator.mediaDevices : undefined;
  return {
    socket: (url) => new WebSocket(url) as unknown as SocketLike,
    mic: () => navigator.mediaDevices.getUserMedia({ audio: MIC_CONSTRAINTS }),
    vad: (stream, cb) => createVad(stream, cb),
    asr: (cb, track) => createSpeech(cb, { track }),
    capture: (cb, stream, upload) => (captureSupported() ? createServerAsr(cb, { stream, upload }) : null),
    keys: typeof window === 'undefined' ? null : window,
    devices: md && typeof md.enumerateDevices === 'function' ? (md as unknown as DeviceSource) : null,
    permit:
      typeof navigator !== 'undefined' && navigator.permissions?.query
        ? () => navigator.permissions.query({ name: 'microphone' as PermissionName }) as Promise<PermitWatch>
        : null,
    uplink: null, // wired by the page once uplink/ is in (WP7-A/B/C); v0.6 paths meanwhile
  };
}

/** v0.7: the uplink of uplink/index.ts where the browser can run it (AudioWorklet), else null. */
function defaultUplink(playback: VoiceOptions['playback']): VoiceDeps['uplink'] {
  if (typeof AudioContext === 'undefined' || typeof AudioWorkletNode === 'undefined') return null;
  return (stream, act) => import('./uplink').then((m) => m.startUplink(stream, act, { playback }));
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

/** Counters of the lesson's audio (`audioDigest`, §6.9): page memory only, never uploaded. */
export interface AudioDigest {
  /** suspected voices that dipped the tutor */
  dips: number;
  /** dips that turned out to be nothing */
  falseDips: number;
  /** confirmed barge-ins (halt by vad) */
  barges: number;
  /** voices held back by the echo gate (`unheard`) */
  held: number;
  /** manual interrupts (button / space) */
  manual: number;
  /** echo rechecks that undid a barge-in */
  echoes: number;
  /** uplink frames dropped because the socket was not open */
  lostFrames: number;
}

/** What the dock reads about the microphone (the `DockVoice` seam of lesson/dockModel.ts, WP7-E). */
export interface MicView {
  micState: MicState;
  micPermit: MicPermit;
  /** the one capture switch */
  muted: boolean;
  /** frames are going up right now: micPolicy allows it and the gate is open */
  uplink: boolean;
  /** hash of the input device label (never the label) */
  device?: string | null;
  /** voices held back by the echo gate so far (each increase shows the space-bar hint) */
  unheard?: number;
}

/** A captured frame for the level meter and the voice bars (memory only). */
export type MicFrameFn = (frame: Int16Array, floor: number, heard: boolean) => void;

export class VoiceClient implements VoiceBridge, PollVoice {
  private state: State = INITIAL;
  /** v0.8: the ring worklet is ready, greet claims `caps.tts = "stream"` */
  private canStream = false;
  private tun: Tunables;
  private deps: VoiceDeps;
  private readonly listeners = new Set<(e: PageEvent) => void>();
  private readonly timers = new Map<TimerName, ReturnType<typeof setTimeout>>();
  private queue: Input[] = [];
  private running = false;

  private lessonId = '';
  private stopped = true;
  private ws: SocketLike | null = null;
  private link: LinkState = LINK_INITIAL;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  /** settles the promise of start() when the first connection attempt is over */
  private firstTry: (() => void) | null = null;
  private stream: MediaStream | null = null;
  private micSrc: MicSource | null = null;
  /** the first open has been handled by initAudio; later stream changes are device swaps */
  private bound = false;
  private vad: VadHandle | null = null;
  private uplink: UplinkHandle | null = null;
  private relay: UtterRelay | null = null;
  /** `ready.stream.asr` of the current connection */
  private streamAsr = false;
  /** the server refused a stream on this connection: whole utterances only */
  private streamOff = false;
  /** the recogniser the state machine drives: `relay`, `serverAsr` or `webAsr` (or none) */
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
  private output: OutputInfo | null = null;
  private muted = false;
  private policy: MicDecision | null = null;
  private mic_: { state: MicState; permit: MicPermit } = { state: 'off', permit: 'prompt' };
  /** caps last sent on this connection (greet or caps.update), as JSON */
  private sentCaps = '';
  /** last accepted manual interrupt (button or key: one shared 300 ms debounce, §6.5) */
  private lastCut = -Infinity;
  /** the uplink's gate is open (between its `open` and `close`) */
  private gateOpen = false;
  private readonly micFns = new Set<(m: MicView) => void>();
  private readonly frameFns = new Set<MicFrameFn>();
  private micSent = '';
  private bufferWarned = false;
  private digest: AudioDigest = { dips: 0, falseDips: 0, barges: 0, held: 0, manual: 0, echoes: 0, lostFrames: 0 };
  private pos: PlaybackPos = { stanza: null, utt: null, ms: 0, state: 'paused' };
  private posAt = 0;
  private sentPos = '';
  private sentPosAt = 0;

  constructor(private readonly opts: VoiceOptions = {}) {
    this.deps = { ...defaultDeps(), ...(opts.uplink === false ? {} : { uplink: defaultUplink(opts.playback) }), ...opts.deps };
    this.tun = { ...DEFAULTS, ...(this.deps.uplink ? UPLINK_TUNABLES : {}), ...opts };
  }

  get phase(): VoicePhase {
    return this.state.phase;
  }

  /** what the greet message reports */
  get caps(): ClientCaps {
    let asr: ClientCaps['asr'] = !this.asr ? 'none' : this.asr === this.serverAsr ? 'server' : 'speech';
    // v0.7: with the uplink the page can stream and send whole utterances; streaming is only decided at
    // greet (ready.stream), so it is claimed whenever the page could do it
    if (this.deps.uplink && this.opts.mic !== false && !this.serverOff && (this.opts.asr ?? asrMode()) !== 'web') asr = 'stream';
    return { aec: this.aec, route: 'local', asr, vad: this.uplink?.kind ?? this.vad?.kind ?? 'none', ...(this.canStream ? { tts: 'stream' as const } : {}), ...(this.opts.draw ? { draw: true } : {}) };
  }

  /** v0.7: `micState` and `micPermit` (also sent as `{type: 'mic'}` events) */
  get micStatus(): { state: MicState; permit: MicPermit } {
    return { ...this.mic_ };
  }

  /** v0.7 (DockVoice): the microphone as the dock shows it */
  get mic(): MicView {
    const track = this.stream?.getAudioTracks()[0] as (MediaStreamTrack & { label?: string }) | undefined;
    return {
      micState: this.mic_.state,
      micPermit: this.mic_.permit,
      muted: this.muted,
      uplink: !!this.policy?.uplink && this.gateOpen,
      device: track?.label ? deviceKey(track.label) : null,
      unheard: this.digest.held,
    };
  }

  /** v0.7 (DockVoice): called with the new view whenever a field changes */
  onMic(fn: (m: MicView) => void): () => void {
    this.micFns.add(fn);
    return () => this.micFns.delete(fn);
  }

  /** v0.7 (DockVoice): every captured frame, for the level meter and the voice bars (memory only) */
  onFrame(fn: MicFrameFn): () => void {
    this.frameFns.add(fn);
    return () => this.frameFns.delete(fn);
  }

  /** v0.7: the lesson's audio counters (memory only) */
  get audioDigest(): AudioDigest {
    return { ...this.digest, lostFrames: this.digest.lostFrames + (this.relay?.lost ?? 0) };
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
   * the button work without waiting for a permission prompt; a `caps` event (and, v0.7, `caps.update`
   * upstream) follows when the microphone has settled. The returned promise resolves when the first
   * connection attempt is over and the microphone has settled (or after `micWaitMs`).
   */
  async start(lessonId: string): Promise<void> {
    this.stop();
    this.lessonId = lessonId;
    this.stopped = false;
    this.deps.keys?.addEventListener('keydown', this.onKey);
    const audio = this.initAudio().catch((e) => console.warn('[voice] audio setup failed', e));
    const waited = Promise.race([audio, new Promise((r) => setTimeout(r, this.opts.micWaitMs ?? 4000))]);
    const first = new Promise<void>((resolve) => (this.firstTry = resolve));
    // v0.8: greet says whether this page plays streamed answers, and the server decides at greet; the worklet
    // loads in tens of milliseconds, so the socket waits for it (at most STREAM_WAIT_MS)
    if (this.opts.stream) {
      const ok = await Promise.race([this.opts.stream.ready.catch(() => false), new Promise<boolean>((r) => setTimeout(() => r(false), STREAM_WAIT_MS))]);
      if (this.stopped || this.lessonId !== lessonId) return;
      this.canStream = ok;
    }
    this.linkEvent({ type: 'start' });
    await Promise.all([first, waited]);
  }

  stop(): void {
    this.stopped = true;
    this.deps.keys?.removeEventListener('keydown', this.onKey);
    this.linkEvent({ type: 'stop' });
    this.link = LINK_INITIAL;
    this.settleFirst();
    this.dispatch({ type: 'stop' });
    this.vad?.stop();
    this.vad = null;
    this.uplink?.stop();
    this.uplink = null;
    this.relay?.abort();
    this.relay = null;
    this.asr?.abort();
    this.asr = null;
    this.webAsr?.abort();
    this.webAsr = null;
    this.serverAsr?.abort();
    this.serverAsr = null;
    this.serverStt = null;
    this.serverOff = false;
    this.streamAsr = false;
    this.streamOff = false;
    this.failUploads('closed');
    this.micSrc?.stop();
    this.micSrc = null;
    this.bound = false;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.policy = null;
  }

  setPosition(pos: PlaybackPos): void {
    this.pos = pos;
    this.posAt = Date.now();
    this.sendPos(false);
    this.syncUplink();
  }

  /** Button or space: pause now and listen; pressed again while listening = never mind, go on.
   *  Presses within 300 ms of the last accepted one are ignored. */
  interrupt(): void {
    this.cut('button');
  }

  ask(text: string): void {
    if (text.trim()) this.dispatch({ type: 'typed', text: text.trim() });
  }

  resume(): void {
    this.dispatch({ type: 'user.resume' });
  }

  /** v0.7: the microphone switch (`muted`): stops the uplink, keeps the device open (§6.2) */
  setMuted(muted: boolean): void {
    if (this.muted === muted) return;
    this.muted = muted;
    this.refreshMic();
    this.syncUplink();
  }

  /** v0.7: open the microphone again (the microphone card's retry, or after a permission change) */
  async reopenMic(): Promise<void> {
    if (this.stopped || this.opts.mic === false) return;
    if (!this.micSrc) return;
    await this.micSrc.reopen();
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
        const onServer = this.asr === this.serverAsr || this.asr === this.relay;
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
      const src = new MicSource(
        { open: () => this.deps.mic(), devices: this.deps.devices, permit: this.deps.permit, headset: this.opts.headset },
        {
          stream: (s) => this.onMicStream(src, s),
          state: () => this.refreshMic(),
          output: (info) => this.onOutput(info),
        },
      );
      this.micSrc = src;
      stream = await src.start();
      if (!stream && src === this.micSrc) this.emit({ type: 'error', code: 'mic_unavailable', message: String(src.error) });
    }
    if (this.stopped) return stream?.getTracks().forEach((t) => t.stop());
    this.bound = true;
    this.stream = stream;
    const track = stream?.getAudioTracks()[0] ?? null;
    this.aec = track?.getSettings?.().echoCancellation === true;
    // `mic: false` means button and typing only: no recogniser either (it would open the microphone itself)
    this.webAsr = this.opts.mic === false ? null : this.deps.asr(cb, track);
    if (stream && this.deps.uplink) await this.startUplink(stream);
    if (this.stopped) return;
    this.selectAsr(false);
    // the button was pressed before the microphone was there: start listening now
    if (this.state.phase === 'listening' && this.state.by === 'button') this.asr?.start();
    // Voice interrupts only when asked for (see VoiceOptions.vad), and only when its words can be
    // recognised; otherwise the button and typing remain.
    if (stream && !this.deps.uplink && this.asr && this.opts.vad === true) await this.startVad(stream);
    if (!this.stopped) {
      this.emitCaps();
      this.syncUplink();
    }
  }

  private async startVad(stream: MediaStream): Promise<void> {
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

  private async startUplink(stream: MediaStream): Promise<void> {
    try {
      const up = await this.deps.uplink!(stream, (a) => this.onUplink(a));
      if (this.stopped) return up.stop();
      this.uplink = up;
      if (this.output) up.output(this.output);
      this.relay = new UtterRelay(this.asrCb!, {
        json: (msg) => this.sendIfOpen(msg),
        binary: (data) => this.sendBinary(data),
        streaming: () => this.streamAsr && !this.streamOff,
        nextId: () => `u${++this.uttSeq}`,
        capped: () => this.uplink?.shut(),
      }, { finalMs: this.opts.sttWaitMs });
    } catch (e) {
      // the uplink cannot run here (no AudioWorklet, the worklet failed to load): the v0.6 paths take over
      console.info('[voice] uplink unavailable, v0.6 capture:', String(e));
      this.deps = { ...this.deps, uplink: null };
      this.tun = { ...DEFAULTS, ...this.opts };
    }
  }

  /** A new stream from the microphone after the first open (device swapped), or null (lost). */
  private onMicStream(src: MicSource, stream: MediaStream | null): void {
    if (src !== this.micSrc || !this.bound || this.stopped) return; // the first open is initAudio's
    this.stream = stream;
    this.relay?.gateClose('abort'); // an utterance in flight is cut by the device change
    if (!stream) {
      // lost and not reopened: the page shows the microphone card; button and typing remain
      this.vad?.stop();
      this.vad = null;
      this.refreshMic();
      this.emitCaps();
      this.syncUplink();
      return;
    }
    const track = stream.getAudioTracks()[0] ?? null;
    this.aec = track?.getSettings?.().echoCancellation === true;
    // recognisers bound to the old stream are rebuilt on the new one
    const wasWeb = this.asr !== null && this.asr === this.webAsr;
    this.webAsr?.abort();
    this.webAsr = this.deps.asr(this.asrCb!, track);
    if (wasWeb) this.asr = this.webAsr;
    if (this.serverAsr) {
      this.serverAsr.abort();
      if (this.asr === this.serverAsr) this.asr = null;
      this.serverAsr = null;
    }
    if (this.uplink) this.uplink.swap(stream);
    else if (this.deps.uplink) void this.startUplink(stream).then(() => this.afterSwap());
    if (this.vad) {
      this.vad.stop();
      this.vad = null;
      void this.startVad(stream).then(() => this.emitCaps());
    } else if (!this.deps.uplink && this.opts.vad === true && this.asr) void this.startVad(stream).then(() => this.emitCaps());
    this.afterSwap();
  }

  private afterSwap(): void {
    if (this.stopped) return;
    this.selectAsr(false);
    this.emitCaps();
    this.syncUplink();
  }

  private onOutput(info: OutputInfo): void {
    this.output = info;
    this.uplink?.output(info);
    this.syncUplink();
  }

  /** The uplink's actions (see UplinkAct). */
  private onUplink(a: UplinkAct): void {
    if (this.stopped) return;
    const voice = this.voiceRouted();
    switch (a.k) {
      case 'onset':
        if (voice) this.dispatch({ type: 'vad.onset', verdict: this.verdict().act });
        break;
      case 'drop':
        if (voice) this.dispatch({ type: 'vad.end' });
        break;
      case 'blocked':
        this.digest.held++;
        this.emit({ type: 'unheard' });
        this.tellMic();
        break;
      case 'frame':
        for (const fn of [...this.frameFns]) fn(a.pcm, a.floor, a.heard);
        break;
      case 'open':
        this.bufferWarned = false;
        this.gateOpen = true;
        this.tellMic();
        // the gate applied the verdict before opening: confirmed voice halts first, then utter.open goes up
        if (a.why === 'voice' && voice) this.dispatch({ type: 'vad.voiced', verdict: 'allow' });
        this.relay?.gateOpen(a.preMs);
        break;
      case 'send':
        this.relay?.gateFrame(a.pcm);
        break;
      case 'close':
        this.gateOpen = false;
        this.tellMic();
        this.relay?.gateClose(a.reason);
        if (voice && a.reason !== 'abort') this.dispatch({ type: 'vad.end' });
        break;
      case 'detector':
        this.emitCaps();
        break;
      case 'echo':
        this.digest.echoes++;
        this.dispatch({ type: 'echo' });
        break;
    }
  }

  /** Voice events reach the machine when voice may interrupt (`vad`), a poll waits, or it listens. */
  private voiceRouted(): boolean {
    return this.opts.vad === true || !!this.state.poll?.open || this.state.phase === 'listening';
  }

  private playing(): boolean {
    return this.pos.state === 'playing' || this.pos.state === 'answering';
  }

  /** bargeVerdict with the facts of this moment (the position is extrapolated between reports). */
  private verdict(): ReturnType<typeof bargeVerdict> {
    const playing = this.playing();
    const facts: BargeFacts = {
      playing,
      vadKind: this.uplink?.kind ?? this.vad?.kind ?? 'none',
      aec: this.aec,
      sinceUttStartMs: playing ? this.pos.ms + (Date.now() - this.posAt) : this.pos.ms,
      echoGate: !(this.opts.headset === true || this.output?.headset === true),
    };
    return bargeVerdict(facts);
  }

  /** micPolicy → the uplink; one log line when the decision changes. */
  private syncUplink(): void {
    if (this.stopped) return;
    const s = this.state;
    const play: MicPlay = s.phase === 'listening' ? 'listening' : s.poll?.open ? 'polling' : this.playing() || s.phase === 'dipped' ? 'playing' : 'idle';
    const decision = micPolicy({
      link: this.link.phase,
      paused: this.pos.state === 'paused',
      micReady: !!this.stream && (this.deps.uplink ? !!this.uplink : true),
      muted: this.muted,
      play,
      vad: this.opts.vad === true,
    });
    const line = policyLine(this.policy, decision);
    const wasOn = this.policy?.uplink === true;
    this.policy = decision;
    if (line) console.info(`[voice] ${line}`);
    // an utterance in flight when the uplink turns off (muted, link down) is given up
    if (wasOn && !decision.uplink) this.relay?.gateClose('abort');
    this.uplink?.set({ uplink: decision.uplink, playing: this.playing(), verdict: () => this.verdict().act, muted: decision.why === 'muted' });
    this.tellMic();
  }

  /** Recompute `micState` from the microphone and the mute switch; emit it when it changes. */
  private refreshMic(): void {
    const src = this.micSrc;
    let state: MicState = 'off';
    const permit: MicPermit = src?.permit ?? (this.opts.mic === false ? 'absent' : 'prompt');
    if (src?.open === 'starting') state = 'starting';
    else if (src?.open === 'on') state = this.muted ? 'muted' : 'on';
    else state = permit === 'denied' ? 'denied' : 'off';
    if (state !== this.mic_.state || permit !== this.mic_.permit) {
      this.mic_ = { state, permit };
      this.emit({ type: 'mic', state, permit });
    }
    this.tellMic();
  }

  /** DockVoice listeners, when the view changed */
  private tellMic(): void {
    if (!this.micFns.size) return;
    const view = this.mic;
    const key = JSON.stringify(view);
    if (key === this.micSent) return;
    this.micSent = key;
    for (const fn of [...this.micFns]) {
      try {
        fn(view);
      } catch (e) {
        console.error('[voice] mic listener failed', e);
      }
    }
  }

  private emitCaps(): void {
    const voice = this.opts.vad === true && (this.uplink !== null || this.vad !== null);
    this.emit({ type: 'caps', asr: this.asr !== null, vad: this.deps.uplink ? voice : this.vad !== null });
    this.sendCaps();
  }

  /** `caps.update` when the capabilities differ from what this connection last heard. */
  private sendCaps(): void {
    if (this.link.phase !== 'greeted' && this.link.phase !== 'ready') return;
    const caps = this.caps;
    const key = JSON.stringify(caps);
    if (key === this.sentCaps) return;
    if (this.sendIfOpen({ t: 'caps.update', caps })) this.sentCaps = key;
  }

  /**
   * Pick the recogniser: the server's when the session offers one (`ready.stt`), the page may
   * record (a microphone stream; v0.7 the uplink, else an AudioWorklet) and `?asr=web` is not set;
   * otherwise Web Speech; otherwise none (typing). Called when the microphone settles and on every
   * `ready`.
   */
  private selectAsr(announce = true): void {
    const before = this.asr;
    let next = this.webAsr;
    const mode = this.opts.asr ?? asrMode();
    if (this.serverStt && mode !== 'web' && !this.serverOff && this.stream && this.asrCb) {
      if (this.relay) next = this.relay;
      else if (!this.deps.uplink) {
        this.serverAsr ??= this.deps.capture(this.asrCb, this.stream, (wav, ms) => this.upload(wav, ms));
        if (this.serverAsr) next = this.serverAsr;
      }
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

  /** Feed the connection state machine and carry out its actions. */
  private linkEvent(e: LinkEvent): void {
    const { link, actions } = linkStep(this.link, e);
    this.link = link;
    for (const a of actions) {
      switch (a.do) {
        case 'dial':
          this.dial();
          break;
        case 'greet':
          this.sentCaps = JSON.stringify(this.caps);
          this.send({
            t: 'greet',
            lesson_id: this.lessonId,
            caps: this.caps,
            ...(this.opts.learner ? { learner: this.opts.learner } : {}),
            ...(this.opts.chat ? { chat: this.opts.chat } : {}),
          });
          break;
        case 'wait':
          if (this.retryTimer) clearTimeout(this.retryTimer);
          this.retryTimer = setTimeout(() => {
            this.retryTimer = null;
            if (!this.stopped) this.linkEvent({ type: 'due' });
          }, a.ms);
          break;
        case 'hangup': {
          if (this.retryTimer) clearTimeout(this.retryTimer);
          this.retryTimer = null;
          const ws = this.ws;
          this.ws = null;
          ws?.close();
          break;
        }
      }
    }
    this.syncUplink();
  }

  private settleFirst(): void {
    const f = this.firstTry;
    this.firstTry = null;
    f?.();
  }

  private dial(): void {
    let ws: SocketLike;
    try {
      ws = this.deps.socket(this.opts.url ?? defaultUrl());
    } catch (e) {
      this.emit({ type: 'error', code: 'socket_failed', message: String(e) });
      this.emit({ type: 'closed' });
      this.settleFirst();
      this.linkEvent({ type: 'close' });
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.linkEvent({ type: 'open' });
      this.settleFirst();
    };
    if (this.opts.stream) ws.binaryType = 'arraybuffer';
    ws.onmessage = (e) => {
      if (this.ws !== ws) return;
      if (e.data instanceof ArrayBuffer) {
        // v0.8: a frame of a streamed answer sentence (the player drops frames of streams it does not know)
        if (this.canStream) this.opts.stream?.feed(e.data);
        return;
      }
      if (typeof e.data !== 'string') return;
      let msg: DownMsg;
      try {
        msg = JSON.parse(e.data) as DownMsg;
      } catch {
        return;
      }
      this.receive(msg);
    };
    ws.onclose = () => {
      this.settleFirst();
      if (this.ws !== ws) return;
      this.ws = null;
      this.failUploads('closed');
      this.dispatch({ type: 'stop' });
      this.streamAsr = false;
      this.streamOff = false;
      this.emit({ type: 'closed' });
      this.linkEvent({ type: 'close' });
    };
  }

  private receive(msg: DownMsg): void {
    switch (msg.t) {
      case 'ready':
        this.serverStt = msg.stt ?? null;
        this.streamAsr = msg.stream?.asr === true;
        this.streamOff = false;
        this.linkEvent({ type: 'ready' });
        this.selectAsr();
        this.emit({ type: 'ready', session: msg.session, asr: msg.asr, tts: msg.tts, model: msg.model, ...(msg.stt ? { stt: msg.stt } : {}) });
        this.dispatch({ type: 'start' });
        this.sendPos(true);
        this.sendCaps();
        break;
      case 'ruling':
        this.dispatch({ type: 'ruling', verdict: msg.verdict, text: msg.text ?? null, reason: msg.reason ?? null, qa: msg.qa ?? null, ...turnOf(msg) });
        break;
      case 'live.utt':
        this.dispatch({ type: 'live', seq: msg.seq, utt: msg.utt, ...turnOf(msg), ...(msg.stream ? { stream: msg.stream } : {}) });
        break;
      // v0.8 (§5.7): streamed sentences; the player ignores sentences it does not have
      case 'live.times':
        this.emit({ type: 'live.times', utt: msg.utt, times: msg.times });
        break;
      case 'live.sealed':
        this.emit({ type: 'live.sealed', utt: msg.utt, dur: msg.dur });
        break;
      // v1.1 (docs/V11-ARCH.md §6.3): a figure the live answer draws, before the sentence that uses it; the player
      // drops one of an older turn or outside an answer. Only when greet claimed `caps.draw`
      case 'live.fig':
        if (this.opts.draw) this.emit({ type: 'live.fig', fig: msg });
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
      // v0.7
      case 'asr.partial':
        this.relay?.partial(msg.id, msg.text);
        break;
      case 'asr.final':
        if (!this.relay?.final(msg.id ?? null, msg.text)) this.settleUpload(msg.id ?? null, msg.text);
        break;
      case 'error': {
        const id = msg.id ?? null;
        // a stream the server cannot take: whole utterances for the rest of this connection
        if (id && msg.code === 'asr_unavailable' && this.relay?.current === id && this.streamAsr) {
          this.streamOff = true;
          this.relay.failed(id, 'stream_off');
        } else if (/^(asr_failed|asr_unavailable|audio_too_long|bad_message)$/.test(msg.code) && this.relay?.failed(id, msg.code)) {
          // handled by the relay
        } else if (/^(asr_failed|asr_unavailable|audio_too_long)$/.test(msg.code)) this.settleUpload(null, null, msg.code);
        this.emit({ type: 'error', code: msg.code, message: msg.message });
        break;
      }
    }
  }

  private send(msg: UpMsg): void {
    if (this.ws?.readyState === OPEN) this.ws.send(JSON.stringify(msg));
  }

  private sendIfOpen(msg: UpMsg): boolean {
    if (this.ws?.readyState !== OPEN) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  /** A binary frame (PCM16 view itself, never `view.buffer`: it may be a slice of a larger buffer). */
  private sendBinary(data: Int16Array | ArrayBuffer): boolean {
    const ws = this.ws;
    if (ws?.readyState !== OPEN) {
      this.digest.lostFrames++;
      return false;
    }
    ws.send(data);
    if (!this.bufferWarned && (ws.bufferedAmount ?? 0) > BUFFER_WARN) {
      this.bufferWarned = true;
      console.warn('[voice] socket send queue above 256 KB');
    }
    return true;
  }

  private sendPos(force: boolean): void {
    if (this.state.phase === 'off') return;
    const { stanza, utt, state } = this.pos;
    const r = this.opts.rate?.() ?? null;
    const rate = r !== null && r > 0 && r <= 4 ? r : null;
    const key = `${stanza}|${utt}|${state}|${rate}`;
    const now = Date.now();
    if (!force && key === this.sentPos && now - this.sentPosAt < 1000) return;
    this.sentPos = key;
    this.sentPosAt = now;
    this.send({ t: 'pos', stanza, utt, ms: Math.round(this.pos.ms), state, ...(rate !== null ? { rate } : {}) });
  }

  // ------------------------------------------------------------------ state machine

  private dispatch(input: Input): void {
    this.queue.push(input);
    if (this.running) return; // a listener called back into us: finish the current input first
    this.running = true;
    const before = this.state;
    try {
      for (let next = this.queue.shift(); next; next = this.queue.shift()) {
        const prev = this.state;
        const { state, effects } = step(this.state, next, this.tun);
        this.state = state;
        this.count(prev, state, next);
        for (const fx of effects) this.perform(fx);
        // halt before utter.open: what the gate holds goes up only once the machine listens
        if (this.state.phase === 'listening') this.relay?.release();
      }
    } finally {
      this.running = false;
    }
    if (this.state !== before) this.syncUplink();
  }

  /** audioDigest counters from the machine's transitions */
  private count(prev: State, next: State, input: Input): void {
    if (prev.phase !== 'dipped' && next.phase === 'dipped') this.digest.dips++;
    if (prev.phase === 'dipped' && (next.phase === 'idle' || next.phase === 'answering')) this.digest.falseDips++;
    if (input.type === 'vad.voiced' && next.phase === 'listening' && prev.phase !== 'listening') this.digest.barges++;
    if (input.type === 'button' && next.by === 'button' && prev.phase !== 'listening') this.digest.manual++;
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
      case 'force':
        this.syncUplink(); // the machine listens now: frames may go up before the gate is forced open
        this.uplink?.force();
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
    // "≥ 300 ms and the voice is still there": a blip that already stopped is a false trigger (v0.6 detector)
    if (name === 'confirm' && this.tun.confirmBy === 'timer' && this.vad && !this.vad.voiced()) this.dispatch({ type: 'vad.end' });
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

  /** a manual interrupt; false when debounced: within 300 ms of the last accepted one, from either
   *  source (a double click, a key bounce, or a click and Space together are one press, §6.5). */
  private cut(_source: 'button' | 'key'): boolean {
    const now = Date.now();
    if (now - this.lastCut < INTERRUPT_DEBOUNCE_MS) return false;
    this.lastCut = now;
    this.dispatch({ type: 'button' });
    return true;
  }

  private onKey = (ev: Event): void => {
    const e = ev as KeyboardEvent;
    if (!isInterruptKey(e)) return;
    if (this.state.phase === 'off') return;
    e.preventDefault(); // no page scroll, and no click on a focused button
    const el = e.target as Partial<HTMLElement> | null;
    if (el?.tagName === 'BUTTON' && typeof el.blur === 'function') el.blur();
    this.cut('key');
  };
}
