// gate (docs/V05-ARCH.md §6.3; AUDIO §14.4–§14.6): the speech gate of the uplink.
//
//   closed ──voiced (verdict allows)──► open ──quiet──► tail ──n frames──► closed   (close: end)
//     │  ▲                               │ ▲              │
//     │  └──quiet (candidate dropped)    │ └───voiced─────┘
//     └──voiced, held by the echo gate → pending (re-checked every frame; 19 frames → `blocked`)
//   open/tail ──625 frames incl. pre-roll (20 s)──► closed  (close: max)
//   forceOpen (manual interrupt) → open for at least 94 frames; no voice by then → closed (close: abort)
//
// Opening sends the preRoll first (oldest first), then the live frames. The tail keeps sending after
// the voice ends: 7 frames with sileroWorker, 1 with levelVad (its own 13-frame hang-over is enough).
// While the gate is closed every frame goes into the preRoll, flagged voice-like or not: during
// playback in echo-gate mode, a frame the echo gate does not take for a voice (below its threshold and
// not loud enough to dip) is flagged not voice-like. Opening in echo-gate mode sends the newest run of
// voice-like frames with a few frames of lead-in, as one contiguous stretch (preRoll.ts `drain('voice')`),
// so the pre-roll is the student and not the tutor's echo, and never older audio spliced in front.
//
// The class only mutates itself and returns actions (`GateAct[]`); sending, halting, dipping and
// logging happen outside (frames.ts → the caller). No timers: everything counts 32 ms frames.
import { PreRoll, type DrainMode } from './preRoll';
import type { VadEdge } from './levelVad';

export type GateState = 'closed' | 'open' | 'tail';

/**
 * What the barge-in rule (bargeVerdict, WP7-D) says about opening right now:
 *   allow  open on confirmed voice (not playing, headphones, polling)
 *   echo   open only once the echo gate confirms the voice (playing on speakers)
 *   reject hold any opening (AEC still converging at the start of a sentence)
 */
export type Verdict = 'allow' | 'echo' | 'reject';

export type CloseReason = 'end' | 'max' | 'abort';

/** The echo gate's view of the current frame (WP7-C echoGate fills it; null fields = no playback). */
export interface EchoView {
  /** enough loud frames in the window: a real voice over the playback */
  verified: boolean;
  /** some loud frames: the player may dip */
  dipOk: boolean;
  /** microphone level the playback alone is expected to produce (full scale 1) */
  thr: number;
}

export const NO_ECHO: EchoView = { verified: false, dipOk: false, thr: 0 };

export interface GateEnv {
  verdict: Verdict;
  echo: EchoView;
  /** detector in charge is sileroWorker (tail 7 frames) rather than levelVad (tail 1 frame) */
  neural: boolean;
}

export type GateAct =
  /** suspected voice while closed (sileroWorker onset, or voice held back by the echo gate): dip candidate */
  | { k: 'onset' }
  /** the candidate ended without the gate opening: restore the volume */
  | { k: 'drop' }
  /** voice held back by the echo gate for BLOCKED_FRAMES: show 「没听清，按空格打断」 */
  | { k: 'blocked' }
  /** the gate opened: `utter.open{pre_ms: preMs}` (voice: confirmed; force: manual interrupt) */
  | { k: 'open'; why: 'voice' | 'force'; preMs: number }
  /** one 512-sample frame of the open utterance (`pre`: from the pre-roll) */
  | { k: 'send'; pcm: Int16Array; pre: boolean }
  /** the gate closed: `utter.close{reason}` */
  | { k: 'close'; reason: CloseReason };

/** tail after the voice ends: ceil(200 / 32) with sileroWorker, 1 with levelVad */
export const TAIL_NEURAL = 7;
export const TAIL_LEVEL = 1;
/** forceOpen hold: ceil(3000 / 32) = 94 frames ≈ 3 s */
export const FORCE_FRAMES = 94;
/** held back this long → `blocked`: ceil(600 / 32) = 19 frames ≈ 608 ms */
export const BLOCKED_FRAMES = 19;
/** longest utterance, pre-roll included: 20 s = 625 frames = 640 000 bytes (V07-contracts §2) */
export const MAX_FRAMES = 625;

const allows = (env: GateEnv): boolean =>
  env.verdict === 'allow' || (env.verdict === 'echo' && env.echo.verified);
/** which pre-roll an opening sends: on speakers only the student's voice-like run */
const mode = (env: GateEnv): DrainMode => (env.verdict === 'echo' ? 'voice' : 'all');

export class Gate {
  state: GateState = 'closed';
  readonly pre: PreRoll;
  private tailLeft = 0;
  private forceLeft = 0;
  private heard = false;
  private pending = false;
  private pendingFrames = 0;
  private candidate = false;
  private sent = 0;

  constructor(pre = new PreRoll()) {
    this.pre = pre;
  }

  /** voice confirmed but held back (echo gate / AEC convergence) */
  get held(): boolean {
    return this.pending;
  }

  /** frames sent in the open utterance, pre-roll included */
  get frames(): number {
    return this.sent;
  }

  /** forceOpen frames left */
  get forced(): number {
    return this.forceLeft;
  }

  /** A detector edge (from the detector in charge). */
  edge(e: VadEdge, env: GateEnv): GateAct[] {
    const acts: GateAct[] = [];
    if (e === 'onset') {
      if (this.state === 'closed' && !this.candidate) {
        this.candidate = true;
        acts.push({ k: 'onset' });
      }
    } else if (e === 'voiced') {
      if (this.forceLeft > 0) this.heard = true;
      if (this.state === 'tail') this.state = 'open'; // the voice came back: carry on, same utterance
      else if (this.state === 'closed') {
        if (allows(env)) this.open('voice', acts, mode(env));
        else {
          this.pending = true;
          this.pendingFrames = -1; // the frame it was confirmed on does not count: blocked 608 ms later
          if (!this.candidate) {
            this.candidate = true;
            acts.push({ k: 'onset' });
          }
        }
      }
    } else {
      this.pending = false;
      if (this.forceLeft > 0 && !this.heard) return acts; // forced open: wait for the 3 s to run out
      if (this.state === 'open') {
        this.state = 'tail';
        this.tailLeft = env.neural ? TAIL_NEURAL : TAIL_LEVEL;
      } else if (this.state === 'closed' && this.candidate) {
        this.candidate = false;
        acts.push({ k: 'drop' });
      }
    }
    return acts;
  }

  /**
   * One frame after this frame's edges. `mute` = the frame is inside the playback echo tail: it is
   * neither kept nor (while closed) looked at; an open gate still sends it.
   */
  frame(pcm: Int16Array, rms: number, env: GateEnv, mute = false): GateAct[] {
    const acts: GateAct[] = [];
    if (this.pending && this.state === 'closed') {
      if (allows(env)) this.open('voice', acts, mode(env));
      else if (++this.pendingFrames === BLOCKED_FRAMES) acts.push({ k: 'blocked' });
    }
    if (this.state === 'closed') {
      if (mute) {
        this.pre.gap(); // skipped frames: what is held would not run on into the next one
        return acts;
      }
      const echoOnly = env.verdict === 'echo' && !env.echo.dipOk && rms < env.echo.thr;
      this.pre.push(pcm, !echoOnly, env.verdict === 'echo');
      return acts;
    }
    if (this.send(pcm, false, acts)) return acts; // hit the 20 s cap
    if (this.state === 'open' && this.forceLeft > 0 && --this.forceLeft === 0 && !this.heard) {
      this.close('abort', acts);
    } else if (this.state === 'tail' && --this.tailLeft <= 0) {
      this.close('end', acts);
    }
    return acts;
  }

  /**
   * Manual interrupt: open now and stay open for at least FORCE_FRAMES. `talking` = the detector is
   * already inside a voice (no new `voiced` edge will come). `keepPre` = send the usual pre-roll (false
   * in echo-gate mode, where it may still hold the tutor's echo: only a recent voice-like run is sent).
   */
  force(talking: boolean, keepPre: boolean): GateAct[] {
    const acts: GateAct[] = [];
    this.forceLeft = FORCE_FRAMES;
    this.heard = talking;
    if (this.state === 'open') return acts;
    if (this.state === 'tail') {
      this.state = 'open';
      return acts;
    }
    this.open('force', acts, keepPre ? 'all' : 'voice');
    return acts;
  }

  /** Drop the current utterance (muted, echo recheck, typed instead): close with `abort`, forget the pre-roll and any candidate. */
  abort(): GateAct[] {
    const acts: GateAct[] = [];
    if (this.state !== 'closed') this.close('abort', acts);
    else if (this.candidate) acts.push({ k: 'drop' });
    this.candidate = false;
    this.pending = false;
    this.pre.clear();
    return acts;
  }

  private open(why: 'voice' | 'force', acts: GateAct[], from: DrainMode): void {
    const pre = this.pre.drain(from);
    this.state = 'open';
    this.candidate = false;
    this.pending = false;
    this.pendingFrames = 0;
    this.sent = 0;
    acts.push({ k: 'open', why, preMs: pre.length * 32 });
    for (const f of pre) {
      if (this.send(f, true, acts)) return; // cap reached inside the pre-roll (only with a huge custom pre-roll)
    }
  }

  /** Sends one frame; true when that frame reached the 20 s cap and closed the gate. */
  private send(pcm: Int16Array, pre: boolean, acts: GateAct[]): boolean {
    acts.push({ k: 'send', pcm, pre });
    if (++this.sent < MAX_FRAMES) return false;
    this.close('max', acts);
    return true;
  }

  private close(reason: CloseReason, acts: GateAct[]): void {
    this.state = 'closed';
    this.tailLeft = 0;
    this.forceLeft = 0;
    this.heard = false;
    this.pending = false;
    this.candidate = false;
    this.sent = 0;
    acts.push({ k: 'close', reason });
  }
}
