// Voice bars and level meter (v0.7, docs/V05-ARCH.md §8 "操作坞"; AUDIO §30, UI §7; WP7-E).
//
// `voiceBars`: 24 bands from 0 to 4 kHz of one 32 ms frame (16 kHz, 512 samples), each band the summed
// Goertzel power of its DFT bins under a 512-point Hann window, minus 1.6 × the noise floor, on a square
// root curve. `levelMeter`: one 0..1 level per frame, the RMS above 1.6 × the noise floor on the same kind
// of curve, fast up (55 % per frame) and slow down (18 %), like a VU meter. Both are plain functions on
// numbers (tested in VoiceBars.test.ts); the canvas only draws them.
//
// The bars are mirrored: the middle bar shows the lowest band and the outer ones the highest, so a voice
// (energy low in the spectrum) is a hump in the middle. Frames the voice layer marks as not heard (the
// tutor is playing and the echo gate has not confirmed the student) count as silence: the student never
// sees the tutor's voice move "their" bars. With reduced motion there is one bar that follows the level.
//
// Frames are only read, never kept: the bands and the level are all that outlive a frame.
import { useEffect, useRef, useState } from 'react';
import type { MicFrame } from './dockModel';

export const RATE = 16000;
export const FRAME = 512;
export const BANDS = 24;
/** 4 kHz is DFT bin 128 at 16 kHz with 512 points */
export const TOP_BIN = Math.round((4000 / RATE) * FRAME);
/** the noise floor is scaled by this before it is taken off (level and bands alike) */
export const FLOOR_SCALE = 1.6;

let hann: Float32Array | null = null;
/** 512-point Hann window, w[n] = 0.5 − 0.5 cos(2πn / (N − 1)) */
export function hannWindow(): Float32Array {
  if (hann) return hann;
  hann = new Float32Array(FRAME);
  for (let n = 0; n < FRAME; n++) hann[n] = 0.5 - 0.5 * Math.cos((2 * Math.PI * n) / (FRAME - 1));
  return hann;
}

/** The DFT bins of band b: [first, end), never the DC bin, never empty. */
export function bandBins(b: number): [number, number] {
  const first = Math.max(1, Math.round((b / BANDS) * TOP_BIN));
  const end = Math.max(first + 1, Math.round(((b + 1) / BANDS) * TOP_BIN));
  return [first, end];
}

const clamp01 = (x: number): number => (x < 0 ? 0 : x > 1 ? 1 : x);

/** RMS of a PCM16 frame, full scale = 1. */
export function rmsOf(frame: Int16Array): number {
  if (!frame.length) return 0;
  let s = 0;
  for (let i = 0; i < frame.length; i++) {
    const x = frame[i]! / 32768;
    s += x * x;
  }
  return Math.sqrt(s / frame.length);
}

const windowed = new Float32Array(FRAME);

/**
 * 24 band values (0..1) of one frame into `out`. A frame that is not 512 samples long gives all zeros.
 * Goertzel per bin: c = 2 cos(2πk/N), s = x[n]·w[n] + c·s1 − s2, power = s1² + s2² − c·s1·s2.
 * Band magnitude = √(Σ power) × 4 / N (a full-scale sine centred on a bin reads 1), value =
 * clamp((√max(0, magnitude − 1.6 × floor) − 0.02) × 2.4).
 */
export function voiceBars(frame: Int16Array, floor: number, out: Float32Array = new Float32Array(BANDS)): Float32Array {
  if (frame.length !== FRAME) return out.fill(0);
  const w = hannWindow();
  for (let n = 0; n < FRAME; n++) windowed[n] = (frame[n]! / 32768) * w[n]!;
  const less = FLOOR_SCALE * Math.max(0, floor);
  for (let b = 0; b < BANDS; b++) {
    const [first, end] = bandBins(b);
    let power = 0;
    for (let k = first; k < end; k++) {
      const c = 2 * Math.cos((2 * Math.PI * k) / FRAME);
      let s1 = 0;
      let s2 = 0;
      for (let n = 0; n < FRAME; n++) {
        const s = windowed[n]! + c * s1 - s2;
        s2 = s1;
        s1 = s;
      }
      power += s1 * s1 + s2 * s2 - c * s1 * s2;
    }
    const mag = (Math.sqrt(Math.max(0, power)) * 4) / FRAME;
    const d = Math.max(0, mag - less);
    out[b] = clamp01((Math.sqrt(d) - 0.02) * 2.4);
  }
  return out;
}

/** The level meter: one value 0..1 per frame from the frame RMS `e` and the noise floor `n`. */
export class LevelMeter {
  value = 0;
  /** target = clamp((√max(0, e − 1.6 n) − 0.02) × 3.2); up 55 % of the way per frame, down 18 % */
  step(e: number, n: number): number {
    const eff = Math.max(0, e - FLOOR_SCALE * Math.max(0, n));
    const target = clamp01((Math.sqrt(eff) - 0.02) * 3.2);
    this.value += (target - this.value) * (target > this.value ? 0.55 : 0.18);
    return this.value;
  }
  reset(): number {
    return (this.value = 0);
  }
}

/** Factory with the glossary's name (V05 §8 `levelMeter`). */
export const levelMeter = (): LevelMeter => new LevelMeter();

// ---------------------------------------------------------------- drawing

export const BAR_W = 2;
export const BAR_GAP = 2;
export const BAR_EASE = 0.32;
export const BAR_MIN = 2;
export const BAR_TOP = 0.92;
/** every bar at or below this is "silent": draw the faint line */
export const BAR_STILL = 2.05;
export const LINE_ALPHA = 0.35;

/** How many bars fit in `w` CSS pixels (one with reduced motion). */
export function barCount(w: number, reduced: boolean): number {
  return reduced ? 1 : Math.max(1, Math.floor((w + BAR_GAP) / (BAR_W + BAR_GAP)));
}

/** The band a bar shows: the middle bar(s) the lowest band, the outermost ones the highest. */
export function bandOf(i: number, n: number): number {
  const mid = (n - 1) / 2;
  const off = n % 2 === 0 ? 0.5 : 0;
  const d = Math.abs(i - mid) - off;
  const span = mid - off;
  const t = span > 0 ? Math.max(0, d) / span : 0;
  return Math.round(t * (BANDS - 1));
}

/**
 * One animation step: bar heights move 32 % of the way to their targets. `values` are the bands (or, with
 * reduced motion, `[level]`); `live` false = all targets at the minimum. Returns true when every bar is still.
 */
export function easeBars(bars: Float32Array, values: ArrayLike<number>, live: boolean, h: number, reduced: boolean): boolean {
  const top = Math.max(BAR_MIN, h * BAR_TOP);
  let still = true;
  for (let i = 0; i < bars.length; i++) {
    const v = live ? clamp01(reduced ? (values[0] ?? 0) : (values[bandOf(i, bars.length)] ?? 0)) : 0;
    const target = Math.max(BAR_MIN, v * top);
    bars[i] = bars[i]! + (target - bars[i]!) * BAR_EASE;
    if (bars[i]! > BAR_STILL) still = false;
  }
  if (still || !live) bars.fill(BAR_MIN);
  return still || !live;
}

const motionQuery = (): MediaQueryList | null =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => !!motionQuery()?.matches);
  useEffect(() => {
    const query = motionQuery();
    if (!query) return;
    const on = (): void => setReduced(query.matches);
    query.addEventListener?.('change', on);
    return () => query.removeEventListener?.('change', on);
  }, []);
  return reduced;
}

export interface VoiceBarsProps {
  /** the voice layer's frame tap (DockVoice.onFrame); absent = a flat line */
  subscribe?: ((fn: MicFrame) => () => void) | null;
  /** capture is on and not muted */
  live: boolean;
  className?: string;
}

/** The bars on a canvas; colour from `--accent` read each frame (follows the theme). */
export function VoiceBars({ subscribe, live, className }: VoiceBarsProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const reduced = useReducedMotion();
  const on = live && !!subscribe;
  useEffect(() => {
    const canvas = ref.current;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas?.getContext('2d') ?? null;
    } catch {
      ctx = null; // jsdom without a canvas implementation
    }
    if (!canvas || !ctx) return;
    const g = ctx;
    const bands = new Float32Array(BANDS);
    const meter = levelMeter();
    const level = [0];
    let bars = new Float32Array(0);
    let w = 0;
    let h = 0;
    const size = (): void => {
      const r = canvas.getBoundingClientRect();
      w = r.width || canvas.clientWidth || 64;
      h = r.height || canvas.clientHeight || 36;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.max(1, Math.round(w * dpr));
      canvas.height = Math.max(1, Math.round(h * dpr));
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      const n = barCount(w, reduced);
      if (n !== bars.length) bars = new Float32Array(n).fill(BAR_MIN);
    };
    const draw = (): void => {
      g.clearRect(0, 0, w, h);
      g.fillStyle = getComputedStyle(canvas).getPropertyValue('--accent').trim() || '#2563eb';
      const still = easeBars(bars, reduced ? level : bands, on, h, reduced);
      if (still) {
        g.globalAlpha = LINE_ALPHA;
        g.beginPath();
        if (g.roundRect) g.roundRect(0, (h - BAR_MIN) / 2, w, BAR_MIN, 1);
        else g.rect(0, (h - BAR_MIN) / 2, w, BAR_MIN);
        g.fill();
        g.globalAlpha = 1;
        return;
      }
      const n = bars.length;
      const total = n * BAR_W + (n - 1) * BAR_GAP;
      let x = (w - total) / 2;
      g.beginPath();
      for (let i = 0; i < n; i++, x += BAR_W + BAR_GAP) {
        const bh = bars[i]!;
        if (g.roundRect) g.roundRect(x, (h - bh) / 2, BAR_W, bh, Math.min(1, BAR_W / 2));
        else g.rect(x, (h - bh) / 2, BAR_W, bh);
      }
      g.fill();
    };
    size();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => (size(), draw())) : null;
    ro?.observe(canvas);
    let raf = 0;
    const off = on
      ? subscribe!((frame, floor, heard) => {
          if (heard) {
            voiceBars(frame, floor, bands);
            level[0] = meter.step(rmsOf(frame), floor);
          } else {
            bands.fill(0);
            level[0] = meter.reset();
          }
          if (reduced) draw();
        })
      : null;
    if (on && !reduced && typeof requestAnimationFrame === 'function') {
      const loop = (): void => {
        draw();
        raf = requestAnimationFrame(loop);
      };
      raf = requestAnimationFrame(loop);
    } else draw();
    return () => {
      if (raf) cancelAnimationFrame(raf);
      off?.();
      ro?.disconnect();
    };
  }, [subscribe, on, reduced]);
  return <canvas ref={ref} className={className ?? 'lt-bars'} aria-hidden="true" data-testid="voice-bars" data-live={on ? '1' : '0'} />;
}
