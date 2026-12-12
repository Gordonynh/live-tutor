// The dock's view model (v0.7, docs/V05-ARCH.md §8 "底部操作坞", WP7-E): one pure function that folds the
// lesson, the voice layer and the microphone into what the dock shows. Every branch lives here and is
// table-tested (dockModel.test.ts); Dock.tsx, MicCard.tsx and VoiceBars.tsx only draw what it says.
//
// It also holds the page's seam to the v0.7 voice layer (`DockVoice`): the microphone's state, the
// one `muted` switch, a retry, and the per-frame tap the voice bars are drawn from. WP7-D's VoiceClient
// is expected to implement it; until it does, `legacyMic` derives the same view from what the v0.6
// client already tells the page (`caps`, `error mic_unavailable`, the listening phase).
//
// Names (docs/GLOSSARY-V05.md §6, §7): `micState` off / starting / on / muted / denied, `micPermit`
// granted / denied / prompt / absent, `muted` (the only capture switch: granted = on), `uplink`
// (frames are going up right now), `levelMeter`, `voiceBars`, `micHint`, `Dock`, `dockModel`.
import type { VoicePhase } from '../voiceBridge';

export type MicState = 'off' | 'starting' | 'on' | 'muted' | 'denied';
export type MicPermit = 'granted' | 'denied' | 'prompt' | 'absent';

/** What the voice layer says about the microphone. */
export interface MicView {
  micState: MicState;
  micPermit: MicPermit;
  /** the student's one switch (M key, mic button); permission given = capture on unless muted */
  muted: boolean;
  /** frames are going up right now (micPolicy said so and the gate is open) */
  uplink: boolean;
  /** a hash or a short label of the input device, for the button's title; never stored */
  device?: string | null;
  /** counts the times a voice was held back by the echo gate and not confirmed (V05 §6.4 item 9);
   *  each increase shows 「没听清，按空格打断」 for UNHEARD_MS */
  unheard?: number;
}

/** One 32 ms frame for the level meter and the voice bars: 512 samples of 16 kHz PCM16, the level
 *  detector's noise floor (RMS, full scale 1), and whether the frame may be shown: false while the tutor
 *  plays and the echo gate has not confirmed the student (the bars stay flat on the tutor's own voice). */
export type MicFrame = (frame: Int16Array, floor: number, heard: boolean) => void;

/** What the dock needs from a v0.7 voice layer, on top of VoiceBridge. */
export interface DockVoice {
  readonly mic: MicView;
  setMuted(muted: boolean): void;
  /** open the microphone again (permission card, mic button while denied, permission turned granted) */
  reopenMic(): void;
  /** called with the new view whenever any field changes; returns the unsubscribe function */
  onMic(fn: (m: MicView) => void): () => void;
  /** every captured frame (in memory only, never kept); returns the unsubscribe function */
  onFrame(fn: MicFrame): () => void;
}

export function hasDockVoice(v: unknown): v is DockVoice {
  const o = v as Partial<DockVoice> | null;
  return (
    !!o &&
    typeof o === 'object' &&
    !!o.mic &&
    typeof o.setMuted === 'function' &&
    typeof o.reopenMic === 'function' &&
    typeof o.onMic === 'function' &&
    typeof o.onFrame === 'function'
  );
}

export const MIC_NONE: MicView = { micState: 'off', micPermit: 'prompt', muted: false, uplink: false };

/** How long the 「没听清，按空格打断」 line stays (V05 §6.4 item 9). */
export const UNHEARD_MS = 6000;
/** How long the first-time hint stays (V05 §8 `micHint`). */
export const MIC_HINT_MS = 8000;
/** Clicks on the interrupt button closer than this are one click (V05 §6.5). */
export const BUTTON_GAP_MS = 300;

// ---------------------------------------------------------------- the v0.6 client

/** What the page knows about the microphone from a voice layer that predates DockVoice. */
export interface LegacyMicInput {
  /** who answers: the session service, the lesson's own branches, or nobody yet */
  route: 'session' | 'local' | null;
  /** the page asked for a microphone (`?mic=0` asks for none) */
  wanted: boolean;
  /** the last `caps` event (null: not settled yet) */
  caps: { asr: boolean; vad: boolean } | null;
  /** the message of the last `error mic_unavailable` (null: none) */
  micError: string | null;
  /** the browser's permission state, when it could be read */
  permit: MicPermit | null;
  phase: VoicePhase;
}

/** getUserMedia rejections that mean "there is no microphone", not "the student said no". */
const NO_DEVICE = /NotFound|DevicesNotFound|NotReadable|OverconstrainedError|Requested device not found/i;

export function legacyMic(i: LegacyMicInput): MicView {
  const permit: MicPermit = i.permit ?? (i.micError ? (NO_DEVICE.test(i.micError) ? 'absent' : 'denied') : i.caps?.asr ? 'granted' : 'prompt');
  if (!i.wanted || i.route !== 'session') return { ...MIC_NONE, micPermit: permit };
  if (i.micError) return { micState: 'denied', micPermit: permit === 'granted' ? (NO_DEVICE.test(i.micError) ? 'absent' : 'denied') : permit, muted: false, uplink: false };
  if (!i.caps) return { micState: 'starting', micPermit: permit, muted: false, uplink: false };
  // the microphone is there but nothing can recognise speech: questions are typed, the mic has no part
  if (!i.caps.asr) return { ...MIC_NONE, micPermit: permit };
  return { micState: 'on', micPermit: 'granted', muted: false, uplink: i.phase === 'listening' };
}

// ---------------------------------------------------------------- the view model

export interface DockInput {
  /** the lesson is loaded and the page usable */
  ready: boolean;
  /** who answers (FailoverVoice.route, or the kind of the last `ready`) */
  route: 'session' | 'local' | null;
  phase: VoicePhase;
  mic: MicView;
  /** the tutor's voice is playing (player state playing / answering) */
  playing: boolean;
  /** the tutor waits for a poll answer */
  polling: boolean;
  /** questions can be spoken in this session (a recogniser is there) */
  spoken: boolean;
  /** the answer / question box is not empty */
  hasText: boolean;
  /** the first-time hint is due (once per lesson, V05 §8 `micHint`; the page times its 8 s) */
  hintDue: boolean;
  /** within UNHEARD_MS of the echo gate holding a voice back */
  unheard: boolean;
  /** the student closed the permission card for this lesson */
  cardClosed: boolean;
}

export type MicLook = 'hidden' | 'starting' | 'on' | 'muted' | 'denied';

export interface DockView {
  /** what the mic button shows; hidden = no button at all (no session, `?mic=0`, nothing to recognise with) */
  mic: MicLook;
  /** the mic button does something when clicked (mute / unmute / retry) */
  micEnabled: boolean;
  /** mic button aria-label and title */
  micLabel: string;
  /** the red recording dot: frames are going up */
  recording: boolean;
  /** the static ring 「该你说了」: polling and the microphone is not taking the answer */
  yourTurn: boolean;
  /** the small status line under the mic button (role=status); '' = none */
  micText: string;
  /** the voice bars pill next to the mic button */
  bars: boolean;
  /** the bars move (capture on and not muted); otherwise a faint flat line */
  barsLive: boolean;
  /** the interrupt button (testid `interrupt`, v0.6 texts kept) */
  interruptEnabled: boolean;
  interruptText: string;
  /** the floating line above the dock: the first-time hint, or 「没听清，按空格打断」; null = none */
  hint: { kind: 'first' | 'unheard'; text: string } | null;
  /** the pulse ring on the mic button (the first-time hint is up) */
  pulse: boolean;
  /** the permission card in the left column */
  card: 'none' | 'denied' | 'absent';
  /** the M key does something */
  muteKey: boolean;
}

export const UNHEARD_TEXT = '没听清，按空格打断';

/** The dock for one moment of the lesson. Priority: no session / not ready → denied → starting → on / muted. */
export function dockModel(i: DockInput): DockView {
  const listening = i.phase === 'listening';
  const interruptText = listening ? (i.polling ? '说完了' : '继续讲') : i.polling ? '说答案' : '打断提问';
  const interruptEnabled = i.ready && i.phase !== 'off';
  const base: DockView = {
    mic: 'hidden',
    micEnabled: false,
    micLabel: '',
    recording: false,
    yourTurn: false,
    micText: '',
    bars: false,
    barsLive: false,
    interruptEnabled,
    interruptText,
    hint: null,
    pulse: false,
    card: 'none',
    muteKey: false,
  };
  const m = i.mic;
  // no session (the lesson's own branches, or not connected yet) or no microphone wanted: the v0.6 dock
  if (!i.ready || i.route !== 'session' || m.micState === 'off') return base;

  if (m.micState === 'denied') {
    const absent = m.micPermit === 'absent';
    return {
      ...base,
      mic: 'denied',
      micEnabled: true,
      micLabel: '重试麦克风',
      micText: '麦克风不可用',
      yourTurn: false,
      card: i.cardClosed ? 'none' : absent ? 'absent' : 'denied',
    };
  }
  if (m.micState === 'starting') {
    return { ...base, mic: 'starting', micLabel: '麦克风启动中', micText: '麦克风启动中', bars: true };
  }

  const muted = m.micState === 'muted' || m.muted;
  const recording = !muted && m.uplink;
  const yourTurn = i.polling && !recording && !listening;
  let micText: string;
  if (muted) micText = i.polling ? '轮到你了，按 M 打开麦克风' : '麦克风已关';
  else if (recording) micText = '在听';
  else if (i.polling) micText = '轮到你了，直接说';
  else if (!i.spoken) micText = '只能打字提问';
  else micText = i.playing ? '按空格打断' : '有问题直接说';

  let hint: DockView['hint'] = null;
  if (i.unheard && i.playing && !muted && interruptEnabled) hint = { kind: 'unheard', text: UNHEARD_TEXT };
  else if (i.hintDue && !recording && !i.hasText) hint = { kind: 'first', text: muted ? '点这里打开麦克风' : '有问题直接说，或按空格打断' };

  return {
    ...base,
    mic: muted ? 'muted' : 'on',
    micEnabled: i.phase !== 'off',
    micLabel: muted ? '取消静音（M）' : '静音（M）',
    recording,
    yourTurn,
    micText,
    bars: true,
    barsLive: !muted,
    hint,
    pulse: hint?.kind === 'first',
    muteKey: i.phase !== 'off',
  };
}

/** What a click on the mic button asks for. */
export function micClick(v: DockView, m: MicView): 'retry' | 'mute' | 'unmute' | null {
  if (!v.micEnabled) return null;
  if (v.mic === 'denied') return 'retry';
  if (v.mic === 'muted') return 'unmute';
  if (v.mic === 'on') return m.muted ? 'unmute' : 'mute';
  return null;
}

/** The interrupt button's 300 ms debounce (V05 §6.5): true = act on this click. */
export function buttonGate(last: number | null, now: number, gap = BUTTON_GAP_MS): boolean {
  return last === null || now - last >= gap;
}

/** The title of the mic button, with the device when known. */
export function micTitle(v: DockView, m: MicView): string {
  return m.device && v.mic !== 'denied' ? `${v.micLabel} · ${m.device}` : v.micLabel;
}
