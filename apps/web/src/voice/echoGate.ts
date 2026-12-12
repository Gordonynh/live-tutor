// echoGate: is the voice the microphone hears while the tutor plays the student, or the tutor's own
// voice coming back through the speakers? (docs/V05-ARCH.md §6.4 items 1–6 and 9.)
//
// The tutor's main-track audio is a baked file, so the player knows exactly how loud the speaker is at
// every moment (`PlaybackRef`, implemented by `AudioEngine.level()`). Per 32 ms capture frame:
//
//   expected echo = k × ref(at − d)   (ref = max over the frame's own ±16 ms, then a short release)
//   threshold     = max(0.004, noiseMul × noise floor, margin × expected echo)
//   hot           = mic ≥ threshold
//
// - d (item 2): acoustic + pipeline delay, the peak of the mic/ref envelope cross-correlation over
//   0–640 ms (Bluetooth / HDMI speakers reach 300–600 ms), measured over the first 2 s of *audible*
//   reference after each playback start or output-device change, and kept measuring until a confident
//   estimate exists (sums kept across starts, older ones weighted 0.7 per start, `DelayMeter`). A peak
//   on the edge of the search range means the true delay lies outside it: d stays unknown. Until d is
//   known the reference is the maximum over the whole 0–640 ms range and no coupling is learned
//   (conservative: harder to interrupt, never easier, and nothing wrong is stored for the device).
// - k (item 3): coupling, the 75th percentile of mic / ref over frames outside a suspected voice (fewer
//   than 2 hot frames in the window, no dip; leaving out every hot frame would cut the top of the ratio
//   distribution and pull k down until the echo itself crosses the threshold), learned only once d is
//   known (ratios against the conservative maximum would come out too low); margin 1.2.
// - window (item 3): 16 frames (512 ms); ≥ 2 hot → `dipOk`, ≥ 10 hot → `verified` (not consecutive),
//   of which ≥ 3 judged against a fully dipped reference (see dip).
// - per device (item 4): k and d are kept in localStorage under the hash of the output device's
//   label, so the first sentence of the next lesson can already be interrupted.
// - recheck (item 5): after a confirmed interruption stops the tutor, skip the echo still in flight
//   (ceil((d + 15 + 64) / 32) frames: delay, fade-out, settle), average 10; below 0.3 × the level at
//   confirmation, and the neural VAD no longer hearing a voice at the end → it was echo: every learned ratio × 1.25 (nothing is cleared, and
//   the raise fades as new ratios replace the old ones over ~16 s of playback). Addition: only a
//   confirmation below 2 × the expected echo can be found to be echo (a voice well above the echo
//   that stops is a student who said a short word, not the tutor).
// - dip (item 6): the gate asks for a dip as soon as `dipOk` is true, also without browser AEC; it lets
//   go when the window has no hot frame left or after 1.5 s without confirmation (then the window
//   starts afresh and no dip for 512 ms). Two levels, from the offline simulation: soft (0.4) at 2 hot
//   frames, full (0.2) at 4: echo alone trips the first often, the second much less. Frames whose
//   reference carries the dip use margin 1.5 (soft) / 2 (full) instead of 1.2: the student's voice
//   stands further above the dipped echo, while a syllable that couples unusually strongly keeps its
//   ratio. A confirmation needs ≥ 3 hot frames judged while the full dip was in force (at − d ± 64 ms).
// - blocked (item 9): the VAD has heard a voice for 608 ms that the gate did not confirm → hint.
//
// Pure TypeScript, no audio objects: the caller feeds frames and applies the verdicts.

/** One capture frame: 512 samples at 16 kHz. */
export const FRAME_MS = 32;

export interface EchoTunables {
  /** coupling percentile over the learned mic / ref ratios */
  quantile: number;
  /** threshold = margin × k × ref */
  margin: number;
  /** margin on frames whose reference carries the full dip (the voice stands out 5×, an odd echo does not) */
  dipMargin: number;
  /** margin on frames whose reference carries the soft dip */
  softMargin: number;
  /** tutor gain of the soft dip (asked for at `dipHot` hot frames) */
  softLevel: number;
  /** tutor gain of the full dip (asked for at `fullHot` hot frames) */
  fullLevel: number;
  /** hot frames in the window for the full dip */
  fullHot: number;
  /** of the hot frames in the window, this many must have been judged against a fully dipped reference */
  dippedHot: number;
  /** after a dip gave up, no new dip for this long, ms */
  dipCoolMs: number;
  /** threshold never below this (full scale = 1) */
  floor: number;
  /** ratios are learned only while ref ≥ this */
  learnRef: number;
  /** ratio ring size (≈ 16 s of playback) */
  ring: number;
  /** learned ratios needed before the percentile replaces the stored / prior coupling */
  minRatios: number;
  /** with fewer than `minRatios` and nothing stored: from this many on, the largest ratio is used */
  firstRatios: number;
  /** coupling assumed on a device never seen before, until `firstRatios` */
  priorK: number;
  /** recompute the percentile every this many new ratios */
  every: number;
  /** decision window, frames */
  window: number;
  /** hot frames in the window for `verified` */
  confirmHot: number;
  /** hot frames in the window for `dipOk` */
  dipHot: number;
  /** delay search range, ms */
  delayMaxMs: number;
  /** delay search step, ms */
  delayStepMs: number;
  /** delay is measured over this much audible playback after each start, ms (then until confident) */
  delayLearnMs: number;
  /**
   * a correlation peak below this keeps the previous delay (0.6: an echo correlates at 0.8–0.98 even
   * with the student talking over it at c ≥ 0.4; a delay outside the range leaves spurious peaks of
   * at most ~0.55 inside it)
   */
  delayMinCorr: number;
  /** per-frame release of the reference (room tail and envelope cells that straddle a frame) */
  tailDecay: number;
  /** the reference is the maximum over at − d ± this (the frame's own span), ms */
  refSpanMs: number;
  /** threshold ≥ noiseMul × noise floor */
  noiseMul: number;
  /** a stop counts as caused by the confirmation within this many ms */
  recheckArmMs: number;
  /** frames skipped before the recheck measures, at least (more when d is long, see `recheckSkipFor`) */
  recheckSkip: number;
  recheckFrames: number;
  recheckRatio: number;
  /** learned ratios × this when the recheck finds echo */
  raise: number;
  /** the recheck can only find echo when the confirmed level was below this × the expected echo */
  recheckExcess: number;
  /**
   * a dip not confirmed within this many ms (plus d: the dipped tutor reaches the microphone d ms
   * later) is let go (spec: 1 s; the simulation misses fewer at 1.5 s)
   */
  dipGiveUpMs: number;
  /** VAD voiced this long without confirmation → `blocked` */
  blockedMs: number;
}

export const ECHO_DEFAULTS: EchoTunables = {
  quantile: 0.75,
  margin: 1.2,
  dipMargin: 2,
  softMargin: 1.5,
  softLevel: 0.4,
  fullLevel: 0.2,
  fullHot: 4,
  dippedHot: 3,
  dipCoolMs: 512,
  floor: 0.004,
  learnRef: 0.01,
  ring: 512,
  minRatios: 32,
  firstRatios: 8,
  priorK: 1,
  every: 8,
  window: 16,
  confirmHot: 10,
  dipHot: 2,
  delayMaxMs: 640,
  delayStepMs: 8,
  delayLearnMs: 2000,
  delayMinCorr: 0.6,
  tailDecay: 0.6,
  refSpanMs: 16,
  noiseMul: 2,
  recheckArmMs: 500,
  recheckSkip: 3,
  recheckFrames: 10,
  recheckRatio: 0.3,
  raise: 1.25,
  recheckExcess: 2,
  dipGiveUpMs: 1500,
  blockedMs: 608,
};

/** How long the "没听清，按空格打断" hint stays (§6.4 item 9), ms. */
export const BLOCKED_HINT_MS = 6000;
/** Text of that hint. */
export const BLOCKED_HINT = '没听清，按空格打断';

/** What the speaker played: RMS at time `ms` (performance.now() base) after every gain; null = unknown. */
export interface PlaybackRef {
  level(ms: number): number | null;
}

export interface EchoFrame {
  /** RMS of the 32 ms frame, full scale = 1, before any software gain */
  mic: number;
  /** capture time of the frame's middle, ms on the performance.now() base (constant offsets fold into d) */
  at: number;
  /** the VAD says voice (only for `blocked`) */
  voiced?: boolean;
}

export interface EchoVerdict {
  /** the gate is running (between `begin` and `end`); when false, everything below passes */
  playing: boolean;
  /** mic level a voice had to reach in this frame */
  threshold: number;
  /** expected echo level, k × ref (0 when idle; NaN without a reference) */
  echo: number;
  hot: boolean;
  hotCount: number;
  /** ≥ 2 hot frames in 512 ms: may be a voice */
  dipOk: boolean;
  /** ≥ 10 hot frames in 512 ms: a real interruption */
  verified: boolean;
  /** true on the one frame where `verified` first holds */
  confirm: boolean;
  /** keep the tutor dipped (call `AudioEngine.dip(dipLevel)` while true, `undip()` when it turns false) */
  dip: boolean;
  /** tutor gain the gate asks for: 1, the soft dip (0.5) or the full dip (0.2) */
  dipLevel: number;
  /** true on the one frame where the VAD's voice has gone unconfirmed for 608 ms (show the hint) */
  blocked: boolean;
  /** the frame may hold the student's voice: it may enter the pre-roll (§6.3) */
  voiceLike: boolean;
}

/** What `recheck()` decided: still measuring, the student was speaking, or it was echo. */
export type RecheckResult = 'wait' | 'voice' | 'echo';

/** What is kept per output device. */
export interface DeviceEcho {
  /** learned coupling (the percentile, recheck raises included) */
  q: number;
  /** delay in ms, or null when not measured */
  d: number | null;
  /** when it was saved (ms since epoch) */
  at: number;
}

export interface EchoStore {
  load(device: string): DeviceEcho | null;
  save(device: string, v: DeviceEcho): void;
}

/** localStorage key of the per-device table. */
export const ECHO_STORE_KEY = 'lt.echoGate';
/** devices kept (oldest dropped). */
export const ECHO_STORE_MAX = 8;

const validEcho = (v: unknown): v is DeviceEcho => {
  const o = v as DeviceEcho;
  return !!o && typeof o === 'object' && o.q > 0 && o.q < 50 && (o.d === null || (o.d >= 0 && o.d <= 1000)) && Number.isFinite(o.at);
};

/** Per-device coupling in `localStorage` (only hashes of device labels, never the labels). */
export function localEchoStore(storage: Pick<Storage, 'getItem' | 'setItem'> | null = typeof localStorage === 'undefined' ? null : localStorage): EchoStore {
  const read = (): Record<string, DeviceEcho> => {
    try {
      const raw = JSON.parse(storage?.getItem(ECHO_STORE_KEY) ?? '{}') as unknown;
      return raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, DeviceEcho>) : {};
    } catch {
      return {};
    }
  };
  return {
    load(device) {
      const v = read()[device];
      return validEcho(v) ? { q: v.q, d: v.d, at: v.at } : null;
    },
    save(device, v) {
      if (!storage || !validEcho(v)) return;
      const all = read();
      all[device] = v;
      const keep = Object.entries(all)
        .filter(([, x]) => validEcho(x))
        .sort((a, b) => b[1].at - a[1].at)
        .slice(0, ECHO_STORE_MAX);
      try {
        storage.setItem(ECHO_STORE_KEY, JSON.stringify(Object.fromEntries(keep)));
      } catch {
        /* storage full or blocked: the next lesson learns again */
      }
    },
  };
}

/** An in-memory store (tests, private browsing). */
export function memoryEchoStore(): EchoStore & { readonly data: Map<string, DeviceEcho> } {
  const data = new Map<string, DeviceEcho>();
  return { data, load: (d) => (data.has(d) ? { ...data.get(d)! } : null), save: (d, v) => void data.set(d, { ...v }) };
}

/**
 * Key of an output device: FNV-1a of its `enumerateDevices()` label (the label itself is never
 * stored). An empty label (no permission yet, or the system default) is `default`.
 */
export function outputKey(label: string | null | undefined): string {
  const s = (label ?? '').trim();
  if (!s) return 'default';
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}

/** `p`-quantile of the first `n` values of `xs` (copies; linear between ranks). */
export function quantile(xs: ArrayLike<number>, n: number, p: number): number {
  if (n <= 0) return NaN;
  const a = Float64Array.from({ length: n }, (_, i) => xs[i]!).sort();
  const r = Math.min(n - 1, Math.max(0, p * (n - 1)));
  const i = Math.floor(r);
  return i + 1 < n ? a[i]! + (a[i + 1]! - a[i]!) * (r - i) : a[i]!;
}

/** Pearson correlation of two equal-length series; NaN when either is flat. */
export function correlation(a: ArrayLike<number>, b: ArrayLike<number>): number {
  const n = Math.min(a.length, b.length);
  let sa = 0;
  let sb = 0;
  for (let i = 0; i < n; i++) (sa += a[i]!), (sb += b[i]!);
  const ma = sa / n;
  const mb = sb / n;
  let num = 0;
  let va = 0;
  let vb = 0;
  for (let i = 0; i < n; i++) {
    const x = a[i]! - ma;
    const y = b[i]! - mb;
    num += x * y;
    va += x * x;
    vb += y * y;
  }
  return va > 1e-12 && vb > 1e-12 ? num / Math.sqrt(va * vb) : NaN;
}

/**
 * Mic / reference cross-correlation per lag (item 2), accumulated over audible stretches of every
 * playback (older playbacks count less, `decay`). A single 2 s window of speech can peak one syllable
 * away from the true delay; the sums over several windows do not.
 */
export class DelayMeter {
  readonly lags: number[] = [];
  private readonly sx: Float64Array;
  private readonly sxx: Float64Array;
  private readonly sxy: Float64Array;
  private sy = 0;
  private syy = 0;
  private n = 0;
  private readonly row: Float64Array;

  constructor(maxMs = 600, stepMs = 8) {
    for (let d = 0; d <= maxMs; d += stepMs) this.lags.push(d);
    this.sx = new Float64Array(this.lags.length);
    this.sxx = new Float64Array(this.lags.length);
    this.sxy = new Float64Array(this.lags.length);
    this.row = new Float64Array(this.lags.length);
  }

  /** Frames accumulated (after decay). */
  get frames(): number {
    return this.n;
  }

  /**
   * Adds one frame; false (and nothing added) when the reference is unknown at some lag, or when it is
   * below `minRef` at every lag (silence on the speaker says nothing about the delay).
   */
  add(mic: number, at: number, ref: PlaybackRef, minRef = 0): boolean {
    let top = 0;
    for (let i = 0; i < this.lags.length; i++) {
      const v = ref.level(at - this.lags[i]!);
      if (v === null) return false;
      this.row[i] = v;
      if (v > top) top = v;
    }
    if (top < minRef) return false;
    for (let i = 0; i < this.lags.length; i++) {
      const v = this.row[i]!;
      this.sx[i] += v;
      this.sxx[i] += v * v;
      this.sxy[i] += v * mic;
    }
    this.sy += mic;
    this.syy += mic * mic;
    this.n++;
    return true;
  }

  /** Older frames count `f` times as much from now on. */
  decay(f: number): void {
    for (const a of [this.sx, this.sxx, this.sxy]) for (let i = 0; i < a.length; i++) a[i] *= f;
    this.sy *= f;
    this.syy *= f;
    this.n *= f;
  }

  reset(): void {
    this.decay(0);
  }

  /** Correlation at each lag (NaN where flat). */
  correlations(): number[] {
    const n = this.n;
    const vy = this.syy - (this.sy * this.sy) / n;
    return this.lags.map((_, i) => {
      const vx = this.sxx[i]! - (this.sx[i]! * this.sx[i]!) / n;
      const c = this.sxy[i]! - (this.sx[i]! * this.sy) / n;
      return n > 2 && vx > 1e-12 * n && vy > 1e-12 * n ? c / Math.sqrt(vx * vy) : NaN;
    });
  }

  /**
   * The peak: lag `d`, correlation `r`, whether another local peak at least 48 ms away comes within
   * 0.05 of it (`ambiguous`), and whether it sits on the last lag of the range (`edge`: the true delay
   * is probably longer than the range, so `d` is not to be trusted). Null without data.
   */
  best(): { d: number; r: number; ambiguous: boolean; edge: boolean } | null {
    const rs = this.correlations();
    let bi = -1;
    for (let i = 0; i < rs.length; i++) if (Number.isFinite(rs[i]) && (bi < 0 || rs[i]! > rs[bi]!)) bi = i;
    if (bi < 0) return null;
    const r = rs[bi]!;
    let ambiguous = false;
    for (let i = 0; i < rs.length; i++) {
      const v = rs[i]!;
      const peak = Number.isFinite(v) && (i === 0 || !(rs[i - 1]! > v)) && (i === rs.length - 1 || !(rs[i + 1]! > v));
      if (peak && Math.abs(this.lags[i]! - this.lags[bi]!) >= 48 && v >= r - 0.05) ambiguous = true;
    }
    return { d: this.lags[bi]!, r, ambiguous, edge: bi === rs.length - 1 && rs.length > 1 };
  }
}

/**
 * Delay (ms) at which `ref.level(at − d)` best follows the mic levels of one batch of frames, searched
 * over [0, maxMs]; null when the best correlation is below `minCorr`, the peak is on the edge of the
 * range, or the reference is unknown.
 */
export function estimateDelay(frames: readonly { mic: number; at: number }[], ref: PlaybackRef, maxMs = 600, stepMs = 8, minCorr = 0.5): { d: number; r: number } | null {
  if (frames.length < 16) return null;
  const m = new DelayMeter(maxMs, stepMs);
  for (const f of frames) if (!m.add(f.mic, f.at, ref)) return null;
  const b = m.best();
  return b && b.r >= minCorr && !b.edge ? { d: b.d, r: b.r } : null;
}

export interface EchoGateOptions {
  store?: EchoStore | null;
  /** `outputKey()` of the output device */
  device?: string;
  tunables?: Partial<EchoTunables>;
  /** ms since epoch, for `DeviceEcho.at` */
  now?: () => number;
}

/** Counters for `audioDigest` and the AEC test page. */
export interface EchoCounts {
  confirms: number;
  /** soft dips started (every dip starts soft unless 4 frames are already hot) */
  dips: number;
  /** dips that went to the full level */
  fullDips: number;
  blocked: number;
  echoes: number;
}

export class EchoGate {
  readonly k: EchoTunables;
  private store: EchoStore | null;
  private device: string;
  private readonly wallNow: () => number;

  // coupling
  private readonly ratios: Float32Array;
  private nRatios = 0;
  private wr = 0;
  private q: number | null = null;
  private sinceQ = 0;
  private saved: DeviceEcho | null = null;
  /** coupling before anything is learned or stored (the prior, raised by rechecks) */
  private prior = ECHO_DEFAULTS.priorK;
  /** delay in ms; null until measured (or loaded) */
  private d: number | null = null;
  private readonly meter: DelayMeter;

  // per playback
  private playing = false;
  /** the delay is being measured (from `begin` / `setDevice` until a confident estimate, see observe) */
  private measuring = false;
  /** audible frames added to the delay meter since measuring started */
  private learnFrames = 0;
  private refEff = 0;
  private noise: number | null = null;
  /** no-reference mode: echo envelope and frames seen */
  private echoEnv = 0;
  private warm = 0;
  private readonly hotRing: Uint8Array;
  private readonly dippedRing: Uint8Array;
  private dippedCount = 0;
  private coolUntil = -Infinity;
  private readonly micRing: Float32Array;
  private readonly echoRing: Float32Array;
  private ri = 0;
  private hotCount = 0;
  private hotSum = 0;
  private echoSum = 0;
  private confirmed = false;
  private confirmAt = -Infinity;
  private confirmRms = 0;
  private confirmEcho = 0;
  private dipOn = false;
  private dipSince = 0;
  private dipEdgeAt = -Infinity;
  /** dip level asked for now, and the recent changes (time, level) for the margin */
  private dipLevel = 1;
  private dipEdges: [number, number][] = [];
  private voicedSince: number | null = null;
  private blockedSent = false;

  // recheck
  private watch: { skip: number; n: number; sum: number; ref: number; near: boolean; voiced: boolean } | null = null;

  readonly counts: EchoCounts = { confirms: 0, dips: 0, fullDips: 0, blocked: 0, echoes: 0 };

  constructor(opts: EchoGateOptions = {}) {
    this.k = { ...ECHO_DEFAULTS, ...opts.tunables };
    this.store = opts.store ?? null;
    this.device = opts.device ?? 'default';
    this.wallNow = opts.now ?? (() => Date.now());
    this.ratios = new Float32Array(this.k.ring);
    this.meter = new DelayMeter(this.k.delayMaxMs, this.k.delayStepMs);
    this.hotRing = new Uint8Array(this.k.window);
    this.dippedRing = new Uint8Array(this.k.window);
    this.micRing = new Float32Array(this.k.window);
    this.echoRing = new Float32Array(this.k.window);
    this.load();
  }

  /** Coupling in use: learned percentile, else the stored value, else the largest first ratio, else the prior. */
  get coupling(): number {
    const { minRatios, firstRatios, quantile: p } = this.k;
    if (this.nRatios >= minRatios) {
      if (this.q === null || this.sinceQ >= this.k.every) {
        this.q = quantile(this.ratios, this.nRatios, p);
        this.sinceQ = 0;
      }
      return this.q;
    }
    if (this.saved) return this.saved.q;
    if (this.nRatios >= firstRatios) return quantile(this.ratios, this.nRatios, 1);
    return this.prior;
  }

  /** Delay in ms (null until measured on this device). */
  get delayMs(): number | null {
    return this.d;
  }

  /** The gate has a coupling for this device that it did not have to guess (stored, or learned now). */
  get calibrated(): boolean {
    return !!this.saved || this.nRatios >= this.k.minRatios;
  }

  /** Diagnostics: coupling, delay, learned ratio count, noise floor. */
  snapshot(): { device: string; k: number; d: number | null; n: number; noise: number | null; calibrated: boolean } {
    return { device: this.device, k: round4(this.coupling), d: this.d, n: this.nRatios, noise: this.noise === null ? null : round4(this.noise), calibrated: this.calibrated };
  }

  /**
   * The output device changed (§6.2 修订 14): keeps what was learned on the old device, then loads the
   * new one's coupling and delay (or starts from the prior). Learned ratios are per device.
   */
  setDevice(device: string): void {
    if (device === this.device) return;
    this.persist();
    this.device = device;
    this.nRatios = 0;
    this.wr = 0;
    this.q = null;
    this.meter.reset();
    this.load();
    this.refEff = 0;
    this.noise = null;
    // a switch in the middle of a playback: the old delay says nothing about the new device
    this.measuring = true;
    this.learnFrames = 0;
    if (this.playing) {
      this.clearWindow();
      this.confirmed = false;
    }
  }

  /** Playback starts (or resumes): fresh window, and the delay is measured again over the next 2 s of audible playback. */
  begin(_at: number): void {
    this.playing = true;
    this.meter.decay(DELAY_DECAY);
    this.measuring = true;
    this.learnFrames = 0;
    this.refEff = 0;
    this.echoEnv = 0;
    this.warm = 0;
    this.clearWindow();
    this.confirmed = false;
    this.watch = null; // a new playback abandons a recheck
  }

  /** Playback stopped (pause, end of track, interruption). Saves what was learned. */
  end(_at?: number): void {
    if (!this.playing) return;
    this.playing = false;
    this.clearWindow();
    this.persist();
  }

  /** One capture frame while (or when not) playing. */
  observe(f: EchoFrame, ref: PlaybackRef): EchoVerdict {
    const k = this.k;
    const mic = Number.isFinite(f.mic) && f.mic > 0 ? f.mic : 0;
    if (!this.playing) {
      this.learnNoise(mic);
      const threshold = Math.max(k.floor, k.noiseMul * (this.noise ?? 0));
      return { playing: false, threshold, echo: 0, hot: mic >= threshold, hotCount: 0, dipOk: false, verified: false, confirm: false, dip: false, dipLevel: 1, blocked: false, voiceLike: true };
    }

    // reference at the speaker, delayed by d (or the conservative maximum while d is unknown)
    let x: number | null;
    if (this.d !== null) {
      const t = f.at - this.d;
      x = ref.level(t);
      if (k.refSpanMs > 0)
        for (const dt of [-k.refSpanMs, k.refSpanMs]) {
          const v = x === null ? null : ref.level(t + dt);
          x = v === null ? null : Math.max(x!, v);
        }
    } else {
      x = 0;
      for (let lag = 0; lag <= k.delayMaxMs && x !== null; lag += FRAME_MS / 2) {
        const v = ref.level(f.at - lag);
        x = v === null ? null : Math.max(x, v);
      }
    }
    const coupling = this.coupling;
    const noise = this.noise ?? 0;
    let echo: number;
    let threshold: number;
    let hot: boolean;
    /** the frame was judged against a reference that carries the full dip over the whole ±64 ms */
    let fullRef = false;
    if (x === null) {
      // No reference (an envelope is missing): follow the microphone's own echo envelope, as without a
      // player that reports its level (peak hold, slow decay, 8 frames to warm up, 2.5 × above it).
      echo = NaN;
      threshold = Math.max(k.floor, k.noiseMul * noise, NO_REF_MUL * this.echoEnv);
      hot = this.warm >= NO_REF_WARM && mic >= threshold;
      this.warm++;
      if (!hot) this.echoEnv = Math.max(this.echoEnv * NO_REF_DECAY, mic);
    } else {
      this.refEff = Math.max(x, this.refEff * k.tailDecay);
      echo = coupling * this.refEff;
      // frames whose reference already carries the dip (after d plus 64 ms of ramp and frame) get the
      // dip margin: a voice is 5× further above the dipped echo, an echo with an odd coupling is not
      // (the strictest margin of the dip levels in force within ±64 ms of at − d, so that a delay a few
      // ms off cannot turn the dip's own edge into hot frames)
      const t = f.at - (this.d ?? k.delayMaxMs);
      const [lo, hi] = this.dipLevelsIn(t - DIP_SETTLE_MS, t + DIP_SETTLE_MS);
      fullRef = hi <= k.fullLevel; // evidence: the full dip was in force over the whole span
      const margin = lo >= 1 ? k.margin : lo <= k.fullLevel ? k.dipMargin : k.softMargin;
      threshold = Math.max(k.floor, k.noiseMul * noise, margin * echo);
      hot = mic >= threshold;
    }

    // window
    const outHot = this.hotRing[this.ri]!;
    this.dippedCount += (hot && fullRef ? 1 : 0) - this.dippedRing[this.ri]!;
    this.dippedRing[this.ri] = hot && fullRef ? 1 : 0;
    const echoNow = Number.isFinite(echo) ? echo : threshold;
    this.hotCount += hot ? 1 - outHot : -outHot;
    this.hotSum += (hot ? mic : 0) - (outHot ? this.micRing[this.ri]! : 0);
    this.echoSum += (hot ? echoNow : 0) - (outHot ? this.echoRing[this.ri]! : 0);
    this.hotRing[this.ri] = hot ? 1 : 0;
    this.micRing[this.ri] = mic;
    this.echoRing[this.ri] = echoNow;
    this.ri = (this.ri + 1) % k.window;
    const dipOk = this.hotCount >= k.dipHot;
    // a confirmation needs hot frames that survived the dip (x === null: no reference, nothing to test)
    const verified = this.hotCount >= k.confirmHot && (x === null || this.dippedCount >= k.dippedHot);

    // learning: coupling on quiet frames with enough reference (once d is known), noise floor while
    // the tutor is silent
    // (against the raw reference, and not while it is in its release: there refEff > x and the ratio
    // would come out low, pulling k under the steady echo)
    if (x !== null && this.d !== null && this.hotCount < k.dipHot && !this.dipOn && f.at - this.dipEdgeAt > 300 && x >= k.learnRef && x >= 0.8 * this.refEff && mic > 0) {
      this.ratios[this.wr] = mic / x;
      this.wr = (this.wr + 1) % k.ring;
      this.nRatios = Math.min(k.ring, this.nRatios + 1);
      this.sinceQ++;
    }
    if (x !== null && coupling * this.refEff < 0.25 * Math.max(noise, k.floor)) this.learnNoise(mic);

    // delay: measured over audible playback (frames where the speaker said nothing do not count) until
    // 2 s worth have been seen, then re-evaluated every 16 audible frames while there is no estimate
    if (this.measuring && x !== null && this.meter.add(mic, f.at, ref, k.learnRef)) {
      this.learnFrames++;
      const need = Math.ceil(k.delayLearnMs / FRAME_MS);
      if (this.learnFrames >= need && (this.learnFrames - need) % DELAY_EVERY === 0) {
        const b = this.meter.best();
        // a first estimate must be unambiguous; replacing one needs several playbacks' worth of frames
        const settled = this.meter.frames >= DELAY_SETTLED;
        // on few frames a spurious peak can reach ~0.65 (a delay outside the range): a quick first
        // estimate needs 0.8, one from ≥ 120 frames the usual 0.6
        const strong = b !== null && b.r >= (settled ? k.delayMinCorr : DELAY_FIRST_CORR) ? b : null;
        if (strong && !strong.edge && (settled || (this.d === null && !strong.ambiguous && this.meter.frames >= 40))) {
          this.d = strong.d;
          this.measuring = false;
        } else if (strong && strong.edge && settled) {
          // the peak sits on the edge of the range: the delay is longer than we can search, so a stored
          // or earlier value is wrong; back to the conservative reference (and no coupling learning)
          this.d = null;
        } else if (this.d !== null) this.measuring = false; // keep the delay we have
      }
    }

    // confirmation
    let confirm = false;
    if (verified && !this.confirmed) {
      confirm = true;
      this.confirmed = true;
      this.confirmAt = f.at;
      this.confirmRms = this.hotCount > 0 ? this.hotSum / this.hotCount : mic;
      this.confirmEcho = this.hotCount > 0 ? this.echoSum / this.hotCount : echoNow;
      this.counts.confirms++;
    }

    // dip (item 6): soft at 2 hot frames, full at 4, let go when the window empties or after 1 s
    if (!this.dipOn && dipOk && !this.confirmed && f.at >= this.coolUntil) {
      this.dipOn = true;
      this.dipSince = f.at;
      this.dipEdgeAt = f.at;
      this.counts.dips++;
      this.setDipLevel(f.at, this.hotCount >= k.fullHot ? k.fullLevel : k.softLevel);
    } else if (this.dipOn && !this.confirmed && (this.hotCount === 0 || f.at - this.dipSince >= k.dipGiveUpMs + (this.d ?? 0))) {
      const gaveUp = this.hotCount > 0;
      this.dipOn = false;
      this.dipEdgeAt = f.at;
      this.setDipLevel(f.at, 1);
      if (gaveUp) {
        // the dip tested this evidence and it did not hold up: start counting afresh, after a pause
        this.coolUntil = f.at + k.dipCoolMs;
        this.clearHot();
      }
    }
    if (this.dipOn && this.dipLevel > k.fullLevel && (this.hotCount >= k.fullHot || this.confirmed)) {
      this.counts.fullDips++;
      this.setDipLevel(f.at, k.fullLevel);
    }

    // blocked (item 9)
    let blocked = false;
    if (f.voiced) {
      this.voicedSince ??= f.at;
      if (!this.confirmed && !this.blockedSent && f.at - this.voicedSince >= k.blockedMs) {
        blocked = true;
        this.blockedSent = true;
        this.counts.blocked++;
      }
    } else {
      this.voicedSince = null;
      this.blockedSent = false;
    }

    return { playing: true, threshold, echo, hot, hotCount: this.hotCount, dipOk, verified, confirm, dip: this.dipOn, dipLevel: this.dipLevel, blocked, voiceLike: hot || dipOk };
  }

  /**
   * The tutor was stopped because of the interruption confirmed at the last `confirm` (item 5). Within
   * 500 ms of it, arms the recheck; `recheck()` then measures the next frames. Also ends the playback.
   */
  halted(at: number): void {
    this.end(at);
    if (this.confirmAt > -Infinity && at - this.confirmAt <= this.k.recheckArmMs && this.confirmRms > 0)
      this.watch = { skip: this.recheckSkipFrames, n: 0, sum: 0, ref: this.confirmRms, near: this.confirmRms < this.k.recheckExcess * this.confirmEcho, voiced: false };
  }

  /**
   * Frames the recheck skips after the halt: the tutor's echo is still on its way for d ms, plus the
   * 15 ms fade-out and one frame / ramp of settling (64 ms); unknown d counts as the whole range.
   */
  get recheckSkipFrames(): number {
    const d = this.d ?? this.k.delayMaxMs;
    return Math.max(this.k.recheckSkip, Math.ceil((d + 15 + 64) / FRAME_MS));
  }

  /** The recheck is measuring (`halted` armed it and it has not decided yet). */
  get rechecking(): boolean {
    return this.watch !== null;
  }

  /**
   * `echoGate.recheck()`: one frame after `halted`. `wait` while measuring; then once `voice` (the
   * microphone stayed loud: the student is talking) or `echo` (it fell below 0.3 × the level at
   * confirmation once the tutor stopped: coupling × 1.25 for this device, kept). Null when not armed.
   * `voiced`: the neural VAD is inside a voice on this frame (pass it only from sileroWorker; levelVad's
   * hang-over would hold over the echo). A voice still heard on the last measured frame is the student,
   * however quiet: the utterance is never dropped then.
   */
  recheck(mic: number, voiced = false): RecheckResult | null {
    const w = this.watch;
    if (!w) return null;
    if (w.skip > 0) {
      w.skip--;
      return 'wait';
    }
    w.sum += Number.isFinite(mic) && mic > 0 ? mic : 0;
    w.voiced = voiced;
    if (++w.n < this.k.recheckFrames) return 'wait';
    this.watch = null;
    if (w.near && !w.voiced && w.sum / w.n < w.ref * this.k.recheckRatio) {
      this.raiseCoupling();
      this.counts.echoes++;
      this.persist();
      return 'echo';
    }
    return 'voice';
  }

  /** The recheck found echo: coupling × raise, keeping every sample (no clear-and-relearn). */
  private raiseCoupling(): void {
    const r = this.k.raise;
    for (let i = 0; i < this.nRatios; i++) this.ratios[i] = this.ratios[i]! * r;
    this.q = null;
    if (this.saved) this.saved = { ...this.saved, q: this.saved.q * r };
    if (this.nRatios < this.k.firstRatios) this.prior *= r;
  }

  private setDipLevel(at: number, level: number): void {
    if (level === this.dipLevel) return;
    this.dipLevel = level;
    this.dipEdges.push([at, level]);
    if (this.dipEdges.length > 8) this.dipEdges.shift();
  }

  /** Lowest and highest dip level asked for at any time in [a, b] (1 before the first change). */
  private dipLevelsIn(a: number, b: number): [number, number] {
    let before = 1;
    let low = Infinity;
    let high = -Infinity;
    for (const [t, v] of this.dipEdges) {
      if (t <= a) before = v;
      else if (t <= b) (low = Math.min(low, v)), (high = Math.max(high, v));
    }
    return [Math.min(before, low), Math.max(before, high)];
  }

  /** Noise floor: follows quieter frames quickly, louder ones by at most 0.2 % per frame (≈ 2 dB/s). */
  private learnNoise(mic: number): void {
    if (!(mic > 0)) return;
    if (this.noise === null) this.noise = mic;
    else if (mic < this.noise) this.noise += (mic - this.noise) * 0.3;
    else this.noise = Math.min(mic, this.noise * 1.002);
  }

  private clearHot(): void {
    this.hotRing.fill(0);
    this.dippedRing.fill(0);
    this.micRing.fill(0);
    this.echoRing.fill(0);
    this.hotCount = 0;
    this.dippedCount = 0;
    this.hotSum = 0;
    this.echoSum = 0;
  }

  private clearWindow(): void {
    this.clearHot();
    this.coolUntil = -Infinity;
    this.dipOn = false;
    this.dipLevel = 1;
    this.dipEdges = [];
    this.voicedSince = null;
    this.blockedSent = false;
  }

  private load(): void {
    this.saved = this.store?.load(this.device) ?? null;
    this.d = this.saved?.d ?? null;
    this.prior = this.k.priorK;
  }

  private persist(): void {
    if (!this.store) return;
    const learned = this.nRatios >= this.k.minRatios;
    if (!learned && !this.saved) return; // a guessed coupling is not worth keeping
    const q = learned ? quantile(this.ratios, this.nRatios, this.k.quantile) : this.saved!.q;
    const v: DeviceEcho = { q: round4(q), d: this.d, at: this.wallNow() };
    this.store.save(this.device, v);
    this.saved = v;
  }
}

const round4 = (x: number): number => Math.round(x * 1e4) / 1e4;
/** No-reference mode: threshold over the echo envelope, its per-frame decay, warm-up frames. */
const NO_REF_MUL = 2.5;
const NO_REF_DECAY = 0.99;
const NO_REF_WARM = 8;
/** Delay meter: weight of earlier playbacks at each new start; frames needed to replace a delay. */
const DELAY_DECAY = 0.7;
const DELAY_SETTLED = 120;
/** while there is no confident delay, the peak is looked at again every this many audible frames */
const DELAY_EVERY = 16;
/** correlation a delay estimate from fewer than DELAY_SETTLED frames needs */
const DELAY_FIRST_CORR = 0.8;
/** A dip reaches the reference d + this many ms after it was asked for (ramp, output, one frame). */
const DIP_SETTLE_MS = 64;
