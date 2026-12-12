// uplink (docs/V05-ARCH.md §6.1–§6.5): the always-on pipeline that VoiceClient drives through
// `VoiceDeps.uplink`. It joins the pieces of WP7-A/B/C:
//
//   microphone → tap.worklet.ts (16 kHz, 512 samples) → per frame:
//     echoGate.recheck (after a barge-in) → echoGate.observe (playback reference: AudioEngine.level)
//     → AudioEngine.dip / undip as the echo gate asks (speakers only, voice interruption allowed)
//     → frames.ts step() → actions to VoiceClient (`UplinkAct`), `vad` frames to sileroWorker,
//       `{k:'frame'}` for levelMeter / voiceBars
//
// `Uplink` is the frame logic without audio objects (tested in Node with scripted frames); `startUplink`
// is the browser glue (AudioContext, worklet, sileroWorker loading). Audio lives only in the frames
// passing through and in the gate's pre-roll (27 frames, ≈ 864 ms): nothing is stored or logged.
//
// micPolicy says whether frames may go up (`UplinkCtx.uplink`). When it says no because the student
// muted the microphone, the frames are dropped (`muted`: pre-roll and detectors cleared). For every
// other "no" (voice interruption off, paused, link down) the detectors keep running and the pre-roll
// keeps filling, and the gate is only held (`reject`): a manual interrupt then opens on warm detectors,
// and a poll that starts while the student is already talking still gets the first syllable.
//
// On speakers (verdict `echo`) a detector `onset` reaches VoiceClient only once the echo gate itself
// suspects a voice (`dipOk`): Silero fires on the tutor's own residual echo too (it is speech), and an
// onset makes the machine dip the tutor, send `barge.onset` and start a confirm timer.
//
// Frame times come from the worklet's own clock (`FrameClock`): the context time of each frame's middle,
// mapped onto performance.now() by the smallest recent arrival lag. Main-thread arrival times jitter by
// the length of any long task (100–250 ms), which would shift the echo gate's reference by as much.
import type { OutputInfo } from '../capture';
import { EchoGate, localEchoStore, type EchoVerdict, type PlaybackRef } from '../echoGate';
import type { FrameVad } from '../vad';
import type { UplinkAct, UplinkCtx, UplinkHandle } from '../VoiceClient';
import { createUplink, dropUtterance, fallback, forceOpen, step, upgrade, type Action, type NeuralEdge, type UplinkCtx as FrameCtx, type UplinkEnv } from './frames';
import { FrameClock } from './clock';
import { frameRms } from './levelVad';
import { FRAME_SAMPLES, TAP_NAME, TAP_NODE_OPTIONS, TAP_RATE } from './tap.worklet';

/** What the uplink needs from the lesson's player (AudioEngine has all three). */
export interface UplinkPlayback extends PlaybackRef {
  dip(level?: number): void;
  undip(): void;
}

export interface UplinkOptions {
  act: (a: UplinkAct) => void;
  /** the lesson player's audio engine (exact echo reference, two-stage gain); null: no reference */
  playback?: () => UplinkPlayback | null;
  /** default: a gate with the per-device store in localStorage */
  echo?: EchoGate;
  /** browser AEC is on for the capture track */
  aec?: boolean;
}

const NO_REF: PlaybackRef = { level: () => null };
const IDLE: UplinkCtx = { uplink: false, playing: false, verdict: () => 'allow' };

/** The uplink's frame logic: one call per 512-sample frame, actions out through `act`. */
export class Uplink {
  readonly frames: FrameCtx = createUplink();
  readonly echo: EchoGate;
  private c: UplinkCtx = IDLE;
  private edges: NeuralEdge[] = [];
  private detector: FrameVad | null = null;
  private echoPlaying = false;
  private dipOn = false;
  private stopped = false;
  /** an `onset` went out to VoiceClient and has not been followed by `open` / `drop` yet */
  private candidate = false;
  /** an `onset` held back on speakers until the echo gate suspects a voice too */
  private heldOnset = false;
  /** the verdict of the frame being processed */
  private verdictNow: 'allow' | 'echo' | 'reject' = 'allow';
  /** last echo verdict (diagnostics, AEC test page) */
  last: EchoVerdict | null = null;

  constructor(private readonly opts: UplinkOptions) {
    this.echo = opts.echo ?? new EchoGate({ store: localEchoStore() });
  }

  get kind(): 'silero' | 'rms' {
    return this.frames.kind;
  }

  set(c: UplinkCtx): void {
    this.c = c;
    this.detector?.setPlaying(c.playing);
  }

  force(): void {
    forceOpen(this.frames);
  }

  /** the page reached the 20 s cap first: close now, without a `close` action */
  shut(): void {
    dropUtterance(this.frames);
  }

  /** a new input device: the pre-roll and the detectors start afresh (§6.2 revision 14) */
  swapped(): void {
    this.emit(dropUtterance(this.frames));
    this.frames.level.reset(false);
    this.frames.gen++;
    this.frames.talking = false;
    this.detector?.reset();
  }

  output(info: OutputInfo): void {
    this.echo.setDevice(info.key ?? 'default');
  }

  /** sileroWorker is loaded: it takes over at the next quiet moment (frames.ts `upgrade`). */
  attach(det: FrameVad): void {
    if (this.stopped) return det.dispose();
    this.detector?.dispose();
    this.detector = det;
    det.onEdge = (edge, gen) => this.edges.push({ edge, gen });
    det.onFail = () => {
      if (this.detector !== det) return;
      this.detector = null;
      this.edges = [];
      this.emit(fallback(this.frames));
    };
    det.setPlaying(this.c.playing);
    upgrade(this.frames);
  }

  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    this.detector?.dispose();
    this.detector = null;
    if (this.dipOn) this.opts.playback?.()?.undip();
    this.echo.end();
  }

  /** One capture frame; `at` = capture time of its middle on the performance.now() base. */
  frame(pcm: Int16Array, at: number): void {
    if (this.stopped || pcm.length !== FRAME_SAMPLES) return;
    const c = this.c;
    const rms = frameRms(pcm);
    const muted = c.muted === true;
    const hold = !c.uplink && !muted;
    const playback = this.opts.playback?.() ?? null;

    // the echo gate follows the playback; after a barge-in it checks whether that was the tutor's echo
    if (c.playing !== this.echoPlaying) {
      this.echoPlaying = c.playing;
      if (c.playing) this.echo.begin(at);
      else this.echo.end(at);
    }
    // the recheck may only drop the utterance while sileroWorker hears no voice (levelVad's hang-over
    // would hold over the echo itself, so it is not asked)
    const neuralVoice = this.frames.kind === 'silero' && this.frames.talking;
    if (this.echo.rechecking && this.echo.recheck(rms, neuralVoice) === 'echo') {
      this.opts.act({ k: 'echo' });
      this.emit(dropUtterance(this.frames));
    }
    const v = this.echo.observe({ mic: muted ? 0 : rms, at, voiced: this.frames.talking }, playback ?? NO_REF);
    this.last = v;
    const verdict = hold ? 'reject' : c.verdict();
    this.verdictNow = verdict;
    // the onset is no longer held for the echo gate: on speakers it now suspects a voice; off speakers
    // the gate's own `voiced` / `open` path takes over (an onset there only dips a tutor who is not playing)
    if (this.heldOnset && (verdict !== 'echo' || !v.playing)) this.heldOnset = false;

    // §6.4 item 6: dip as soon as the gate suspects a voice (speakers, voice interruption on)
    const wantDip = !muted && !hold && verdict === 'echo' && v.playing && v.dip;
    if (wantDip) playback?.dip(v.dipLevel);
    else if (this.dipOn) playback?.undip();
    this.dipOn = wantDip;

    const env: UplinkEnv = {
      playing: c.playing,
      muted,
      aec: this.opts.aec,
      verdict,
      echo: v.playing ? { verified: v.verified, dipOk: v.dipOk, thr: v.threshold } : null,
      neural: this.edges.length ? this.edges.splice(0) : undefined,
      rms,
    };
    const acts = step(pcm, this.frames, env);
    if (this.heldOnset && v.dipOk && !hold && !this.candidate) {
      this.heldOnset = false;
      this.candidate = true;
      this.opts.act({ k: 'onset' });
    }
    let confirmed = false;
    for (const a of acts) {
      if (a.k === 'open' && a.why === 'voice' && verdict === 'echo' && v.verified) confirmed = true;
    }
    this.emit(acts, hold, pcm);
    // the echo gate confirmed this barge-in and VoiceClient has halted the tutor: arm the recheck (§6.4 item 5)
    if (confirmed) this.echo.halted(at);
  }

  private emit(acts: Action[], hold = false, pcm?: Int16Array): void {
    const act = this.opts.act;
    for (const a of acts) {
      switch (a.k) {
        case 'vad':
          this.detector?.push(a.pcm, a.gen);
          break;
        case 'reset':
          this.detector?.reset();
          break;
        case 'meter':
          if (pcm) act({ k: 'frame', pcm, floor: this.frames.level.floor, heard: a.show });
          break;
        case 'onset':
          // held (voice interruption off, paused): nobody acts on a candidate
          if (!hold && !this.candidate) {
            // speakers: only when the echo gate suspects a voice too (else the tutor's own echo would dip it)
            const last = this.last;
            if (this.verdictNow === 'echo' && last?.playing && !last.dipOk) this.heldOnset = true;
            else {
              this.candidate = true;
              act(a);
            }
          }
          break;
        case 'drop':
          this.heldOnset = false;
          // only the end of a candidate VoiceClient heard about (a held one may end after the hold)
          if (this.candidate) {
            this.candidate = false;
            act(a);
          }
          break;
        case 'blocked':
          if (!hold) act(a); // the hint would nag while voice interruption is off
          break;
        case 'open':
          this.candidate = false;
          this.heldOnset = false;
          act(a);
          break;
        default:
          act(a);
      }
    }
  }
}

/** A worklet message: one frame's samples and its context time (or a bare ArrayBuffer, older worklet). */
type TapMessage = ArrayBuffer | { b: ArrayBuffer; t: number };

export { FrameClock };

/** The browser can run the uplink (AudioWorklet). */
export function uplinkSupported(): boolean {
  return typeof AudioContext !== 'undefined' && typeof AudioWorkletNode !== 'undefined';
}

export interface StartOptions {
  playback?: () => UplinkPlayback | null;
  /** false: levelVad only (no sileroWorker) */
  neural?: boolean;
}

/**
 * `VoiceDeps.uplink`: the uplink on a microphone stream. One AudioContext for the whole lesson; a 16 kHz
 * context is tried first (the browser resamples), else the device rate (the worklet decimates).
 */
export async function startUplink(stream: MediaStream, act: (a: UplinkAct) => void, opts: StartOptions = {}): Promise<UplinkHandle> {
  let ctx: AudioContext;
  let src: MediaStreamAudioSourceNode;
  try {
    ctx = new AudioContext({ sampleRate: TAP_RATE });
    src = ctx.createMediaStreamSource(stream);
  } catch {
    ctx = new AudioContext(); // Firefox will not connect a stream to a context of another rate
    src = ctx.createMediaStreamSource(stream);
  }
  try {
    const { default: tapUrl } = await import('./tap.worklet.ts?worker&url');
    await ctx.audioWorklet.addModule(tapUrl);
  } catch (e) {
    void ctx.close();
    throw e;
  }
  const node = new AudioWorkletNode(ctx, TAP_NAME, TAP_NODE_OPTIONS);
  const sink = ctx.createGain();
  sink.gain.value = 0;
  src.connect(node).connect(sink).connect(ctx.destination);

  const track = stream.getAudioTracks()[0];
  const up = new Uplink({ act, playback: opts.playback, aec: track?.getSettings?.().echoCancellation === true });
  const clock = new FrameClock();
  node.port.onmessage = (e: MessageEvent<TapMessage>) => {
    const d = e.data;
    const now = performance.now();
    if (d instanceof ArrayBuffer) up.frame(new Int16Array(d), now - 16);
    else if (d && d.b instanceof ArrayBuffer && Number.isFinite(d.t)) up.frame(new Int16Array(d.b), clock.at(d.t, now));
  };

  // a context made before any click may start suspended (autoplay policy): resume at the first gesture
  const wake = (): void => {
    if (ctx.state === 'suspended') void ctx.resume().catch(() => {});
  };
  const gestures = ['pointerdown', 'keydown'] as const;
  for (const g of gestures) window.addEventListener(g, wake, { capture: true });
  wake();

  if (opts.neural !== false) {
    void import('./silero')
      .then(async (m) => {
        if (!m.simdSupported()) return; // levelVad stays in charge
        const engine = await m.loadSilero();
        up.attach(engine.detector());
      })
      .catch((e) => console.info('[voice] sileroWorker unavailable, levelVad stays:', String(e)));
  }

  return {
    get kind() {
      return up.kind;
    },
    set: (c) => up.set(c),
    force: () => up.force(),
    shut: () => up.shut(),
    swap: (s) => {
      src.disconnect();
      src = ctx.createMediaStreamSource(s);
      src.connect(node);
      node.port.postMessage({ t: 'reset' });
      clock.reset();
      up.swapped();
    },
    output: (info) => up.output(info),
    stop: () => {
      up.stop();
      for (const g of gestures) window.removeEventListener(g, wake, { capture: true });
      node.port.onmessage = null;
      src.disconnect();
      node.disconnect();
      void ctx.close().catch(() => {});
    },
  };
}
