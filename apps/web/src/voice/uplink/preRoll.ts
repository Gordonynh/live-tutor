// preRoll (docs/V05-ARCH.md §6.3): the frames heard while the gate was closed, kept in one fixed
// Int16Array ring (no per-frame allocation, no push/shift), each with a "voice-like" flag. When the gate
// opens, the uplink sends the chosen frames first (`utter.open.pre_ms` = frames × 32), so the first
// syllable reaches the recogniser even though the voice is only confirmed 64 ms (levelVad) to a few
// hundred ms (sileroWorker) or over a second (echoGate on speakers) after it started.
//
// The ring is always contiguous: every frame the gate sees while closed goes in (`gap()` empties it when
// frames are skipped), so what is sent is one unbroken stretch of audio ending at the opening frame,
// never older frames spliced in front of newer ones.
//   drain('all')    the last PRE_FRAMES (27 × 32 ms = 864 ms ≥ 800 ms), but nothing up to and including
//                   the newest frame that was not voice-like (the tutor's echo stays out)
//   drain('voice')  speakers (echo-gate mode): from PRE_LEAD frames before the start of the newest run of
//                   frames the echo gate took for a voice (gaps of up to PRE_GAP frames inside the run;
//                   frames heard while nothing played only count as lead-in), so the quiet onset
//                   the echo gate did not yet take for a voice is included and the echo before it is not;
//                   at most PRE_ECHO_FRAMES (1504 ms), since on speakers the confirmation may come
//                   1.1–1.4 s after the first sound
//
// Privacy (§6.9): this ring is the only place raw audio waits on the page; it lives in memory, holds at
// most 1504 ms and is cleared whenever the gate opens, the student mutes, or playback ends.
import { FRAME_SAMPLES } from './tap.worklet';

/** frames sent in allow mode: ceil((450 + 300) / 32) + 3 = 27 (≈ 864 ms ≥ 800 ms, V05-ARCH §6.3) */
export const PRE_FRAMES = 27;
/** frames held, and the most sent in echo-gate mode: 47 ≈ 1504 ms (under PRE_MS_MAX 2000) */
export const PRE_ECHO_FRAMES = 47;
/** frames sent before the first voice-like frame of the run (a quiet onset below the echo threshold) */
export const PRE_LEAD = 3;
/** non-voice-like frames that may sit inside one run (pauses between syllables, a dip that gave up) */
export const PRE_GAP = 12;
export const FRAME_MS = (FRAME_SAMPLES / 16000) * 1000; // 32

export type DrainMode = 'all' | 'voice';

export class PreRoll {
  /** frames sent by `drain('all')` */
  readonly cap: number;
  /** frames held (the ring) */
  readonly hold: number;
  private readonly ring: Int16Array;
  /** per frame: 0 = taken for echo, 1 = voice-like during playback (echo gate), 2 = heard while idle */
  private readonly voice: Uint8Array;
  private head = 0; // next slot to write
  private n = 0;

  constructor(cap = PRE_FRAMES, hold = Math.max(cap, PRE_ECHO_FRAMES)) {
    this.cap = cap;
    this.hold = Math.max(cap, hold);
    this.ring = new Int16Array(this.hold * FRAME_SAMPLES);
    this.voice = new Uint8Array(this.hold);
  }

  /** frames held */
  get size(): number {
    return this.n;
  }

  /** milliseconds of audio held */
  get ms(): number {
    return this.n * FRAME_MS;
  }

  /**
   * Copies one frame in (shorter frames are zero-padded, longer ones cut); the oldest frame is dropped
   * when full. `voiceLike` = the frame may hold the student's voice (false: the echo gate took it for
   * the tutor's echo); `echo` = the echo gate was judging it (playback on speakers).
   */
  push(frame: Int16Array, voiceLike = true, echo = false): void {
    const at = this.head * FRAME_SAMPLES;
    if (frame.length >= FRAME_SAMPLES) this.ring.set(frame.subarray(0, FRAME_SAMPLES), at);
    else {
      this.ring.set(frame, at);
      this.ring.fill(0, at + frame.length, at + FRAME_SAMPLES);
    }
    this.voice[this.head] = !voiceLike ? 0 : echo ? 1 : 2;
    this.head = (this.head + 1) % this.hold;
    if (this.n < this.hold) this.n++;
  }

  /** Frames were skipped: what is held is no longer contiguous with what comes next, so it goes. */
  gap(): void {
    if (this.n) this.clear();
  }

  /** How many of the newest frames `drain(mode)` would return. */
  count(mode: DrainMode = 'all'): number {
    const n = this.n;
    // i = age (0 = newest)
    const flag = (i: number): number => this.voice[(this.head - 1 - i + 2 * this.hold) % this.hold]!;
    const isVoice = (i: number): boolean => flag(i) === 1;
    if (mode === 'all') {
      let k = 0;
      while (k < Math.min(n, this.cap) && flag(k) !== 0) k++;
      return k;
    }
    let oldest = -1;
    let quiet = 0;
    for (let i = 0; i < n; i++) {
      if (isVoice(i)) {
        oldest = i;
        quiet = 0;
      } else if (++quiet > PRE_GAP) break; // the run ended (or, before any voice: none is recent)
    }
    return oldest < 0 ? 0 : Math.min(n, oldest + 1 + PRE_LEAD);
  }

  /** The chosen frames (see the header), oldest first, as fresh copies (safe to send or transfer); the ring is emptied. */
  drain(mode: DrainMode = 'all'): Int16Array[] {
    const k = this.count(mode);
    const out: Int16Array[] = [];
    const first = (this.head - k + this.hold) % this.hold;
    for (let i = 0; i < k; i++) {
      const at = ((first + i) % this.hold) * FRAME_SAMPLES;
      out.push(this.ring.slice(at, at + FRAME_SAMPLES));
    }
    this.clear();
    return out;
  }

  /** Forgets everything (and zeroes the memory, so no audio lingers after a clear). */
  clear(): void {
    this.ring.fill(0);
    this.voice.fill(0);
    this.head = 0;
    this.n = 0;
  }
}
