// frames.ts: the uplink's per-frame pipeline as one pure step (docs/V05-ARCH.md §6.1–§6.3; AUDIO §14.3,
// §14.7, §14.8, §14.14):
//
//   step(frame, ctx, env) → Action[]
//
// `ctx` (createUplink) holds every bit of state: levelVad, the gate with its preRoll, the playback echo
// tail, the detector in charge, the forceOpen request. `env` is what the rest of the page knows about
// this frame: playing, muted, AEC, the bargeVerdict, the echoGate's view, the sileroWorker edges that
// arrived since the last frame. step() mutates ctx only and returns actions; it never sends, logs,
// times or touches the DOM. The caller (VoiceClient, WP7-D) carries the actions out in order. Re-entry
// cannot happen (the spec's "callback changed the gate while we were opening it" case is gone), and a
// recording replays offline frame by frame (apps/web/src/voice/tools/replay.ts).
//
// Order inside one step:
//   1. muted → drop the frame (on the transition: abort the utterance, clear the pre-roll, reset
//      both detectors, bump `gen`)
//   2. playback edge → levelVad threshold (3.5 / 3.8); playback stopped with the gate closed and not
//      (AEC + sileroWorker) → ignore 13 frames (416 ms of speaker echo tail), clear the candidate and
//      the pre-roll, reset the detectors, bump `gen`
//   3. hot upgrade levelVad → sileroWorker, only while the gate is closed and nobody is talking
//   4. forceOpen request (manual interrupt) → gate.force
//   5. level (RMS) → levelVad (outside the echo tail); its edges count while it is in charge
//   6. sileroWorker edges from env (current `gen` only) count while it is in charge; the frame goes out
//      to sileroWorker (`vad` action, outside the echo tail)
//   7. gate.frame: pending voice re-checked, pre-roll / send / tail / 20 s cap / forceOpen expiry
//   8. meter: level for levelMeter / voiceBars, 0 unless allowed (echo tail, unconfirmed echo)
//
// What the actions mean for the wire (docs/handoff/V07-contracts.md §2, §4): `open` → `utter.open{id,
// rate: 16000, pre_ms}`, each `send` → one 1024-byte binary frame (ws.send(pcm), the view, not
// pcm.buffer), `close` → `utter.close{id, reason}`. Whether they reach the socket at all is micPolicy's
// call (WP7-D). `pcm` of a live frame is the caller's own input array and pre-roll frames are copies:
// do not transfer either (copy before posting to sileroWorker).
import { FRAME_SAMPLES } from './tap.worklet';
import { Gate, NO_ECHO, type EchoView, type GateAct, type GateEnv, type Verdict } from './gate';
import { LevelVad, frameRms, type LevelVadOptions, type VadEdge } from './levelVad';
import { PreRoll } from './preRoll';

export type { CloseReason, EchoView, GateAct, GateState, Verdict } from './gate';
export type { VadEdge } from './levelVad';

/** detector in charge, named as in ClientCaps.vad */
export type DetectorKind = 'rms' | 'silero';

/** speaker echo tail after playback stops: ceil(400 / 32) = 13 frames */
export const ECHO_TAIL_FRAMES = 13;
/** a forceOpen requested while muted still runs on the next frame if it comes within 5 s */
export const FORCE_VALID_FRAMES = Math.ceil(5000 / 32);

/** A sileroWorker edge, tagged with the ctx.gen current when its frame was submitted. */
export interface NeuralEdge {
  edge: VadEdge;
  gen: number;
}

export interface UplinkEnv {
  /** the tutor's audio is audible (main track or answer track) */
  playing: boolean;
  muted?: boolean;
  /** browser AEC is on (track.getSettings().echoCancellation === true) */
  aec?: boolean;
  /** bargeVerdict for this frame; default: playing → 'echo', else 'allow' */
  verdict?: Verdict;
  /** echoGate's view for this frame (after it observed this frame's level); default: nothing confirmed */
  echo?: EchoView | null;
  /** sileroWorker edges that arrived since the previous frame */
  neural?: readonly NeuralEdge[];
  /** this frame's level if the caller already measured it (echoGate needs it first) */
  rms?: number;
}

export type Action =
  | GateAct
  /** every frame: level for levelMeter; `show` false = keep levelMeter / voiceBars at zero */
  | { k: 'meter'; level: number; show: boolean }
  /** give this frame to sileroWorker, tagged with `gen` (copy it first if you transfer) */
  | { k: 'vad'; pcm: Int16Array; gen: number }
  /** the detector in charge changed: send `caps.update` with ClientCaps.vad = kind */
  | { k: 'detector'; kind: DetectorKind }
  /** reset sileroWorker's RNN state (playback boundary, mute) */
  | { k: 'reset' };

export interface UplinkCtx {
  /** frames seen (muted ones included) */
  n: number;
  kind: DetectorKind;
  /** sileroWorker is ready: switch at the next quiet moment */
  upgrade: boolean;
  /** bumps on every clean-up; sileroWorker edges of an older gen are stale */
  gen: number;
  /** frames of speaker echo tail left */
  echoTail: number;
  playing: boolean;
  muted: boolean;
  /** frame number of a pending forceOpen request */
  forceAt: number | null;
  /** the detector in charge is inside a voice */
  talking: boolean;
  readonly level: LevelVad;
  readonly gate: Gate;
}

export interface UplinkOptions {
  level?: Partial<LevelVadOptions>;
  /** pre-roll frames (default 27) */
  preFrames?: number;
}

export function createUplink(opts: UplinkOptions = {}): UplinkCtx {
  return {
    n: 0, kind: 'rms', upgrade: false, gen: 0, echoTail: 0, playing: false, muted: false, forceAt: null,
    talking: false, level: new LevelVad(opts.level), gate: new Gate(new PreRoll(opts.preFrames)),
  };
}

/** sileroWorker finished loading: it takes over at the next frame where the gate is closed and nobody talks. */
export function upgrade(ctx: UplinkCtx): void {
  if (ctx.kind !== 'silero') ctx.upgrade = true;
}

/** sileroWorker failed: levelVad (warm, it ran all along) takes over at once. */
export function fallback(ctx: UplinkCtx): Action[] {
  ctx.upgrade = false;
  if (ctx.kind === 'rms') return [];
  ctx.kind = 'rms';
  ctx.gen++;
  ctx.talking = ctx.level.talking;
  const acts: Action[] = [{ k: 'detector', kind: 'rms' }];
  // an utterance opened on sileroWorker's word: let levelVad's state decide how it ends
  if (ctx.gate.state === 'open' && !ctx.level.talking) acts.push(...ctx.gate.edge('quiet', gateEnv(ctx, { playing: ctx.playing })));
  return acts;
}

/** Manual interrupt (space / button, already debounced by the caller): the next frame opens the gate for ≥ 3 s. */
export function forceOpen(ctx: UplinkCtx): void {
  ctx.forceAt = ctx.n;
}

/** Drop the current utterance (echo recheck said echo, the student typed instead, leaving the page). */
export function dropUtterance(ctx: UplinkCtx): Action[] {
  ctx.forceAt = null;
  return ctx.gate.abort();
}

function gateEnv(ctx: UplinkCtx, env: UplinkEnv): GateEnv {
  return {
    verdict: env.verdict ?? (env.playing ? 'echo' : 'allow'),
    echo: env.echo ?? NO_ECHO,
    neural: ctx.kind === 'silero',
  };
}

function cleanUp(ctx: UplinkCtx, keepNoise: boolean, acts: Action[]): void {
  ctx.gen++;
  ctx.talking = false;
  acts.push(...ctx.gate.abort());
  ctx.level.reset(keepNoise);
  acts.push({ k: 'reset' });
}

/** One 512-sample frame through the uplink. */
export function step(frame: Int16Array, ctx: UplinkCtx, env: UplinkEnv): Action[] {
  if (frame.length !== FRAME_SAMPLES) throw new Error(`uplink frame of ${frame.length} samples`);
  ctx.n++;
  const acts: Action[] = [];

  // 1. muted
  const muted = !!env.muted;
  if (muted !== ctx.muted) {
    ctx.muted = muted;
    if (muted) {
      ctx.echoTail = 0;
      cleanUp(ctx, false, acts);
      acts.push({ k: 'meter', level: 0, show: false });
    }
  }
  if (muted) return acts;

  // 2. playback edge
  if (env.playing !== ctx.playing) {
    ctx.playing = env.playing;
    ctx.level.setPlaying(env.playing);
    ctx.echoTail = 0;
    if (!env.playing && ctx.gate.state === 'closed' && !(env.aec && ctx.kind === 'silero')) {
      ctx.echoTail = ECHO_TAIL_FRAMES;
      cleanUp(ctx, true, acts);
    }
  }
  const genv = gateEnv(ctx, env);

  // 3. hot upgrade, never in the middle of a voice
  if (ctx.upgrade && ctx.gate.state === 'closed' && !ctx.gate.held && !ctx.talking) {
    ctx.upgrade = false;
    ctx.kind = 'silero';
    ctx.gen++;
    genv.neural = true;
    acts.push({ k: 'detector', kind: 'silero' });
  }

  // 4. forceOpen
  if (ctx.forceAt !== null) {
    if (ctx.n - ctx.forceAt <= FORCE_VALID_FRAMES) {
      acts.push(...ctx.gate.force(ctx.talking, genv.verdict !== 'echo'));
    }
    ctx.forceAt = null;
  }

  // 5. levelVad
  const rms = env.rms ?? frameRms(frame);
  const inTail = ctx.echoTail > 0;
  const edges: VadEdge[] = [];
  if (!inTail) {
    const e = ctx.level.push(rms);
    if (e && ctx.kind === 'rms' && e !== 'onset') edges.push(e); // a 1-frame onset is too short to act on
  }

  // 6. sileroWorker
  if (ctx.kind === 'silero' && !inTail) {
    for (const n of env.neural ?? []) if (n.gen === ctx.gen) edges.push(n.edge);
  }
  if ((ctx.kind === 'silero' || ctx.upgrade) && !inTail) acts.push({ k: 'vad', pcm: frame, gen: ctx.gen });

  for (const e of edges) {
    if (e === 'voiced') ctx.talking = true;
    else if (e === 'quiet') ctx.talking = false;
    acts.push(...ctx.gate.edge(e, genv));
  }

  // 7. gate
  if (inTail) ctx.echoTail--;
  acts.push(...ctx.gate.frame(frame, rms, genv, inTail));

  // 8. meter
  const open = ctx.gate.state !== 'closed';
  const show = (!inTail || open) && (genv.verdict !== 'echo' || open || genv.echo.verified);
  acts.push({ k: 'meter', level: show ? rms : 0, show });
  return acts;
}
