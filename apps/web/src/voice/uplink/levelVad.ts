// levelVad (docs/V05-ARCH.md §6.2; AUDIO §11): the energy VAD, first stage of the uplink. Zero load
// time, so it works from the first frame; it stays the detector when sileroWorker is not available
// (no SIMD, load failure) and keeps a warm noise floor for a fallback after a sileroWorker error.
// Replaces v0.4's RmsGate (EMA floor) and Endpointer (two separate thresholds).
//
// Per 32 ms frame:
//   noise floor = 20th percentile of a 64-frame ring of levels, learnt only while nobody speaks and no
//     run above the opening threshold is in progress (speech never lifts the floor; a single very
//     quiet frame does not drop it to zero)
//   open threshold  = max(3e-4, floor × 3.5), × 3.8 instead while the tutor is playing
//   close threshold = max(3e-4 × 0.65, floor × 2) (hysteresis while talking)
//   onset after 1 frame above, voiced after 2 consecutive frames above, quiet after 13 frames below
// Edges: `onset` (suspected), `voiced` (confirmed), `quiet` (finished). No software gain (V05 §0.12),
// so levels are compared as measured.
//
// Choices beyond the spec (docs/handoff/V07-A.md):
//   - nothing is detected until the ring has 8 levels (256 ms): with no floor the opening threshold
//     would be the bare 3e-4, a real microphone's hiss would count as voice, the floor would never be
//     learnt and the detector would stay `talking` for good;
//   - a talk longer than `maxRun` frames (20 s, the utterance cap) ends with `quiet` and the floor is
//     learnt again: a noise that switched on (a fan) cannot hold the gate open forever.

export type VadEdge = 'onset' | 'voiced' | 'quiet';

export interface LevelVadOptions {
  /** levels kept for the floor (64 frames ≈ 2 s) */
  ring: number;
  /** percentile of the ring taken as the floor */
  pct: number;
  /** levels needed before anything is detected */
  minLearn: number;
  /** absolute lower bound of the opening threshold (≈ −70 dBFS) */
  base: number;
  /** opening threshold = floor × this, idle */
  openIdle: number;
  /** ... and while the tutor plays */
  openPlaying: number;
  /** closing threshold = floor × this, at least base × closeBase */
  close: number;
  closeBase: number;
  /** consecutive frames above the opening threshold for `voiced` */
  riseFrames: number;
  /** consecutive frames below the closing threshold for `quiet` */
  fallFrames: number;
  /** longest talk in frames before a forced `quiet` and a fresh floor (625 = 20 s) */
  maxRun: number;
}

export const LEVEL_DEFAULTS: LevelVadOptions = {
  ring: 64, pct: 0.2, minLearn: 8, base: 3e-4, openIdle: 3.5, openPlaying: 3.8, close: 2, closeBase: 0.65,
  riseFrames: 2, fallFrames: 13, maxRun: 625,
};

/** RMS of an Int16 frame on the full-scale-1 axis. */
export function frameRms(frame: Int16Array): number {
  let s = 0;
  for (let i = 0; i < frame.length; i++) {
    const v = frame[i]! / 32768;
    s += v * v;
  }
  return frame.length ? Math.sqrt(s / frame.length) : 0;
}

export class LevelVad {
  readonly opts: LevelVadOptions;
  /** voice confirmed and not yet finished */
  talking = false;
  /** current noise floor (0 until learnt) */
  floor = 0;
  private readonly levels: Float32Array;
  private readonly sorted: Float32Array;
  private n = 0;
  private head = 0;
  private riseRun = 0;
  private fallRun = 0;
  private talkRun = 0;
  private playing = false;

  constructor(opts: Partial<LevelVadOptions> = {}) {
    this.opts = { ...LEVEL_DEFAULTS, ...opts };
    this.levels = new Float32Array(this.opts.ring);
    this.sorted = new Float32Array(this.opts.ring);
  }

  /** enough levels to trust the floor */
  get ready(): boolean {
    return this.n >= this.opts.minLearn;
  }

  /** threshold a level must reach to count as voice in the current state */
  get threshold(): number {
    const o = this.opts;
    if (this.talking) return Math.max(o.base * o.closeBase, this.floor * o.close);
    return Math.max(o.base, this.floor * (this.playing ? o.openPlaying : o.openIdle));
  }

  /** The tutor started / stopped playing: switches the opening multiple (3.5 / 3.8). */
  setPlaying(on: boolean): void {
    this.playing = on;
  }

  /** One frame's level → the edge it produced, if any. */
  push(rms: number): VadEdge | null {
    const o = this.opts;
    if (!this.ready) {
      this.learn(rms);
      return null;
    }
    let edge: VadEdge | null = null;
    if (rms >= this.threshold) {
      this.fallRun = 0;
      this.riseRun++;
      if (!this.talking) {
        if (this.riseRun === 1) edge = 'onset';
        if (this.riseRun >= o.riseFrames) {
          this.talking = true;
          this.talkRun = 0;
          edge = 'voiced';
        }
      }
    } else {
      this.riseRun = 0;
      if (this.talking && ++this.fallRun >= o.fallFrames) {
        this.talking = false;
        this.fallRun = 0;
        edge = 'quiet';
      } else if (!this.talking) {
        this.learn(rms);
      }
    }
    if (this.talking && ++this.talkRun >= o.maxRun) {
      // stuck open (a steady noise came up while talking): finish and learn the floor again
      this.talking = false;
      this.riseRun = this.fallRun = this.talkRun = 0;
      this.n = this.head = 0;
      this.floor = 0;
      edge = 'quiet';
    }
    return edge;
  }

  /** Clears the run counters and the talking state; `keepNoise = false` forgets the floor too. */
  reset(keepNoise = true): void {
    this.talking = false;
    this.riseRun = this.fallRun = this.talkRun = 0;
    if (!keepNoise) {
      this.n = this.head = 0;
      this.floor = 0;
    }
  }

  private learn(rms: number): void {
    const o = this.opts;
    this.levels[this.head] = rms;
    this.head = (this.head + 1) % o.ring;
    if (this.n < o.ring) this.n++;
    // 64 values: copying and sorting every frame costs well under a microsecond-scale budget per 32 ms
    const s = this.sorted.subarray(0, this.n);
    s.set(this.levels.subarray(0, this.n));
    s.sort();
    this.floor = s[Math.min(this.n - 1, Math.floor(this.n * o.pct))]!;
  }
}
