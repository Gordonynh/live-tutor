// resample4 (docs/V05-ARCH.md §6.6; AUDIO §21.4, §21.12, §34 item 8): rate conversion of a streamed live
// answer (24 kHz PCM from the server) to the AudioContext's rate when the two differ (48 kHz / 44.1 kHz
// devices). Four-point, third-order Hermite (Catmull-Rom) interpolation instead of the linear interpolation
// the spec describes: linear interpolation leaves audible images of the upper speech band when going
// 24 k → 48 k; the cubic one keeps them well lower at the same cost class (4 multiplies per output sample).
//
// Streaming: output sample k sits exactly at input position k · src / dst (integer arithmetic, so a
// 30 s sentence does not drift by a single sample). An output needs one input sample before and two after
// its position, so each `push` holds back the last two input samples until the next chunk (or `flush`,
// at the end of the stream, which pads with silence). Samples before the start of the stream are silence.
// No allocation besides the returned array.

/** One running conversion: `push` chunks of the stream in order, `flush` once at its end. */
export interface Resample4State {
  readonly src: number;
  readonly dst: number;
  /** input samples taken so far */
  readonly taken: number;
  /** output samples given so far; the next output's index in the converted stream */
  readonly given: number;
  /** Converts the next chunk (Int16 PCM is scaled to [-1, 1)); returns the outputs that are complete. */
  push(x: Int16Array | Float32Array): Float32Array;
  /** End of the stream: the outputs held back, with silence after the last input sample. */
  flush(): Float32Array;
}

/** Catmull-Rom value between p1 (f = 0) and p2 (f = 1). */
export function hermite4(p0: number, p1: number, p2: number, p3: number, f: number): number {
  const c1 = 0.5 * (p2 - p0);
  const c2 = p0 - 2.5 * p1 + 2 * p2 - 0.5 * p3;
  const c3 = 0.5 * (p3 - p0) + 1.5 * (p1 - p2);
  return ((c3 * f + c2) * f + c1) * f + p1;
}

/**
 * A streaming 4-point Hermite resampler from `src` Hz to `dst` Hz (both positive integers). The output is
 * Float32 in [-1, 1] (clamped: the cubic can overshoot a full-scale step).
 */
export function resample4(src: number, dst: number): Resample4State {
  if (!(Number.isInteger(src) && src > 0 && Number.isInteger(dst) && dst > 0)) throw new RangeError(`resample4: bad rates ${src} → ${dst}`);
  // the last three input samples before the current chunk: index n0 − 3, n0 − 2, n0 − 1
  let h0 = 0;
  let h1 = 0;
  let h2 = 0;
  let n = 0; // input samples taken
  let k = 0; // outputs given
  let ended = false;
  const scale = (x: Int16Array | Float32Array): number => (x instanceof Int16Array ? 1 / 32768 : 1);

  /** outputs whose position is ≤ `lastPos` (an input index), reading input index i via `at` */
  const run = (lastIdx: number, limit: number, at: (i: number) => number): Float32Array => {
    // count first, so exactly one array is allocated
    let count = 0;
    for (let kk = k; ; kk++) {
      const i = Math.floor((kk * src) / dst);
      if (i > lastIdx || kk >= limit) break;
      count++;
    }
    const out = new Float32Array(count);
    for (let j = 0; j < count; j++, k++) {
      const num = k * src;
      const i = Math.floor(num / dst);
      const f = (num - i * dst) / dst;
      const v = hermite4(at(i - 1), at(i), at(i + 1), at(i + 2), f);
      out[j] = v > 1 ? 1 : v < -1 ? -1 : v;
    }
    return out;
  };

  return {
    src,
    dst,
    get taken() {
      return n;
    },
    get given() {
      return k;
    },
    push(x) {
      if (ended) throw new Error('resample4: push after flush');
      const s = scale(x);
      const n0 = n;
      const len = x.length;
      const at = (i: number): number => {
        if (i < 0) return 0;
        const j = i - n0;
        if (j >= 0) return x[j]! * s;
        return j === -1 ? h2 : j === -2 ? h1 : h0;
      };
      n = n0 + len;
      // an output at input index i needs i + 2 ≤ n − 1
      const out = run(n - 3, Infinity, at);
      // keep the last three input samples
      const a = at(n - 3);
      const b = at(n - 2);
      const c = at(n - 1);
      h0 = a;
      h1 = b;
      h2 = c;
      return out;
    },
    flush() {
      if (ended) return new Float32Array(0);
      ended = true;
      const n0 = n;
      const at = (i: number): number => {
        if (i < 0 || i >= n0) return 0;
        const j = i - n0;
        return j === -1 ? h2 : j === -2 ? h1 : h0;
      };
      // every output whose position lies before the end of the input
      return run(n0 - 1, Math.ceil((n0 * dst) / src), at);
    },
  };
}

/** Whole-buffer convenience: `resample4(src, dst)`, one push and the flush. */
export function resampleAll(x: Int16Array | Float32Array, src: number, dst: number): Float32Array {
  const r = resample4(src, dst);
  const a = r.push(x);
  const b = r.flush();
  const out = new Float32Array(a.length + b.length);
  out.set(a);
  out.set(b, a.length);
  return out;
}

/** Output index of input sample `pos` (an exact position when it falls on an output sample). */
export function resamplePos(pos: number, src: number, dst: number): number {
  return Math.ceil((pos * dst) / src);
}
